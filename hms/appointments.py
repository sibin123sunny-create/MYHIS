import re
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from . import dbapi
from .errors import json_endpoint
from .auth import login_required, safe_path
from .db import audit, get_db, parallel_save
from .modules import can, require, requires, status_action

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


# Patient columns for appointment lists: a registered patient, or the details typed at booking.
PATIENT_COLS = ("COALESCE(p.full_name, a.guest_name) AS patient_name, p.mrn, "
                "COALESCE(p.phone, a.guest_phone) AS phone")
PATIENT_VISIBLE = "(a.patient_id IS NULL OR p.deleted = 0)"  # hide appointments of deleted patients
PHONE_RE = re.compile(r"[+\d][\d\s()-]{4,19}")


def get_appt(aid):
    a = get_db().execute(
        f"""SELECT a.*, {PATIENT_COLS}, p.date_of_birth, COALESCE(p.gender, a.guest_gender) AS gender,
                   p.allergies, p.blood_group, d.full_name AS doctor_name, d.consultation_fee
            FROM appointments a LEFT JOIN patients p ON p.id = a.patient_id
            JOIN doctors d ON d.id = a.doctor_id WHERE a.id = ? AND {PATIENT_VISIBLE}""",
        (aid,),
    ).fetchone()
    if a is None:
        abort(404)
    if g.user["role"] == "doctor" and a["doctor_id"] != g.user["doctor_id"]:
        abort(403)
    from .encounter_types import shown_fee
    fee = shown_fee(get_db(), a["doctor_id"], a["consultation_fee"])
    if fee != a["consultation_fee"]:
        a = {**dict(a), "consultation_fee": fee}
    return a


def free_slots(doctor_id, day, ignore_appt_id=None):
    """All bookable HH:MM slots for a doctor on a day (YYYY-MM-DD): the doctor's weekday sessions (or daily window),
    minus booked, blocked (leave / closures) and past slots – frontdesk.slot_table holds the rule."""
    from .frontdesk import slot_table
    return sorted(slot_table(doctor_id, day, ignore_appt_id))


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
        f"""SELECT a.*, {PATIENT_COLS}, d.full_name AS doctor_name
            FROM appointments a LEFT JOIN patients p ON p.id = a.patient_id
            JOIN doctors d ON d.id = a.doctor_id
            WHERE {PATIENT_VISIBLE} AND {' AND '.join(where)} ORDER BY a.appt_date, a.appt_time, d.full_name""",
        params,
    ).fetchall()
    return render_template(
        "appointments/index.html", appts=rows, day=day, doctor_id=doctor_id, status=status,
        statuses=STATUSES, doctors=active_doctors(), upcoming=show_all_dates,
    )


@bp.route("/slots")
@login_required
@json_endpoint
def slots():
    return jsonify(free_slots(request.args.get("doctor_id", type=int), request.args.get("date")))


@bp.route("/patient-search")
@login_required
@json_endpoint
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


def read_guest(f):
    """Details of a caller who isn't registered yet. Returns (dict, errors)."""
    from .fields import lookups
    g_ = {
        "guest_name": " ".join(f.get("guest_name", "").split())[:100] or None,
        "guest_phone": f.get("guest_phone", "").strip()[:20] or None,
        "guest_gender": f.get("guest_gender") or None,
        "guest_age": f.get("guest_age", type=int),
    }
    errors = []
    if not g_["guest_name"]:
        errors.append("Enter the patient's name.")
    if not g_["guest_phone"]:
        errors.append("Enter the patient's mobile number.")
    elif not PHONE_RE.fullmatch(g_["guest_phone"]):
        errors.append("Enter the mobile number in digits, e.g. 05XXXXXXXX")
    if g_["guest_gender"] and g_["guest_gender"] not in lookups()["gender"]:
        errors.append("Choose a valid gender.")
    if f.get("guest_age") and (g_["guest_age"] is None or not 0 <= g_["guest_age"] <= 130):
        errors.append("Age must be a number of years between 0 and 130.")
    return g_, errors


def registered_with_phone(phone):
    """Registered patients with this mobile number (to avoid a duplicate record)."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) < 6:
        return []
    return [r for r in get_db().execute(
        "SELECT id, mrn, full_name, phone, gender, date_of_birth FROM patients WHERE deleted = 0 AND phone IS NOT NULL"
    ).fetchall() if re.sub(r"\D", "", r["phone"]) == digits][:10]


def _save(appt_id=None):
    """Validate the booking form; insert (new booking) or move (reschedule).
    Returns (appointment id | None, errors, phone matches for an unregistered booking)."""
    f = request.form
    doctor_id = f.get("doctor_id", type=int)
    day = f.get("appt_date", "")
    time = f.get("appt_time", "")
    reason = f.get("reason", "").strip() or None
    errors, matches, patient_id, guest = [], [], None, {}
    db = get_db()
    referral_id = f.get("referral_id", type=int)  # held before anything is checked (57d-4 rules 5, 16)
    if referral_id and not appt_id:
        db.lock_row("appointment_referrals", referral_id)
    if appt_id:
        db.lock_row("appointments", appt_id)
        if db.execute("SELECT status FROM appointments WHERE id = ?", (appt_id,)).fetchone()["status"] in ("Completed", "Checked-in"):
            return None, ["Only scheduled, cancelled or no-show appointments can be rescheduled."], []
    if doctor_id and day:
        db.lock("place", f"doctor {doctor_id} {day}")
    if not appt_id:  # the patient of an existing appointment doesn't change on reschedule
        if f.get("patient_mode") == "new":
            guest, errors = read_guest(f)
            if not errors and not f.get("confirm_new"):
                matches = registered_with_phone(guest["guest_phone"])
                if matches:
                    errors.append("This mobile number belongs to a registered patient. Choose them below, "
                                  "or tick 'Book as a new patient' if it's someone else.")
        else:
            patient_id = f.get("patient_id", type=int)
            if not patient_id or not db.execute("SELECT 1 FROM patients WHERE id = ? AND deleted = 0",
                                                (patient_id,)).fetchone():
                errors.append("Select a patient.")
    if not doctor_id:
        errors.append("Select a doctor.")
    if not day:
        errors.append("Choose a date.")
    if not time:
        errors.append("Choose a time slot.")
    if not errors:
        from .identity import licence_problem
        lp = licence_problem(db, doctor_id, day)
        if lp:
            errors.append(lp)
    if not errors:
        from .frontdesk import booking_problems, pending_leave_warning
        pid_for_rules = patient_id
        if appt_id:
            pid_for_rules = db.execute("SELECT patient_id FROM appointments WHERE id = ?", (appt_id,)).fetchone()["patient_id"]
        tele = bool(f.get("telemedicine")) if not appt_id else bool(db.execute(
            "SELECT telemedicine FROM appointments WHERE id = ?", (appt_id,)).fetchone()["telemedicine"])
        errors += booking_problems(db, pid_for_rules, doctor_id, day, time, telemedicine=tele,
                                   referral_id=referral_id if not appt_id else None, ignore_appt_id=appt_id)
        if not errors:
            warn = pending_leave_warning(db, doctor_id, day)
            if warn:
                flash(warn, "warning")
    if errors:
        return None, errors, matches
    try:
        if appt_id:
            old = db.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
            db.execute(
                """UPDATE appointments SET doctor_id = ?, appt_date = ?, appt_time = ?,
                   reason = ?, status = 'Scheduled' WHERE id = ?""",
                (doctor_id, day, time, reason, appt_id),
            )
            audit("reschedule", "appointment", appt_id)
            if old["status"] == "Scheduled" and (old["doctor_id"], old["appt_date"], old["appt_time"]) != (doctor_id, day, time):
                from .frontdesk import freed_slot
                freed_slot(db, old)
        else:
            cols = {"patient_id": patient_id, "doctor_id": doctor_id, "appt_date": day, "appt_time": time,
                    "reason": reason, "created_by": g.user["id"],
                    "telemedicine": 1 if f.get("telemedicine") else 0, "referral_id": referral_id, **guest}
            cur = db.execute(f"INSERT INTO appointments ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             list(cols.values()))
            appt_id = cur.lastrowid
            audit("create", "appointment", appt_id)
        db.commit()
    except dbapi.IntegrityError:
        db.rollback()
        return None, ["That slot was just booked by someone else. Pick another time."], []
    return appt_id, [], []


@bp.route("/new", methods=("GET", "POST"))
@parallel_save
@requires("appointments", "create")
def create():
    form = {
        "patient_id": request.args.get("patient_id", type=int),
        "doctor_id": request.args.get("doctor_id", type=int),
        # a follow-up booked from a completed encounter arrives with the doctor, patient and reason
        "appt_date": request.args.get("appt_date") or date.today().isoformat(),
        "reason": request.args.get("reason", ""),
        "referral_id": request.args.get("referral_id", type=int),
    }
    matches = []
    if request.method == "POST":
        aid, errors, matches = _save()
        if not errors:
            flash("Appointment booked." if request.form.get("patient_mode") != "new" else
                  "Appointment booked for an unregistered patient. Register them when they arrive.", "success")
            return redirect(url_for("appointments.view", aid=aid))
        for e in errors:
            flash(e, "error")
        form = request.form.to_dict()
    patient = None
    if form.get("patient_id"):
        patient = get_db().execute("SELECT * FROM patients WHERE id = ? AND deleted = 0",
                                   (form["patient_id"],)).fetchone()
    referrals = get_db().execute("""SELECT * FROM appointment_referrals WHERE patient_id = ? AND status = 'Active'
                                    AND valid_until >= date('now', 'localtime') ORDER BY id DESC""",
                                 (patient["id"],)).fetchall() if patient else []
    return render_template("appointments/form.html", form=form, patient=patient, matches=matches, referrals=referrals,
                           doctors=active_doctors(), editing=False, genders=_genders())


@bp.route("/<int:aid>")
@login_required
def view(aid):
    a = get_appt(aid)
    db = get_db()
    enc = db.execute("SELECT id, encounter_no, status FROM encounters WHERE appointment_id = ? "
                     "ORDER BY id DESC LIMIT 1", (aid,)).fetchone()
    policies = db.execute("""SELECT * FROM patient_insurance WHERE patient_id = ? AND deleted = 0
                             ORDER BY sort, id""", (a["patient_id"],)).fetchall() if a["patient_id"] else []
    return render_template("appointments/view.html", a=a, enc=enc, next_statuses=TRANSITIONS[a["status"]],
                           policies=policies)


@bp.route("/<int:aid>/eligibility", methods=("POST",))
@requires("ins_eligibility", "create")
def check_eligibility(aid):
    """Run the eligibility check of every policy now (NPHIES when switched on, else locally)."""
    a = get_appt(aid)
    if a["patient_id"] is None:
        flash("Register the patient before checking eligibility.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    db = get_db()
    from .contracts import check_patient
    results = check_patient(db, a["patient_id"])
    db.commit()
    for status, note in [x for x in results if x]:
        flash(f"{status}: {note or ''}", "success" if status == "Eligible" else "warning")
    if not results:
        flash("The patient has no insurance policy to check.", "error")
    return redirect(url_for("appointments.view", aid=aid))


@bp.route("/<int:aid>/reschedule", methods=("GET", "POST"))
@parallel_save
@requires("appointments", "edit")
def reschedule(aid):
    a = get_appt(aid)
    if a["status"] in ("Completed", "Checked-in"):
        flash("Only scheduled, cancelled or no-show appointments can be rescheduled.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    form = dict(a)
    if request.method == "POST":
        _, errors, _m = _save(appt_id=aid)
        if not errors:
            flash("Appointment rescheduled.", "success")
            return redirect(url_for("appointments.view", aid=aid))
        for e in errors:
            flash(e, "error")
        form = {**form, **request.form.to_dict()}
    patient = get_db().execute("SELECT * FROM patients WHERE id = ?", (a["patient_id"],)).fetchone()
    return render_template("appointments/form.html", form=form, patient=patient, a=a, matches=[],
                           doctors=active_doctors(), editing=True, aid=aid, genders=_genders())


def _genders():
    from .fields import lookups
    return lookups()["gender"]


@bp.route("/<int:aid>/status", methods=("POST",))
@login_required
def set_status(aid):
    a = get_appt(aid)
    new = request.form.get("status")
    if new not in TRANSITIONS[a["status"]]:
        flash(f"Can't change a {a['status'].lower()} appointment to {new}.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    require("appointments", status_action(new))
    if new == "Checked-in":  # arrival: register if needed, then create the encounter
        if a["patient_id"] is None:
            if not can("patients", "create"):
                flash("This patient isn't registered yet. Someone with Patient Registration → Create "
                      "must register them before check-in.", "error")
                return redirect(url_for("appointments.view", aid=aid))
            return redirect(url_for("patients.create", appt_id=aid, checkin=1))
        if not can("encounters", "create"):
            flash("Checking in creates an encounter, which needs the Encounter → Create privilege.", "error")
            return redirect(url_for("appointments.view", aid=aid))
        return redirect(url_for("encounters.create", appointment_id=aid))
    db = get_db()
    enc = db.execute("SELECT * FROM encounters WHERE appointment_id = ? AND status = 'Open'", (aid,)).fetchone()
    if enc and new == "Cancelled":
        from .encounters import paid_bill
        bill = paid_bill(db, enc["id"])
        if bill:
            flash(f"{bill['paid']:.2f} was collected on bill {bill['bill_no']}. Cancel the bill (refund) first.",
                  "error")
            return redirect(url_for("appointments.view", aid=aid))
    slot_at = datetime.strptime(f"{a['appt_date']} {a['appt_time']}", "%Y-%m-%d %H:%M")
    if new == "No-show" and slot_at > datetime.now():
        flash("A no-show can be recorded only after the appointment time.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    if new == "Scheduled":  # re-activating: the slot must still be free
        if a["appt_time"] not in free_slots(a["doctor_id"], a["appt_date"], ignore_appt_id=aid):
            flash("That slot is taken or in the past now. Reschedule instead.", "error")
            return redirect(url_for("appointments.view", aid=aid))
    try:
        db.execute("UPDATE appointments SET status = ? WHERE id = ?", (new, aid))
        audit(f"status:{new}", "appointment", aid)
        if new == "Cancelled":
            from .frontdesk import cancel_kind
            late = cancel_kind(db, a) if a["status"] == "Scheduled" else 0
            db.execute("""UPDATE appointments SET cancel_source = 'Patient', late_cancel = ?, cancelled_at = datetime('now', 'localtime'),
                          cancel_reason = ? WHERE id = ?""", (late, (request.form.get("cancel_reason") or "").strip()[:300] or None, aid))
            if late:
                flash("Cancelled within the cut-off: counted as a late cancellation.", "warning")
        elif new == "Scheduled":
            db.execute("UPDATE appointments SET cancel_source = NULL, late_cancel = 0, cancelled_at = NULL WHERE id = ?", (aid,))
        if new in ("Cancelled", "No-show") and a["status"] == "Scheduled":
            from .frontdesk import freed_slot
            freed_slot(db, a)
        if enc and new == "Completed":
            from .encounters import close
            close(db, enc)
        elif enc and new == "Cancelled":
            from .encounters import cancel as cancel_encounter
            cancel_encounter(db, enc, "Appointment cancelled", appointment_back=False)
        db.commit()
    except dbapi.IntegrityError:
        db.rollback()
        flash("That slot is taken now. Reschedule instead.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    flash(f"Marked as {new}.", "success")
    return redirect(safe_path(request.form.get("back"), url_for("appointments.view", aid=aid)))


@bp.route("/<int:aid>/print")
@requires("appointments", "print")
def print_slip(aid):
    """Printable appointment slip for the patient (with the telemedicine link once it is released)."""
    a = get_appt(aid)
    db = get_db()
    tm = db.execute("SELECT * FROM tm_sessions WHERE appointment_id = ? ORDER BY id DESC LIMIT 1",
                    (aid,)).fetchone() if a["telemedicine"] else None
    audit("print", "appointment", aid)
    db.commit()
    return render_template("appointments/print.html", a=a, tm=tm)


def link_patient(db, aid, pid):
    """Attach a registered patient to an unregistered appointment."""
    db.execute("UPDATE appointments SET patient_id = ? WHERE id = ? AND patient_id IS NULL", (pid, aid))
    audit("link_patient", "appointment", aid)


@bp.route("/<int:aid>/link-patient", methods=("POST",))
@requires("appointments", "edit")
def link_existing(aid):
    """The caller turned out to be a registered patient: use that record."""
    a = get_appt(aid)
    pid = request.form.get("patient_id", type=int)
    db = get_db()
    if a["patient_id"] is not None:
        flash("This appointment already has a registered patient.", "error")
    elif not db.execute("SELECT 1 FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone():
        abort(404)
    else:
        link_patient(db, aid, pid)
        db.commit()
        flash("Appointment linked to the registered patient.", "success")
        if request.form.get("checkin") and can("encounters", "create"):
            return redirect(url_for("encounters.create", appointment_id=aid))
    return redirect(url_for("appointments.view", aid=aid))
