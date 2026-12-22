"""Remote patient monitoring (TM-3): enrolment with consent and per-patient thresholds, readings judged against
them, an alert queue (Warning / Critical) with acknowledgement and follow-up, and the EMR chart panel.

Follows the Saudi Governing Rules of Telehealth (NHIC): informed consent recorded before monitoring (3.1.17), the
patient may stop at any time without a reason (3.1.18), and every activity is kept with who / when (3.3.1).
Pages live under /telemedicine/monitoring on the `telemedicine` menu; enrolling and changing thresholds are doctor
acts (`emr_patients:consult`).
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import next_no
from .modules import can, require, requires
from .telemedicine import MONITOR_PARAMETERS

bp = Blueprint("rpm", __name__, url_prefix="/telemedicine/monitoring")

RPM_STATUSES = ("Active", "Paused", "Ended")
CONSENT_METHODS = ("In person", "Phone", "Video", "Written form")
END_REASONS = ("Goal reached", "Patient withdrew", "Transferred care", "Admitted", "Deceased", "Other")
ALERT_LEVELS = ("Warning", "Critical")
ALERT_STATUSES = ("Open", "Acknowledged", "Closed")
ALERT_ACTIONS = ("Called patient", "Advised", "Medication changed", "Booked visit", "Sent to ER", "Other")
OVERDUE_MINUTES = {"Critical": 60, "Warning": 24 * 60}
# parameter: (low, high, critical low, critical high) – starting values the doctor may change per patient
DEFAULT_THRESHOLDS = {
    "SpO2": (92, None, 88, None), "Systolic BP": (90, 180, 80, 200), "Diastolic BP": (None, 110, None, 120),
    "Pulse": (50, 120, 40, 140), "Glucose": (70, 300, 54, 400), "Temperature": (35, 38.5, 34, 40),
    "Weight": (None, None, None, None),
}
# alert levels ranked (a repeat reading may raise Warning to Critical, never lower it)
_RANK = {"Warning": 1, "Critical": 2}


def _text(form, name, limit):
    return (form.get(name) or "").strip()[:limit]


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _num(raw):
    raw = (raw or "").strip()
    if raw == "":
        return None
    try:
        v = float(raw)
    except ValueError:
        raise ValueError
    if v != v or v in (float("inf"), float("-inf")):
        raise ValueError
    return v


def _enrolment(db, eid):
    e = db.execute("""SELECT r.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name
                      FROM tm_rpm_enrolments r JOIN patients p ON p.id = r.patient_id
                      LEFT JOIN doctors d ON d.id = r.doctor_id WHERE r.id = ?""", (eid,)).fetchone()
    if e is None:
        abort(404)
    return e


def thresholds_of(db, eid):
    return {t["parameter"]: t for t in db.execute(
        "SELECT * FROM tm_rpm_thresholds WHERE enrolment_id = ? ORDER BY id", (eid,))}


def threshold_problem(low, high, crit_low, crit_high):
    """Why a set of limits is refused (None when fine)."""
    if low is not None and high is not None and not low < high:
        return "The low limit must be below the high limit."
    if crit_low is not None and low is not None and crit_low > low:
        return "The critical low limit can't be above the low limit."
    if crit_high is not None and high is not None and crit_high < high:
        return "The critical high limit can't be below the high limit."
    if crit_low is not None and crit_high is not None and not crit_low < crit_high:
        return "The critical low limit must be below the critical high limit."
    return None


def judge(t, value):
    """'Critical', 'Warning' or None for a value against one parameter's limits, with the reason."""
    unit = MONITOR_PARAMETERS.get(t["parameter"], ("",))[0]
    name = t["parameter"]
    if t["critical_low"] is not None and value < t["critical_low"]:
        return "Critical", f"{name} {value:g} {unit} is below the critical limit {t['critical_low']:g} {unit}."
    if t["critical_high"] is not None and value > t["critical_high"]:
        return "Critical", f"{name} {value:g} {unit} is above the critical limit {t['critical_high']:g} {unit}."
    if t["low"] is not None and value < t["low"]:
        return "Warning", f"{name} {value:g} {unit} is below {t['low']:g} {unit}."
    if t["high"] is not None and value > t["high"]:
        return "Warning", f"{name} {value:g} {unit} is above {t['high']:g} {unit}."
    return None, None


def active_enrolment(db, patient_id):
    """The patient's earliest Active enrolment (readings from a telemedicine session go to it), or None."""
    return db.execute("""SELECT * FROM tm_rpm_enrolments WHERE patient_id = ? AND status = 'Active'
                         ORDER BY id LIMIT 1""", (patient_id,)).fetchone()


def record_reading(db, enrolment, parameter, value, source, session_id=None):
    """Store a reading against the enrolment's limits and raise / update its alert.
    Returns (reading id, level or None, reason or None). Refuses (ValueError) a closed or paused enrolment."""
    if enrolment["status"] != "Active":
        raise ValueError("Readings are recorded only while monitoring is Active.")
    if parameter not in MONITOR_PARAMETERS:
        raise ValueError("Choose the reading and enter its value.")
    t = thresholds_of(db, enrolment["id"]).get(parameter)
    level, reason = judge(t, value) if t else (None, None)
    rid = db.execute("""INSERT INTO tm_monitor_readings (patient_id, session_id, enrolment_id, parameter, value,
                            source, alert, alert_reason, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (enrolment["patient_id"], session_id, enrolment["id"], parameter, value, source or None,
                      1 if level else 0, reason, g.user["id"])).lastrowid
    audit("create", "tm_monitor_reading", rid, f"{parameter}={value:g}")
    if level:
        now = _now()
        open_alert = db.execute("""SELECT * FROM tm_rpm_alerts WHERE enrolment_id = ? AND parameter = ?
                                   AND status = 'Open' ORDER BY id DESC LIMIT 1""",
                                (enrolment["id"], parameter)).fetchone()
        if open_alert:  # the same problem again: one alert, latest value, raised (never lowered) level
            new_level = level if _RANK[level] > _RANK[open_alert["level"]] else open_alert["level"]
            db.execute("""UPDATE tm_rpm_alerts SET latest_value = ?, reading_id = ?, readings_count = readings_count + 1,
                          level = ?, reason = ?, updated_at = ? WHERE id = ?""",
                       (value, rid, new_level, reason, now, open_alert["id"]))
            audit("update", "tm_rpm_alert", open_alert["id"], f"repeat {parameter}={value:g}")
        else:
            aid = db.execute("""INSERT INTO tm_rpm_alerts (enrolment_id, patient_id, parameter, level, reason,
                                    first_value, latest_value, first_reading_id, reading_id, raised_at, updated_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (enrolment["id"], enrolment["patient_id"], parameter, level, reason, value, value,
                              rid, rid, now, now)).lastrowid
            audit("create", "tm_rpm_alert", aid, f"{level} {parameter}={value:g}")
    return rid, level, reason


def _overdue(a, now=None):
    if a["status"] != "Open":
        return False
    now = now or datetime.now()
    return datetime.fromisoformat(a["raised_at"]) + timedelta(minutes=OVERDUE_MINUTES[a["level"]]) < now


def _minutes_waiting(a, now=None):
    now = now or datetime.now()
    return int((now - datetime.fromisoformat(a["raised_at"])).total_seconds() // 60)


ALERT_SQL = """SELECT a.*, p.full_name AS patient_name, p.mrn, r.condition, r.doctor_id, r.enrol_no,
                      d.full_name AS doctor_name, u.full_name AS ack_name, c.full_name AS closed_name
               FROM tm_rpm_alerts a JOIN tm_rpm_enrolments r ON r.id = a.enrolment_id
               JOIN patients p ON p.id = a.patient_id LEFT JOIN doctors d ON d.id = r.doctor_id
               LEFT JOIN users u ON u.id = a.acknowledged_by LEFT JOIN users c ON c.id = a.closed_by"""


def no_readings(db, doctor_id=None, now=None):
    """Active enrolments without a reading for their expected interval (counted from the consent when none yet)."""
    now = now or datetime.now()
    sql = """SELECT r.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name,
                    (SELECT MAX(read_at) FROM tm_monitor_readings m WHERE m.enrolment_id = r.id) AS last_read
             FROM tm_rpm_enrolments r JOIN patients p ON p.id = r.patient_id
             LEFT JOIN doctors d ON d.id = r.doctor_id WHERE r.status = 'Active'"""
    params = []
    if doctor_id:
        sql += " AND r.doctor_id = ?"
        params.append(doctor_id)
    out = []
    for r in db.execute(sql + " ORDER BY r.id", params):
        since = r["last_read"] or r["consent_at"] or r["created_at"]
        if datetime.fromisoformat(since) + timedelta(hours=r["expected_every_hours"] or 24) < now:
            out.append(r)
    return out


def header_count():
    """(the signed-in doctor's overdue open alerts, url) for the header badge."""
    user = g.get("user")
    if user is None or not user["doctor_id"] or not can("telemedicine", "view"):
        return 0, None
    db = get_db()
    rows = db.execute(f"{ALERT_SQL} WHERE a.status = 'Open' AND r.doctor_id = ?", (user["doctor_id"],)).fetchall()
    n = sum(1 for a in rows if _overdue(a))
    return n, url_for("rpm.alerts", doctor_id=user["doctor_id"])


def chart_panel(patient_id):
    """The EMR chart panel: enrolments in use, the last reading per parameter and alerts not closed – or None.
    An alert that isn't closed is always shown, even after the enrolment ended."""
    db = get_db()
    enrolments = db.execute("""SELECT r.*, d.full_name AS doctor_name FROM tm_rpm_enrolments r
                               LEFT JOIN doctors d ON d.id = r.doctor_id
                               WHERE r.patient_id = ? AND r.status != 'Ended' ORDER BY r.id""",
                            (patient_id,)).fetchall()
    alerts = db.execute(f"""{ALERT_SQL} WHERE a.patient_id = ? AND a.status != 'Closed'
                            ORDER BY a.level = 'Critical' DESC, a.raised_at""", (patient_id,)).fetchall()
    if not enrolments and not alerts:
        return None
    latest = db.execute("""SELECT m.* FROM tm_monitor_readings m
                           WHERE m.patient_id = ? AND m.enrolment_id IS NOT NULL AND m.id = (
                               SELECT m2.id FROM tm_monitor_readings m2 WHERE m2.patient_id = m.patient_id
                               AND m2.parameter = m.parameter AND m2.enrolment_id IS NOT NULL
                               ORDER BY m2.read_at DESC, m2.id DESC LIMIT 1)
                           ORDER BY m.parameter""", (patient_id,)).fetchall()
    return {"enrolments": enrolments, "alerts": alerts, "latest": latest,
            "overdue": {a["id"] for a in alerts if _overdue(a)}}


@bp.app_context_processor
def helpers():
    return {"rpm_header": header_count, "rpm_panel": chart_panel}


def _may_prescribe_monitoring():
    """Enrolling and changing limits are doctor acts."""
    return can("emr_patients", "consult")


# ---------------- pages ----------------

@bp.route("/")
@requires("telemedicine", "view")
def index():
    db = get_db()
    status = request.args.get("status", "Active")
    where, params = [], []
    if status in RPM_STATUSES:
        where.append("r.status = ?")
        params.append(status)
    rows = db.execute(f"""SELECT r.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name,
                                 (SELECT COUNT(*) FROM tm_rpm_alerts a WHERE a.enrolment_id = r.id
                                  AND a.status = 'Open') AS open_alerts,
                                 (SELECT MAX(read_at) FROM tm_monitor_readings m WHERE m.enrolment_id = r.id) AS last_read
                          FROM tm_rpm_enrolments r JOIN patients p ON p.id = r.patient_id
                          LEFT JOIN doctors d ON d.id = r.doctor_id
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY r.id DESC LIMIT 300""",
                      params).fetchall()
    return render_template("rpm/index.html", rows=rows, status=status, statuses=RPM_STATUSES,
                           may_enrol=_may_prescribe_monitoring())


@bp.route("/new", methods=("GET", "POST"))
@requires("telemedicine", "view")
def new():
    """Enrol a patient in remote monitoring (a doctor, with the patient's consent)."""
    if not _may_prescribe_monitoring():
        abort(403)
    db = get_db()
    mrn = (request.values.get("mrn") or "").strip()
    pid = request.values.get("pid", type=int)
    if pid:
        patient = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    else:
        patient = db.execute("SELECT * FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0",
                             (mrn,)).fetchone() if mrn else None
    doctors = db.execute("SELECT id, full_name FROM doctors ORDER BY full_name").fetchall()
    session_id = request.values.get("session_id", type=int)
    form = {"doctor_id": g.user["doctor_id"], "expected_every_hours": 24}
    if request.method == "POST":
        f = request.form
        form = f.to_dict()
        errors = []
        condition = _text(f, "condition", 200)
        doctor_id = f.get("doctor_id", type=int)
        consent_by = _text(f, "consent_by", 120)
        method = f.get("consent_method")
        hours = f.get("expected_every_hours", type=int)
        if patient is None:
            errors.append("Find the patient by MRN first.")
        if not condition:
            errors.append("Enter the condition being monitored.")
        if not doctor_id or db.execute("SELECT 1 FROM doctors WHERE id = ?", (doctor_id,)).fetchone() is None:
            errors.append("Choose the responsible doctor.")
        if not consent_by or method not in CONSENT_METHODS:
            errors.append("Record the patient's consent to remote monitoring (who gave it and how) before enrolling.")
        if not hours or not 1 <= hours <= 24 * 30:
            errors.append("Enter how often a reading is expected, in hours (1 to 720).")
        if patient is not None and condition and db.execute(
                """SELECT 1 FROM tm_rpm_enrolments WHERE patient_id = ? AND condition = ? COLLATE NOCASE
                   AND status IN ('Active', 'Paused')""", (patient["id"], condition)).fetchone():
            errors.append("This patient is already monitored for this condition.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            now = _now()
            eid = db.execute("""INSERT INTO tm_rpm_enrolments (enrol_no, patient_id, doctor_id, condition, start_date,
                                    consent_by, consent_method, consent_at, expected_every_hours, device_note,
                                    session_id, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (next_no(db, "tm_rpm_enrolments", "enrol_no", "RPM"), patient["id"], doctor_id,
                              condition, date.today().isoformat(), consent_by, method, now, hours,
                              _text(f, "device_note", 300) or None, session_id, g.user["id"])).lastrowid
            for name, (low, high, cl, ch) in DEFAULT_THRESHOLDS.items():
                db.execute("""INSERT INTO tm_rpm_thresholds (enrolment_id, parameter, low, high, critical_low,
                              critical_high) VALUES (?, ?, ?, ?, ?, ?)""", (eid, name, low, high, cl, ch))
            audit("create", "tm_rpm_enrolment", eid, f"{condition}; consent {method}")
            db.commit()
            flash("Patient enrolled in remote monitoring. Check the limits for this patient.", "success")
            return redirect(url_for("rpm.enrolment", eid=eid))
    return render_template("rpm/form.html", patient=patient, doctors=doctors, form=form, methods=CONSENT_METHODS,
                           session_id=session_id, mrn=mrn)


@bp.route("/<int:eid>")
@requires("telemedicine", "view")
def enrolment(eid):
    db = get_db()
    e = _enrolment(db, eid)
    readings = db.execute("""SELECT m.*, u.full_name AS by_name FROM tm_monitor_readings m
                             LEFT JOIN users u ON u.id = m.recorded_by WHERE m.enrolment_id = ?
                             ORDER BY m.read_at DESC, m.id DESC LIMIT 100""", (eid,)).fetchall()
    alerts = db.execute(f"{ALERT_SQL} WHERE a.enrolment_id = ? ORDER BY a.status = 'Closed', a.raised_at DESC",
                        (eid,)).fetchall()
    return render_template("rpm/enrolment.html", e=e, thresholds=thresholds_of(db, eid), readings=readings,
                           alerts=alerts, parameters=MONITOR_PARAMETERS, end_reasons=END_REASONS,
                           may_limits=_may_prescribe_monitoring(), overdue={a["id"] for a in alerts if _overdue(a)})


@bp.route("/<int:eid>/thresholds", methods=("POST",))
@requires("telemedicine", "view")
def thresholds(eid):
    """The doctor's limits for this patient (every change audited old → new)."""
    if not _may_prescribe_monitoring():
        abort(403)
    db = get_db()
    e = _enrolment(db, eid)
    back = redirect(url_for("rpm.enrolment", eid=eid))
    if e["status"] == "Ended":
        flash("Monitoring has ended: the limits can no longer be changed.", "error")
        return back
    current = thresholds_of(db, eid)
    new, problems = {}, []
    for name in MONITOR_PARAMETERS:
        try:
            vals = tuple(_num(request.form.get(f"{k}_{name}")) for k in ("low", "high", "critical_low", "critical_high"))
        except ValueError:
            problems.append(f"{name}: enter numbers only.")
            continue
        bad = threshold_problem(*vals)
        if bad:
            problems.append(f"{name}: {bad}")
        new[name] = vals
    if problems:
        for m in problems:
            flash(m, "error")
        return back
    changed = []
    for name, (low, high, cl, ch) in new.items():
        old = current.get(name)
        before = (old["low"], old["high"], old["critical_low"], old["critical_high"]) if old else (None,) * 4
        if before == (low, high, cl, ch):
            continue
        if old:
            db.execute("""UPDATE tm_rpm_thresholds SET low = ?, high = ?, critical_low = ?, critical_high = ?
                          WHERE id = ?""", (low, high, cl, ch, old["id"]))
        else:
            db.execute("""INSERT INTO tm_rpm_thresholds (enrolment_id, parameter, low, high, critical_low, critical_high)
                          VALUES (?, ?, ?, ?, ?, ?)""", (eid, name, low, high, cl, ch))
        fmt = lambda t: "/".join("–" if v is None else f"{v:g}" for v in t)
        changed.append(f"{name} {fmt(before)} → {fmt((low, high, cl, ch))}")
    if changed:
        audit("update", "tm_rpm_thresholds", eid, "; ".join(changed)[:900])
        db.execute("UPDATE tm_rpm_enrolments SET updated_at = ?, updated_by = ? WHERE id = ?",
                   (_now(), g.user["id"], eid))
        db.commit()
        flash("Limits saved.", "success")
    else:
        flash("No limits were changed.", "info")
    return back


@bp.route("/<int:eid>/status", methods=("POST",))
@requires("telemedicine", "edit")
def change_status(eid):
    """Pause, resume or end monitoring. Ending needs a reason; the patient may withdraw at any time."""
    db = get_db()
    e = _enrolment(db, eid)
    back = redirect(url_for("rpm.enrolment", eid=eid))
    to = request.form.get("status")
    reason = request.form.get("end_reason")
    note = _text(request.form, "note", 300)
    now = _now()
    if e["status"] == "Ended":
        flash("Monitoring has already ended.", "error")
    elif to == "Paused" and e["status"] == "Active":
        db.execute("UPDATE tm_rpm_enrolments SET status = 'Paused', updated_at = ?, updated_by = ? WHERE id = ?",
                   (now, g.user["id"], eid))
        audit("pause", "tm_rpm_enrolment", eid, note or None)
        db.commit()
        flash("Monitoring paused: readings can't be recorded until it is resumed.", "success")
    elif to == "Active" and e["status"] == "Paused":
        db.execute("UPDATE tm_rpm_enrolments SET status = 'Active', updated_at = ?, updated_by = ? WHERE id = ?",
                   (now, g.user["id"], eid))
        audit("resume", "tm_rpm_enrolment", eid)
        db.commit()
        flash("Monitoring resumed.", "success")
    elif to == "Ended":
        if reason not in END_REASONS or (reason == "Other" and not note):
            flash("Choose why monitoring ends (and explain 'Other').", "error")
        else:
            db.execute("""UPDATE tm_rpm_enrolments SET status = 'Ended', end_date = ?, end_reason = ?, end_note = ?,
                          updated_at = ?, updated_by = ? WHERE id = ?""",
                       (date.today().isoformat(), reason, note or None, now, g.user["id"], eid))
            audit("end", "tm_rpm_enrolment", eid, f"{reason}{': ' + note if note else ''}")
            db.commit()
            flash("Monitoring ended. Open alerts stay in the queue until they are closed.", "success")
    else:
        flash("That change is not possible from the current status.", "error")
    return back


@bp.route("/<int:eid>/reading", methods=("POST",))
@requires("telemedicine", "edit")
def reading(eid):
    db = get_db()
    e = _enrolment(db, eid)
    parameter = request.form.get("parameter")
    try:
        value = _num(request.form.get("value"))
    except ValueError:
        value = None
    if value is None:
        flash("Choose the reading and enter its value.", "error")
        return redirect(url_for("rpm.enrolment", eid=eid))
    try:
        _rid, level, reason = record_reading(db, e, parameter, value, _text(request.form, "source", 120))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("rpm.enrolment", eid=eid))
    db.commit()
    if level:
        flash(f"Reading recorded – {level} alert: {reason}", "warning")
    else:
        flash("Reading recorded.", "success")
    return redirect(url_for("rpm.enrolment", eid=eid))


@bp.route("/alerts")
@requires("telemedicine", "view")
def alerts():
    """The alert queue: Open first, Critical first, oldest first; plus enrolments with no recent reading."""
    db = get_db()
    tab = request.args.get("tab", "Open")
    doctor_id = request.args.get("doctor_id", type=int)
    where, params = ["a.status = ?"], [tab if tab in ALERT_STATUSES else "Open"]
    if doctor_id:
        where.append("r.doctor_id = ?")
        params.append(doctor_id)
    order = "a.level = 'Critical' DESC, a.raised_at" if params[0] == "Open" else "a.updated_at DESC"
    rows = db.execute(f"{ALERT_SQL} WHERE {' AND '.join(where)} ORDER BY {order} LIMIT 300", params).fetchall()
    now = datetime.now()
    doctors = db.execute("SELECT id, full_name FROM doctors ORDER BY full_name").fetchall()
    return render_template("rpm/alerts.html", rows=rows, tab=params[0], tabs=ALERT_STATUSES, doctor_id=doctor_id,
                           doctors=doctors, waiting={a["id"]: _minutes_waiting(a, now) for a in rows},
                           overdue={a["id"] for a in rows if _overdue(a, now)},
                           silent=no_readings(db, doctor_id, now) if params[0] == "Open" else [])


@bp.route("/alert/<int:aid>", methods=("GET", "POST"))
@requires("telemedicine", "view")
def alert(aid):
    db = get_db()
    a = db.execute(f"{ALERT_SQL} WHERE a.id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    if request.method == "POST":
        require("telemedicine", "edit")
        step = request.form.get("step")
        now = _now()
        back = redirect(url_for("rpm.alert", aid=aid))
        if step == "acknowledge":
            if a["status"] != "Open":
                flash("This alert is already acknowledged.", "error")
                return back
            action = request.form.get("action")
            note = _text(request.form, "action_note", 500)
            if action not in ALERT_ACTIONS:
                flash("Record the action taken before acknowledging the alert.", "error")
                return back
            if action == "Other" and not note:
                flash("Describe the action taken.", "error")
                return back
            appt_id = None
            if action == "Booked visit":
                appt_id, problem = _book_follow_up(db, a, request.form)
                if problem:
                    flash(problem, "error")
                    return back
            db.execute("""UPDATE tm_rpm_alerts SET status = 'Acknowledged', action = ?, action_note = ?,
                          appointment_id = ?, acknowledged_by = ?, acknowledged_at = ?, updated_at = ? WHERE id = ?""",
                       (action, note or None, appt_id, g.user["id"], now, now, aid))
            audit("acknowledge", "tm_rpm_alert", aid, f"{action}{': ' + note if note else ''}")
            db.commit()
            flash("Follow-up appointment booked and alert acknowledged." if appt_id else "Alert acknowledged.",
                  "success")
        elif step == "close":
            outcome = _text(request.form, "outcome", 500)
            if a["status"] != "Acknowledged":
                flash("Acknowledge the alert (with the action taken) before closing it.", "error")
            elif not outcome:
                flash("Record the outcome before closing the alert.", "error")
            else:
                db.execute("""UPDATE tm_rpm_alerts SET status = 'Closed', outcome = ?, closed_by = ?, closed_at = ?,
                              updated_at = ? WHERE id = ?""", (outcome, g.user["id"], now, now, aid))
                audit("close", "tm_rpm_alert", aid, outcome[:200])
                db.commit()
                flash("Alert closed.", "success")
        return back
    readings = db.execute("""SELECT * FROM tm_monitor_readings WHERE enrolment_id = ? AND parameter = ?
                             AND id BETWEEN ? AND ? ORDER BY read_at, id""",
                          (a["enrolment_id"], a["parameter"], a["first_reading_id"], a["reading_id"])).fetchall()
    appt = db.execute("SELECT * FROM appointments WHERE id = ?", (a["appointment_id"],)).fetchone() \
        if a["appointment_id"] else None
    doctors = db.execute("SELECT id, full_name FROM doctors ORDER BY full_name").fetchall()
    return render_template("rpm/alert.html", a=a, readings=readings, actions=ALERT_ACTIONS, appt=appt,
                           doctors=doctors, overdue=_overdue(a), waiting=_minutes_waiting(a),
                           tomorrow=(date.today() + timedelta(days=1)).isoformat())


def _book_follow_up(db, a, f):
    """Book the follow-up as a telemedicine appointment through the booking rules (free slot, licence).
    No payment is taken at booking: the meeting link waits for the paid bill as for any telemedicine visit.
    Returns (appointment id, None) or (None, why)."""
    from .appointments import free_slots
    from .identity import licence_problem
    doctor_id = f.get("follow_doctor_id", type=int) or a["doctor_id"]
    day = (f.get("follow_date") or "").strip()
    time = (f.get("follow_time") or "").strip()
    try:
        date.fromisoformat(day)
    except ValueError:
        return None, "Choose the date of the follow-up visit."
    if day < date.today().isoformat():
        return None, "The follow-up can't be booked in the past."
    if not doctor_id:
        return None, "Choose the doctor for the follow-up visit."
    lp = licence_problem(db, doctor_id, day)
    if lp:
        return None, lp
    if time not in free_slots(doctor_id, day):
        return None, "That slot isn't free for the doctor. Pick another time."
    aid = db.execute("""INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time, reason, created_by,
                            telemedicine) VALUES (?, ?, ?, ?, ?, ?, 1)""",
                     (a["patient_id"], doctor_id, day, time,
                      f"Remote monitoring follow-up: {a['parameter']} ({a['level']})"[:200], g.user["id"])).lastrowid
    audit("create", "appointment", aid, f"rpm alert {a['id']}")
    return aid, None


@bp.route("/<int:eid>/print")
@requires("telemedicine", "print")
def print_trend(eid):
    db = get_db()
    e = _enrolment(db, eid)
    readings = db.execute("""SELECT m.*, u.full_name AS by_name FROM tm_monitor_readings m
                             LEFT JOIN users u ON u.id = m.recorded_by WHERE m.enrolment_id = ?
                             ORDER BY m.parameter, m.read_at, m.id""", (eid,)).fetchall()
    alerts = db.execute(f"{ALERT_SQL} WHERE a.enrolment_id = ? ORDER BY a.raised_at", (eid,)).fetchall()
    audit("print", "tm_rpm_enrolment", eid)
    db.commit()
    return render_template("rpm/print.html", e=e, readings=readings, alerts=alerts,
                           thresholds=thresholds_of(db, eid))
