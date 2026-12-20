"""Labour & Delivery (M3): labour episodes and the WHO Labour Care Guide (partograph) observations.

M3-1 records the labour of an antenatal pregnancy (`ob_labours`, one open per pregnancy) and its observations
(`ob_partograph_entries`). Alerts follow the WHO Labour Care Guide (2020): the active first stage starts at 5 cm and a
dilatation that has not advanced within its time limit, or a vital sign outside its range, is flagged. Alerts are
worked out from the entries each time; nothing derived is stored. M3-2 adds the delivery and the babies.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("labour", __name__, url_prefix="/obstetrics/labour")

STATUSES = ["In labour", "Delivered", "Transferred", "Cancelled"]
MEMBRANES = ["Intact", "Ruptured"]
LIQUOR = ["Intact", "Clear", "Meconium (thin)", "Meconium (thick)", "Blood-stained", "Absent"]
MOULDING = ["0", "+", "++", "+++"]
URINE = ["Nil", "Trace", "+", "++", "+++"]
END_REASONS = ["Transferred", "Cancelled"]  # Delivered is set by recording the delivery (M3-2)
# Labour Care Guide: hours a dilatation may stay unchanged in the active first stage before an alert.
PROGRESS_LIMIT_H = {5: 6, 6: 5, 7: 3, 8: 2.5, 9: 2}
ALERTS = ["Fetal heart rate below 110 or 160 and over", "Contractions 2 or fewer, or more than 5, in 10 minutes",
          "Maternal pulse below 60 or 120 and over", "Systolic BP below 80 or 140 and over", "Diastolic BP 90 and over",
          "Temperature below 35.0 or 37.5 °C and over", "Meconium (thick) or blood-stained liquor", "Moulding +++"]


def _ts(s):
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def entry_alerts(e):
    """The Labour Care Guide alerts of one observation (a list of ALERTS texts)."""
    out = []
    if e["fhr"] is not None and (e["fhr"] < 110 or e["fhr"] >= 160):
        out.append(ALERTS[0])
    if e["contractions_10min"] is not None and (e["contractions_10min"] <= 2 or e["contractions_10min"] > 5):
        out.append(ALERTS[1])
    if e["pulse"] is not None and (e["pulse"] < 60 or e["pulse"] >= 120):
        out.append(ALERTS[2])
    if e["bp_systolic"] is not None and (e["bp_systolic"] < 80 or e["bp_systolic"] >= 140):
        out.append(ALERTS[3])
    if e["bp_diastolic"] is not None and e["bp_diastolic"] >= 90:
        out.append(ALERTS[4])
    if e["temperature"] is not None and (e["temperature"] < 35.0 or e["temperature"] >= 37.5):
        out.append(ALERTS[5])
    if e["liquor"] in ("Meconium (thick)", "Blood-stained"):
        out.append(ALERTS[6])
    if e["moulding"] == "+++":
        out.append(ALERTS[7])
    return out


def progress(labour, entries, parity, now=None):
    """{'active_at', 'second_at', 'last_cm', 'alert'}: the active first stage starts at the first 5 cm or more; the
    alert is a dilatation unchanged past its Labour Care Guide limit, or a long second stage (10 cm)."""
    now = now or datetime.now()
    out = {"active_at": None, "second_at": None, "last_cm": None, "alert": None}
    timed = [(e, _ts(e["observed_at"])) for e in entries if e["dilatation_cm"] is not None and _ts(e["observed_at"])]
    if not timed:
        return out
    timed.sort(key=lambda x: x[1])
    for e, t in timed:
        if out["active_at"] is None and e["dilatation_cm"] >= 5:
            out["active_at"] = t
        if out["second_at"] is None and e["dilatation_cm"] >= 10:
            out["second_at"] = t
    last_cm = timed[-1][0]["dilatation_cm"]
    out["last_cm"] = last_cm
    if labour["status"] != "In labour":
        return out
    if last_cm >= 10 and out["second_at"]:
        limit = 3 if not parity else 2  # nulliparous 3 h, parous 2 h
        hours = (now - out["second_at"]).total_seconds() / 3600
        if hours >= limit:
            out["alert"] = f"Second stage {limit} h or longer"
    elif last_cm in PROGRESS_LIMIT_H:
        since = min(t for e, t in timed if e["dilatation_cm"] == last_cm)
        hours = (now - since).total_seconds() / 3600
        if hours >= PROGRESS_LIMIT_H[last_cm]:
            out["alert"] = f"No progress from {last_cm} cm for {PROGRESS_LIMIT_H[last_cm]:g} h or longer"
    return out


def cervicograph_svg(entries, active_at):
    """A small dilatation-over-time chart (server-side SVG): x = hours from the active phase (or first entry), y = cm."""
    pts = sorted((_ts(e["observed_at"]), e["dilatation_cm"]) for e in entries
                 if e["dilatation_cm"] is not None and _ts(e["observed_at"]))
    if not pts:
        return ""
    start = active_at or pts[0][0]
    w, h, left, top, hours = 520, 220, 34, 10, 12
    pw, ph = w - left - 10, h - top - 26
    x = lambda t: left + max(0.0, min(hours, (t - start).total_seconds() / 3600)) / hours * pw
    y = lambda cm: top + (10 - cm) / 10 * ph
    parts = [f'<svg class="cervicograph" viewBox="0 0 {w} {h}" width="{w}" height="{h}" dir="ltr" role="img" '
             f'aria-label="Cervicograph">']
    for cm in range(0, 11, 1):
        parts.append(f'<line x1="{left}" y1="{y(cm):.1f}" x2="{left + pw}" y2="{y(cm):.1f}" stroke="#ddd"/>'
                     f'<text x="4" y="{y(cm) + 4:.1f}" font-size="10">{cm}</text>')
    for hr in range(0, hours + 1, 2):
        xx = left + hr / hours * pw
        parts.append(f'<line x1="{xx:.1f}" y1="{top}" x2="{xx:.1f}" y2="{top + ph}" stroke="#eee"/>'
                     f'<text x="{xx - 4:.1f}" y="{h - 8}" font-size="10">{hr}h</text>')
    parts.append(f'<line x1="{left}" y1="{y(5):.1f}" x2="{left + pw}" y2="{y(5):.1f}" stroke="#c77" stroke-dasharray="4"/>')
    line = " ".join(f"{x(t):.1f},{y(cm):.1f}" for t, cm in pts if t >= start)
    if line:
        parts.append(f'<polyline points="{line}" fill="none" stroke="#2a6" stroke-width="2"/>')
    for t, cm in pts:
        if t >= start:
            parts.append(f'<circle cx="{x(t):.1f}" cy="{y(cm):.1f}" r="3.5" fill="#2a6"/>')
    parts.append("</svg>")
    return "".join(parts)


def _labour(db, lid):
    lb = db.execute("""SELECT l.*, p.patient_id, p.para, p.gravida, p.lmp_date, p.edd_date, p.status AS pregnancy_status,
                              pt.full_name AS patient_name, pt.mrn, pt.date_of_birth
                       FROM ob_labours l JOIN ob_pregnancies p ON p.id = l.pregnancy_id
                       JOIN patients pt ON pt.id = p.patient_id WHERE l.id = ? AND pt.deleted = 0""", (lid,)).fetchone()
    if lb is None:
        abort(404)
    return lb


def _entries(db, lid):
    return db.execute("""SELECT e.*, u.full_name AS recorded_by_name FROM ob_partograph_entries e
                         LEFT JOIN users u ON u.id = e.recorded_by WHERE e.labour_id = ?
                         ORDER BY e.observed_at, e.id""", (lid,)).fetchall()


def _dt_field(value):
    """A 'YYYY-MM-DDTHH:MM' form value as a stored local timestamp, or None."""
    value = (value or "").strip().replace("T", " ")
    try:
        return datetime.strptime(value[:16], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:00")
    except ValueError:
        return None


@bp.route("/")
@requires("labour", "view")
def index():
    db = get_db()
    status = request.args.get("status") if request.args.get("status") in STATUSES else "In labour"
    rows = db.execute("""SELECT l.*, pt.full_name AS patient_name, pt.mrn, p.para FROM ob_labours l
                         JOIN ob_pregnancies p ON p.id = l.pregnancy_id JOIN patients pt ON pt.id = p.patient_id
                         WHERE l.status = ? AND pt.deleted = 0 ORDER BY l.started_at DESC LIMIT 300""", (status,)).fetchall()
    board = []
    for r in rows:
        entries = _entries(db, r["id"])
        prog = progress(r, entries, r["para"])
        last = entries[-1] if entries else None
        board.append({"l": r, "last": last, "progress": prog,
                      "alerts": len(entry_alerts(last)) if last else 0})
    return render_template("labour/index.html", board=board, status=status, statuses=STATUSES)


@bp.route("/start", methods=("GET", "POST"))
@requires("labour", "create")
def start():
    """Find the mother (by MRN, name or phone) and start labour on her active pregnancy."""
    from .ipd import current_admission
    db = get_db()
    q = (request.values.get("q") or "").strip()
    if request.method == "POST":
        preg = db.execute("""SELECT p.* FROM ob_pregnancies p JOIN patients pt ON pt.id = p.patient_id
                             WHERE p.id = ? AND pt.deleted = 0""", (request.form.get("pregnancy_id", type=int),)).fetchone()
        if preg is None:
            abort(404)
        if preg["status"] != "Active":
            flash("This pregnancy episode is closed.", "error")
            return redirect(url_for("labour.start"))
        if db.execute("SELECT 1 FROM ob_labours WHERE pregnancy_id = ? AND status = 'In labour'", (preg["id"],)).fetchone():
            flash("This pregnancy already has a labour in progress.", "error")
            return redirect(url_for("labour.start"))
        f = request.form
        onset = _dt_field(f.get("onset_at"))
        rom = _dt_field(f.get("rom_at"))
        membranes = f.get("membranes") if f.get("membranes") in MEMBRANES else "Intact"
        now = datetime.now().strftime("%Y-%m-%d %H:%M:00")
        errors = []
        if f.get("onset_at") and not onset:
            errors.append("Enter a valid onset time.")
        if onset and onset > now:
            errors.append("The onset time can't be in the future.")
        if membranes == "Ruptured" and f.get("rom_at") and not rom:
            errors.append("Enter a valid time the membranes ruptured.")
        if rom and rom > now:
            errors.append("The rupture time can't be in the future.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("labour.start", q=q))
        adm = current_admission(db, preg["patient_id"])
        er = None if adm else db.execute("""SELECT id FROM encounters WHERE patient_id = ? AND status = 'Open'
                                            AND encounter_type = 'ER' ORDER BY id DESC LIMIT 1""",
                                         (preg["patient_id"],)).fetchone()
        lid = db.execute("""INSERT INTO ob_labours (pregnancy_id, admission_id, encounter_id, onset_at, membranes, rom_at,
                                                    companion, notes, started_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (preg["id"], adm["id"] if adm else None, er["id"] if er else None, onset, membranes,
                          rom if membranes == "Ruptured" else None, (f.get("companion") or "").strip()[:100] or None,
                          (f.get("notes") or "").strip()[:1000] or None, g.user["id"])).lastrowid
        audit("create", "ob_labour", lid)
        db.commit()
        flash("Labour started.", "success")
        return redirect(url_for("labour.view", lid=lid))
    found = []
    if len(q) >= 2:
        like = f"%{q}%"
        found = db.execute("""SELECT pt.id AS patient_id, pt.full_name, pt.mrn, pt.phone, p.id AS pregnancy_id,
                                     p.lmp_date, p.edd_date,
                                     (SELECT l.id FROM ob_labours l WHERE l.pregnancy_id = p.id AND l.status = 'In labour') AS labour_id
                              FROM patients pt LEFT JOIN ob_pregnancies p ON p.patient_id = pt.id AND p.status = 'Active'
                              WHERE pt.deleted = 0 AND (pt.full_name LIKE ? OR pt.mrn LIKE ? OR pt.phone LIKE ?)
                              ORDER BY pt.full_name LIMIT 30""", (like, like, like)).fetchall()
    return render_template("labour/start.html", q=q, found=found, membranes=MEMBRANES,
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


@bp.route("/<int:lid>")
@requires("labour", "view")
def view(lid):
    db = get_db()
    lb = _labour(db, lid)
    entries = _entries(db, lid)
    prog = progress(lb, entries, lb["para"])
    rows = [{"e": e, "alerts": entry_alerts(e)} for e in entries]
    d, babies = _delivery(db, lid)
    return render_template("labour/view.html", lb=lb, rows=rows, prog=prog, d=d,
                           d_flags=delivery_flags(d) if d else [],
                           babies=[{"b": b, "flags": baby_flags(b), "death": death_kind(b),
                                    "cradle": cradle_of_baby(db, b["id"]),
                                    "visit": baby_visit(db, b["baby_patient_id"]) if b["baby_patient_id"] else None}
                                   for b in babies], nb_summary=_nb_summary,
                           chart=cervicograph_svg(entries, prog["active_at"]), liquor=LIQUOR, moulding=MOULDING,
                           urine=URINE, end_reasons=END_REASONS, now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


def _int(f, name, lo, hi, label, errors):
    v = (f.get(name) or "").strip()
    if not v:
        return None
    if not v.isdigit() or not lo <= int(v) <= hi:
        errors.append(f"{label}: enter a whole number from {lo} to {hi}.")
        return None
    return int(v)


@bp.route("/<int:lid>/entry", methods=("POST",))
@requires("labour", "create")
def add_entry(lid):
    """Record one partograph observation (any of the values; the time must not be before the last one)."""
    db = get_db()
    lb = _labour(db, lid)
    back = redirect(url_for("labour.view", lid=lid) + "#entry")
    if lb["status"] != "In labour":
        flash("This labour is no longer in progress.", "error")
        return back
    f = request.form
    errors = []
    at = _dt_field(f.get("observed_at"))
    now = datetime.now().strftime("%Y-%m-%d %H:%M:59")
    if not at:
        errors.append("Enter the time of the observation.")
    elif at > now:
        errors.append("The observation time can't be in the future.")
    else:
        last = db.execute("SELECT MAX(observed_at) FROM ob_partograph_entries WHERE labour_id = ?", (lid,)).fetchone()[0]
        if last and at < last:
            errors.append("The observation time can't be before the last observation.")
    vals = {
        "dilatation_cm": _int(f, "dilatation_cm", 0, 10, "Cervical dilatation (cm)", errors),
        "descent_fifths": _int(f, "descent_fifths", 0, 5, "Descent (fifths palpable)", errors),
        "contractions_10min": _int(f, "contractions_10min", 0, 10, "Contractions in 10 minutes", errors),
        "contraction_seconds": _int(f, "contraction_seconds", 0, 300, "Contraction duration (seconds)", errors),
        "fhr": _int(f, "fhr", 40, 240, "Fetal heart rate", errors),
        "pulse": _int(f, "pulse", 20, 250, "Maternal pulse", errors),
        "bp_systolic": _int(f, "bp_systolic", 40, 300, "Systolic BP", errors),
        "bp_diastolic": _int(f, "bp_diastolic", 20, 200, "Diastolic BP", errors),
    }
    temp = (f.get("temperature") or "").strip()
    try:
        vals["temperature"] = round(float(temp), 1) if temp else None
        if vals["temperature"] is not None and not 30 <= vals["temperature"] <= 45:
            raise ValueError
    except ValueError:
        errors.append("Temperature: enter a number from 30 to 45.")
        vals["temperature"] = None
    for key, options in (("liquor", LIQUOR), ("moulding", MOULDING), ("urine", URINE)):
        v = f.get(key) or ""
        if v and v not in options:
            errors.append("Choose a value from the list.")
        vals[key] = v or None
    for key, n in (("oxytocin", 100), ("medicine", 200), ("note", 500)):
        vals[key] = (f.get(key) or "").strip()[:n] or None
    if not errors and all(v is None for v in vals.values()):
        errors.append("Enter at least one observation.")
    if (vals["bp_systolic"] is None) != (vals["bp_diastolic"] is None):
        errors.append("Enter both systolic and diastolic BP.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    cols = list(vals)
    eid = db.execute(f"""INSERT INTO ob_partograph_entries (labour_id, observed_at, {', '.join(cols)}, recorded_by)
                         VALUES (?, ?, {', '.join('?' * len(cols))}, ?)""",
                     (lid, at, *[vals[c] for c in cols], g.user["id"])).lastrowid
    audit("create", "ob_partograph_entry", eid)
    db.commit()
    alerts = entry_alerts(vals)
    flash("Observation recorded." + (" Check the flagged values." if alerts else ""), "error" if alerts else "success")
    return back


@bp.route("/<int:lid>/end", methods=("POST",))
@requires("labour", "edit")
def end(lid):
    """End a labour without a delivery here: transferred out, or cancelled (false labour / entered in error)."""
    db = get_db()
    lb = _labour(db, lid)
    reason = (request.form.get("end_reason") or "").strip()[:300]
    status = request.form.get("status")
    if lb["status"] != "In labour":
        flash("This labour is no longer in progress.", "error")
    elif status not in END_REASONS:
        flash("Choose transferred or cancelled.", "error")
    elif not reason:
        flash("Enter the reason.", "error")
    else:
        db.execute("""UPDATE ob_labours SET status = ?, end_reason = ?, ended_at = datetime('now', 'localtime'), ended_by = ?
                      WHERE id = ?""", (status, reason, g.user["id"], lid))
        audit("end", "ob_labour", lid, status)
        db.commit()
        flash("Labour marked transferred." if status == "Transferred" else "Labour marked cancelled.", "success")
    return redirect(url_for("labour.view", lid=lid))


# ---------------------------------------------------------------- M3-2: delivery, babies, birth registration

MODES = ["Spontaneous vaginal", "Vacuum", "Forceps", "Vaginal breech", "Elective caesarean", "Emergency caesarean"]
CAESAREAN = ("Elective caesarean", "Emergency caesarean")
NEEDS_INDICATION = ("Vacuum", "Forceps", "Elective caesarean", "Emergency caesarean")
PRESENTATIONS = ["Cephalic", "Breech", "Transverse / other"]
PLACENTA = ["Complete", "Incomplete", "Manual removal"]
THIRD_STAGE = ["Active management", "Expectant"]
PERINEUM = ["Intact", "First-degree tear", "Second-degree tear", "Third-degree tear", "Fourth-degree tear", "Episiotomy"]
OUTCOMES = ["Live birth", "Stillbirth", "Neonatal death"]
BIRTH_OUTCOMES = ["Live birth", "Stillbirth"]  # at delivery; a neonatal death is recorded afterwards
STILLBIRTH_TYPES = ["Fresh", "Macerated"]  # fresh: died during labour (intrapartum); macerated: before labour
DEATH_KINDS = ["Early neonatal death (first 7 days)", "Late neonatal death (7–27 days)"]
RESUSCITATION = ["None", "Stimulation", "Bag and mask", "Intubation", "Chest compressions"]
APGAR_PARTS = ["Appearance", "Pulse", "Grimace", "Activity", "Respiration"]
APGAR_MINUTES = ("1", "5", "10")
FLAGS = ["Postpartum haemorrhage", "APGAR below 7 at 5 minutes", "Low birth weight (below 2500 g)",
         "Large baby (4000 g or more)", "Stillbirth", "Neonatal death"]


def death_kind(b):
    """Early (first 7 days) or late (7–27 days) neonatal death, from the birth and death times; None otherwise."""
    born, died = _ts(b["born_at"]), _ts(b["died_at"])
    if b["outcome"] != "Neonatal death" or not born or not died:
        return None
    return DEATH_KINDS[0] if died - born < timedelta(days=7) else DEATH_KINDS[1]


def delivery_flags(d):
    """Computed: postpartum haemorrhage (500 mL vaginal / 1000 mL caesarean)."""
    limit = 1000 if d["mode"] in CAESAREAN else 500
    return [FLAGS[0]] if d["blood_loss_ml"] is not None and d["blood_loss_ml"] >= limit else []


def baby_flags(b):
    out = []
    if b["apgar5"] is not None and b["apgar5"] < 7:
        out.append(FLAGS[1])
    if b["weight_g"] is not None and b["weight_g"] < 2500:
        out.append(FLAGS[2])
    if b["weight_g"] is not None and b["weight_g"] >= 4000:
        out.append(FLAGS[3])
    if b["outcome"] == "Stillbirth":
        out.append(FLAGS[4])
    if b["outcome"] == "Neonatal death":
        out.append(FLAGS[5])
    return out


def _delivery(db, lid):
    d = db.execute("""SELECT d.*, u.full_name AS recorded_by_name FROM ob_deliveries d
                      LEFT JOIN users u ON u.id = d.recorded_by WHERE d.labour_id = ?""", (lid,)).fetchone()
    babies = db.execute("""SELECT b.*, p.mrn AS baby_mrn, p.full_name AS baby_name FROM ob_babies b
                           LEFT JOIN patients p ON p.id = b.baby_patient_id WHERE b.delivery_id = ?
                           ORDER BY b.birth_order""", (d["id"],)).fetchall() if d else []
    return d, babies


def _num(f, name, lo, hi, label, errors, decimal=False):
    v = (f.get(name) or "").strip()
    if not v:
        return None
    try:
        n = float(v) if decimal else int(v)
    except ValueError:
        n = None
    if n is None or not lo <= n <= hi:
        errors.append(f"{label}: enter a number from {lo} to {hi}.")
        return None
    return round(n, 1) if decimal else n


def _baby_form(f, i, delivered_at, now, errors):
    """One baby's values from the form (fields suffixed _<i>)."""
    from .fields import lookups
    import json
    k = lambda n: f"{n}_{i}"
    sex = f.get(k("sex"))
    outcome = f.get(k("outcome"))
    born = _dt_field(f.get(k("born_at"))) or delivered_at
    if sex not in lookups()["gender"]:
        errors.append(f"Baby {i}: choose the sex.")
    if outcome not in BIRTH_OUTCOMES:
        errors.append(f"Baby {i}: choose the outcome.")
    still = f.get(k("stillbirth_type")) or None
    if outcome == "Stillbirth" and still not in STILLBIRTH_TYPES:
        errors.append(f"Baby {i}: choose fresh or macerated for a stillbirth.")
    if born and born > now:
        errors.append(f"Baby {i}: the birth time can't be in the future.")
    resus = f.get(k("resuscitation")) or "None"
    if resus not in RESUSCITATION:
        errors.append("Choose a value from the list.")
    apgar, totals = {}, {}
    for minute in APGAR_MINUTES:
        parts = [f.get(k(f"apgar{minute}_{j}")) for j in range(5)]
        if all(p in (None, "") for p in parts):
            continue
        if any(p not in ("0", "1", "2") for p in parts):
            errors.append(f"Baby {i}: score every APGAR sign at {minute} minutes (0, 1 or 2).")
            continue
        apgar[minute] = [int(p) for p in parts]
        totals[minute] = sum(apgar[minute])
    if outcome == "Live birth" and "5" not in totals:
        errors.append(f"Baby {i}: score the APGAR at 5 minutes.")
    return {"birth_order": i, "born_at": born, "sex": sex, "outcome": outcome, "resuscitation": resus,
            "stillbirth_type": still if outcome == "Stillbirth" else None,
            "weight_g": _num(f, k("weight_g"), 200, 7000, "Birth weight (g)", errors),
            "length_cm": _num(f, k("length_cm"), 20, 70, "Length (cm)", errors, decimal=True),
            "head_cm": _num(f, k("head_cm"), 15, 50, "Head circumference (cm)", errors, decimal=True),
            "apgar_json": json.dumps(apgar), "apgar1": totals.get("1"), "apgar5": totals.get("5"),
            "apgar10": totals.get("10"), "notes": (f.get(k("notes")) or "").strip()[:500] or None}


def _gest_weeks_at(lb, when):
    from .obstetrics import gest_weeks_now
    try:
        return gest_weeks_now(lb, date.fromisoformat(when[:10]))
    except ValueError:
        return None


def register_baby(db, mother, baby):
    """A live-born (or later died) baby's patient record, created like an ER quick registration (MRN, audit, HL7)."""
    from .db import next_mrn
    from .hl7 import emit
    name = f"Baby of {mother['full_name']}"
    pid = db.execute("""INSERT INTO patients (mrn, first_name, last_name, full_name, gender, date_of_birth, phone, created_by)
                        VALUES (?, 'Baby', ?, ?, ?, ?, ?, ?)""",
                     (next_mrn(db), f"of {mother['full_name']}", name, baby["sex"], baby["born_at"][:10],
                      mother["phone"], g.user["id"])).lastrowid
    audit("create", "patient", pid, "newborn")
    emit(db, "A28", pid)
    return pid


@bp.route("/<int:lid>/delivery", methods=("GET", "POST"))
@requires("labour", "create")
def delivery(lid):
    """Record the delivery and its babies: the labour becomes Delivered, the pregnancy closes ('Delivered'), and each
    baby born alive gets a patient record (MRN)."""
    from .fields import lookups
    db = get_db()
    lb = _labour(db, lid)
    if lb["status"] != "In labour":
        flash("This labour is no longer in progress.", "error")
        return redirect(url_for("labour.view", lid=lid))
    count = max(1, min(request.values.get("babies", 1, type=int), 4))
    if request.method == "POST":
        f = request.form
        errors = []
        now = datetime.now().strftime("%Y-%m-%d %H:%M:59")
        at = _dt_field(f.get("delivered_at"))
        if not at:
            errors.append("Enter the time of delivery.")
        elif at > now:
            errors.append("The delivery time can't be in the future.")
        mode = f.get("mode")
        if mode not in MODES:
            errors.append("Choose the mode of delivery.")
        indication = (f.get("indication") or "").strip()[:300] or None
        if mode in NEEDS_INDICATION and not indication:
            errors.append("Enter the indication for an instrumental or caesarean delivery.")
        for key, options in (("presentation", PRESENTATIONS), ("placenta", PLACENTA), ("third_stage", THIRD_STAGE),
                             ("perineum", PERINEUM)):
            if f.get(key) and f.get(key) not in options:
                errors.append("Choose a value from the list.")
        placenta_at = _dt_field(f.get("placenta_at"))
        if placenta_at and at and placenta_at < at:
            errors.append("The placenta can't be delivered before the baby.")
        loss = _num(f, "blood_loss_ml", 0, 10000, "Blood loss (mL)", errors)
        babies = [_baby_form(f, i, at, now, errors) for i in range(1, count + 1)]
        if errors:
            for m in errors:
                flash(m, "error")
            return render_template("labour/delivery.html", lb=lb, count=count, f=f, **_choices(lookups))
        did = db.execute("""INSERT INTO ob_deliveries (labour_id, delivered_at, mode, presentation, indication, placenta,
                                                       placenta_at, third_stage, blood_loss_ml, perineum, complications,
                                                       delivered_by, assisted_by, notes, recorded_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (lid, at, mode, f.get("presentation") or None, indication, f.get("placenta") or None,
                          placenta_at, f.get("third_stage") or None, loss, f.get("perineum") or None,
                          (f.get("complications") or "").strip()[:500] or None,
                          (f.get("delivered_by") or "").strip()[:100] or None,
                          (f.get("assisted_by") or "").strip()[:100] or None,
                          (f.get("notes") or "").strip()[:1000] or None, g.user["id"])).lastrowid
        audit("create", "ob_delivery", did)
        mother = db.execute("SELECT * FROM patients WHERE id = ?", (lb["patient_id"],)).fetchone()
        from .ipd import current_admission
        mother_adm = current_admission(db, lb["patient_id"])
        registered = 0
        for b in babies:
            baby_pid = register_baby(db, mother, b) if b["outcome"] != "Stillbirth" else None
            registered += baby_pid is not None
            bid = db.execute("""INSERT INTO ob_babies (delivery_id, birth_order, born_at, sex, weight_g, length_cm, head_cm,
                                                       apgar_json, apgar1, apgar5, apgar10, resuscitation, outcome,
                                                       stillbirth_type, notes, baby_patient_id)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (did, b["birth_order"], b["born_at"], b["sex"], b["weight_g"], b["length_cm"], b["head_cm"],
                              b["apgar_json"], b["apgar1"], b["apgar5"], b["apgar10"], b["resuscitation"], b["outcome"],
                              b["stillbirth_type"], b["notes"], baby_pid)).lastrowid
            audit("create", "ob_baby", bid)
            if baby_pid and mother_adm is not None:  # rooming-in: the baby's cradle beside the mother's bed
                rid = db.execute("""INSERT INTO ob_rooming_in (baby_id, mother_admission_id, created_by)
                                    VALUES (?, ?, ?)""", (bid, mother_adm["id"], g.user["id"])).lastrowid
                audit("create", "ob_rooming_in", rid)
        db.execute("""UPDATE ob_labours SET status = 'Delivered', ended_at = datetime('now', 'localtime'), ended_by = ?
                      WHERE id = ?""", (g.user["id"], lid))
        db.execute("""UPDATE ob_pregnancies SET status = 'Closed', closed_reason = 'Delivered', outcome = 'Delivered',
                      outcome_date = ?, end_gest_weeks = ?, closed_at = datetime('now', 'localtime'), closed_by = ?
                      WHERE id = ? AND status = 'Active'""",
                   (at[:10], _gest_weeks_at(lb, at), g.user["id"], lb["pregnancy_id"]))
        audit("close", "ob_pregnancy", lb["pregnancy_id"], "Delivered")
        db.commit()
        flash("Delivery recorded." if not registered else "Delivery recorded; 1 baby registered." if registered == 1
              else f"Delivery recorded; {registered} babies registered.", "success")
        return redirect(url_for("labour.view", lid=lid))
    return render_template("labour/delivery.html", lb=lb, count=count, f={}, **_choices(lookups))


def _choices(lookups):
    return {"modes": MODES, "presentations": PRESENTATIONS, "placentas": PLACENTA, "third_stages": THIRD_STAGE,
            "perinea": PERINEUM, "outcomes": BIRTH_OUTCOMES, "stillbirth_types": STILLBIRTH_TYPES, "resuscitations": RESUSCITATION, "apgar_parts": APGAR_PARTS,
            "apgar_minutes": APGAR_MINUTES, "sexes": lookups()["gender"],
            "now": datetime.now().strftime("%Y-%m-%dT%H:%M")}


@bp.route("/<int:lid>/print")
@requires("labour", "print")
def print_record(lid):
    """The labour record: details, Labour Care Guide observations, cervicograph and the delivery (audited)."""
    db = get_db()
    lb = _labour(db, lid)
    entries = _entries(db, lid)
    prog = progress(lb, entries, lb["para"])
    d, babies = _delivery(db, lid)
    audit("print", "ob_labour", lid)
    db.commit()
    return render_template("labour/print.html", lb=lb, rows=[{"e": e, "alerts": entry_alerts(e)} for e in entries],
                           chart=cervicograph_svg(entries, prog["active_at"]), d=d, babies=babies)


@bp.route("/<int:lid>/baby/<int:bid>/notification")
@requires("labour", "print")
def birth_notification(lid, bid):
    """The hospital's bilingual birth notification for one baby (audited)."""
    db = get_db()
    lb = _labour(db, lid)
    d, babies = _delivery(db, lid)
    baby = next((b for b in babies if b["id"] == bid), None)
    if d is None or baby is None:
        abort(404)
    mother = db.execute("SELECT * FROM patients WHERE id = ?", (lb["patient_id"],)).fetchone()
    audit("print_birth_notification", "ob_baby", bid)
    db.commit()
    return render_template("labour/birth_notification.html", lb=lb, d=d, b=baby, mother=mother)


@bp.route("/<int:lid>/baby/<int:bid>/death", methods=("POST",))
@requires("labour", "edit")
def baby_death(lid, bid):
    """Record the death of a live-born baby within 28 days (early neonatal: first 7 days; late: 7–27 days)."""
    db = get_db()
    _labour(db, lid)
    d, babies = _delivery(db, lid)
    b = next((x for x in babies if x["id"] == bid), None)
    if d is None or b is None:
        abort(404)
    back = redirect(url_for("labour.view", lid=lid) + "#delivery")
    died = _dt_field(request.form.get("died_at"))
    cause = (request.form.get("death_cause") or "").strip()[:300]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:59")
    born = b["born_at"]
    errors = []
    if b["outcome"] != "Live birth":
        errors.append("Only a live-born baby's death can be recorded here.")
    elif not died:
        errors.append("Enter the time of death.")
    elif died > now:
        errors.append("The time of death can't be in the future.")
    elif died < born:
        errors.append("The time of death can't be before the birth.")
    elif _ts(died) - _ts(born) >= timedelta(days=28):
        errors.append("A neonatal death is within the first 28 days: record a later death in the patient's record.")
    if not errors and not cause:
        errors.append("Enter the cause of death.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    db.execute("""UPDATE ob_babies SET outcome = 'Neonatal death', died_at = ?, death_cause = ?, death_recorded_by = ?
                  WHERE id = ?""", (died, cause, g.user["id"], bid))
    audit("neonatal_death", "ob_baby", bid)
    db.commit()
    flash("Neonatal death recorded.", "success")
    return back


# ---------------------------------------------------------------- rooming-in cradle and the newborn wristband

CRADLE_SQL = """SELECT r.id AS cradle_id, r.mother_admission_id, b.id AS baby_id, b.birth_order, b.sex, b.born_at,
                       b.delivery_id, d.labour_id, p.id AS baby_patient_id, p.full_name AS baby_name, p.mrn AS baby_mrn
                FROM ob_rooming_in r JOIN ob_babies b ON b.id = r.baby_id JOIN ob_deliveries d ON d.id = b.delivery_id
                JOIN patients p ON p.id = b.baby_patient_id JOIN admissions ma ON ma.id = r.mother_admission_id
                WHERE ma.status IN ('Admitted', 'Discharge advised') AND b.outcome = 'Live birth' AND p.deleted = 0
                  AND NOT EXISTS (SELECT 1 FROM admissions ba WHERE ba.patient_id = p.id
                                  AND ba.status IN ('Admitted', 'Discharge advised'))"""


def active_cradles():
    """{mother admission id: [cradle rows]} for the request. A cradle is shown while the mother's admission is current,
    the baby is alive and has no admission of its own (then the normal ADT / NICU flow takes over)."""
    if "_cradles" not in g:
        out = {}
        for r in get_db().execute(CRADLE_SQL + " ORDER BY b.birth_order"):
            out.setdefault(r["mother_admission_id"], []).append(r)
        g._cradles = out
    return g._cradles


def cradles_of(admission_id):
    return active_cradles().get(admission_id, []) if admission_id else []


def cradle_of_baby(db, baby_id):
    """The baby's active cradle with the mother's bed (ADT location), or None."""
    from .ipd import get_admission
    r = db.execute(CRADLE_SQL + " AND b.id = ?", (baby_id,)).fetchone()
    if r is None:
        return None
    a = get_admission(r["mother_admission_id"])
    return {"cradle": r, "ward": a["ward"], "bed_no": a["bed_no"], "station": a["station"],
            "mother_admission_id": a["id"]}


@bp.app_context_processor
def _cradle_helpers():
    from .newborn_billing import cover_for
    return {"cradles_of": cradles_of, "newborn_cover": cover_for}


@bp.route("/<int:lid>/baby/<int:bid>/band")
@requires("labour", "print")
def baby_band(lid, bid):
    """The newborn identification band from the delivery (no admission needed): the baby's MRN as a barcode, date and
    time of birth, sex, and the mother's name and MRN (two identifiers and the mother link). Infant size, audited."""
    from .barcode import code128_svg
    db = get_db()
    lb = _labour(db, lid)
    d, babies = _delivery(db, lid)
    b = next((x for x in babies if x["id"] == bid), None)
    if d is None or b is None or not b["baby_patient_id"]:
        abort(404)
    mother = db.execute("SELECT * FROM patients WHERE id = ?", (lb["patient_id"],)).fetchone()
    copies = max(1, min(request.args.get("copies", 2, type=int), 4))
    audit("print_band", "ob_baby", bid)
    db.commit()
    return render_template("labour/baby_band.html", b=b, mother=mother, copies=copies,
                           barcode=code128_svg(b["baby_mrn"], height=26, module=0.8))


# ---------------------------------------------------------------- newborn referral (Neonatal / Pediatrics)

def _nb_summary(eid):
    from .newborn_billing import summary
    return summary(get_db(), eid)


def referral_doctors(db):
    """Active doctors with an OP encounter type, Neonatal / Pediatrics departments first (all of them when the hospital
    has no such department): [(doctor row, [types])]."""
    from .encounter_types import offered
    types = offered(db)
    rows = db.execute("""SELECT d.*, dep.name AS department FROM doctors d LEFT JOIN departments dep ON dep.id = d.department_id
                         WHERE d.active = 1 ORDER BY d.full_name""").fetchall()
    paeds = lambda d: any(k in (d["department"] or "").lower() for k in ("neonat", "pediatr", "paediatr"))
    out = [(d, [t for t in types.get(d["id"], []) if t["base"] == "OP" and not t.get("couple")]) for d in rows]
    out = [x for x in out if x[1]]
    first = [x for x in out if paeds(x[0])]
    return first or out


def baby_visit(db, baby_patient_id):
    """The baby's latest open OPD visit (encounter), or None."""
    return db.execute("""SELECT e.*, d.full_name AS doctor_name FROM encounters e JOIN doctors d ON d.id = e.doctor_id
                         WHERE e.patient_id = ? AND e.status = 'Open' AND e.encounter_type = 'OP'
                         ORDER BY e.id DESC LIMIT 1""", (baby_patient_id,)).fetchone()


@bp.route("/<int:lid>/baby/<int:bid>/refer", methods=("GET", "POST"))
@requires("labour", "create")
def baby_refer(lid, bid):
    """Refer a live-born baby to Neonatal / Pediatrics as an OPD visit (no admission): the doctor's OP encounter type and
    fee, billed at the front office like any OPD visit; the visit gives the EMR chart, vitals, orders and medicines."""
    from .encounters import create_encounter, read_form
    db = get_db()
    _labour(db, lid)
    d, babies = _delivery(db, lid)
    b = next((x for x in babies if x["id"] == bid), None)
    if d is None or b is None or not b["baby_patient_id"] or b["outcome"] != "Live birth":
        abort(404)
    open_visit = baby_visit(db, b["baby_patient_id"])
    if open_visit is not None:
        flash("The baby already has an open OPD visit.", "error")
        return redirect(url_for("labour.view", lid=lid) + "#delivery")
    doctors = referral_doctors(db)
    if request.method == "POST":
        f = request.form.to_dict()
        doc, _, typ = (f.pop("doctor_type", "") or "").partition(":")
        f["doctor_id"], f["encounter_type_id"] = doc, typ
        f["referral_source"] = "Doctor"
        f["payer_type"] = "Self pay"  # set from the mother's insurance below
        f["referred_by"] = g.user["full_name"]
        f["chief_complaint"] = (request.form.get("reason") or "").strip()
        from werkzeug.datastructures import MultiDict
        data, errors = read_form(MultiDict(f), db, b["baby_patient_id"])
        if not f["chief_complaint"]:
            errors.append("Enter the reason for the referral.")
        if not errors and data.get("encounter_type") != "OP":
            errors.append("Choose an outpatient encounter type.")
        if not errors and data["doctor_id"] not in {x[0]["id"] for x in doctors}:
            errors.append("Choose the doctor.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            data.pop("_couple", None)
            from .newborn_billing import COVER_DAYS, dependent_policy, mother_policy
            lb = _labour(db, lid)
            pol = mother_policy(db, lb["patient_id"])
            born = b["born_at"] or ""
            within = bool(born) and (date.today() - date.fromisoformat(born[:10])).days <= COVER_DAYS
            data["payer_type"], data["insurance_id"] = "Self pay", None
            ins_id, until = (dependent_policy(db, b["baby_patient_id"], pol, born, b["sex"]) if pol and within
                             else (None, None))
            eid = create_encounter(db, b["baby_patient_id"], data, bill=False)  # no consultation bill
            rid = db.execute("""INSERT INTO nb_referrals (baby_id, patient_id, encounter_id, mother_insurance_id,
                                    baby_insurance_id, cover_until, created_by) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                             (bid, b["baby_patient_id"], eid, pol["id"] if pol else None, ins_id, until,
                              g.user["id"])).lastrowid
            audit("create", "nb_referral", rid)
            db.commit()
            no = db.execute("SELECT encounter_no FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
            flash(f"Referred: visit {no} opened for the baby.", "success")
            if ins_id:
                flash(f"Covered under the mother's insurance until {until}.", "success")
            else:
                flash("Not covered under the mother's insurance: services are paid at the front office first, like OPD.",
                      "warning")
            return redirect(url_for("labour.view", lid=lid) + "#delivery")
    from .newborn_billing import COVER_DAYS, mother_policy
    pol = mother_policy(db, _labour(db, lid)["patient_id"])
    within = bool(b["born_at"]) and (date.today() - date.fromisoformat(b["born_at"][:10])).days <= COVER_DAYS
    return render_template("labour/refer.html", lid=lid, b=b, doctors=doctors, policy=pol, within=within,
                           cover_days=COVER_DAYS)

