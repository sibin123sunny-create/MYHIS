"""Telemedicine (TM-1): teleconsultation sessions.

A session is booked for a patient (optionally on an open visit) with a mode (Video / Phone), a doctor, a reason and
a consent record. Starting needs the recorded consent; ending needs a note; a completed session prints a summary.
The meeting link is typed (any video tool); the HIS never calls a third party itself.

Menu `telemedicine` (view / create / edit / print), granted by hand.
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import next_no
from .modules import can, require, requires

bp = Blueprint("telemedicine", __name__, url_prefix="/telemedicine")

TM_MODES = ("Video", "Phone")
TM_STATUSES = ("Scheduled", "In progress", "Completed", "Cancelled", "No show")
# parameter: (unit, alert below, alert above) – None means no threshold on that side
MONITOR_PARAMETERS = {
    "SpO2": ("%", 92, None), "Systolic BP": ("mmHg", None, 180), "Diastolic BP": ("mmHg", None, 110),
    "Pulse": ("bpm", 40, 130), "Glucose": ("mg/dL", 70, 300), "Temperature": ("°C", 35, 40), "Weight": ("kg", None, None),
}


def _text(form, name, limit):
    return (form.get(name) or "").strip()[:limit]


def _stamp_now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _session(db, sid):
    row = db.execute("""SELECT s.*, p.full_name AS patient_name, p.mrn, p.phone AS patient_phone,
                               d.full_name AS doctor_name, u.full_name AS created_by_name
                        FROM tm_sessions s JOIN patients p ON p.id = s.patient_id
                        LEFT JOIN doctors d ON d.id = s.doctor_id LEFT JOIN users u ON u.id = s.created_by
                        WHERE s.id = ? AND p.deleted = 0""", (sid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _encounter_for(db, s):
    """The visit of the session: its own encounter, or the latest one of the linked appointment."""
    if s["encounter_id"]:
        return db.execute("SELECT * FROM encounters WHERE id = ?", (s["encounter_id"],)).fetchone()
    if s["appointment_id"]:
        return db.execute("SELECT * FROM encounters WHERE appointment_id = ? ORDER BY id DESC LIMIT 1",
                          (s["appointment_id"],)).fetchone()
    return None


def payment_state(db, s):
    """(encounter, patient due or None, why the link can't be released yet or None)."""
    from .contracts import share_figures
    e = _encounter_for(db, s)
    if e is None:
        return None, None, "The patient has not been checked in yet."
    bills = db.execute("SELECT * FROM bills WHERE encounter_id = ? AND status != 'Cancelled'",
                       (e["id"],)).fetchall()
    if not bills:
        return e, None, "No invoice has been raised yet."
    due = 0.0
    for b in bills:
        if b["payer_type"] == "Insurance":
            due += share_figures(db, b)["pat_due"]  # the patient pays the share; the insurer part is claimed
        else:
            due += max(round((b["net"] or 0) - (b["paid"] or 0), 2), 0)  # self pay: the whole balance
    return e, round(due, 2), None


def release_link(db, s):
    """Release the meeting link once the patient's share is settled and queue the patient message.
    Returns a note when it stays locked, None when released (or already released)."""
    if s["link_released_at"]:
        return None
    _e, due, note = payment_state(db, s)
    if note:
        return note
    if due is None or due > 0.005:
        return f"The meeting link is released after payment (patient due: {due or 0:.2f})."
    if not s["meeting_link"]:
        return "Enter the meeting link first."
    now = _stamp_now()
    db.execute("UPDATE tm_sessions SET link_released_at = ?, updated_at = ?, updated_by = ? WHERE id = ?",
               (now, now, g.user["id"], s["id"]))
    text = (f"Telemedicine appointment {s['scheduled_at'][:16]} with {s['doctor_name'] or 'the doctor'}: "
            f"join at {s['meeting_link']}")
    db.execute("INSERT INTO tm_link_messages (session_id, channel, recipient, text) VALUES (?, 'SMS', ?, ?)",
               (s["id"], s["patient_phone"], text))
    audit("release", "tm_session", s["id"], "meeting link")
    return None


def _link_messages(db, sid):
    return db.execute("SELECT * FROM tm_link_messages WHERE session_id = ? ORDER BY id", (sid,)).fetchall()


@bp.route("/")
@requires("telemedicine", "view")
def index():
    db = get_db()
    day = request.args.get("date") or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    status = request.args.get("status", "")
    where, params = ["date(s.scheduled_at) = ?"], [day]
    if status in TM_STATUSES:
        where.append("s.status = ?")
        params.append(status)
    rows = db.execute(f"""SELECT s.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name
                          FROM tm_sessions s JOIN patients p ON p.id = s.patient_id
                          LEFT JOIN doctors d ON d.id = s.doctor_id
                          WHERE {' AND '.join(where)} ORDER BY s.scheduled_at, s.id""",
                      params).fetchall()
    counts = {x: db.execute("SELECT COUNT(*) FROM tm_sessions WHERE status = ?", (x,)).fetchone()[0]
              for x in TM_STATUSES}
    appts = db.execute("""SELECT a.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name,
                                 (SELECT id FROM tm_sessions t WHERE t.appointment_id = a.id
                                   ORDER BY t.id DESC LIMIT 1) AS session_id
                          FROM appointments a LEFT JOIN patients p ON p.id = a.patient_id
                          JOIN doctors d ON d.id = a.doctor_id
                          WHERE a.telemedicine = 1 AND a.appt_date = ? AND a.status NOT IN ('Cancelled', 'No-show')
                          ORDER BY a.appt_time, a.id""", (day,)).fetchall()
    return render_template("telemedicine/index.html", rows=rows, day=day, status=status, statuses=TM_STATUSES,
                           counts=counts, appts=appts)


@bp.route("/from-appointment/<int:aid>", methods=("POST",))
@requires("telemedicine", "create")
def from_appointment(aid):
    """Open (or create) the telemedicine session of a telemedicine appointment."""
    db = get_db()
    a = db.execute("SELECT * FROM appointments WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    if not a["telemedicine"]:
        flash("This appointment is not a telemedicine appointment.", "error")
        return redirect(url_for("telemedicine.index"))
    existing = db.execute("SELECT id FROM tm_sessions WHERE appointment_id = ? ORDER BY id DESC LIMIT 1",
                          (aid,)).fetchone()
    if existing:
        return redirect(url_for("telemedicine.session", sid=existing["id"]))
    if a["patient_id"] is None:
        flash("Register the patient before opening the telemedicine session.", "error")
        return redirect(url_for("appointments.view", aid=aid))
    enc = db.execute("SELECT id FROM encounters WHERE appointment_id = ? ORDER BY id DESC LIMIT 1",
                     (aid,)).fetchone()
    sid = db.execute("""INSERT INTO tm_sessions (session_no, patient_id, encounter_id, appointment_id, doctor_id,
                            mode, scheduled_at, reason, created_by)
                        VALUES (?, ?, ?, ?, ?, 'Video', ?, ?, ?)""",
                     (next_no(db, "tm_sessions", "session_no", "TM"), a["patient_id"],
                      enc["id"] if enc else None, aid, a["doctor_id"], f"{a['appt_date']} {a['appt_time']}:00",
                      a["reason"], g.user["id"])).lastrowid
    audit("create", "tm_session", sid, f"appointment={aid}")
    db.commit()
    flash("Telemedicine session opened.", "success")
    return redirect(url_for("telemedicine.session", sid=sid))


@bp.route("/new", methods=("GET", "POST"))
@requires("telemedicine", "create")
def new():
    db = get_db()
    mrn = (request.values.get("mrn") or "").strip()
    patient = db.execute("SELECT * FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0",
                         (mrn,)).fetchone() if mrn else None
    doctors = db.execute("SELECT id, full_name FROM doctors ORDER BY full_name").fetchall()
    form = {"mode": "Video", "scheduled_at": datetime.now().strftime("%Y-%m-%dT%H:%M")}
    if request.method == "POST":
        require("telemedicine", "create")
        errors = []
        mode = request.form.get("mode")
        doctor_id = request.form.get("doctor_id", type=int) or None
        when = (request.form.get("scheduled_at") or "").strip().replace("T", " ")
        try:
            scheduled = datetime.strptime(when, "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            scheduled = None
            errors.append("Enter a valid session date and time.")
        if patient is None:
            errors.append("Find the patient by MRN before booking the session.")
        if mode not in TM_MODES:
            errors.append("Choose Video or Phone.")
        if doctor_id and db.execute("SELECT 1 FROM doctors WHERE id = ?", (doctor_id,)).fetchone() is None:
            errors.append("Choose a valid doctor.")
        form = request.form.to_dict()
        if errors:
            for message in errors:
                flash(message, "error")
        else:
            data = {"patient_id": patient["id"], "doctor_id": doctor_id, "mode": mode, "scheduled_at": scheduled,
                    "reason": _text(request.form, "reason", 500) or None,
                    "meeting_link": _text(request.form, "meeting_link", 500) or None,
                    "consent_recorded": 1 if request.form.get("consent_recorded") else 0,
                    "consent_by": _text(request.form, "consent_by", 120) or None,
                    "created_by": g.user["id"]}
            data["session_no"] = next_no(db, "tm_sessions", "session_no", "TM")
            sid = db.execute(f"INSERT INTO tm_sessions ({', '.join(data)}) "
                             f"VALUES ({', '.join('?' * len(data))})", list(data.values())).lastrowid
            audit("create", "tm_session", sid)
            db.commit()
            flash(f"Telemedicine session {data['session_no']} booked.", "success")
            return redirect(url_for("telemedicine.session", sid=sid))
    return render_template("telemedicine/form.html", patient=patient, doctors=doctors, modes=TM_MODES, form=form)


@bp.route("/<int:sid>", methods=("GET", "POST"))
@requires("telemedicine", "view")
def session(sid):
    db = get_db()
    s = _session(db, sid)
    if request.method == "POST":
        require("telemedicine", "edit")
        action = request.form.get("action")
        now = _stamp_now()
        if s["status"] not in ("Scheduled", "In progress"):
            flash("This session is closed and can no longer be changed.", "error")
        elif action == "consent":
            if s["consent_recorded"]:
                flash("Consent is already recorded.", "error")
            elif not _text(request.form, "consent_by", 120):
                flash("Enter who gave the consent (the patient, or the relative and relation).", "error")
            else:
                db.execute("""UPDATE tm_sessions SET consent_recorded = 1, consent_by = ?, updated_at = ?,
                              updated_by = ? WHERE id = ?""",
                           (_text(request.form, "consent_by", 120), now, g.user["id"], sid))
                audit("consent", "tm_session", sid)
                db.commit()
                flash("Consent recorded.", "success")
        elif action == "start":
            if not s["consent_recorded"]:
                flash("Record the patient's consent before starting the consultation.", "error")
            elif s["appointment_id"] and not s["link_released_at"]:
                flash("The consultation starts after the patient's share is paid (the meeting link is released then).", "error")
            else:
                db.execute("""UPDATE tm_sessions SET status = 'In progress', started_at = ?, updated_at = ?,
                              updated_by = ? WHERE id = ?""", (now, now, g.user["id"], sid))
                audit("start", "tm_session", sid)
                db.commit()
                flash("Consultation started.", "success")
        elif action == "end":
            note = _text(request.form, "note", 2000)
            if not note:
                flash("Enter the consultation note before ending.", "error")
            else:
                db.execute("""UPDATE tm_sessions SET status = 'Completed', ended_at = ?, note = ?,
                              recommendation = ?, follow_up = ?, updated_at = ?, updated_by = ? WHERE id = ?""",
                           (now, note, _text(request.form, "recommendation", 1000) or None,
                            _text(request.form, "follow_up", 100) or None, now, g.user["id"], sid))
                audit("complete", "tm_session", sid)
                db.commit()
                flash("Consultation completed.", "success")
        elif action == "link":
            link = _text(request.form, "meeting_link", 500)
            if s["link_released_at"]:
                flash("The link was already released: it can no longer be changed.", "error")
            elif not link.startswith(("http://", "https://")):
                flash("Enter a meeting link starting with http:// or https://.", "error")
            else:
                db.execute("UPDATE tm_sessions SET meeting_link = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                           (link, now, g.user["id"], sid))
                audit("update", "tm_session", sid, "meeting link")
                db.commit()
                flash("Meeting link saved.", "success")
        elif action in ("cancel", "noshow"):
            db.execute("UPDATE tm_sessions SET status = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                       ("Cancelled" if action == "cancel" else "No show", now, g.user["id"], sid))
            audit("update", "tm_session", sid, action)
            db.commit()
            flash("Session closed.", "success")
        return redirect(url_for("telemedicine.session", sid=sid))
    if not s["link_released_at"] and s["status"] in ("Scheduled", "In progress"):
        if release_link(db, s) is None:
            db.commit()
            flash("The meeting link was released and the patient message queued.", "success")
            s = _session(db, sid)
    e, due, pay_note = payment_state(db, s)
    readings = db.execute("""SELECT r.*, u.full_name AS by_name FROM tm_monitor_readings r
                             LEFT JOIN users u ON u.id = r.recorded_by
                             WHERE r.patient_id = ? ORDER BY r.read_at DESC, r.id DESC LIMIT 20""",
                          (s["patient_id"],)).fetchall()
    return render_template("telemedicine/session.html", s=s, encounter=e, due=due, pay_note=pay_note,
                           messages=_link_messages(db, sid), readings=readings, parameters=MONITOR_PARAMETERS,
                           emr=url_for("emr.chart", pid=s["patient_id"], eid=e["id"]) if e else None)


@bp.route("/<int:sid>/reading", methods=("POST",))
@requires("telemedicine", "edit")
def add_reading(sid):
    """A home-device reading, flagged against the simple thresholds (TM-3)."""
    db = get_db()
    s = _session(db, sid)
    parameter = request.form.get("parameter")
    value = request.form.get("value", type=float)
    from .rpm import active_enrolment, record_reading
    enrolment = active_enrolment(db, s["patient_id"])
    if parameter not in MONITOR_PARAMETERS or value is None:
        flash("Choose the reading and enter its value.", "error")
    elif enrolment is not None:  # judged against the patient's own limits, feeding the alert queue
        _rid, level, reason = record_reading(db, enrolment, parameter, value, _text(request.form, "source", 120), sid)
        db.commit()
        flash(f"Reading recorded – {level} alert: {reason}" if level else "Reading recorded.",
              "warning" if level else "success")
    else:
        unit, low, high = MONITOR_PARAMETERS[parameter]
        reason = None
        if low is not None and value < low:
            reason = f"{parameter} {value:g} {unit} is below {low:g} {unit}."
        elif high is not None and value > high:
            reason = f"{parameter} {value:g} {unit} is above {high:g} {unit}."
        rid = db.execute("""INSERT INTO tm_monitor_readings (patient_id, session_id, parameter, value, source, alert,
                                alert_reason, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                         (s["patient_id"], sid, parameter, value, _text(request.form, "source", 120) or None,
                          1 if reason else 0, reason, g.user["id"])).lastrowid
        audit("create", "tm_monitor_reading", rid, f"{parameter}={value:g}")
        db.commit()
        flash(f"Reading recorded. {reason}" if reason else "Reading recorded.", "warning" if reason else "success")
    return redirect(url_for("telemedicine.session", sid=sid))


@bp.route("/<int:sid>/print")
@requires("telemedicine", "print")
def print_session(sid):
    db = get_db()
    s = _session(db, sid)
    audit("print", "tm_session", sid)
    db.commit()
    return render_template("telemedicine/print.html", s=s, patient_print=True)
