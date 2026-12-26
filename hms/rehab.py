"""Rehabilitation: physiotherapy, occupational therapy and speech therapy (RH).

The doctor refers from the EMR with service lines (units per session × sessions); each line is ordered on the visit as
qty = units × sessions, so it is billed like any OPD order (inpatients straight onto the IP account). For each line the
therapist sees the sessions billed, done and pending; a session is refused for a line with no billed session left.
Therapists accept the referral, assess (pain, Barthel Index, FOIS), set goals, book appointments against a service line
and / or a room (room capacity, therapist clash, sessions remaining), record sessions and discharge with a summary.
"""
import json
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires
from . import site_masters

bp = Blueprint("rehab", __name__, url_prefix="/rehab")
doc = Blueprint("rehabdoc", __name__, url_prefix="/emr/rehab")

DISCIPLINES = {"Physiotherapy": "Physiotherapy", "Occupational therapy": "Occupational Therapy",
               "Speech therapy": "Speech Therapy"}  # discipline → service sub-category
URGENCY = ["Routine", "Urgent"]
STATUSES = ["Referred", "Active", "Discharged", "Declined"]
GOAL_STATUSES = ["Not met", "Partly met", "Met"]
APPT_STATUSES = ["Booked", "Arrived", "Done", "Did not attend", "Cancelled"]
ATTENDANCE = ["Attended", "Did not attend"]
ASSESSMENT_KINDS = ["Initial", "Discharge"]
# Barthel Index (Mahoney & Barthel 1965, 0–100): item → allowed scores
BARTHEL = [("Feeding", (0, 5, 10)), ("Bathing", (0, 5)), ("Grooming", (0, 5)), ("Dressing", (0, 5, 10)),
           ("Bowels", (0, 5, 10)), ("Bladder", (0, 5, 10)), ("Toilet use", (0, 5, 10)),
           ("Transfers (bed to chair)", (0, 5, 10, 15)), ("Mobility on level surfaces", (0, 5, 10, 15)), ("Stairs", (0, 5, 10))]
FOIS = ["1 – Nothing by mouth", "2 – Tube dependent, minimal trials of food or liquid",
        "3 – Tube dependent, consistent oral intake", "4 – Total oral intake of a single consistency",
        "5 – Total oral intake, multiple consistencies, special preparation",
        "6 – Total oral intake, no special preparation, specific food limitations", "7 – Total oral intake with no restrictions"]
SEED_ROOMS = [("Physiotherapy gym", "Physiotherapy", 4), ("Physiotherapy cubicle 1", "Physiotherapy", 1),
              ("Occupational therapy room", "Occupational therapy", 2), ("Speech therapy room", "Speech therapy", 1)]
SEED_SERVICES = [("PT01", "Physiotherapy assessment", "Physiotherapy", 250), ("PT02", "Therapeutic exercise (per unit)", "Physiotherapy", 150),
                 ("PT03", "Electrotherapy / modality (per unit)", "Physiotherapy", 120),
                 ("OT01", "Occupational therapy assessment", "Occupational Therapy", 250), ("OT02", "Occupational therapy session", "Occupational Therapy", 200),
                 ("ST01", "Speech and swallowing assessment", "Speech Therapy", 300), ("ST02", "Speech therapy session", "Speech Therapy", 220)]


def seed_rehab(db):
    """Rooms and, under OP Procedures, the therapy sub-categories and starter services (when their codes are free)."""
    if not db.execute("SELECT 1 FROM rehab_rooms LIMIT 1").fetchone():
        db.executemany("INSERT INTO rehab_rooms (name, discipline, capacity) VALUES (?, ?, ?)", SEED_ROOMS)
    cat = db.execute("SELECT id FROM service_categories WHERE name = 'OP Procedures'").fetchone()
    if cat is None:
        return
    subs = {}
    for name in DISCIPLINES.values():
        r = db.execute("SELECT id FROM service_subcategories WHERE category_id = ? AND name = ?", (cat["id"], name)).fetchone()
        subs[name] = r["id"] if r else db.execute(
            "INSERT INTO service_subcategories (category_id, name, sort_order) VALUES (?, ?, 80)", (cat["id"], name)).lastrowid
    for code, name, sub, price in SEED_SERVICES:
        db.execute("INSERT OR IGNORE INTO services (code, name, category_id, subcategory_id, price) VALUES (?, ?, ?, ?, ?)",
                   (code, name, cat["id"], subs[sub], price))


def discipline_services(db, discipline):
    return db.execute(f"""SELECT v.id, v.code, v.name, v.price FROM services v JOIN service_subcategories s ON s.id = v.subcategory_id
                          WHERE s.name = ? AND v.active = 1 AND {site_masters.applies('services', 'v', site_masters.place(db))}
                          ORDER BY v.code""", (DISCIPLINES[discipline],)).fetchall()


LINE_SQL = """SELECT l.*, v.name AS service_name, v.code AS service_code,
                     (SELECT COUNT(*) FROM rehab_session_lines x JOIN rehab_sessions s ON s.id = x.session_id
                      WHERE x.line_id = l.id AND s.attendance = 'Attended') AS done,
                     (SELECT COUNT(*) FROM rehab_appointments a WHERE a.line_id = l.id AND a.status IN ('Booked', 'Arrived')) AS booked
              FROM rehab_lines l JOIN services v ON v.id = l.service_id"""


def _order_sessions(db, oid, units):
    """(sessions ordered, sessions billed) of one service order (qty = units × sessions)."""
    if not oid:
        return 0, 0
    o = db.execute("""SELECT o.qty, o.status, o.bill_id, b.status AS bill_status FROM service_orders o
                      LEFT JOIN bills b ON b.id = o.bill_id WHERE o.id = ?""", (oid,)).fetchone()
    if o is None or o["status"] != "Ordered":
        return 0, 0
    n = int(round((o["qty"] or 0) / (units or 1)))
    return n, (n if o["bill_id"] and o["bill_status"] != "Cancelled" else 0)


def lines_of(db, rid):
    """Each line with sessions ordered / billed / done / pending / still to book (the insurer-approved order and the
    patient's own share both count)."""
    out_lines = []
    for l in db.execute(f"{LINE_SQL} WHERE l.referral_id = ? ORDER BY l.id", (rid,)).fetchall():
        o1, b1 = _order_sessions(db, l["order_id"], l["units"])
        o2, b2 = _order_sessions(db, l["cash_order_id"], l["units"])
        ordered, billed = o1 + o2, b1 + b2
        out_lines.append({"l": l, "ordered": ordered, "billed": billed, "done": l["done"],
                          "pending": max(billed - l["done"], 0), "unbilled": ordered - billed,
                          "insured": o1 if l["approval_status"] else 0, "cash": o2,
                          "to_book": max(ordered - l["done"] - l["booked"], 0)})
    return out_lines


def _referral(db, rid):
    r = db.execute("""SELECT r.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, e.encounter_no, e.encounter_type,
                             d.full_name AS doctor_name, t.full_name AS therapist_name
                      FROM rehab_referrals r JOIN patients p ON p.id = r.patient_id JOIN encounters e ON e.id = r.encounter_id
                      LEFT JOIN doctors d ON d.id = r.doctor_id LEFT JOIN users t ON t.id = r.therapist_id
                      WHERE r.id = ? AND p.deleted = 0""", (rid,)).fetchone()
    if r is None:
        abort(404)
    return r


def barthel_total(scores):
    return sum(scores.values())


# ---------------- doctor: referral with session-wise lines ----------------

@doc.route("/encounter/<int:eid>", methods=("GET", "POST"))
@requires("emr_patients", "view")
def refer(eid):
    from .encounters import editable
    db = get_db()
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
    if e is None:
        abort(404)
    p = db.execute("SELECT * FROM patients WHERE id = ?", (e["patient_id"],)).fetchone()
    discipline = request.values.get("discipline") if request.values.get("discipline") in DISCIPLINES else "Physiotherapy"
    if request.method == "POST":
        if not can("emr_patients", "consult"):
            abort(403)
        from .ipd import can_order, post_orders
        from .orders import place_services
        f = request.form
        reason = (f.get("reason") or "").strip()[:500]
        errors = []
        if not editable(e):
            errors.append("This visit can no longer be changed: refer from an open visit.")
        ok, why = can_order(db, e)
        if not ok:
            errors.append(why)
        if not reason:
            errors.append("Enter the reason for the referral.")
        allowed = {s["id"] for s in discipline_services(db, discipline)}
        lines = []
        for sid, units, sessions in zip(f.getlist("service_id"), f.getlist("units"), f.getlist("sessions")):
            if not sid:
                continue
            try:
                sid, units, sessions = int(sid), int(units or 0), int(sessions or 0)
            except ValueError:
                errors.append("Units and sessions must be whole numbers.")
                continue
            if sid not in allowed:
                errors.append("Choose a service of the referred discipline.")
            elif not (1 <= units <= 10 and 1 <= sessions <= 60):
                errors.append("Units per session must be 1–10 and sessions 1–60.")
            else:
                lines.append((sid, units, sessions))
        if not lines:
            errors.append("Add at least one service with its units per session and number of sessions.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("rehabdoc.refer", eid=eid, discipline=discipline))
        from .diagnostics import next_no
        no = next_no(db, "rehab_referrals", "referral_no", "RH")
        rid = db.execute("""INSERT INTO rehab_referrals (referral_no, patient_id, encounter_id, doctor_id, discipline, reason,
                                precautions, urgency, referred_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (no, e["patient_id"], eid, e["doctor_id"], discipline, reason,
                          (f.get("precautions") or "").strip()[:300] or None,
                          f.get("urgency") if f.get("urgency") in URGENCY else "Routine", g.user["id"])).lastrowid
        from .contracts import approval_needed
        from .price_lists import master_price
        insured = False
        for sid, units, sessions in lines:
            svc = db.execute("SELECT * FROM services WHERE id = ?", (sid,)).fetchone()
            held = (e["payer_type"] == "Insurance" and e["encounter_type"] == "OP"
                    and approval_needed(db, e, service=svc, amount=(master_price(db, svc, site_masters.place(db, e)) or 0) * units * sessions)[0] == "Approval required")
            if held:  # PC: the payer contract says these sessions need the insurer's approval
                insured = True
                db.execute("""INSERT INTO rehab_lines (referral_id, service_id, units, sessions, requested_sessions, approval_status)
                              VALUES (?, ?, ?, ?, ?, 'Awaiting')""", (rid, sid, units, sessions, sessions))
                continue
            _n, placed, errs = place_services(db, e, [(sid, units * sessions, "Routine", f"{no}: {sessions} sessions × {units}")],
                                              repeat=True)
            if errs:
                db.rollback()
                for m in errs:
                    flash(m, "error")
                return redirect(url_for("rehabdoc.refer", eid=eid, discipline=discipline))
            if e["encounter_type"] == "IP":
                post_orders(db, e, placed)
            db.execute("""INSERT INTO rehab_lines (referral_id, service_id, units, sessions, requested_sessions, order_id)
                          VALUES (?, ?, ?, ?, ?, ?)""", (rid, sid, units, sessions, sessions, placed[0]))
        audit("create", "rehab_referral", rid)
        db.commit()
        flash(f"Referral {no} sent.", "success")
        if insured:
            flash("The sessions wait for the insurance company's approval (billing records the approved sessions).", "info")
        elif e["encounter_type"] != "IP":
            flash("The sessions are billed at the front office before therapy starts.", "info")
        return redirect(url_for("emr.chart", pid=e["patient_id"], eid=eid))
    referrals = db.execute("""SELECT * FROM rehab_referrals WHERE patient_id = ? ORDER BY id DESC LIMIT 20""", (e["patient_id"],)).fetchall()
    return render_template("rehab/refer.html", e=e, p=p, discipline=discipline, disciplines=DISCIPLINES, urgency=URGENCY,
                           services=discipline_services(db, discipline), referrals=referrals,
                           lines_of=lambda rid: lines_of(db, rid))


# ---------------- therapist ----------------

@bp.route("/")
@requires("rehab", "view")
def index():
    db = get_db()
    discipline = request.args.get("discipline") if request.args.get("discipline") in DISCIPLINES else None
    show = request.args.get("show") or "Open"
    cond = "r.status IN ('Referred', 'Active')" if show == "Open" else "r.status IN ('Discharged', 'Declined')"
    params = []
    if discipline:
        cond += " AND r.discipline = ?"
        params.append(discipline)
    rows = db.execute(f"""SELECT r.*, p.full_name AS patient_name, p.mrn, e.encounter_type, t.full_name AS therapist_name
                          FROM rehab_referrals r JOIN patients p ON p.id = r.patient_id JOIN encounters e ON e.id = r.encounter_id
                          LEFT JOIN users t ON t.id = r.therapist_id WHERE p.deleted = 0 AND {cond}
                          ORDER BY r.urgency = 'Urgent' DESC, r.id LIMIT 300""", params).fetchall()
    summary = {r["id"]: lines_of(db, r["id"]) for r in rows}
    return render_template("rehab/index.html", rows=rows, summary=summary, discipline=discipline, disciplines=DISCIPLINES, show=show)


@bp.route("/<int:rid>")
@requires("rehab", "view")
def view(rid):
    db = get_db()
    r = _referral(db, rid)
    assessments = db.execute("""SELECT a.*, u.full_name AS by_name FROM rehab_assessments a LEFT JOIN users u ON u.id = a.created_by
                                WHERE a.referral_id = ? ORDER BY a.id""", (rid,)).fetchall()
    goals = db.execute("SELECT * FROM rehab_goals WHERE referral_id = ? ORDER BY id", (rid,)).fetchall()
    sessions = db.execute("""SELECT s.*, u.full_name AS by_name,
                                    (SELECT GROUP_CONCAT(o.service_name, ', ') FROM rehab_session_lines x JOIN rehab_lines l ON l.id = x.line_id
                                     JOIN service_orders o ON o.id = l.order_id WHERE x.session_id = s.id) AS services
                             FROM rehab_sessions s LEFT JOIN users u ON u.id = s.therapist_id WHERE s.referral_id = ? ORDER BY s.at DESC""",
                          (rid,)).fetchall()
    appts = db.execute("""SELECT a.*, m.name AS room, o.service_name, u.full_name AS therapist_name FROM rehab_appointments a
                          LEFT JOIN rehab_rooms m ON m.id = a.room_id LEFT JOIN rehab_lines l ON l.id = a.line_id
                          LEFT JOIN service_orders o ON o.id = l.order_id LEFT JOIN users u ON u.id = a.therapist_id
                          WHERE a.referral_id = ? ORDER BY a.start_at""", (rid,)).fetchall()
    return render_template("rehab/view.html", r=r, lines=lines_of(db, rid), assessments=assessments, goals=goals,
                           sessions=sessions, appts=appts, barthel=BARTHEL, fois=FOIS, goal_statuses=GOAL_STATUSES,
                           kinds=ASSESSMENT_KINDS, attendance=ATTENDANCE, appt_statuses=APPT_STATUSES,
                           rooms=db.execute("SELECT * FROM rehab_rooms WHERE active = 1 ORDER BY name").fetchall(),
                           therapists=db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall(),
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
                           barthel_json=lambda a: json.loads(a["barthel"] or "{}"))


def _open_referral(r):
    return r["status"] in ("Referred", "Active")


@bp.route("/<int:rid>/accept", methods=("POST",))
@requires("rehab", "edit")
def accept(rid):
    db = get_db()
    r = _referral(db, rid)
    f = request.form
    if r["status"] != "Referred":
        flash("This referral is already accepted or closed.", "error")
    elif f.get("what") == "decline":
        reason = (f.get("reason") or "").strip()[:300]
        if not reason:
            flash("Enter the reason for declining the referral.", "error")
        else:
            db.execute("UPDATE rehab_referrals SET status = 'Declined', closed_at = datetime('now', 'localtime'), summary = ? WHERE id = ?",
                       (reason, rid))
            audit("decline", "rehab_referral", rid)
            db.commit()
            flash("Referral declined.", "success")
    else:
        t = db.execute("SELECT id FROM users WHERE id = ? AND active = 1", (f.get("therapist_id", type=int) or g.user["id"],)).fetchone()
        db.execute("UPDATE rehab_referrals SET status = 'Active', therapist_id = ?, accepted_at = datetime('now', 'localtime') WHERE id = ?",
                   (t["id"] if t else g.user["id"], rid))
        audit("accept", "rehab_referral", rid)
        db.commit()
        flash("Referral accepted.", "success")
    return redirect(url_for("rehab.view", rid=rid))


@bp.route("/<int:rid>/assessment", methods=("POST",))
@requires("rehab", "create")
def assessment(rid):
    db = get_db()
    r = _referral(db, rid)
    f = request.form
    kind = f.get("kind")
    errors = []
    if r["status"] != "Active":
        errors.append("Accept the referral first.")
    if kind not in ASSESSMENT_KINDS:
        errors.append("Choose the kind of assessment.")
    pain = f.get("pain", type=int)
    if pain is not None and not 0 <= pain <= 10:
        errors.append("Pain must be 0–10.")
    scores = {}
    for i, (item, allowed) in enumerate(BARTHEL):
        v = f.get(f"b{i}")
        if v in (None, ""):
            continue
        if not v.isdigit() or int(v) not in allowed:
            errors.append(f"Barthel {item}: choose one of the listed scores.")
        else:
            scores[item] = int(v)
    if scores and len(scores) != len(BARTHEL):
        errors.append("Score all ten Barthel items, or none.")
    fois = f.get("fois") if f.get("fois") in FOIS else None
    findings = (f.get("findings") or "").strip()[:4000]
    if not findings:
        errors.append("Enter the assessment findings.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("rehab.view", rid=rid) + "#assessment")
    aid = db.execute("""INSERT INTO rehab_assessments (referral_id, kind, pain, barthel, barthel_total, fois, findings, plan, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (rid, kind, pain, json.dumps(scores) if scores else None, barthel_total(scores) if scores else None, fois,
                      findings, (f.get("plan") or "").strip()[:2000] or None, g.user["id"])).lastrowid
    audit("create", "rehab_assessment", aid)
    db.commit()
    flash(f"{kind} assessment saved." + (f" Barthel {barthel_total(scores)}/100." if scores else ""), "success")
    return redirect(url_for("rehab.view", rid=rid) + "#assessment")


@bp.route("/<int:rid>/goal", methods=("POST",))
@requires("rehab", "create")
def goal(rid):
    db = get_db()
    r = _referral(db, rid)
    f = request.form
    gid = f.get("goal_id", type=int)
    if gid:
        st = f.get("status")
        if st in GOAL_STATUSES:
            db.execute("UPDATE rehab_goals SET status = ? WHERE id = ? AND referral_id = ?", (st, gid, rid))
            audit("update", "rehab_goal", gid)
            db.commit()
        return redirect(url_for("rehab.view", rid=rid) + "#goals")
    text = (f.get("goal") or "").strip()[:300]
    if not _open_referral(r):
        flash("The referral is closed.", "error")
    elif not text:
        flash("Enter the goal.", "error")
    else:
        gid = db.execute("INSERT INTO rehab_goals (referral_id, goal, target_date) VALUES (?, ?, ?)",
                         (rid, text, (f.get("target_date") or "")[:10] or None)).lastrowid
        audit("create", "rehab_goal", gid)
        db.commit()
        flash("Goal added.", "success")
    return redirect(url_for("rehab.view", rid=rid) + "#goals")


@bp.route("/<int:rid>/session", methods=("POST",))
@requires("rehab", "create")
def session(rid):
    """Record a session: the lines delivered (each needs a billed session left), or a did-not-attend."""
    db = get_db()
    r = _referral(db, rid)
    f = request.form
    attendance = f.get("attendance")
    at = (f.get("at") or "").replace("T", " ")[:16]
    lines = {x["l"]["id"]: x for x in lines_of(db, rid)}
    chosen = [int(i) for i in f.getlist("line_id") if i.isdigit() and int(i) in lines]
    errors = []
    if r["status"] != "Active":
        errors.append("Accept the referral first.")
    if attendance not in ATTENDANCE:
        errors.append("Choose whether the patient attended.")
    try:
        datetime.strptime(at, "%Y-%m-%d %H:%M")
        if at > datetime.now().strftime("%Y-%m-%d %H:%M"):
            errors.append("The session time can't be in the future.")
    except ValueError:
        errors.append("Enter the session date and time.")
    if attendance == "Attended":
        if not chosen:
            errors.append("Tick the services given in this session.")
        for i in chosen:
            x = lines[i]
            if x["pending"] < 1 and x["unbilled"]:
                errors.append(f"{x['l']['service_name']}: no billed session left – send the patient to the front office to pay.")
            elif x["pending"] < 1:
                errors.append(f"{x['l']['service_name']}: no billed session left.")
        minutes = f.get("minutes", type=int)
        if not minutes or not 5 <= minutes <= 240:
            errors.append("Enter the session length (5–240 minutes).")
    for k in ("pain_before", "pain_after"):
        v = f.get(k, type=int)
        if v is not None and not 0 <= v <= 10:
            errors.append("Pain must be 0–10.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("rehab.view", rid=rid) + "#sessions")
    appt = db.execute("SELECT * FROM rehab_appointments WHERE id = ? AND referral_id = ? AND status IN ('Booked', 'Arrived')",
                      (f.get("appointment_id", type=int), rid)).fetchone()
    sid = db.execute("""INSERT INTO rehab_sessions (referral_id, appointment_id, at, attendance, minutes, interventions, pain_before,
                            pain_after, response, therapist_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (rid, appt["id"] if appt else None, at, attendance, f.get("minutes", type=int) if attendance == "Attended" else None,
                      (f.get("interventions") or "").strip()[:2000] or None, f.get("pain_before", type=int), f.get("pain_after", type=int),
                      (f.get("response") or "").strip()[:500] or None, g.user["id"])).lastrowid
    if attendance == "Attended":
        db.executemany("INSERT INTO rehab_session_lines (session_id, line_id) VALUES (?, ?)", [(sid, i) for i in chosen])
    if appt:
        db.execute("UPDATE rehab_appointments SET status = ? WHERE id = ?",
                   ("Done" if attendance == "Attended" else "Did not attend", appt["id"]))
    audit("create", "rehab_session", sid, attendance)
    db.commit()
    flash("Session recorded." if attendance == "Attended" else "Did not attend recorded.", "success")
    return redirect(url_for("rehab.view", rid=rid) + "#sessions")


@bp.route("/<int:rid>/discharge", methods=("POST",))
@requires("rehab", "edit")
def discharge(rid):
    db = get_db()
    r = _referral(db, rid)
    f = request.form
    summary = (f.get("summary") or "").strip()[:3000]
    errors = []
    if r["status"] != "Active":
        errors.append("Only an active referral can be discharged.")
    if not summary:
        errors.append("Enter the discharge summary.")
    if not db.execute("SELECT 1 FROM rehab_assessments WHERE referral_id = ? AND kind = 'Discharge'", (rid,)).fetchone():
        errors.append("Record the discharge assessment first.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("rehab.view", rid=rid) + "#discharge")
    db.execute("""UPDATE rehab_referrals SET status = 'Discharged', summary = ?, home_programme = ?, closed_at = datetime('now', 'localtime'),
                  closed_by = ? WHERE id = ?""", (summary, (f.get("home_programme") or "").strip()[:2000] or None, g.user["id"], rid))
    db.execute("UPDATE rehab_appointments SET status = 'Cancelled' WHERE referral_id = ? AND status = 'Booked' AND start_at > ?",
               (rid, datetime.now().strftime("%Y-%m-%d %H:%M")))
    audit("discharge", "rehab_referral", rid)
    db.commit()
    flash("Patient discharged from therapy.", "success")
    return redirect(url_for("rehab.view", rid=rid))


@bp.route("/<int:rid>/print")
@requires("rehab", "print")
def print_summary(rid):
    db = get_db()
    r = _referral(db, rid)
    assessments = db.execute("SELECT * FROM rehab_assessments WHERE referral_id = ? ORDER BY id", (rid,)).fetchall()
    audit("print", "rehab_referral", rid)
    db.commit()
    return render_template("rehab/print.html", r=r, lines=lines_of(db, rid), assessments=assessments,
                           goals=db.execute("SELECT * FROM rehab_goals WHERE referral_id = ? ORDER BY id", (rid,)).fetchall(),
                           sessions=db.execute("SELECT COUNT(*) FROM rehab_sessions WHERE referral_id = ? AND attendance = 'Attended'",
                                               (rid,)).fetchone()[0])


# ---------------- appointments ----------------

def _clash_problems(db, room, therapist_id, start, minutes, ignore=None):
    """Room full or therapist busy for [start, start + minutes)."""
    problems = []
    end = (datetime.strptime(start, "%Y-%m-%d %H:%M") + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M")
    overlap = """status IN ('Booked', 'Arrived') AND start_at < ? AND
                 substr(datetime(start_at, '+' || minutes || ' minutes'), 1, 16) > ?"""
    if room:
        n = db.execute(f"SELECT COUNT(*) FROM rehab_appointments WHERE room_id = ? AND {overlap} AND id IS DISTINCT FROM ?",
                       (room["id"], end, start, ignore)).fetchone()[0]
        if n >= room["capacity"]:
            problems.append(f"{room['name']} is full at {start[11:16]} on {start[:10]}.")
    if therapist_id and db.execute(f"SELECT 1 FROM rehab_appointments WHERE therapist_id = ? AND {overlap} AND id IS DISTINCT FROM ?",
                                   (therapist_id, end, start, ignore)).fetchone():
        problems.append(f"The therapist is busy at {start[11:16]} on {start[:10]}.")
    return problems


@bp.route("/<int:rid>/book", methods=("POST",))
@requires("rehab", "create")
def book(rid):
    """Book one appointment or a series (every N days) against a service line and / or a room, with a therapist."""
    db = get_db()
    r = _referral(db, rid)
    f = request.form
    lines = {x["l"]["id"]: x for x in lines_of(db, rid)}
    line = lines.get(f.get("line_id", type=int))
    room = db.execute("SELECT * FROM rehab_rooms WHERE id = ? AND active = 1", (f.get("room_id", type=int),)).fetchone()
    therapist = db.execute("SELECT id FROM users WHERE id = ? AND active = 1", (f.get("therapist_id", type=int),)).fetchone()
    start = (f.get("start_at") or "").replace("T", " ")[:16]
    minutes, count, every = f.get("minutes", type=int) or 30, f.get("count", type=int) or 1, f.get("every_days", type=int) or 1
    errors = []
    if not _open_referral(r):
        errors.append("The referral is closed.")
    if line is None and room is None:
        errors.append("Book against a service, a room or both.")
    try:
        first = datetime.strptime(start, "%Y-%m-%d %H:%M")
        if first < datetime.now() - timedelta(minutes=5):
            errors.append("The appointment can't be in the past.")
    except ValueError:
        first = None
        errors.append("Enter the date and time.")
    if not (5 <= minutes <= 240 and 1 <= count <= 30 and 1 <= every <= 14):
        errors.append("Minutes 5–240, appointments 1–30, every 1–14 days.")
    if line and count > line["to_book"]:
        errors.append(f"{line['l']['service_name']}: only {line['to_book']} sessions are left to book.")
    times = [(first + timedelta(days=every * i)).strftime("%Y-%m-%d %H:%M") for i in range(count)] if first else []
    if not errors:
        for t in times:
            errors += _clash_problems(db, room, therapist["id"] if therapist else None, t, minutes)
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("rehab.view", rid=rid) + "#appointments")
    for t in times:
        db.execute("""INSERT INTO rehab_appointments (referral_id, line_id, room_id, therapist_id, start_at, minutes, booked_by)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""", (rid, line["l"]["id"] if line else None, room["id"] if room else None,
                                                        therapist["id"] if therapist else None, t, minutes, g.user["id"]))
    audit("book", "rehab_referral", rid, str(count))
    db.commit()
    flash(f"Appointments booked: {count}.", "success")
    return redirect(url_for("rehab.view", rid=rid) + "#appointments")


@bp.route("/appointment/<int:aid>", methods=("POST",))
@requires("rehab", "create")
def appointment(aid):
    db = get_db()
    a = db.execute("SELECT * FROM rehab_appointments WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    st = request.form.get("status")
    if st in ("Arrived", "Cancelled", "Did not attend") and a["status"] in ("Booked", "Arrived"):
        db.execute("UPDATE rehab_appointments SET status = ? WHERE id = ?", (st, aid))
        audit("status", "rehab_appointment", aid, st)
        db.commit()
        flash(f"Appointment: {st}.", "success")
    else:
        flash("This appointment can't be changed.", "error")
    return redirect(request.form.get("back") if request.form.get("back", "").startswith("/rehab") else url_for("rehab.view", rid=a["referral_id"]))


@bp.route("/board")
@requires("rehab", "view")
def board():
    """Day board: appointments per room (and without a room)."""
    db = get_db()
    day = (request.args.get("day") or date.today().isoformat())[:10]
    rows = db.execute("""SELECT a.*, m.name AS room, p.full_name AS patient_name, p.mrn, o.service_name, u.full_name AS therapist_name,
                                r.referral_no, r.discipline
                         FROM rehab_appointments a JOIN rehab_referrals r ON r.id = a.referral_id JOIN patients p ON p.id = r.patient_id
                         LEFT JOIN rehab_rooms m ON m.id = a.room_id LEFT JOIN rehab_lines l ON l.id = a.line_id
                         LEFT JOIN service_orders o ON o.id = l.order_id LEFT JOIN users u ON u.id = a.therapist_id
                         WHERE date(a.start_at) = ? ORDER BY m.name, a.start_at""", (day,)).fetchall()
    rooms = {}
    for a in rows:
        rooms.setdefault(a["room"] or "—", []).append(a)
    return render_template("rehab/board.html", rooms=rooms, day=day)


@bp.route("/rooms", methods=("GET", "POST"))
@requires("rehab", "view")
def rooms():
    db = get_db()
    if request.method == "POST":
        if not can("rehab", "edit"):
            abort(403)
        f = request.form
        if f.get("id"):
            db.execute("UPDATE rehab_rooms SET active = 1 - active WHERE id = ?", (f.get("id", type=int),))
        else:
            name = " ".join((f.get("name") or "").split())[:80]
            cap = f.get("capacity", type=int) or 1
            if not name or f.get("discipline") not in DISCIPLINES or not 1 <= cap <= 30:
                flash("Enter the room name, discipline and capacity (1–30).", "error")
                return redirect(url_for("rehab.rooms"))
            db.execute("INSERT OR IGNORE INTO rehab_rooms (name, discipline, capacity) VALUES (?, ?, ?)", (name, f.get("discipline"), cap))
        audit("update", "rehab_room", None)
        db.commit()
        flash("Saved.", "success")
        return redirect(url_for("rehab.rooms"))
    return render_template("rehab/rooms.html", rooms=db.execute("SELECT * FROM rehab_rooms ORDER BY active DESC, name").fetchall(),
                           disciplines=DISCIPLINES)


# ---------------- insurance approval of sessions (billing) ----------------

APPROVAL_STATUSES = ["Awaiting", "Approved", "Partly approved", "Rejected"]


def _post_order(db, e, payer_type, insurance_id, service_id, qty, rate, note):
    """Order the service on the visit and post it at once onto a Services bill of the given payer."""
    from .billing import new_bill, recalc
    from .orders import next_order_no
    s = db.execute("""SELECT v.*, c.name AS category, sc.name AS subcategory FROM services v JOIN service_categories c ON c.id = v.category_id
                      LEFT JOIN service_subcategories sc ON sc.id = v.subcategory_id WHERE v.id = ?""", (service_id,)).fetchone()
    amount = round(rate * qty, 2)
    oid = db.execute("""INSERT INTO service_orders (order_no, encounter_id, patient_id, service_id, service_code, service_name,
                            category_name, subcategory_name, qty, rate, amount, priority, note, ordered_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Routine', ?, ?)""",
                     (next_order_no(db), e["id"], e["patient_id"], s["id"], s["code"], s["name"], s["category"], s["subcategory"],
                      qty, rate, amount, note, g.user["id"])).lastrowid
    bid = new_bill(db, e["patient_id"], {"id": e["id"], "payer_type": payer_type, "insurance_id": insurance_id}, "Services")
    db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id, code_system, item_code)
                  VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?)""",
               (bid, f"{s['category']} – {s['name']} ({s['code']}) · {note}", qty, rate, amount, oid,
                "SBS" if s["sbs_code"] else None, s["sbs_code"]))
    db.execute("UPDATE service_orders SET bill_id = ? WHERE id = ?", (bid, oid))
    recalc(db, bid)
    audit("create", "service_order", oid)
    return oid, bid


@bp.route("/approvals", methods=("GET", "POST"))
@requires(("billing", "ins_preauth"), "create")
def approvals():
    """Billing / insurance: record how many sessions the insurer approved per line, with the payer's approved amount and
    approval number. Approved sessions are billed to the insurer at that amount; the rest to the patient (cash price) or
    dropped."""
    db = get_db()
    if request.method == "POST":
        f = request.form
        l = db.execute("""SELECT l.*, r.referral_no, r.encounter_id, r.status AS ref_status FROM rehab_lines l
                          JOIN rehab_referrals r ON r.id = l.referral_id WHERE l.id = ? AND l.approval_status = 'Awaiting'""",
                       (f.get("line_id", type=int),)).fetchone()
        if l is None:
            flash("This line is not waiting for approval.", "error")
            return redirect(url_for("rehab.approvals"))
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (l["encounter_id"],)).fetchone()
        approved = f.get("approved_sessions", type=int)
        amount = f.get("approved_amount", type=float)
        ref = (f.get("approval_no") or "").strip()[:60]
        patient_pays = bool(f.get("patient_pays"))
        errors = []
        if l["ref_status"] in ("Discharged", "Declined"):
            errors.append("The referral is closed.")
        if approved is None or not 0 <= approved <= l["sessions"]:
            errors.append(f"Approved sessions must be 0–{l['sessions']}.")
        elif approved > 0:
            if not ref:
                errors.append("Enter the insurer's approval number.")
            if amount is None or amount <= 0:
                errors.append("Enter the amount approved by the payer for these sessions.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("rehab.approvals"))
        rest = l["sessions"] - approved
        status = "Approved" if approved == l["sessions"] else ("Partly approved" if approved else "Rejected")
        order_id = cash_id = None
        if approved:
            qty = l["units"] * approved
            order_id, _b = _post_order(db, e, "Insurance", e["insurance_id"], l["service_id"], qty, round(amount / qty, 2),
                                       f"{l['referral_no']}: insurer approved {approved} of {l['sessions']} sessions ({ref})")
        if rest and patient_pays:
            from .price_lists import master_price
            price = master_price(db, db.execute("SELECT id, price FROM services WHERE id = ?", (l["service_id"],)).fetchone(), site_masters.place(db, e))
            cash_id, _b = _post_order(db, e, "Self pay", None, l["service_id"], l["units"] * rest, price,
                                      f"{l['referral_no']}: {rest} sessions not approved by the insurer – paid by the patient")
        sessions = l["sessions"] if patient_pays else approved
        db.execute("""UPDATE rehab_lines SET approval_status = ?, approved_sessions = ?, approved_amount = ?, approval_no = ?,
                      approved_by = ?, approved_at = datetime('now', 'localtime'), order_id = ?, cash_order_id = ?, sessions = ?
                      WHERE id = ?""", (status, approved, amount if approved else None, ref or None, g.user["id"],
                                        order_id, cash_id, sessions, l["id"]))
        audit("insurance_approval", "rehab_line", l["id"], f"{approved}/{l['sessions']}")
        db.commit()
        flash(f"{l['referral_no']}: insurer approved {approved} of {l['sessions']} sessions.", "success")
        if cash_id:
            flash(f"{rest} sessions billed to the patient: collect the payment at the front office.", "info")
        return redirect(url_for("rehab.approvals"))
    show = request.args.get("show") or "Awaiting"
    cond = "l.approval_status = 'Awaiting'" if show == "Awaiting" else "l.approval_status IN ('Approved', 'Partly approved', 'Rejected')"
    rows = db.execute(f"""SELECT l.*, v.name AS service_name, v.code AS service_code, v.price, r.referral_no, r.discipline, r.id AS rid,
                                 p.full_name AS patient_name, p.mrn, i.ins_company, i.ins_policy_number
                          FROM rehab_lines l JOIN rehab_referrals r ON r.id = l.referral_id JOIN services v ON v.id = l.service_id
                          JOIN patients p ON p.id = r.patient_id JOIN encounters e ON e.id = r.encounter_id
                          LEFT JOIN patient_insurance i ON i.id = e.insurance_id
                          WHERE {cond} AND p.deleted = 0 ORDER BY l.id DESC LIMIT 300""").fetchall()
    own = site_masters.values(db, "services", site_masters.place(db), "price")
    rows = [{**dict(r), "price": own.get((r["service_id"], "price"), r["price"])} for r in rows]
    return render_template("rehab/approvals.html", rows=rows, show=show)
