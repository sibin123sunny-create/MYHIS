"""Deaths and mortuary (MO).

One death record per patient (`mort_deaths`). *Deaths to register* is computed from where a death is noted today – the
ER disposition *Deceased*, the IP discharge type *Death*, a neonatal death, an ICU / NICU episode ended *Died*, or a
patient already marked Deceased – so those flows need no change. Registering sets `patients.patient_status =
'Deceased'`. The doctor completes the medical certificate of cause of death (WHO international form: Part I a–d with
intervals and ICD-10 codes, Part II, manner, pregnancy status). Medico-legal deaths carry the police report and a hold;
autopsy is tracked. The body is received into a fridge slot with an identification tag and released to the family,
a funeral service, the police or another facility only when no hold, no pending autopsy and (natural deaths) the
certificate is done.
"""
import csv
import io
from datetime import date, datetime

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .security import csv_writer as safe_csv_writer
from .modules import can, requires

bp = Blueprint("mortuary", __name__, url_prefix="/mortuary")

PLACES = ["Emergency", "Ward", "ICU", "NICU", "Operation theatre", "Labour room", "Brought in dead", "Other"]
MANNERS = ["Natural", "Accident", "Suicide", "Homicide", "Pending investigation", "Undetermined"]
NON_NATURAL = ("Accident", "Suicide", "Homicide", "Pending investigation", "Undetermined")
PREGNANCY = ["Not pregnant within the past year", "Pregnant at the time of death",
             "Pregnant within 42 days before death", "Pregnant 43 days to 1 year before death", "Unknown"]
AUTOPSY = ["Not required", "Requested", "Done"]
RELEASE_TO = ["Family", "Funeral service", "Police", "Another facility"]
STATUSES = ["Registered", "Certified"]
BODY_STATUSES = ["In mortuary", "Released"]
HELD_HOURS = 72
SOURCES = {"er": "ER disposition", "ip": "IP discharge (death)", "neonatal": "Neonatal death", "icu": "ICU", "nicu": "NICU",
           "status": "Patient marked deceased"}

PENDING_SQL = """
SELECT * FROM (
  SELECT e.patient_id, 'er' AS source, e.id AS ref_id, COALESCE(e.er_disposition_at, e.encounter_at) AS at, e.id AS encounter_id,
         NULL AS admission_id, 'Emergency' AS place
  FROM encounters e WHERE e.er_disposition = 'Deceased'
  UNION ALL
  SELECT a.patient_id, 'ip', a.id, COALESCE(a.discharged_at, a.advised_at), a.encounter_id, a.id, 'Ward'
  FROM admissions a WHERE a.discharge_type = 'Death'
  UNION ALL
  SELECT b.baby_patient_id, 'neonatal', b.id, b.died_at, NULL, NULL, 'Labour room'
  FROM ob_babies b WHERE b.outcome = 'Neonatal death' AND b.baby_patient_id IS NOT NULL
  UNION ALL
  SELECT i.patient_id, 'icu', i.id, i.ended_at, NULL, i.admission_id, 'ICU' FROM icu_episodes i WHERE i.status = 'Died'
  UNION ALL
  SELECT n.patient_id, 'nicu', n.id, n.ended_at, NULL, n.admission_id, 'NICU' FROM nicu_episodes n WHERE n.status = 'Died'
  UNION ALL
  SELECT p.id, 'status', p.id, NULL, NULL, NULL, 'Other' FROM patients p WHERE p.patient_status = 'Deceased'
) x WHERE NOT EXISTS (SELECT 1 FROM mort_deaths d WHERE d.patient_id = x.patient_id)"""

DEATH_SQL = """SELECT d.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.full_name_ar,
                      doc.full_name AS certifier_name, ru.full_name AS registered_by_name
               FROM mort_deaths d JOIN patients p ON p.id = d.patient_id
               LEFT JOIN doctors doc ON doc.id = d.certified_doctor_id LEFT JOIN users ru ON ru.id = d.registered_by"""


def seed_mortuary(db):
    if not db.execute("SELECT 1 FROM mort_slots LIMIT 1").fetchone():
        db.executemany("INSERT INTO mort_slots (code, location) VALUES (?, 'Mortuary')", [(f"F1-{i}",) for i in range(1, 5)])


def pending(db):
    """Deaths noted elsewhere without a death record, one row per patient (earliest source)."""
    rows = {}
    for r in db.execute(f"""{PENDING_SQL} ORDER BY at""").fetchall():
        rows.setdefault(r["patient_id"], r)
    if not rows:
        return []
    pats = {p["id"]: p for p in db.execute(
        f"SELECT id, full_name, mrn, gender FROM patients WHERE deleted = 0 AND id IN ({','.join('?' * len(rows))})", list(rows))}
    return [{"r": r, "p": pats[pid]} for pid, r in rows.items() if pid in pats]


def _death(db, did):
    d = db.execute(f"{DEATH_SQL} WHERE d.id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    return d


def _dt(v):
    v = (v or "").replace("T", " ").strip()[:16]
    try:
        datetime.strptime(v, "%Y-%m-%d %H:%M")
        return v
    except ValueError:
        return None


def hours_held(b, now=None):
    try:
        end = datetime.strptime(b["released_at"][:16], "%Y-%m-%d %H:%M") if b["released_at"] else (now or datetime.now())
        return round((end - datetime.strptime(b["received_at"][:16], "%Y-%m-%d %H:%M")).total_seconds() / 3600, 1)
    except (TypeError, ValueError):
        return None


def release_problems(db, d, b):
    """What stops the body from being released (empty = may be released)."""
    problems = []
    if d["police_hold"] and not d["hold_lifted_at"]:
        problems.append("The police hold must be lifted first.")
    if d["autopsy"] == "Requested":
        problems.append("The autopsy is requested: record it as done first.")
    if d["manner"] in (None, "Natural") and not d["police_hold"] and d["status"] != "Certified":
        problems.append("The cause of death must be certified first.")
    if b["status"] != "In mortuary":
        problems.append("The body is not in the mortuary.")
    return problems


@bp.route("/")
@requires("mortuary", "view")
def index():
    db = get_db()
    tab = request.args.get("tab") or "To register"
    deaths = []
    if tab != "To register":
        where = {"Certificate due": "d.status = 'Registered'", "In mortuary": "b.status = 'In mortuary'",
                 "Released": "b.status = 'Released'"}.get(tab, "1 = 1")
        deaths = db.execute(f"""SELECT d.*, p.full_name AS patient_name, p.mrn, b.id AS body_id, b.status AS body_status,
                                       b.received_at, b.released_at, s.code AS slot
                                FROM mort_deaths d JOIN patients p ON p.id = d.patient_id
                                LEFT JOIN mort_bodies b ON b.death_id = d.id LEFT JOIN mort_slots s ON s.id = b.slot_id
                                WHERE {where} ORDER BY d.died_at DESC LIMIT 300""").fetchall()
    rows = pending(db) if tab == "To register" else []
    slots = db.execute("""SELECT s.*, b.id AS body_id, b.received_at, p.full_name AS patient_name, d.id AS death_id
                          FROM mort_slots s LEFT JOIN mort_bodies b ON b.slot_id = s.id AND b.status = 'In mortuary'
                          LEFT JOIN mort_deaths d ON d.id = b.death_id LEFT JOIN patients p ON p.id = d.patient_id
                          WHERE s.active = 1 ORDER BY s.code""").fetchall()
    return render_template("mortuary/index.html", tab=tab, rows=rows, deaths=deaths, slots=slots, sources=SOURCES,
                           held_hours=HELD_HOURS, hours_held=hours_held)


@bp.route("/register", methods=("GET", "POST"))
@requires("mortuary", "create")
def register():
    """Register a death: from a pending source (`pid` + source) or a brought-in-dead patient by MRN."""
    db = get_db()
    pid = request.values.get("pid", type=int)
    mrn = (request.values.get("mrn") or "").strip()
    if not pid and mrn:
        p = db.execute("SELECT id FROM patients WHERE mrn = ? AND deleted = 0", (mrn,)).fetchone()
        if p is None:
            flash("No patient with that MRN.", "error")
            return redirect(url_for("mortuary.index"))
        pid = p["id"]
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None
    if p is None:
        abort(404)
    existing = db.execute("SELECT id FROM mort_deaths WHERE patient_id = ?", (pid,)).fetchone()
    if existing:
        return redirect(url_for("mortuary.view", did=existing["id"]))
    src = next((x["r"] for x in pending(db) if x["r"]["patient_id"] == pid), None)
    if request.method == "POST":
        f = request.form
        died = _dt(f.get("died_at"))
        place = f.get("place")
        errors = []
        if not died:
            errors.append("Enter the date and time of death.")
        elif died > datetime.now().strftime("%Y-%m-%d %H:%M"):
            errors.append("The time of death can't be in the future.")
        if place not in PLACES:
            errors.append("Choose the place of death.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("mortuary.register", pid=pid))
        from .diagnostics import next_no
        no = next_no(db, "mort_deaths", "death_no", "DTH")
        ml = 1 if f.get("medico_legal") or place == "Brought in dead" else 0
        did = db.execute("""INSERT INTO mort_deaths (death_no, patient_id, died_at, place, source, source_id, encounter_id,
                                admission_id, medico_legal, registered_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (no, pid, died, place, src["source"] if src else "manual", src["ref_id"] if src else None,
                          src["encounter_id"] if src else None, src["admission_id"] if src else None, ml, g.user["id"])).lastrowid
        db.execute("UPDATE patients SET patient_status = 'Deceased' WHERE id = ?", (pid,))
        audit("create", "mort_death", did)
        audit("deceased", "patient", pid)
        db.commit()
        flash(f"Death {no} registered.", "success")
        return redirect(url_for("mortuary.view", did=did))
    default_at = (src["at"] or "")[:16].replace(" ", "T") if src else ""
    return render_template("mortuary/register.html", p=p, src=src, sources=SOURCES, places=PLACES, default_at=default_at,
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


@bp.route("/<int:did>")
@requires("mortuary", "view")
def view(did):
    db = get_db()
    d = _death(db, did)
    b = db.execute("""SELECT b.*, s.code AS slot FROM mort_bodies b LEFT JOIN mort_slots s ON s.id = b.slot_id
                      WHERE b.death_id = ?""", (did,)).fetchone()
    corrections = db.execute("""SELECT c.*, u.full_name AS by_name FROM mort_corrections c LEFT JOIN users u ON u.id = c.created_by
                                WHERE c.death_id = ? ORDER BY c.id""", (did,)).fetchall()
    free = db.execute("""SELECT s.* FROM mort_slots s WHERE s.active = 1 AND NOT EXISTS
                         (SELECT 1 FROM mort_bodies b WHERE b.slot_id = s.id AND b.status = 'In mortuary') ORDER BY s.code""").fetchall()
    doctors = db.execute("SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall()
    return render_template("mortuary/view.html", d=d, b=b, corrections=corrections, free=free, doctors=doctors,
                           manners=MANNERS, pregnancy=PREGNANCY, autopsy=AUTOPSY, release_to=RELEASE_TO,
                           problems=release_problems(db, d, b) if b else [], held=hours_held(b) if b else None,
                           held_hours=HELD_HOURS, now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
                           woman=_pregnancy_applies(d))


def _age_years(dob, at):
    try:
        b = datetime.strptime(dob[:10], "%Y-%m-%d")
        a = datetime.strptime(at[:10], "%Y-%m-%d")
        return a.year - b.year - ((a.month, a.day) < (b.month, b.day))
    except (TypeError, ValueError):
        return None


def _pregnancy_applies(d):
    age = _age_years(d["date_of_birth"], d["died_at"])
    return d["gender"] == "Female" and (age is None or 10 <= age <= 54)


def _icd(db, code):
    code = (code or "").strip().upper()[:10]
    if not code:
        return None, None
    r = db.execute("SELECT code FROM icd10_codes WHERE code = ? AND active = 1", (code,)).fetchone()
    return (r["code"], None) if r else (None, code)


@bp.route("/<int:did>/certify", methods=("POST",))
@requires("mortuary", "verify")
def certify(did):
    """Medical certificate of cause of death (WHO form). Once certified, changes need a reason (kept)."""
    db = get_db()
    d = _death(db, did)
    f = request.form
    errors = []
    causes = {}
    for k in "abcd":
        text = (f.get(f"cause_{k}") or "").strip()[:200]
        code, bad = _icd(db, f.get(f"icd_{k}"))
        if bad:
            errors.append(f"Line {k}: {bad} is not in the ICD-10 code list.")
        causes[k] = (text or None, (f.get(f"interval_{k}") or "").strip()[:40] or None, code)
    if not causes["a"][0]:
        errors.append("Enter the disease or condition directly leading to death (line a).")
    manner = f.get("manner")
    if manner not in MANNERS:
        errors.append("Choose the manner of death.")
    doctor = db.execute("SELECT id FROM doctors WHERE id = ? AND active = 1", (f.get("doctor_id", type=int),)).fetchone()
    if doctor is None:
        errors.append("Choose the certifying doctor.")
    preg = f.get("pregnancy") if f.get("pregnancy") in PREGNANCY else None
    if _pregnancy_applies(d) and not preg:
        errors.append("Enter the pregnancy status (women aged 10–54).")
    ml = 1 if f.get("medico_legal") or manner in NON_NATURAL else 0
    police = (f.get("police_report") or "").strip()[:60] or None
    if ml and not police:
        errors.append("A medico-legal death needs the police report number.")
    reason = (f.get("reason") or "").strip()[:300]
    if d["status"] == "Certified" and not reason:
        errors.append("The certificate is already issued: enter the reason for the correction.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("mortuary.view", did=did) + "#certificate")
    if d["status"] == "Certified":
        db.execute("INSERT INTO mort_corrections (death_id, previous, reason, created_by) VALUES (?, ?, ?, ?)",
                   (did, f"{d['cause_a']} [{d['icd_a'] or ''}] / {d['manner']}", reason, g.user["id"]))
    vals = []
    for k in "abcd":
        vals += list(causes[k])
    underlying = next((causes[k][2] or causes[k][0] for k in "dcba" if causes[k][0]), None)
    db.execute(f"""UPDATE mort_deaths SET cause_a = ?, interval_a = ?, icd_a = ?, cause_b = ?, interval_b = ?, icd_b = ?,
                   cause_c = ?, interval_c = ?, icd_c = ?, cause_d = ?, interval_d = ?, icd_d = ?, contributing = ?,
                   underlying = ?, manner = ?, pregnancy = ?, medico_legal = ?, police_report = ?,
                   police_hold = CASE WHEN ? AND hold_lifted_at IS NULL THEN 1 ELSE police_hold END,
                   certified_doctor_id = ?, certified_at = datetime('now', 'localtime'), certified_by = ?, status = 'Certified'
                   WHERE id = ?""",
               (*vals, (f.get("contributing") or "").strip()[:300] or None, underlying, manner, preg, ml, police, ml,
                doctor["id"], g.user["id"], did))
    audit("certify", "mort_death", did)
    db.commit()
    flash("Cause of death certified." if d["status"] != "Certified" else "Certificate corrected.", "success")
    return redirect(url_for("mortuary.view", did=did))


@bp.route("/<int:did>/legal", methods=("POST",))
@requires("mortuary", "edit")
def legal(did):
    """Police hold lifted (by whom / reference), autopsy requested / done with findings."""
    db = get_db()
    d = _death(db, did)
    f = request.form
    what = f.get("what")
    if what == "lift_hold":
        ref = (f.get("hold_lifted_ref") or "").strip()[:100]
        if not d["police_hold"] or d["hold_lifted_at"]:
            flash("There is no police hold to lift.", "error")
        elif not ref:
            flash("Enter the police release reference.", "error")
        else:
            db.execute("""UPDATE mort_deaths SET hold_lifted_at = datetime('now', 'localtime'), hold_lifted_ref = ?, hold_lifted_by = ?
                          WHERE id = ?""", (ref, g.user["id"], did))
            audit("lift_hold", "mort_death", did)
            db.commit()
            flash("Police hold lifted.", "success")
    elif what == "autopsy":
        status = f.get("autopsy")
        findings = (f.get("autopsy_findings") or "").strip()[:2000] or None
        if status not in AUTOPSY:
            flash("Choose the autopsy status.", "error")
        elif status == "Done" and not findings:
            flash("Enter the autopsy findings.", "error")
        else:
            db.execute("UPDATE mort_deaths SET autopsy = ?, autopsy_findings = ? WHERE id = ?", (status, findings, did))
            audit("autopsy", "mort_death", did, status)
            db.commit()
            flash(f"Autopsy: {status}.", "success")
    else:
        abort(400)
    return redirect(url_for("mortuary.view", did=did) + "#legal")


@bp.route("/<int:did>/receive", methods=("POST",))
@requires("mortuary", "create")
def receive(did):
    """Receive the body: tag number, fridge slot (one body per slot), identification, belongings."""
    db = get_db()
    _death(db, did)
    f = request.form
    if db.execute("SELECT 1 FROM mort_bodies WHERE death_id = ?", (did,)).fetchone():
        flash("The body is already received.", "error")
        return redirect(url_for("mortuary.view", did=did))
    slot = db.execute("""SELECT * FROM mort_slots s WHERE s.id = ? AND s.active = 1 AND NOT EXISTS
                         (SELECT 1 FROM mort_bodies b WHERE b.slot_id = s.id AND b.status = 'In mortuary')""",
                      (f.get("slot_id", type=int),)).fetchone()
    ident = (f.get("identified_by") or "").strip()[:150]
    errors = []
    if slot is None:
        errors.append("Choose a free fridge slot.")
    if not ident:
        errors.append("Enter who identified the body (name and relation or staff).")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("mortuary.view", did=did) + "#body")
    from .diagnostics import next_no
    tag = next_no(db, "mort_bodies", "tag_no", "MT")
    bid = db.execute("""INSERT INTO mort_bodies (death_id, tag_no, slot_id, received_from, identified_by, belongings, received_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (did, tag, slot["id"], (f.get("received_from") or "").strip()[:100] or None, ident,
                      (f.get("belongings") or "").strip()[:500] or None, g.user["id"])).lastrowid
    audit("receive", "mort_body", bid, slot["code"])
    db.commit()
    flash(f"Body received: tag {tag}, slot {slot['code']}.", "success")
    return redirect(url_for("mortuary.view", did=did) + "#body")


@bp.route("/<int:did>/move", methods=("POST",))
@requires("mortuary", "edit")
def move(did):
    db = get_db()
    _death(db, did)
    b = db.execute("SELECT * FROM mort_bodies WHERE death_id = ? AND status = 'In mortuary'", (did,)).fetchone()
    slot = db.execute("""SELECT * FROM mort_slots s WHERE s.id = ? AND s.active = 1 AND NOT EXISTS
                         (SELECT 1 FROM mort_bodies x WHERE x.slot_id = s.id AND x.status = 'In mortuary')""",
                      (request.form.get("slot_id", type=int),)).fetchone()
    if b is None or slot is None:
        flash("Choose a free fridge slot.", "error")
    else:
        db.execute("UPDATE mort_bodies SET slot_id = ?, preparation = COALESCE(?, preparation) WHERE id = ?",
                   (slot["id"], (request.form.get("preparation") or "").strip()[:300] or None, b["id"]))
        audit("move", "mort_body", b["id"], slot["code"])
        db.commit()
        flash(f"Moved to slot {slot['code']}.", "success")
    return redirect(url_for("mortuary.view", did=did) + "#body")


@bp.route("/<int:did>/release", methods=("POST",))
@requires("mortuary", "release")
def release(did):
    db = get_db()
    d = _death(db, did)
    b = db.execute("SELECT * FROM mort_bodies WHERE death_id = ?", (did,)).fetchone()
    if b is None:
        abort(404)
    f = request.form
    errors = release_problems(db, d, b)
    to = f.get("release_to")
    name, rel = (f.get("receiver_name") or "").strip()[:150], (f.get("receiver_relation") or "").strip()[:60]
    idno, phone = (f.get("receiver_id") or "").strip()[:40], (f.get("receiver_phone") or "").strip()[:20]
    if to not in RELEASE_TO:
        errors.append("Choose to whom the body is released.")
    if not (name and idno):
        errors.append("Enter the receiver's name and ID number.")
    if to == "Family" and not rel:
        errors.append("Enter the receiver's relation to the deceased.")
    if to == "Another facility" and not (f.get("destination") or "").strip():
        errors.append("Enter the receiving facility.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("mortuary.view", did=did) + "#body")
    db.execute("""UPDATE mort_bodies SET status = 'Released', released_at = datetime('now', 'localtime'), released_by = ?,
                  release_to = ?, receiver_name = ?, receiver_relation = ?, receiver_id = ?, receiver_phone = ?, destination = ?
                  WHERE id = ?""", (g.user["id"], to, name, rel or None, idno, phone or None,
                                    (f.get("destination") or "").strip()[:150] or None, b["id"]))
    audit("release", "mort_body", b["id"], to)
    db.commit()
    flash(f"Body released to {name}.", "success")
    return redirect(url_for("mortuary.view", did=did))


@bp.route("/<int:did>/certificate")
@requires("mortuary", "print")
def certificate(did):
    db = get_db()
    d = _death(db, did)
    if d["status"] != "Certified":
        flash("The certificate is printed after the cause of death is certified.", "error")
        return redirect(url_for("mortuary.view", did=did))
    audit("print_certificate", "mort_death", did)
    db.commit()
    return render_template("mortuary/certificate.html", d=d)


@bp.route("/<int:did>/tag")
@requires("mortuary", "print")
def tag(did):
    db = get_db()
    d = _death(db, did)
    b = db.execute("SELECT b.*, s.code AS slot FROM mort_bodies b LEFT JOIN mort_slots s ON s.id = b.slot_id WHERE b.death_id = ?",
                   (did,)).fetchone()
    if b is None:
        abort(404)
    from .barcode import code128_svg
    audit("print_tag", "mort_body", b["id"])
    db.commit()
    return render_template("mortuary/tag.html", d=d, b=b, barcode=code128_svg(b["tag_no"], height=40))


@bp.route("/slots", methods=("GET", "POST"))
@requires("mortuary", "view")
def slots():
    db = get_db()
    if request.method == "POST":
        if not can("mortuary", "edit"):
            abort(403)
        f = request.form
        if f.get("id"):
            db.execute("""UPDATE mort_slots SET active = 1 - active WHERE id = ? AND NOT EXISTS
                          (SELECT 1 FROM mort_bodies b WHERE b.slot_id = mort_slots.id AND b.status = 'In mortuary')""",
                       (f.get("id", type=int),))
        else:
            code = (f.get("code") or "").strip().upper()[:20]
            if not code:
                flash("Enter the slot code.", "error")
                return redirect(url_for("mortuary.slots"))
            db.execute("INSERT OR IGNORE INTO mort_slots (code, location) VALUES (?, ?)",
                       (code, (f.get("location") or "").strip()[:60] or "Mortuary"))
        audit("update", "mort_slot", None)
        db.commit()
        flash("Saved.", "success")
        return redirect(url_for("mortuary.slots"))
    return render_template("mortuary/slots.html", slots=db.execute(
        """SELECT s.*, (SELECT COUNT(*) FROM mort_bodies b WHERE b.slot_id = s.id AND b.status = 'In mortuary') AS occupied
           FROM mort_slots s ORDER BY s.active DESC, s.code""").fetchall())


@bp.route("/report")
@requires("mortuary", "view")
def report():
    db = get_db()
    today = date.today()
    d_from = (request.args.get("from") or today.replace(day=1).isoformat())[:10]
    d_to = (request.args.get("to") or today.isoformat())[:10]
    rows = db.execute(f"""{DEATH_SQL} WHERE date(d.died_at) BETWEEN ? AND ? ORDER BY d.died_at""", (d_from, d_to)).fetchall()
    by = {}
    for key in ("place", "manner", "underlying"):
        counts = {}
        for r in rows:
            k = r[key] or "Not certified"
            counts[k] = counts.get(k, 0) + 1
        by[key] = sorted(counts.items(), key=lambda x: (-x[1], x[0]))
    if request.args.get("format") == "csv":
        buf = io.StringIO()
        w = safe_csv_writer(buf)
        w.writerow(["Death no.", "MRN", "Patient", "Died at", "Place", "Manner", "Underlying cause", "Medico-legal"])
        for r in rows:
            w.writerow([r["death_no"], r["mrn"], r["patient_name"], r["died_at"], r["place"], r["manner"] or "",
                        r["underlying"] or "", "Yes" if r["medico_legal"] else ""])
        audit("export", "mort_report", None)
        db.commit()
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=deaths-{d_from}-{d_to}.csv"})
    return render_template("mortuary/report.html", rows=rows, by=by, d_from=d_from, d_to=d_to)
