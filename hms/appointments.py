import sqlite3
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .auth import login_required
from .db import audit, get_db
from .modules import require, requires, status_action

bp = Blueprint("appointments", __name__, url_prefix="/appointments")

STATUSES = ["Scheduled", "Checked-in", "Completed", "Cancelled", "No-show"]
# Allowed status moves: front desk drives check-in; doctors complete visits.
TRANSITIONS = {
    "Scheduled": ["Checked-in", "Cancelled", "No-show"],
    "Checked-in": ["Completed", "Cancelled"],
    "Completed": [],
    "Cancelled": ["Scheduled"],
    "No-show": ["Scheduled"],
}


def get_appt(aid):
    a = get_db().execute(
        """SELECT a.*, p.full_name AS patient_name, p.mrn, p.phone,
                  p.date_of_birth, p.gender, p.allergies, p.blood_group,
                  d.full_name AS doctor_name, d.consultation_fee
           FROM appointments a JOIN patients p ON p.id = a.patient_id
           JOIN doctors d ON d.id = a.doctor_id WHERE a.id = ? AND p.deleted = 0""",
        (aid,),
    ).fetchone()
    if a is None:
        abort(404)
    if g.user["role"] == "doctor" and a["doctor_id"] != g.user["doctor_id"]:
        abort(403)
    return a


def free_slots(doctor_id, day, ignore_appt_id=None):
    """All bookable HH:MM slots for a doctor on a day (YYYY-MM-DD)."""
    db = get_db()
    doc = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (doctor_id,)).fetchone()
    if doc is None:
        return []
    try:
        d = date.fromisoformat(day)
    except (TypeError, ValueError):
        return []
    if d < date.today():
        return []
    taken = {
        r["appt_time"] for r in db.execute(
            """SELECT appt_time FROM appointments WHERE doctor_id = ? AND appt_date = ?
               AND status NOT IN ('Cancelled', 'No-show') AND id != ?""",
            (doctor_id, day, ignore_appt_id or -1),
        )
    }
    start = datetime.combine(d, datetime.strptime(doc["work_start"], "%H:%M").time())
    end = datetime.combine(d, datetime.strptime(doc["work_end"], "%H:%M").time())
    now = datetime.now()
    slots, t = [], start
    while t + timedelta(minutes=doc["slot_minutes"]) <= end:
        hhmm = t.strftime("%H:%M")
        if hhmm not in taken and t > now:
            slots.append(hhmm)
        t += timedelta(minutes=doc["slot_minutes"])
    return slots


def active_doctors():
    return get_db().execute(
        """SELECT d.id, d.full_name, d.specialization, d.clinic_id, c.name AS clinic, dep.name AS department
           FROM doctors d LEFT JOIN departments dep ON dep.id = d.department_id
           LEFT JOIN clinics c ON c.id = d.clinic_id
           WHERE d.active = 1 ORDER BY dep.name, d.full_name"""
    ).fetchall()


@bp.route("/")
@login_required
def index():
    day = request.args.get("date", date.today().isoformat())
    doctor_id = request.args.get("doctor_id", type=int)
    status = request.args.get("status", "")
    show_all_dates = request.args.get("range") == "upcoming"
    where, params = [], []
    if show_all_dates:
        where.append("a.appt_date >= ?")
        params.append(date.today().isoformat())
    else:
        where.append("a.appt_date = ?")
        params.append(day)
    if g.user["role"] == "doctor":
        doctor_id = g.user["doctor_id"] or -1
    if doctor_id:
        where.append("a.doctor_id = ?")
        params.append(doctor_id)
    if status in STATUSES:
        where.append("a.status = ?")
        params.append(status)
    rows = get_db().execute(
        f"""SELECT a.*, p.full_name AS patient_name, p.mrn, p.phone,
                   d.full_name AS doctor_name
            FROM appointments a JOIN patients p ON p.id = a.patient_id
            JOIN doctors d ON d.id = a.doctor_id
            WHERE p.deleted = 0 AND {' AND '.join(where)} ORDER BY a.appt_date, a.appt_time, d.full_name""",
        params,
    ).fetchall()
    return render_template(
        "appointments/index.html", appts=rows, day=day, doctor_id=doctor_id, status=status,
        statuses=STATUSES, doctors=active_doctors(), upcoming=show_all_dates,
    )


@bp.route("/slots")
@login_required
def slots():
    return jsonify(free_slots(request.args.get("doctor_id", type=int), request.args.get("date")))


@bp.route("/patient-search")
@login_required
def patient_search():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify([])
    like = f"%{q}%"
    rows = get_db().execute(
        """SELECT id, mrn, full_name AS name, phone FROM patients
           WHERE deleted = 0 AND (mrn LIKE ? OR phone LIKE ? OR full_name LIKE ? OR full_name_ar LIKE ?)
           ORDER BY full_name LIMIT 10""",
        (like, like, like, like),
    ).fetchall()
    return jsonify([dict(r) for r in rows])


def _save(appt_id=None):
    """Validate the booking form; insert or update. Returns (appointment id | None, errors)."""
    f = request.form
    patient_id = f.get("patient_id", type=int)
    doctor_id = f.get("doctor_id", type=int)
    day = f.get("appt_date", "")
    time = f.get("appt_time", "")
    reason = f.get("reason", "").strip() or None
    errors = []
    db = get_db()
    if not patient_id or not db.execute("SELECT 1 FROM patients WHERE id = ? AND deleted = 0",
                                             (patient_id,)).fetchone():
        errors.append("Select a patient.")
    if not doctor_id:
        errors.append("Select a doctor.")
    if not day:
        errors.append("Choose a date.")
    if not time:
        errors.append("Choose a time slot.")
    if not errors and time not in free_slots(doctor_id, day, ignore_appt_id=appt_id):
        errors.append("That slot is no longer available. Pick another time.")
    if errors:
        return None, errors
    try:
        if appt_id:
            db.execute(
                """UPDATE appointments SET patient_id = ?, doctor_id = ?, appt_date = ?, appt_time = ?,
                   reason = ?, status = 'Scheduled' WHERE id = ?""",
                (patient_id, doctor_id, day, time, reason, appt_id),
            )
            audit("reschedule", "appointment", appt_id)
        else:
            cur = db.execute(
                """INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time, reason, created_by)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (patient_id, doctor_id, day, time, reason, g.user["id"]),
            )
            appt_id = cur.lastrowid
            audit("create", "appointment", appt_id)
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        return None, ["That slot was just booked by someone else. Pick another time."]
    return appt_id, []


@bp.route("/new", methods=("GET", "POST"))
@requires("appointments", "create")
def create():
    form = {
        "patient_id": request.args.get("patient_id", type=int),
        "doctor_id": request.args.get("doctor_id", type=int),
        "appt_date": date.today().isoformat(),
    }
    if request.method == "POST":
        aid, errors = _save()
        if not errors:
            flash("Appointment booked.", "success")
            return redirect(url_for("appointments.view", aid=aid))
        for e in errors:
            flash(e, "error")
        form = request.form.to_dict()
    patient = None
    if form.get("patient_id"):
        patient = get_db().execute("SELECT * FROM patients WHERE id = ? AND deleted = 0",
                                   (form["patient_id"],)).fetchone()
    return render_template("appointments/form.html", form=form, patient=patient,
                           doctors=active_doctors(), editing=False)


@bp.route("/<int:aid>")
@login_required
def view(aid):
    a = get_appt(aid)
    return render_template("appointments/view.html", a=a, next_statuses=TRANSITIONS[a["status"]])


@bp.route("/<int:aid>/reschedule", methods=("GET", "POST"))
@requires("appointments", "edit")
def reschedule(aid):
    a = get_appt(aid)
    if a["status"] in ("Completed", "Checked-in"):
        flash("Only scheduled, cancelled or no-show appointments can be rescheduled.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    form = dict(a)
    if request.method == "POST":
        _, errors = _save(appt_id=aid)
        if not errors:
            flash("Appointment rescheduled.", "success")
            return redirect(url_for("appointments.view", aid=aid))
        for e in errors:
            flash(e, "error")
        form = {**form, **request.form.to_dict()}
    patient = get_db().execute("SELECT * FROM patients WHERE id = ?", (a["patient_id"],)).fetchone()
    return render_template("appointments/form.html", form=form, patient=patient,
                           doctors=active_doctors(), editing=True, aid=aid)


@bp.route("/<int:aid>/status", methods=("POST",))
@login_required
def set_status(aid):
    a = get_appt(aid)
    new = request.form.get("status")
    if new not in TRANSITIONS[a["status"]]:
        flash(f"Can't change a {a['status'].lower()} appointment to {new}.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    require("appointments", status_action(new))
    db = get_db()
    if new == "Scheduled":  # re-activating: the slot must still be free
        if a["appt_time"] not in free_slots(a["doctor_id"], a["appt_date"], ignore_appt_id=aid):
            flash("That slot is taken or in the past now. Reschedule instead.", "error")
            return redirect(url_for("appointments.view", aid=aid))
    try:
        db.execute("UPDATE appointments SET status = ? WHERE id = ?", (new, aid))
        audit(f"status:{new}", "appointment", aid)
        db.commit()
    except sqlite3.IntegrityError:
        db.rollback()
        flash("That slot is taken now. Reschedule instead.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    flash(f"Marked as {new}.", "success")
    back = request.form.get("back", "")
    if not back.startswith("/") or back.startswith("//"):
        back = url_for("appointments.view", aid=aid)
    return redirect(back)


@bp.route("/<int:aid>/notes", methods=("POST",))
@requires("appointments", "consult")
def save_notes(aid):
    get_appt(aid)
    db = get_db()
    db.execute("UPDATE appointments SET notes = ? WHERE id = ?",
               (request.form.get("notes", "").strip() or None, aid))
    audit("notes", "appointment", aid)
    db.commit()
    flash("Consultation notes saved.", "success")
    return redirect(url_for("appointments.view", aid=aid))


@bp.route("/<int:aid>/print")
@requires("appointments", "print")
def print_slip(aid):
    """Printable appointment slip for the patient."""
    a = get_appt(aid)
    audit("print", "appointment", aid)
    get_db().commit()
    return render_template("appointments/print.html", a=a)
