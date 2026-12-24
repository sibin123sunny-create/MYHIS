"""Dialysis D1 / D3: the nephrologist's dialysis order from the EMR and recurring session booking.

D1 – the doctor orders dialysis from an open visit (`dialysisdoc` on the EMR patient list privilege): modality (HD / HDF,
inpatients also acute HD / SLED), sessions per week on fixed weekdays of the Saudi week, shift, duration, blood and
dialysate flow, dialyser, dialysate, anticoagulation, dry weight and standing session medicines (EPO, iron …, checked
for allergies / interactions like any prescription). Signing needs `emr_patients:consult`. A new order supersedes the
patient's active one (history kept); stopping it cancels the booked sessions. A patient not yet enrolled waits in the
unit's *New orders* queue until the unit enrols (serology, usual chair); an enrolled patient's prescription is updated at
once (the `dialysis_patients` prescription columns are the current order's copy).

D3 – the unit books a series from the order's weekdays for N weeks; every slot runs the same checks as a single booking
(serology isolation chair, chair free, one session per patient per shift, order valid) and clashing slots are skipped and
listed. Sessions are moved (reason, same checks), marked missed (reason) and counted on the missed-sessions report;
future sessions are cancelled from a date, when the order stops or the patient leaves the programme.
"""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires
from .dialysis import bp, SHIFTS, chair_problem, _next_session_no, _dp, SEROLOGY, serology_due

doc = Blueprint("dialysisdoc", __name__, url_prefix="/emr/dialysis")

MODALITIES = ["HD", "HDF", "Acute HD", "SLED"]
IP_ONLY = {"SLED"}
SETTINGS = ["OP", "IP"]
WEEKDAYS = ["Sat", "Sun", "Mon", "Tue", "Wed", "Thu", "Fri"]          # Saudi week
PY_WEEKDAY = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
DEFAULT_DAYS = {1: "Sat", 2: "Sat,Tue", 3: "Sat,Mon,Wed", 4: "Sat,Mon,Wed,Thu", 5: "Sat,Sun,Mon,Tue,Wed",
                6: "Sat,Sun,Mon,Tue,Wed,Thu", 7: "Sat,Sun,Mon,Tue,Wed,Thu,Fri"}
ORDER_STATUSES = ["Active", "Superseded", "Stopped"]
MED_SCHEDULES = ["Every session", "Once a week", "Every 2 weeks", "Once a month"]
MED_GAP_DAYS = {"Every session": 0, "Once a week": 6, "Every 2 weeks": 13, "Once a month": 27}
MAX_WEEKS = 12
BOOKED = ("Scheduled", "In progress", "Completed")


def active_order(db, patient_id):
    return db.execute("""SELECT o.*, d.full_name AS doctor_name, u.full_name AS signed_by_name FROM dialysis_orders o
                         LEFT JOIN doctors d ON d.id = o.doctor_id LEFT JOIN users u ON u.id = o.signed_by
                         WHERE o.patient_id = ? AND o.status = 'Active' ORDER BY o.id DESC LIMIT 1""", (patient_id,)).fetchone()


def order_meds(db, oid, active_only=True):
    return db.execute(f"""SELECT * FROM dialysis_order_meds WHERE order_id = ? {'AND active = 1' if active_only else ''}
                          ORDER BY id""", (oid,)).fetchall()


def days_of(o):
    return [d for d in (o["days"] or "").split(",") if d in PY_WEEKDAY] if o else []


def read_order(f, setting):
    """(data, problems) of the order form."""
    problems = []
    modality = f.get("modality")
    if modality not in MODALITIES:
        problems.append("Choose the dialysis modality.")
    elif modality in IP_ONLY and setting != "IP":
        problems.append("SLED is ordered for admitted patients only.")
    spw = f.get("sessions_per_week", type=int)
    if spw is None or not 1 <= spw <= 7:
        problems.append("Sessions per week must be between 1 and 7.")
    days = [d for d in WEEKDAYS if d in f.getlist("days")]
    if setting == "OP" and spw and len(days) != spw:
        problems.append("Tick one weekday for each session of the week.")
    shift = f.get("shift") or None
    if shift and shift not in SHIFTS:
        problems.append("Choose a valid shift.")
    dur = f.get("duration_min", type=int)
    if dur is None or not 60 <= dur <= 480:
        problems.append("Session duration must be between 60 and 480 minutes.")
    bfr = f.get("blood_flow_ml_min", type=int)
    if bfr is None or not 100 <= bfr <= 600:
        problems.append("Blood flow must be between 100 and 600 mL/min.")
    dfr = f.get("dialysate_flow_ml_min", type=int)
    if dfr is not None and not 300 <= dfr <= 1000:
        problems.append("Dialysate flow must be between 300 and 1000 mL/min.")
    dry = f.get("dry_weight_kg", type=finite_float)
    if dry is None or not 5 <= dry <= 250:
        problems.append("Dry weight must be between 5 and 250 kg.")
    dialyser = (f.get("dialyser") or "").strip()[:100]
    dialysate = (f.get("dialysate") or "").strip()[:200]
    if not dialyser or not dialysate:
        problems.append("Enter the dialyser and the dialysate (e.g. K 2, Ca 1.25, Na 138, HCO3 32).")
    vf = (f.get("valid_from") or date.today().isoformat())[:10]
    vt = (f.get("valid_to") or "")[:10] or None
    try:
        if vt and date.fromisoformat(vt) < date.fromisoformat(vf):
            problems.append("The order cannot end before it starts.")
    except ValueError:
        problems.append("Enter valid order dates.")
    return {"modality": modality, "setting": setting, "sessions_per_week": spw, "days": ",".join(days) or None,
            "shift": shift, "duration_min": dur, "blood_flow_ml_min": bfr, "dialysate_flow_ml_min": dfr,
            "dry_weight_kg": dry, "dialyser": dialyser, "dialysate": dialysate,
            "anticoagulation": (f.get("anticoagulation") or "").strip()[:200] or None,
            "reason": (f.get("reason") or "").strip()[:300] or None, "valid_from": vf, "valid_to": vt}, problems


def enrolment(db, patient_id):
    """The patient's dialysis enrolment that is still in the programme (Active / On hold), if any."""
    return db.execute("""SELECT * FROM dialysis_patients WHERE patient_id = ? AND status IN ('Active', 'On hold')
                         ORDER BY id DESC LIMIT 1""", (patient_id,)).fetchone()


def apply_order(db, oid, dp_id):
    """Copy the order onto the enrolment (the unit's current prescription) and move booked sessions onto it."""
    o = db.execute("SELECT * FROM dialysis_orders WHERE id = ?", (oid,)).fetchone()
    db.execute("""UPDATE dialysis_patients SET duration_min = ?, sessions_per_week = ?, blood_flow_ml_min = ?, dry_weight_kg = ?,
                  dialyser = ?, dialysate = ?, heparin_protocol = ?, presc_doctor_id = ?, presc_signed_by = ?,
                  presc_signed_at = ?, updated_at = datetime('now', 'localtime'), updated_by = ? WHERE id = ?""",
               (o["duration_min"], o["sessions_per_week"], o["blood_flow_ml_min"], o["dry_weight_kg"], o["dialyser"],
                o["dialysate"], o["anticoagulation"], o["doctor_id"], o["signed_by"], o["signed_at"], g.user["id"], dp_id))
    db.execute("UPDATE dialysis_orders SET dp_id = ? WHERE id = ?", (dp_id, oid))
    db.execute("""UPDATE dialysis_sessions SET dorder_id = ?, modality = ? WHERE dp_id = ? AND status = 'Scheduled'
                  AND session_date >= date('now', 'localtime')""", (oid, o["modality"], dp_id))


def create_order(db, patient_id, e, data):
    """Sign a new order (supersedes the active one). Returns its id; the caller audits and commits."""
    from .diagnostics import next_no
    old = active_order(db, patient_id)
    no = next_no(db, "dialysis_orders", "order_no", "DO")
    oid = db.execute("""INSERT INTO dialysis_orders (order_no, patient_id, encounter_id, doctor_id, modality, setting,
                            sessions_per_week, days, shift, duration_min, blood_flow_ml_min, dialysate_flow_ml_min, dialyser,
                            dialysate, anticoagulation, dry_weight_kg, reason, valid_from, valid_to, supersedes_id, signed_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (no, patient_id, e["id"] if e else None, g.user["doctor_id"] or (e["doctor_id"] if e else None),
                      data["modality"], data["setting"], data["sessions_per_week"], data["days"], data["shift"],
                      data["duration_min"], data["blood_flow_ml_min"], data["dialysate_flow_ml_min"], data["dialyser"],
                      data["dialysate"], data["anticoagulation"], data["dry_weight_kg"], data["reason"], data["valid_from"],
                      data["valid_to"], old["id"] if old else None, g.user["id"])).lastrowid
    if old:
        db.execute("UPDATE dialysis_orders SET status = 'Superseded' WHERE id = ?", (old["id"],))
        # standing medicines carry over to the new order
        db.execute("""INSERT INTO dialysis_order_meds (order_id, drug, generic_id, dose_id, item_id, dose, route, schedule,
                          instructions, created_by)
                      SELECT ?, drug, generic_id, dose_id, item_id, dose, route, schedule, instructions, ?
                      FROM dialysis_order_meds WHERE order_id = ? AND active = 1""", (oid, g.user["id"], old["id"]))
    dp = enrolment(db, patient_id)
    if dp is not None:
        apply_order(db, oid, dp["id"])
        db.execute("UPDATE dialysis_orders SET accepted_by = ?, accepted_at = datetime('now', 'localtime') WHERE id = ?",
                   (g.user["id"], oid))
    return oid


def cancel_future(db, dp_id, from_day, reason):
    """Cancel the booked (Scheduled, not arrived) sessions from a day on. Returns how many."""
    n = db.execute("""UPDATE dialysis_sessions SET status = 'Cancelled', change_note = ? WHERE dp_id = ? AND status = 'Scheduled'
                      AND arrived_at IS NULL AND session_date >= ?""", (reason[:300], dp_id, from_day)).rowcount
    return n


def slot_problems(db, dp, chair, day, shift, ignore_sid=None):
    """Why a session can't be booked in this slot (empty: it can)."""
    found = []
    if dp is None or dp["status"] != "Active":
        found.append("Choose an active dialysis patient.")
    if chair is None or not chair["active"]:
        found.append("Choose an active dialysis chair.")
    try:
        date.fromisoformat(day)
    except (TypeError, ValueError):
        found.append("Enter a valid session date.")
        return found
    if shift not in SHIFTS:
        found.append("Choose a valid shift.")
    if found:
        return found
    prob = chair_problem(dp["serology_status"], chair["zone"], chair["unknown_status"])
    if prob:
        found.append(prob)
    marks = ",".join("?" * len(BOOKED))
    if db.execute(f"""SELECT 1 FROM dialysis_sessions WHERE chair_id = ? AND session_date = ? AND shift = ?
                      AND status IN ({marks}) AND id != ?""", (chair["id"], day, shift, *BOOKED, ignore_sid or 0)).fetchone():
        found.append("That chair is already booked for the selected date and shift.")
    if db.execute(f"""SELECT 1 FROM dialysis_sessions WHERE dp_id = ? AND session_date = ? AND shift = ?
                      AND status IN ({marks}) AND id != ?""", (dp["id"], day, shift, *BOOKED, ignore_sid or 0)).fetchone():
        found.append("This patient already has a session in that shift.")
    return found


def insert_session(db, dp, chair_id, day, shift, order=None):
    acc = db.execute("SELECT id FROM dialysis_access WHERE dp_id = ? AND status = 'Active' ORDER BY id DESC LIMIT 1",
                     (dp["id"],)).fetchone()
    sno = _next_session_no(db)
    sid = db.execute("""INSERT INTO dialysis_sessions (session_no, dp_id, patient_id, chair_id, access_id, session_date, shift,
                            status, created_by, dorder_id, modality)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'Scheduled', ?, ?, ?)""",
                     (sno, dp["id"], dp["patient_id"], chair_id, acc["id"] if acc else None, day, shift, g.user["id"],
                      order["id"] if order else None, order["modality"] if order else "HD")).lastrowid
    audit("create", "dialysis_session", sid, sno)
    return sid


def series_slots(order, start, weeks):
    """The dates of a series: the order's weekdays from start for N weeks, within the order's validity."""
    days = {PY_WEEKDAY[d] for d in days_of(order)}
    first = max(start, date.fromisoformat(order["valid_from"]))
    end = start + timedelta(days=weeks * 7)
    if order["valid_to"]:
        end = min(end, date.fromisoformat(order["valid_to"]) + timedelta(days=1))
    out_days, d = [], first
    while d < end:
        if d.weekday() in days:
            out_days.append(d.isoformat())
        d += timedelta(days=1)
    return out_days


# ---------------- doctor: order from the EMR ----------------

def _encounter(db, eid):
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
    if e is None:
        abort(404)
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (e["patient_id"],)).fetchone()
    if p is None:
        abort(404)
    return e, p


@doc.route("/encounter/<int:eid>", methods=("GET", "POST"))
@requires("emr_patients", "view")
def order(eid):
    from .encounters import editable
    from .fields import lookups
    db = get_db()
    e, p = _encounter(db, eid)
    setting = "IP" if e["encounter_type"] == "IP" else "OP"
    back = url_for("dialysisdoc.order", eid=eid)
    if request.method == "POST":
        if not can("emr_patients", "consult"):
            abort(403)
        if e["status"] == "Cancelled" or not editable(e):
            raise RuleError("This visit can no longer be changed: order dialysis from an open visit.", back=back)
        data, problems = read_order(request.form, setting)
        if problems:
            for m in problems[1:]:
                flash(m, "error")
            raise RuleError(problems[0], back=back)
        oid = create_order(db, p["id"], e, data)
        audit("create", "dialysis_order", oid)
        db.commit()
        o = db.execute("SELECT order_no, dp_id FROM dialysis_orders WHERE id = ?", (oid,)).fetchone()
        flash(f"Dialysis order {o['order_no']} signed.", "success")
        if not o["dp_id"]:
            flash("The dialysis unit enrols the patient (serology, usual chair) and books the sessions.", "info")
        return redirect(back)
    cur = active_order(db, p["id"])
    history = db.execute("""SELECT o.*, u.full_name AS signed_by_name FROM dialysis_orders o LEFT JOIN users u ON u.id = o.signed_by
                            WHERE o.patient_id = ? ORDER BY o.id DESC LIMIT 20""", (p["id"],)).fetchall()
    dp = enrolment(db, p["id"])
    lk = lookups()
    return render_template("dialysis/order.html", e=e, p=p, cur=cur, history=history, dp=dp, setting=setting,
                           meds=order_meds(db, cur["id"]) if cur else [], modalities=MODALITIES, ip_only=IP_ONLY,
                           weekdays=WEEKDAYS, shifts=SHIFTS, schedules=MED_SCHEDULES, default_days=DEFAULT_DAYS,
                           routes=lk["med_route"], frequencies=lk["med_frequency"], can_write=can("emr_patients", "consult"),
                           cur_days=days_of(cur))


@doc.route("/order/<int:oid>/stop", methods=("POST",))
@requires("emr_patients", "consult")
def stop(oid):
    db = get_db()
    o = db.execute("SELECT * FROM dialysis_orders WHERE id = ?", (oid,)).fetchone()
    if o is None:
        abort(404)
    back = url_for("dialysisdoc.order", eid=request.form.get("eid", type=int) or o["encounter_id"] or 0)
    reason = (request.form.get("reason") or "").strip()[:300]
    if o["status"] != "Active":
        raise RuleError("Only the active order can be stopped.", back=back)
    if not reason:
        raise RuleError("Enter the reason for stopping dialysis.", back=back)
    db.execute("""UPDATE dialysis_orders SET status = 'Stopped', stop_reason = ?, stopped_by = ?,
                  stopped_at = datetime('now', 'localtime') WHERE id = ?""", (reason, g.user["id"], oid))
    n = cancel_future(db, o["dp_id"], date.today().isoformat(), f"Dialysis order stopped: {reason}") if o["dp_id"] else 0
    audit("stop", "dialysis_order", oid, reason)
    db.commit()
    flash(f"Dialysis order {o['order_no']} stopped.", "success")
    if n:
        flash(f"Booked sessions cancelled: {n}", "info")
    return redirect(back)


@doc.route("/order/<int:oid>/med", methods=("POST",))
@requires("emr_patients", "consult")
def add_med(oid):
    """A standing session medicine (EPO, iron …) on the active order, checked like any prescription."""
    from .emr import check_prescription
    from .allergies import record_overrides
    from . import interactions as ix
    db = get_db()
    o = db.execute("SELECT * FROM dialysis_orders WHERE id = ? AND status = 'Active'", (oid,)).fetchone()
    if o is None:
        abort(404)
    back = url_for("dialysisdoc.order", eid=request.form.get("eid", type=int) or o["encounter_id"] or 0) + "#meds"
    f = request.form
    schedule = f.get("schedule")
    if schedule not in MED_SCHEDULES:
        raise RuleError("Choose how often the medicine is given.", back=back)
    data, found, rx_alerts, error = check_prescription(db, o["patient_id"], f)
    if error:
        raise RuleError(error, back=back)
    mid = db.execute("""INSERT INTO dialysis_order_meds (order_id, drug, generic_id, dose_id, item_id, dose, route, schedule,
                            instructions, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (oid, data["drug"], data.get("generic_id"), data.get("dose_id"), data.get("item_id"), data["dose"],
                      data["route"], schedule, data["instructions"], g.user["id"])).lastrowid
    if found:
        record_overrides(db, o["patient_id"], found, "Prescribe", data["drug"], f["allergy_reason"].strip())
    if rx_alerts:
        ix.record_overrides(db, o["patient_id"], rx_alerts, data["drug"], f["interaction_reason"].strip()[:300], None)
    audit("create", "dialysis_order_med", mid, data["drug"])
    db.commit()
    flash(f"{data['drug']} added to the session medicines.", "success")
    return redirect(back)


@doc.route("/order-med/<int:mid>/stop", methods=("POST",))
@requires("emr_patients", "consult")
def stop_med(mid):
    db = get_db()
    m = db.execute("""SELECT m.*, o.encounter_id FROM dialysis_order_meds m JOIN dialysis_orders o ON o.id = m.order_id
                      WHERE m.id = ?""", (mid,)).fetchone()
    if m is None:
        abort(404)
    db.execute("UPDATE dialysis_order_meds SET active = 0 WHERE id = ?", (mid,))
    audit("stop", "dialysis_order_med", mid, m["drug"])
    db.commit()
    flash(f"{m['drug']} stopped.", "success")
    return redirect(url_for("dialysisdoc.order", eid=request.form.get("eid", type=int) or m["encounter_id"] or 0) + "#meds")


# ---------------- unit: new orders, enrolment, series booking ----------------

@bp.route("/orders")
@requires("dialysis", "view")
def orders():
    """New orders waiting for enrolment, and active orders without sessions booked ahead."""
    db = get_db()
    waiting = db.execute("""SELECT o.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name
                            FROM dialysis_orders o JOIN patients p ON p.id = o.patient_id LEFT JOIN doctors d ON d.id = o.doctor_id
                            WHERE o.status = 'Active' AND o.dp_id IS NULL AND p.deleted = 0 ORDER BY o.id""").fetchall()
    unbooked = db.execute("""SELECT o.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name
                             FROM dialysis_orders o JOIN patients p ON p.id = o.patient_id LEFT JOIN doctors d ON d.id = o.doctor_id
                             JOIN dialysis_patients dp ON dp.id = o.dp_id
                             WHERE o.status = 'Active' AND dp.status = 'Active' AND p.deleted = 0
                               AND NOT EXISTS (SELECT 1 FROM dialysis_sessions s WHERE s.dp_id = o.dp_id AND s.status = 'Scheduled'
                                               AND s.session_date >= date('now', 'localtime'))
                             ORDER BY o.id""").fetchall()
    chairs = db.execute("SELECT * FROM dialysis_chairs WHERE active = 1 ORDER BY zone != 'General', code").fetchall()
    return render_template("dialysis/orders.html", waiting=waiting, unbooked=unbooked, chairs=chairs, serology_opts=SEROLOGY)


@bp.route("/order/<int:oid>/accept", methods=("POST",))
@requires("dialysis", "create")
def accept(oid):
    """Enrol the patient of a new order: serology status and usual chair (isolation rules apply)."""
    db = get_db()
    o = db.execute("SELECT * FROM dialysis_orders WHERE id = ? AND status = 'Active' AND dp_id IS NULL", (oid,)).fetchone()
    back = url_for("dialysis.orders")
    if o is None:
        raise RuleError("This order is no longer waiting for enrolment.", back=back)
    f = request.form
    serology = f.get("serology_status") or "Unknown"
    if serology not in SEROLOGY:
        raise RuleError("Choose a valid serology status.", back=back)
    chair_id = f.get("default_chair_id", type=int)
    if chair_id:
        ch = db.execute("SELECT * FROM dialysis_chairs WHERE id = ? AND active = 1", (chair_id,)).fetchone()
        if ch is None:
            raise RuleError("Choose an active chair.", back=back)
        prob = chair_problem(serology, ch["zone"], ch["unknown_status"])
        if prob:
            raise RuleError(prob, back=back)
    dp = enrolment(db, o["patient_id"])
    if dp is None:
        dp_id = db.execute("""INSERT INTO dialysis_patients (patient_id, diagnosis, serology_status, dry_weight_kg, sessions_per_week,
                                  duration_min, dialyser, default_chair_id, enrolled_by, hbv_status)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (o["patient_id"], (f.get("diagnosis") or o["reason"] or "").strip()[:300] or None, serology,
                            o["dry_weight_kg"], o["sessions_per_week"], o["duration_min"], o["dialyser"], chair_id, g.user["id"],
                            "HBsAg positive" if serology == "Hep B positive" else "Unknown")).lastrowid
        audit("create", "dialysis_patient", dp_id)
    else:
        dp_id = dp["id"]
    apply_order(db, oid, dp_id)
    db.execute("UPDATE dialysis_orders SET accepted_by = ?, accepted_at = datetime('now', 'localtime') WHERE id = ?",
               (g.user["id"], oid))
    audit("accept", "dialysis_order", oid)
    db.commit()
    flash("Patient enrolled from the dialysis order: book the sessions.", "success")
    return redirect(url_for("dialysis.patient", dp_id=dp_id) + "#booking")


@bp.route("/patient/<int:dp_id>/series", methods=("POST",))
@requires("dialysis", "create")
def book_series(dp_id):
    db = get_db()
    dp = _dp(db, dp_id)
    back = url_for("dialysis.patient", dp_id=dp_id) + "#booking"
    o = active_order(db, dp["patient_id"])
    f = request.form
    if o is None or not days_of(o):
        raise RuleError("A signed dialysis order with weekdays is needed to book a series.", back=back)
    weeks = f.get("weeks", type=int)
    if weeks is None or not 1 <= weeks <= MAX_WEEKS:
        raise RuleError(f"Book between 1 and {MAX_WEEKS} weeks.", back=back)
    try:
        start = date.fromisoformat((f.get("start") or "")[:10])
    except ValueError:
        raise RuleError("Enter a valid start date.", back=back)
    if start < date.today():
        raise RuleError("The series cannot start in the past.", back=back)
    shift = f.get("shift") or o["shift"] or "Morning"
    chair = db.execute("SELECT * FROM dialysis_chairs WHERE id = ?", (f.get("chair_id", type=int) or dp["default_chair_id"] or 0,)).fetchone()
    if chair is None:
        raise RuleError("Choose the chair for the series.", back=back)
    made, skipped = 0, []
    for day in series_slots(o, start, weeks):
        found = slot_problems(db, dp, chair, day, shift)
        if found:
            skipped.append(f"{day}: {found[0]}")
            continue
        insert_session(db, dp, chair["id"], day, shift, o)
        made += 1
    if not made and skipped:
        raise RuleError(f"No session could be booked. {skipped[0]}", back=back)
    audit("book_series", "dialysis_patient", dp_id, f"{made} sessions")
    db.commit()
    flash(f"Sessions booked: {made}", "success")
    for m in skipped[:10]:
        flash(f"Not booked – {m}", "warning")
    for t in serology_due(dp):
        flash(f"Serology due: {t}", "warning")
    return redirect(back)


@bp.route("/patient/<int:dp_id>/cancel-future", methods=("POST",))
@requires("dialysis", "edit")
def cancel_series(dp_id):
    db = get_db()
    _dp(db, dp_id)
    back = url_for("dialysis.patient", dp_id=dp_id) + "#booking"
    reason = (request.form.get("reason") or "").strip()[:300]
    day = (request.form.get("from_date") or date.today().isoformat())[:10]
    if not reason:
        raise RuleError("Enter the reason for cancelling the sessions.", back=back)
    try:
        if date.fromisoformat(day) < date.today():
            raise ValueError
    except ValueError:
        raise RuleError("Choose today or a later date.", back=back)
    n = cancel_future(db, dp_id, day, reason)
    audit("cancel_sessions", "dialysis_patient", dp_id, f"{n} from {day}")
    db.commit()
    flash(f"Booked sessions cancelled: {n}", "success")
    return redirect(back)


@bp.route("/session/<int:sid>/reschedule", methods=("POST",))
@requires("dialysis", "edit")
def reschedule(sid):
    db = get_db()
    s = db.execute("SELECT * FROM dialysis_sessions WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    back = url_for("dialysis.session", sid=sid)
    if s["status"] != "Scheduled" or s["arrived_at"]:
        raise RuleError("Only a booked session the patient has not arrived for can be moved.", back=back)
    f = request.form
    reason = (f.get("reason") or "").strip()[:300]
    if not reason:
        raise RuleError("Enter the reason for moving the session.", back=back)
    day, shift = (f.get("session_date") or "")[:10], f.get("shift") or s["shift"]
    try:
        if date.fromisoformat(day) < date.today():
            raise RuleError("A session cannot be moved into the past.", back=back)
    except ValueError:
        raise RuleError("Enter a valid session date.", back=back)
    dp = db.execute("SELECT * FROM dialysis_patients WHERE id = ?", (s["dp_id"],)).fetchone()
    chair = db.execute("SELECT * FROM dialysis_chairs WHERE id = ?", (f.get("chair_id", type=int) or s["chair_id"],)).fetchone()
    found = slot_problems(db, dp, chair, day, shift, ignore_sid=sid)
    if found:
        raise RuleError(found[0], back=back)
    db.execute("UPDATE dialysis_sessions SET session_date = ?, shift = ?, chair_id = ?, change_note = ? WHERE id = ?",
               (day, shift, chair["id"], f"Moved from {s['session_date']} {s['shift']}: {reason}", sid))
    audit("reschedule", "dialysis_session", sid, f"{s['session_date']} → {day}")
    db.commit()
    flash("Session moved.", "success")
    return redirect(back)


@bp.route("/missed")
@requires("dialysis", "view")
def missed():
    """Missed sessions per patient in a period (adherence: one or more missed sessions is flagged)."""
    db = get_db()
    days = request.args.get("days", type=int) or 30
    days = days if days in (7, 30, 90) else 30
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = db.execute("""SELECT d.id AS dp_id, p.full_name AS patient_name, p.mrn, COUNT(*) AS missed,
                                MAX(s.session_date) AS last_missed,
                                (SELECT COUNT(*) FROM dialysis_sessions x WHERE x.dp_id = d.id AND x.session_date >= ?
                                 AND x.status IN ('Completed', 'Missed')) AS due
                         FROM dialysis_sessions s JOIN dialysis_patients d ON d.id = s.dp_id JOIN patients p ON p.id = s.patient_id
                         WHERE s.status = 'Missed' AND s.session_date >= ? AND p.deleted = 0
                         GROUP BY d.id, p.id ORDER BY missed DESC, p.full_name""", (since, since)).fetchall()
    recent = db.execute("""SELECT s.*, p.full_name AS patient_name, p.mrn FROM dialysis_sessions s JOIN patients p ON p.id = s.patient_id
                           WHERE s.status = 'Missed' AND s.session_date >= ? AND p.deleted = 0
                           ORDER BY s.session_date DESC LIMIT 200""", (since,)).fetchall()
    return render_template("dialysis/missed.html", rows=rows, recent=recent, days=days)
