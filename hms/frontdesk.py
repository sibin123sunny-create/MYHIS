"""Front office gaps (FO-1 … FO-6): doctor sessions by weekday, schedule blocks (leave / closures), waitlist, family
links, VIP / confidential records with break-the-glass, referral appointments and the no-show booking block.

Saudi practice: MOH Mawid – cancel at least 4 hours before, 2 no-shows within 60 days block booking for 30 days
(a supervisor may lift it; hospital cancellations never count); CBAHI patient rights / PDPL – confidential records
open only for the care team, every other opening is a logged break-the-glass, VIP never changes clinical priority.
The rules engine is used by appointments.free_slots / book checks; pages live on blueprint `fo` (/front-office).
"""
import io
import os
import secrets
from datetime import date, datetime, timedelta

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, session,
                   url_for)

from .db import audit, get_db
from .dbapi import columns
from .diagnostics import next_no
from .modules import can, requires

bp = Blueprint("fo", __name__, url_prefix="/front-office")

WEEKDAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
SESSION_KINDS = ("Clinic", "Telemedicine", "Procedure")
BLOCK_REASONS = ("Leave", "Conference", "Emergency", "Public holiday", "Other")
TIME_PREFS = {"Any": ("00:00", "23:59"), "Morning": ("00:00", "11:59"), "Afternoon": ("12:00", "16:59"),
              "Evening": ("17:00", "23:59")}
WAIT_PRIORITIES = ("Routine", "Urgent")
WAIT_STATUSES = ("Waiting", "Offered", "Booked", "Expired", "Removed")
RESTRICT_LEVELS = ("VIP", "Confidential")
BREAK_REASONS = ("Emergency care", "Clinical consultation", "Continuity of care", "Billing / insurance query",
                 "Medical records request", "Other")
BREAK_HOURS = 8                         # a break-the-glass opening lasts this long for that user and patient
REFERRAL_SOURCES = ("Internal", "External")
FILE_KINDS = {"pdf", "jpg", "jpeg", "png", "webp"}
DEPENDANT_RELATIONS = ("Spouse", "Son", "Daughter")
# what the patient is to the related patient, from what the related patient is to the patient (by gender)
REVERSE = {"Father": ("Son", "Daughter"), "Mother": ("Son", "Daughter"), "Son": ("Father", "Mother"),
           "Daughter": ("Father", "Mother"), "Brother": ("Brother", "Sister"), "Sister": ("Brother", "Sister"),
           "Spouse": ("Spouse", "Spouse"), "Husband": ("Wife", "Wife"), "Wife": ("Husband", "Husband"),
           "Grandfather": ("Grandson", "Granddaughter"), "Grandmother": ("Grandson", "Granddaughter"),
           "Grandson": ("Grandfather", "Grandmother"), "Granddaughter": ("Grandfather", "Grandmother"),
           "Guardian": ("Ward", "Ward")}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _text(form, name, limit):
    return " ".join((form.get(name) or "").split())[:limit]


def settings(db):
    r = db.execute("SELECT * FROM frontdesk_settings WHERE id = 1").fetchone()
    return r or {"cancel_cutoff_hours": 4, "no_show_limit": 2, "no_show_window_days": 60, "no_show_block_days": 30,
                 "waitlist_hold_minutes": 30}


def weekday_of(d):
    """0 = Sunday … 6 = Saturday (the Saudi week)."""
    return (d.weekday() + 1) % 7


def _valid_hhmm(s):
    try:
        datetime.strptime(s or "", "%H:%M")
        return True
    except ValueError:
        return False


# ---------------- FO-1 sessions → slots ----------------

def sessions_on(db, doctor_id, day):
    """The doctor's active sessions on that date (weekday + validity)."""
    iso = day.isoformat()
    return db.execute("""SELECT * FROM doctor_sessions WHERE doctor_id = ? AND weekday = ? AND active = 1
                         AND (valid_from IS NULL OR valid_from <= ?) AND (valid_to IS NULL OR valid_to >= ?)
                         ORDER BY start_time""", (doctor_id, weekday_of(day), iso, iso)).fetchall()


def has_sessions(db, doctor_id):
    return db.execute("SELECT 1 FROM doctor_sessions WHERE doctor_id = ? AND active = 1", (doctor_id,)).fetchone() is not None


def session_slots(db, doc, day):
    """[(HH:MM, kind)] of the day: from the sessions when the doctor has any, else the doctor's daily window."""
    out = []
    if has_sessions(db, doc["id"]):
        for s in sessions_on(db, doc["id"], day):
            t = datetime.combine(day, datetime.strptime(s["start_time"], "%H:%M").time())
            end = datetime.combine(day, datetime.strptime(s["end_time"], "%H:%M").time())
            while t + timedelta(minutes=s["slot_minutes"]) <= end:
                out.append((t.strftime("%H:%M"), s["kind"]))
                t += timedelta(minutes=s["slot_minutes"])
        return out
    t = datetime.combine(day, datetime.strptime(doc["work_start"], "%H:%M").time())
    end = datetime.combine(day, datetime.strptime(doc["work_end"], "%H:%M").time())
    while t + timedelta(minutes=doc["slot_minutes"]) <= end:
        out.append((t.strftime("%H:%M"), "Clinic"))
        t += timedelta(minutes=doc["slot_minutes"])
    return out


def session_problem(db, doctor_id, weekday, start, end, slot, valid_from, valid_to, ignore_id=0):
    from .doctors import SLOT_CHOICES
    if weekday not in range(7):
        return "Choose the weekday."
    if not (_valid_hhmm(start) and _valid_hhmm(end)) or start >= end:
        return "The session must start before it ends (HH:MM)."
    if slot not in SLOT_CHOICES:
        return "Choose the slot length."
    for s in db.execute("SELECT * FROM doctor_sessions WHERE doctor_id = ? AND weekday = ? AND active = 1 AND id != ?",
                        (doctor_id, weekday, ignore_id)):
        dates_overlap = (s["valid_to"] is None or not valid_from or s["valid_to"] >= valid_from) and \
                        (valid_to is None or not s["valid_from"] or valid_to >= s["valid_from"])
        if dates_overlap and start < s["end_time"] and s["start_time"] < end:
            return f"It overlaps the {s['start_time']}–{s['end_time']} session on that day."
    return None


# ---------------- FO-2 blocks (manual + approved HR leave) ----------------

def blocks_on(db, doctor_id, day):
    """[(start, end, why)] datetimes blocking the doctor on that date: manual / hospital blocks and approved leave."""
    iso = day.isoformat()
    out = []
    for b in db.execute("""SELECT * FROM schedule_blocks WHERE active = 1 AND (doctor_id = ? OR doctor_id IS NULL)
                           AND date(starts_at) <= ? AND date(ends_at) >= ?""", (doctor_id, iso, iso)):
        out.append((b["starts_at"][:16].replace("T", " "), b["ends_at"][:16].replace("T", " "), b["reason"]))
    for lv in leave_rows(db, doctor_id, iso, iso, "Approved"):
        out.append((f"{iso} 00:00", f"{iso} 23:59", "Leave"))
    return out


def leave_rows(db, doctor_id, start, end, status):
    """HR leave of the doctor's login(s) overlapping start..end (dates) with that status."""
    return db.execute("""SELECT l.* FROM hr_leaves l JOIN users u ON u.id = l.user_id
                         WHERE u.doctor_id = ? AND l.status = ? AND l.start_date <= ? AND l.end_date >= ?""",
                      (doctor_id, status, end, start)).fetchall()


def blocked(blocks, day, hhmm):
    at = f"{day.isoformat()} {hhmm}"
    return next((why for s, e, why in blocks if s <= at < e or (e.endswith("23:59") and s <= at <= e)), None)


def slot_table(doctor_id, day_iso, ignore_appt_id=None):
    """{HH:MM: kind} of free, unblocked, future slots – the one rule behind free_slots and the booking checks."""
    db = get_db()
    doc = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (doctor_id,)).fetchone()
    try:
        day = date.fromisoformat(day_iso)
    except (TypeError, ValueError):
        return {}
    if doc is None or day < date.today():
        return {}
    from .sites import everywhere
    with everywhere(db):  # nobody is in two hospitals at one time
        taken = {r["appt_time"] for r in db.execute(
            """SELECT appt_time FROM appointments WHERE doctor_id = ? AND appt_date = ?
               AND status NOT IN ('Cancelled', 'No-show') AND id != ?""", (doctor_id, day_iso, ignore_appt_id or -1)).fetchall()}
    blocks = blocks_on(db, doctor_id, day)
    now = datetime.now()
    out = {}
    for hhmm, kind in session_slots(db, doc, day):
        if hhmm in taken or hhmm in out or blocked(blocks, day, hhmm):
            continue
        if datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time()) <= now:
            continue
        out[hhmm] = kind
    return out


def pending_leave_warning(db, doctor_id, day_iso):
    if leave_rows(db, doctor_id, day_iso, day_iso, "Pending"):
        return "The doctor has a leave request waiting for approval on that day: the booking may have to move."
    return None


# ---------------- FO-6 no-show rule ----------------

def no_show_events(db, patient_id, since):
    """No-shows and late cancellations by the patient on or after `since` (appointment dates)."""
    return db.execute("""SELECT appt_date FROM appointments WHERE patient_id = ? AND appt_date >= ?
                         AND (status = 'No-show' OR (status = 'Cancelled' AND late_cancel = 1
                              AND COALESCE(cancel_source, 'Patient') = 'Patient'))
                         ORDER BY appt_date""", (patient_id, since)).fetchall()


def no_show_block(db, patient_id, today=None):
    """(blocked until date or None, count in the window) – computed: limit events in the window block booking for
    the block days from the last one, unless a supervisor lifted it after that event."""
    if not patient_id:
        return None, 0
    today = today or date.today()
    st = settings(db)
    events = no_show_events(db, patient_id, (today - timedelta(days=st["no_show_window_days"])).isoformat())
    if len(events) < st["no_show_limit"]:
        return None, len(events)
    last = date.fromisoformat(events[-1]["appt_date"])
    until = last + timedelta(days=st["no_show_block_days"])
    if until <= today:
        return None, len(events)
    lifted = db.execute("SELECT 1 FROM no_show_overrides WHERE patient_id = ? AND date(created_at) >= ?",
                        (patient_id, last.isoformat())).fetchone()
    return (None if lifted else until), len(events)


def referral_problem(db, referral_id, patient_id, day_iso, ignore_appt_id=None):
    r = db.execute("SELECT * FROM appointment_referrals WHERE id = ?", (referral_id,)).fetchone()
    if r is None or r["patient_id"] != patient_id:
        return "Choose a referral of this patient."
    if r["status"] != "Active":
        return "The referral was cancelled."
    if r["valid_until"] < day_iso:
        return f"The referral is valid until {r['valid_until']}: the appointment must be on or before it."
    used = db.execute("""SELECT COUNT(*) FROM appointments WHERE referral_id = ? AND id != ?
                         AND status NOT IN ('Cancelled', 'No-show')""", (referral_id, ignore_appt_id or -1)).fetchone()[0]
    if used >= r["max_bookings"]:
        return "The referral has already been used for its bookings."
    return None


def booking_problems(db, patient_id, doctor_id, day_iso, hhmm, telemedicine=False, referral_id=None, ignore_appt_id=None):
    """Every FO rule a booking (new or moved) must pass; [] when it may go ahead."""
    out = []
    table = slot_table(doctor_id, day_iso, ignore_appt_id)
    if hhmm not in table:
        try:
            day = date.fromisoformat(day_iso)
            why = blocked(blocks_on(db, doctor_id, day), day, hhmm)
        except ValueError:
            why = None
        out.append(f"The doctor isn't available then ({why})." if why else "That slot is no longer available. Pick another time.")
    elif telemedicine and has_sessions(db, doctor_id) and table[hhmm] != "Telemedicine":
        out.append("Telemedicine is booked in the doctor's telemedicine sessions only.")
    until, _n = no_show_block(db, patient_id)
    if until:
        out.append(f"The patient missed too many appointments: booking is blocked until {until.isoformat()} "
                   "(a supervisor can lift it; walk-in and emergency visits are not blocked).")
    if referral_id:
        rp = referral_problem(db, referral_id, patient_id, day_iso, ignore_appt_id)
        if rp:
            out.append(rp)
    return out


def cancel_kind(db, appt):
    """Late cancellation: within the cut-off hours before the slot."""
    when = datetime.strptime(f"{appt['appt_date']} {appt['appt_time']}", "%Y-%m-%d %H:%M")
    return 1 if when - datetime.now() < timedelta(hours=settings(db)["cancel_cutoff_hours"]) else 0


# ---------------- FO-3 waitlist ----------------

def refresh_waitlist(db):
    """Computed on load: past the latest date → Expired; an offer not booked within the hold → Waiting again."""
    hold = settings(db)["waitlist_hold_minutes"]
    db.execute("UPDATE appointment_waitlist SET status = 'Expired' WHERE status IN ('Waiting', 'Offered') AND latest_date < date('now', 'localtime')")
    db.execute(f"""UPDATE appointment_waitlist SET status = 'Waiting', offered_date = NULL, offered_time = NULL, offered_doctor_id = NULL,
                   offered_at = NULL WHERE status = 'Offered' AND offered_at <= datetime('now', 'localtime', '-{int(hold)} minutes')""")


def waitlist_matches(db, doctor_id, day_iso, hhmm):
    """Waiting entries a freed slot suits (doctor, or the doctor's clinic; date range; time of day): Urgent first, oldest."""
    doc = db.execute("SELECT clinic_id FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
    rows = db.execute("""SELECT w.*, COALESCE(p.full_name, w.guest_name) AS name, p.mrn FROM appointment_waitlist w
                         LEFT JOIN patients p ON p.id = w.patient_id
                         WHERE w.status = 'Waiting' AND (w.doctor_id = ? OR (w.doctor_id IS NULL AND w.clinic_id = ?))
                         AND w.earliest_date <= ? AND w.latest_date >= ?
                         ORDER BY w.priority = 'Urgent' DESC, w.created_at""",
                      (doctor_id, doc["clinic_id"] if doc else None, day_iso, day_iso)).fetchall()
    return [w for w in rows if TIME_PREFS[w["time_pref"]][0] <= hhmm <= TIME_PREFS[w["time_pref"]][1]]


def freed_slot(db, appt):
    """After a cancellation / no-show / move of a future slot: tell the clerk who on the waitlist it suits."""
    when = datetime.strptime(f"{appt['appt_date']} {appt['appt_time']}", "%Y-%m-%d %H:%M")
    if when <= datetime.now():
        return
    refresh_waitlist(db)
    m = waitlist_matches(db, appt["doctor_id"], appt["appt_date"], appt["appt_time"])
    if m:
        flash(f"The freed slot suits {len(m)} patient(s) on the waitlist.", "warning")
        session["fo_freed"] = [appt["doctor_id"], appt["appt_date"], appt["appt_time"]]


# ---------------- FO-5 restricted records ----------------

def in_care_team(db, patient_id, user):
    """The treating doctor (open / today's visit, current admission) or the assigned nurse."""
    if user["doctor_id"]:
        if db.execute("""SELECT 1 FROM encounters WHERE patient_id = ? AND doctor_id = ?
                         AND (status = 'Open' OR date(encounter_at) = date('now', 'localtime'))""",
                      (patient_id, user["doctor_id"])).fetchone():
            return True
        if db.execute("""SELECT 1 FROM appointments WHERE patient_id = ? AND doctor_id = ? AND status IN ('Scheduled', 'Checked-in')
                         AND appt_date >= date('now', 'localtime', '-1 day')""", (patient_id, user["doctor_id"])).fetchone():
            return True
    if db.execute("""SELECT 1 FROM nurse_assignments n JOIN admissions a ON a.id = n.admission_id
                     WHERE a.patient_id = ? AND n.nurse_id = ? AND n.ended_at IS NULL""", (patient_id, user["id"])).fetchone():
        return True
    return False


def may_open(db, patient_id):
    p = db.execute("SELECT restricted FROM patients WHERE id = ?", (patient_id,)).fetchone()
    if not p or not p["restricted"]:
        return True
    if can("patients", "restrict") or in_care_team(db, patient_id, g.user):
        return True
    return broke_glass(db, patient_id)


def broke_glass(db, patient_id):
    """This user gave a reason for this patient in the last 8 hours."""
    return db.execute(f"""SELECT 1 FROM patient_access_breaks WHERE patient_id = ? AND user_id = ?
                          AND at >= datetime('now', 'localtime', '-{BREAK_HOURS} hours')""",
                      (patient_id, g.user["id"])).fetchone() is not None


# endpoint → how to find the patient in its URL arguments
GATED = {"patients.view": "pid", "patients.edit": "pid", "patients.photo": "pid", "emr.chart": "pid", "emr.photo": "pid",
         "dental.chart": "pid", "dental.perio": "pid", "encounters.view": "eid", "adt.view": "aid"}


def restricted_gate():
    """before_request (after the menu check): a restricted record needs the care team, the restrict action or a
    break-the-glass reason."""
    arg = GATED.get(request.endpoint or "")
    if not arg or g.get("user") is None:
        return None
    val = (request.view_args or {}).get(arg)
    db = get_db()
    pid = val
    if arg == "eid":
        r = db.execute("SELECT patient_id FROM encounters WHERE id = ?", (val,)).fetchone()
        pid = r["patient_id"] if r else None
    elif arg == "aid":
        r = db.execute("SELECT patient_id FROM admissions WHERE id = ?", (val,)).fetchone()
        pid = r["patient_id"] if r else None
    if pid and not may_open(db, pid):
        return redirect(url_for("fo.break_glass", pid=pid, next=request.full_path))
    return None


def mask_name(name):
    """A restricted patient's name on lists that leave the department: initials only."""
    parts = (name or "").split()
    return " ".join(p[0] + "." for p in parts if p) or "—"


@bp.app_context_processor
def helpers():
    def family_of(pid):
        return family(get_db(), pid)

    def patient_identifiers(pid):
        return identifiers(get_db(), pid)

    def no_show_state(pid):
        return no_show_block(get_db(), pid)
    def relations():
        from .fields import lookups
        return lookups()["relation"]
    def visit_referral(appointment_id):
        return get_db().execute("""SELECT r.* FROM appointments a JOIN appointment_referrals r ON r.id = a.referral_id
                                   WHERE a.id = ?""", (appointment_id,)).fetchone()
    def list_name(name, mrn=None, encounter_no=None):
        """FO-5 rule 5: on printed lists that leave the department a restricted patient shows initials only."""
        cache = g.__dict__.setdefault("_restricted_keys", None)
        if cache is None:
            db = get_db()
            cache = {r["mrn"] for r in db.execute("SELECT mrn FROM patients WHERE restricted IS NOT NULL AND deleted = 0")}
            cache |= {r["encounter_no"] for r in db.execute("""SELECT e.encounter_no FROM encounters e JOIN patients p ON p.id = e.patient_id
                                                               WHERE p.restricted IS NOT NULL AND p.deleted = 0""")}
            g._restricted_keys = cache
        return mask_name(name) if (mrn and mrn in cache) or (encounter_no and encounter_no in cache) else name
    return {"fo_family": family_of, "fo_no_show": no_show_state, "fo_mask": mask_name, "fo_relations": relations,
            "visit_referral": visit_referral, "list_name": list_name, "patient_identifiers": patient_identifiers}


# ---------------- pages: FO-1 / FO-2 schedules ----------------

def _doctor(db, did):
    d = db.execute("SELECT * FROM doctors WHERE id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    return d


@bp.route("/schedules")
@requires("doctor_schedule", "view")
def schedules():
    db = get_db()
    doctors = db.execute("""SELECT d.*, (SELECT COUNT(*) FROM doctor_sessions s WHERE s.doctor_id = d.id AND s.active = 1) AS sessions
                            FROM doctors d WHERE d.active = 1 ORDER BY d.full_name""").fetchall()
    blocks = db.execute("""SELECT b.*, d.full_name AS doctor_name FROM schedule_blocks b LEFT JOIN doctors d ON d.id = b.doctor_id
                           WHERE b.active = 1 AND b.ends_at >= date('now', 'localtime') ORDER BY b.starts_at""").fetchall()
    return render_template("frontdesk/schedules.html", doctors=doctors, blocks=blocks, reasons=BLOCK_REASONS)


@bp.route("/schedules/<int:did>", methods=("GET", "POST"))
@requires("doctor_schedule", "view")
def schedule(did):
    db = get_db()
    doc = _doctor(db, did)
    if request.method == "POST":
        from .modules import require
        require("doctor_schedule", "edit")
        f = request.form
        weekdays = [int(x) for x in f.getlist("weekday") if x.isdigit()]
        start, end = (f.get("start_time") or "").strip(), (f.get("end_time") or "").strip()
        slot = f.get("slot_minutes", type=int)
        kind = f.get("kind") if f.get("kind") in SESSION_KINDS else None
        vf, vt = (f.get("valid_from") or "").strip() or None, (f.get("valid_to") or "").strip() or None
        clinic = f.get("clinic_id", type=int)
        problems = []
        if not weekdays:
            problems.append("Tick at least one weekday.")
        if not kind:
            problems.append("Choose the session kind.")
        if vf and vt and vt < vf:
            problems.append("The session ends before it starts being valid.")
        for wd in weekdays:
            p = session_problem(db, did, wd, start, end, slot, vf, vt)
            if p:
                problems.append(f"{WEEKDAYS[wd]}: {p}" if wd in range(7) else p)
        if problems:
            for m in problems:
                flash(m, "error")
        else:
            for wd in weekdays:
                db.execute("""INSERT INTO doctor_sessions (doctor_id, weekday, start_time, end_time, slot_minutes, clinic_id, kind,
                              valid_from, valid_to, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (did, wd, start, end, slot, clinic, kind, vf, vt, g.user["id"]))
            audit("create", "doctor_session", did, f"{','.join(WEEKDAYS[w][:3] for w in weekdays)} {start}-{end} {kind}")
            db.commit()
            flash("Session saved.", "success")
        return redirect(url_for("fo.schedule", did=did))
    sessions = db.execute("""SELECT s.*, c.name AS clinic FROM doctor_sessions s LEFT JOIN clinics c ON c.id = s.clinic_id
                             WHERE s.doctor_id = ? ORDER BY s.active DESC, s.weekday, s.start_time""", (did,)).fetchall()
    from .doctors import SLOT_CHOICES
    return render_template("frontdesk/schedule.html", doc=doc, sessions=sessions, weekdays=WEEKDAYS, kinds=SESSION_KINDS,
                           slots=SLOT_CHOICES, clinics=db.execute("SELECT id, name FROM clinics ORDER BY name").fetchall(),
                           week=week_view(db, doc, date.today()))


def week_view(db, doc, start):
    days = []
    for i in range(7):
        d = start + timedelta(days=i)
        bl = blocks_on(db, doc["id"], d)
        days.append({"day": d, "weekday": WEEKDAYS[weekday_of(d)], "slots": len(session_slots(db, doc, d)), "blocks": bl,
                     "booked": db.execute("SELECT COUNT(*) FROM appointments WHERE doctor_id = ? AND appt_date = ? "
                                          "AND status NOT IN ('Cancelled', 'No-show')", (doc["id"], d.isoformat())).fetchone()[0]})
    return days


@bp.route("/schedules/session/<int:sid>/stop", methods=("POST",))
@requires("doctor_schedule", "edit")
def session_stop(sid):
    db = get_db()
    s = db.execute("SELECT * FROM doctor_sessions WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    db.execute("UPDATE doctor_sessions SET active = 0 WHERE id = ?", (sid,))
    audit("stop", "doctor_session", sid)
    db.commit()
    flash("Session stopped. Bookings already made stay; use the affected bookings list to move them.", "success")
    return redirect(url_for("fo.schedule", did=s["doctor_id"]))


@bp.route("/schedules/<int:did>/print")
@requires("doctor_schedule", "print")
def week_print(did):
    db = get_db()
    doc = _doctor(db, did)
    audit("print", "doctor_schedule", did)
    db.commit()
    sessions = db.execute("SELECT * FROM doctor_sessions WHERE doctor_id = ? AND active = 1 ORDER BY weekday, start_time", (did,)).fetchall()
    return render_template("frontdesk/week_print.html", doc=doc, sessions=sessions, weekdays=WEEKDAYS,
                           week=week_view(db, doc, date.today()))


@bp.route("/blocks", methods=("POST",))
@requires("doctor_schedule", "edit")
def block_save():
    db = get_db()
    f = request.form
    did = f.get("doctor_id", type=int)
    starts, ends = (f.get("starts_at") or "").replace("T", " ").strip(), (f.get("ends_at") or "").replace("T", " ").strip()
    reason = f.get("reason")
    problems = []
    try:
        s_dt = datetime.strptime(starts[:16], "%Y-%m-%d %H:%M")
        e_dt = datetime.strptime(ends[:16], "%Y-%m-%d %H:%M")
        if e_dt <= s_dt:
            problems.append("The block must end after it starts.")
    except ValueError:
        problems.append("Enter when the block starts and ends.")
    if reason not in BLOCK_REASONS:
        problems.append("Choose the reason.")
    if did and not db.execute("SELECT 1 FROM doctors WHERE id = ?", (did,)).fetchone():
        problems.append("Choose the doctor.")
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fo.schedules"))
    bid = db.execute("INSERT INTO schedule_blocks (doctor_id, starts_at, ends_at, reason, note, created_by) VALUES (?, ?, ?, ?, ?, ?)",
                     (did, starts[:16], ends[:16], reason, _text(f, "note", 300) or None, g.user["id"])).lastrowid
    audit("create", "schedule_block", bid, f"{did or 'all'} {starts[:16]}–{ends[:16]} {reason}")
    db.commit()
    n = len(affected_bookings(db, did))
    flash(f"Block saved. {n} booking(s) fall in blocked time: move or cancel them." if n else "Block saved.",
          "warning" if n else "success")
    return redirect(url_for("fo.affected", doctor_id=did) if n else url_for("fo.schedules"))


@bp.route("/blocks/<int:bid>/remove", methods=("POST",))
@requires("doctor_schedule", "edit")
def block_remove(bid):
    db = get_db()
    db.execute("UPDATE schedule_blocks SET active = 0 WHERE id = ?", (bid,))
    audit("remove", "schedule_block", bid)
    db.commit()
    flash("Block removed: those slots can be booked again.", "success")
    return redirect(url_for("fo.schedules"))


def affected_bookings(db, doctor_id=None):
    """Scheduled future bookings that now fall in blocked time (manual blocks or approved leave)."""
    q = """SELECT a.*, COALESCE(p.full_name, a.guest_name) AS patient_name, p.mrn, COALESCE(p.phone, a.guest_phone) AS phone,
                  d.full_name AS doctor_name FROM appointments a JOIN doctors d ON d.id = a.doctor_id
                  LEFT JOIN patients p ON p.id = a.patient_id
           WHERE a.status = 'Scheduled' AND a.appt_date >= date('now', 'localtime')"""
    args = []
    if doctor_id:
        q += " AND a.doctor_id = ?"
        args.append(doctor_id)
    out = []
    for a in db.execute(q + " ORDER BY a.appt_date, a.appt_time", args):
        d = date.fromisoformat(a["appt_date"])
        why = blocked(blocks_on(db, a["doctor_id"], d), d, a["appt_time"])
        if why:
            out.append({"a": a, "why": why})
    return out


@bp.route("/affected")
@requires("doctor_schedule", "view")
def affected():
    db = get_db()
    return render_template("frontdesk/affected.html", rows=affected_bookings(db, request.args.get("doctor_id", type=int)))


@bp.route("/affected/<int:aid>/cancel", methods=("POST",))
@requires("doctor_schedule", "edit")
def affected_cancel(aid):
    """Cancel a booking the doctor can't keep: a hospital cancellation (never a no-show), optionally onto the waitlist."""
    db = get_db()
    a = db.execute("SELECT * FROM appointments WHERE id = ? AND status = 'Scheduled'", (aid,)).fetchone()
    if a is None:
        abort(404)
    now = _now()
    db.execute("""UPDATE appointments SET status = 'Cancelled', cancel_source = 'Hospital', late_cancel = 0, cancelled_at = ?,
                  cancel_reason = 'Doctor unavailable' WHERE id = ?""", (now, aid))
    audit("status:Cancelled", "appointment", aid, "Doctor unavailable (hospital)")
    if request.form.get("waitlist") and (a["patient_id"] or a["guest_name"]):
        day = date.fromisoformat(a["appt_date"])
        db.execute("""INSERT INTO appointment_waitlist (patient_id, guest_name, guest_phone, doctor_id, earliest_date, latest_date,
                      priority, urgent_reason, reason, created_by) VALUES (?, ?, ?, ?, ?, ?, 'Urgent', 'Doctor unavailable', ?, ?)""",
                   (a["patient_id"], a["guest_name"], a["guest_phone"], a["doctor_id"], date.today().isoformat(),
                    (day + timedelta(days=30)).isoformat(), a["reason"], g.user["id"]))
    db.commit()
    flash("Booking cancelled by the hospital (doesn't count against the patient).", "success")
    return redirect(url_for("fo.affected", doctor_id=a["doctor_id"]))


# ---------------- pages: FO-3 waitlist ----------------

@bp.route("/waitlist")
@requires("appointment_waitlist", "view")
def waitlist():
    db = get_db()
    refresh_waitlist(db)
    db.commit()
    status = request.args.get("status") or "Waiting"
    doctor_id = request.args.get("doctor_id", type=int)
    where, args = [], []
    if status in WAIT_STATUSES:
        where.append("w.status = ?")
        args.append(status)
    if doctor_id:
        where.append("(w.doctor_id = ? OR w.offered_doctor_id = ?)")
        args += [doctor_id, doctor_id]
    rows = db.execute(f"""SELECT w.*, COALESCE(p.full_name, w.guest_name) AS name, p.mrn, d.full_name AS doctor_name,
                                 c.name AS clinic, od.full_name AS offered_doctor FROM appointment_waitlist w
                          LEFT JOIN patients p ON p.id = w.patient_id LEFT JOIN doctors d ON d.id = w.doctor_id
                          LEFT JOIN clinics c ON c.id = w.clinic_id LEFT JOIN doctors od ON od.id = w.offered_doctor_id
                          {'WHERE ' + ' AND '.join(where) if where else ''}
                          ORDER BY w.priority = 'Urgent' DESC, w.created_at LIMIT 500""", args).fetchall()
    freed = session.get("fo_freed")
    suits = []
    if freed:
        suits = [w["id"] for w in waitlist_matches(db, *freed)]
    from .appointments import active_doctors
    return render_template("frontdesk/waitlist.html", rows=rows, status=status, statuses=WAIT_STATUSES, doctor_id=doctor_id,
                           freed=freed, suits=suits, doctors=active_doctors(), prefs=list(TIME_PREFS), priorities=WAIT_PRIORITIES,
                           clinics=db.execute("SELECT id, name FROM clinics ORDER BY name").fetchall(), today=date.today().isoformat())


@bp.route("/waitlist/new", methods=("POST",))
@requires("appointment_waitlist", "create")
def waitlist_new():
    db = get_db()
    f = request.form
    mrn = _text(f, "mrn", 20)
    patient = db.execute("SELECT id FROM patients WHERE mrn = ? AND deleted = 0", (mrn,)).fetchone() if mrn else None
    doctor_id, clinic_id = f.get("doctor_id", type=int), f.get("clinic_id", type=int)
    earliest, latest = (f.get("earliest_date") or "").strip(), (f.get("latest_date") or "").strip()
    pref, priority = f.get("time_pref") or "Any", f.get("priority") or "Routine"
    problems = []
    if mrn and not patient:
        problems.append("No patient has that MRN.")
    if not patient and not (_text(f, "guest_name", 100) and _text(f, "guest_phone", 20)):
        problems.append("Enter the patient's MRN, or the name and mobile of a patient not registered yet.")
    if _text(f, "guest_phone", 20) and not _text(f, "guest_phone", 20).isdigit():
        problems.append("Enter the mobile number in digits, e.g. 05XXXXXXXX")
    if not doctor_id and not clinic_id:
        problems.append("Choose the doctor or the clinic.")
    try:
        if date.fromisoformat(latest) < date.today():
            problems.append("The latest date can't be in the past.")
        if date.fromisoformat(earliest) > date.fromisoformat(latest):
            problems.append("The earliest date must be on or before the latest date.")
    except ValueError:
        problems.append("Enter the earliest and latest dates.")
    if pref not in TIME_PREFS or priority not in WAIT_PRIORITIES:
        problems.append("Choose the time of day and the priority.")
    if priority == "Urgent" and not _text(f, "urgent_reason", 300):
        problems.append("Give the reason it is urgent.")
    if patient and db.execute("""SELECT 1 FROM appointment_waitlist WHERE patient_id = ? AND status IN ('Waiting', 'Offered')
                                 AND COALESCE(doctor_id, 0) = ? AND COALESCE(clinic_id, 0) = ?""",
                              (patient["id"], doctor_id or 0, clinic_id or 0)).fetchone():
        problems.append("The patient is already on the waitlist for that doctor / clinic.")
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fo.waitlist"))
    wid = db.execute("""INSERT INTO appointment_waitlist (patient_id, guest_name, guest_phone, doctor_id, clinic_id, earliest_date,
                        latest_date, time_pref, priority, urgent_reason, reason, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (patient["id"] if patient else None, None if patient else _text(f, "guest_name", 100),
                      None if patient else _text(f, "guest_phone", 20), doctor_id, None if doctor_id else clinic_id, earliest, latest,
                      pref, priority, _text(f, "urgent_reason", 300) or None, _text(f, "reason", 300) or None, g.user["id"])).lastrowid
    audit("create", "waitlist", wid)
    db.commit()
    flash("Added to the waitlist.", "success")
    return redirect(url_for("fo.waitlist"))


def _wait(db, wid):
    w = db.execute("SELECT * FROM appointment_waitlist WHERE id = ?", (wid,)).fetchone()
    if w is None:
        abort(404)
    return w


@bp.route("/waitlist/<int:wid>/offer", methods=("POST",))
@requires("appointment_waitlist", "edit")
def waitlist_offer(wid):
    db = get_db()
    refresh_waitlist(db)
    w = _wait(db, wid)
    doctor_id = request.form.get("doctor_id", type=int) or w["doctor_id"]
    day, hhmm = (request.form.get("appt_date") or "").strip(), (request.form.get("appt_time") or "").strip()
    if w["status"] != "Waiting":
        flash("Only a waiting entry can be offered a slot.", "error")
    elif not doctor_id or hhmm not in slot_table(doctor_id, day):
        flash("That slot is no longer available. Pick another time.", "error")
    else:
        db.execute("""UPDATE appointment_waitlist SET status = 'Offered', offered_doctor_id = ?, offered_date = ?, offered_time = ?,
                      offered_at = ? WHERE id = ?""", (doctor_id, day, hhmm, _now(), wid))
        audit("offer", "waitlist", wid, f"{day} {hhmm}")
        db.commit()
        flash(f"Slot offered; it is held for {settings(db)['waitlist_hold_minutes']} minutes.", "success")
    return redirect(url_for("fo.waitlist", status="Offered"))


@bp.route("/waitlist/<int:wid>/book", methods=("POST",))
@requires("appointment_waitlist", "edit")
def waitlist_book(wid):
    """The patient accepted: book through the normal rules (slot, blocks, no-show block)."""
    db = get_db()
    refresh_waitlist(db)
    w = _wait(db, wid)
    if not can("appointments", "create"):
        abort(403)
    if w["status"] != "Offered":
        flash("The offer has lapsed or was not made: offer a slot first.", "error")
        return redirect(url_for("fo.waitlist"))
    problems = booking_problems(db, w["patient_id"], w["offered_doctor_id"], w["offered_date"], w["offered_time"])
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fo.waitlist", status="Offered"))
    aid = db.execute("""INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time, reason, created_by, guest_name, guest_phone)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                     (w["patient_id"], w["offered_doctor_id"], w["offered_date"], w["offered_time"], w["reason"], g.user["id"],
                      w["guest_name"], w["guest_phone"])).lastrowid
    db.execute("UPDATE appointment_waitlist SET status = 'Booked', appointment_id = ? WHERE id = ?", (aid, wid))
    audit("create", "appointment", aid, f"from waitlist {wid}")
    db.commit()
    session.pop("fo_freed", None)
    flash("Appointment booked from the waitlist.", "success")
    return redirect(url_for("appointments.view", aid=aid))


@bp.route("/waitlist/<int:wid>/remove", methods=("POST",))
@requires("appointment_waitlist", "edit")
def waitlist_remove(wid):
    db = get_db()
    w = _wait(db, wid)
    reason = _text(request.form, "reason", 300)
    if w["status"] not in ("Waiting", "Offered") or not reason:
        flash("Give the reason to take a waiting patient off the list.", "error")
    else:
        db.execute("UPDATE appointment_waitlist SET status = 'Removed', removed_reason = ? WHERE id = ?", (reason, wid))
        audit("remove", "waitlist", wid, reason)
        db.commit()
        flash("Removed from the waitlist.", "success")
    return redirect(url_for("fo.waitlist"))


# ---------------- FO-4 family ----------------

def reverse_relation(relation, gender):
    pair = REVERSE.get(relation)
    if not pair:
        return "Relative"
    return pair[1] if gender == "Female" else pair[0]


def family(db, pid):
    """[{link, other patient, relation of the other to pid}] from both directions."""
    out = []
    for r in db.execute("""SELECT l.*, p.id AS oid, p.full_name, p.mrn, p.gender, p.date_of_birth, p.restricted
                           FROM patient_family_links l JOIN patients p ON p.id = l.related_patient_id
                           WHERE l.patient_id = ? AND p.deleted = 0""", (pid,)):
        out.append({"link": r, "relation": r["relation"]})
    me = db.execute("SELECT gender FROM patients WHERE id = ?", (pid,)).fetchone()
    for r in db.execute("""SELECT l.*, p.id AS oid, p.full_name, p.mrn, p.gender, p.date_of_birth, p.restricted
                           FROM patient_family_links l JOIN patients p ON p.id = l.patient_id
                           WHERE l.related_patient_id = ? AND p.deleted = 0""", (pid,)):
        out.append({"link": r, "relation": reverse_relation(r["relation"], r["gender"]) if me else r["relation"]})
    return out


def link_problem(db, pid, other, relation):
    from .fields import lookups
    if not other:
        return "No patient has that MRN."
    if other == pid:
        return "A patient can't be linked to themselves."
    if relation not in lookups()["relation"] or relation == "Self":
        return "Choose the relation."
    if db.execute("""SELECT 1 FROM patient_family_links WHERE (patient_id = ? AND related_patient_id = ?)
                     OR (patient_id = ? AND related_patient_id = ?)""", (pid, other, other, pid)).fetchone():
        return "These patients are already linked."
    return None


@bp.route("/family/<int:pid>/add", methods=("POST",))
@requires("patients", "edit")
def family_add(pid):
    db = get_db()
    row = db.execute("SELECT id FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if row is None:
        abort(404)
    other = db.execute("SELECT id FROM patients WHERE mrn = ? AND deleted = 0", (_text(request.form, "mrn", 20),)).fetchone()
    relation = request.form.get("relation")
    p = link_problem(db, pid, other["id"] if other else None, relation)
    if p:
        flash(p, "error")
    else:
        db.execute("INSERT INTO patient_family_links (patient_id, related_patient_id, relation, guarantor, created_by) VALUES (?, ?, ?, ?, ?)",
                   (pid, other["id"], relation, 1 if request.form.get("guarantor") else 0, g.user["id"]))
        audit("family_link", "patient", pid, f"{relation} → {other['id']}")
        db.commit()
        flash("Family member linked.", "success")
    return redirect(url_for("patients.view", pid=pid))


def identifiers(db, pid):
    """The patient's numbers in earlier systems or at hospitals that joined the group (E2-3 rule 15)."""
    return db.execute("SELECT * FROM patient_identifiers WHERE patient_id = ? AND deleted = 0 ORDER BY issuer, id", (pid,)).fetchall()


@bp.route("/identifiers/<int:pid>/add", methods=("POST",))
@requires("patients", "edit")
def identifier_add(pid):
    db = get_db()
    if db.execute("SELECT 1 FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() is None:
        abort(404)
    issuer, value = _text(request.form, "issuer", 80), _text(request.form, "identifier", 40)
    taken = db.execute("""SELECT p.mrn FROM patient_identifiers i JOIN patients p ON p.id = i.patient_id
                          WHERE lower(i.issuer) = lower(?) AND lower(i.identifier) = lower(?) AND i.deleted = 0""", (issuer, value)).fetchone()
    if not issuer or not value:
        flash("Enter the hospital or system and the patient's number there.", "error")
    elif taken:
        flash(f"This number already belongs to {taken['mrn']}. If both are the same person, use Merge Records.", "error")
    else:
        db.execute("INSERT INTO patient_identifiers (patient_id, issuer, identifier, created_by) VALUES (?, ?, ?, ?)", (pid, issuer, value, g.user["id"]))
        audit("identifier_add", "patient", pid, f"{issuer}: {value}")
        db.commit()
        flash("Number added. The patient can be found by it.", "success")
    return redirect(url_for("patients.view", pid=pid))


@bp.route("/identifiers/link/<int:iid>/remove", methods=("POST",))
@requires("patients", "edit")
def identifier_remove(iid):
    db = get_db()
    r = db.execute("SELECT * FROM patient_identifiers WHERE id = ? AND deleted = 0", (iid,)).fetchone()
    if r is None:
        abort(404)
    db.execute("UPDATE patient_identifiers SET deleted = 1 WHERE id = ?", (iid,))
    audit("identifier_remove", "patient", r["patient_id"], f"{r['issuer']}: {r['identifier']}")
    db.commit()
    flash("Number removed.", "success")
    return redirect(url_for("patients.view", pid=r["patient_id"]))


@bp.route("/family/link/<int:lid>/remove", methods=("POST",))
@requires("patients", "edit")
def family_remove(lid):
    db = get_db()
    link = db.execute("SELECT * FROM patient_family_links WHERE id = ?", (lid,)).fetchone()
    if link is None:
        abort(404)
    db.execute("DELETE FROM patient_family_links WHERE id = ?", (lid,))
    audit("family_unlink", "patient", link["patient_id"], f"{link['relation']} → {link['related_patient_id']}")
    db.commit()
    flash("Family link removed.", "success")
    return redirect(url_for("patients.view", pid=request.form.get("back_pid", type=int) or link["patient_id"]))


@bp.route("/family/link/<int:lid>/policy", methods=("POST",))
@requires("patients", "edit")
def family_policy(lid):
    """Copy the insurance holder's policy onto a dependant (spouse / child) as a dependant member."""
    db = get_db()
    link = db.execute("SELECT * FROM patient_family_links WHERE id = ?", (lid,)).fetchone()
    if link is None:
        abort(404)
    # the dependant is the side whose relation to the holder is a dependant one
    holder, dep, rel = link["related_patient_id"], link["patient_id"], link["relation"]   # related is (e.g.) the Father
    dep_gender = db.execute("SELECT gender FROM patients WHERE id = ?", (dep,)).fetchone()["gender"]
    dep_rel = reverse_relation(rel, dep_gender)                                            # what the dependant is to the holder
    if dep_rel not in DEPENDANT_RELATIONS + ("Wife", "Husband"):
        holder, dep = link["patient_id"], link["related_patient_id"]
        dep_rel = rel
    if dep_rel not in DEPENDANT_RELATIONS + ("Wife", "Husband"):
        flash("Only a spouse or a child can be added as a dependant on the holder's policy.", "error")
        return redirect(url_for("patients.view", pid=link["patient_id"]))
    pol = db.execute("""SELECT * FROM patient_insurance WHERE patient_id = ? AND deleted = 0
                        AND (ins_valid_to IS NULL OR ins_valid_to >= date('now', 'localtime')) ORDER BY sort, id LIMIT 1""",
                     (holder,)).fetchone()
    if pol is None:
        flash("The insurance holder has no valid policy to copy.", "error")
        return redirect(url_for("patients.view", pid=link["patient_id"]))
    have = columns(db, "patient_insurance")
    vals = {k: pol[k] for k in ("ins_tpa", "ins_company", "ins_plan", "ins_code", "ins_policy_number", "ins_membership_no",
                                "ins_employee_no", "ins_valid_from", "ins_valid_to") if k in have}
    vals.update({"patient_id": dep, "ins_relation": "Spouse" if dep_rel in ("Spouse", "Wife", "Husband") else dep_rel})
    vals = {k: v for k, v in vals.items() if k in have}
    iid = db.execute(f"INSERT INTO patient_insurance ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})", list(vals.values())).lastrowid
    audit("create", "patient_insurance", iid, f"dependant of patient {holder}")
    db.commit()
    flash("The holder's policy was added to the dependant: enter the dependant membership number on the record.", "success")
    return redirect(url_for("patients.view", pid=dep))


def prefill_from_family(db, pid):
    """Registration of a family member starts from the linked patient's address, phone and nationality."""
    src = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if src is None:
        return {}
    keys = ("home_address1", "home_address2", "home_place", "home_city", "home_state", "home_country", "home_zip",
            "phone", "nationality", "family_name", "family_name_ar")
    return {k: src[k] for k in keys if k in src.keys() and src[k]}


def link_after_register(db, family_of, new_pid, relation):
    """Called by patients.create when the form came from 'Register a family member'."""
    if family_of and relation and not link_problem(db, family_of, new_pid, relation):
        db.execute("INSERT INTO patient_family_links (patient_id, related_patient_id, relation, created_by) VALUES (?, ?, ?, ?)",
                   (family_of, new_pid, relation, g.user["id"]))
        audit("family_link", "patient", family_of, f"{relation} → {new_pid}")


def after_merge(db, keep_id):
    """A merge may leave a self-link or a duplicate pair: remove them."""
    db.execute("DELETE FROM patient_family_links WHERE patient_id = related_patient_id")
    db.execute("""DELETE FROM patient_family_links WHERE id NOT IN (
                      SELECT MIN(id) FROM patient_family_links
                      GROUP BY MIN(patient_id, related_patient_id), MAX(patient_id, related_patient_id))""")


# ---------------- FO-5 restricted records ----------------

@bp.route("/restrict/<int:pid>", methods=("POST",))
@requires("patients", "restrict")
def restrict(pid):
    db = get_db()
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    level = request.form.get("level") or None
    reason = _text(request.form, "reason", 300)
    if level not in (None,) + RESTRICT_LEVELS:
        abort(400)
    if not reason:
        flash("Give the reason for changing the record's access level.", "error")
        return redirect(url_for("patients.view", pid=pid))
    db.execute("UPDATE patients SET restricted = ?, restricted_reason = ?, vip = ? WHERE id = ?",
               (level, reason, 1 if level == "VIP" else 0, pid))
    audit("restrict", "patient", pid, f"{p['restricted'] or 'None'} → {level or 'None'}: {reason}")
    db.commit()
    flash("Access level saved.", "success")
    return redirect(url_for("patients.view", pid=pid))


@bp.route("/break-glass/<int:pid>", methods=("GET", "POST"))
def break_glass(pid):
    """Anyone signed in may open a restricted record in an emergency – with a reason that is logged and reported."""
    db = get_db()
    p = db.execute("SELECT id, mrn, full_name, restricted FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    from .auth import safe_path
    nxt = safe_path(request.values.get("next"), url_for("patients.view", pid=pid))
    other = request.values.get("scope") == "other"  # E2-3: the patient's records at other facilities
    if other:
        from .groupchart import may_read
    if may_read(db, pid) if other else may_open(db, pid):
        return redirect(nxt)
    if request.method == "POST":
        reason = request.form.get("reason")
        note = _text(request.form, "note", 500)
        if reason not in BREAK_REASONS or not note:
            flash("Choose the reason and explain why you need this record.", "error")
        else:
            bid = db.execute("INSERT INTO patient_access_breaks (patient_id, user_id, reason, note, scope) VALUES (?, ?, ?, ?, ?)",
                             (pid, g.user["id"], reason, note, "Other facilities" if other else "Restricted record")).lastrowid
            audit("break_glass", "patient", pid, f"{reason}: {note}")
            db.commit()
            flash("Access granted for 8 hours and recorded for the privacy officer.", "warning")
            return redirect(nxt)
    return render_template("frontdesk/break_glass.html", p=p, reasons=BREAK_REASONS, nxt=nxt, other=other)


@bp.route("/restricted-access")
@requires("restricted_access", "view")
def access_report():
    db = get_db()
    end = request.args.get("end") or date.today().isoformat()
    start = request.args.get("start") or (date.fromisoformat(end) - timedelta(days=30)).isoformat()
    breaks = db.execute("""SELECT b.*, p.mrn, p.full_name, u.full_name AS user_name FROM patient_access_breaks b
                           JOIN patients p ON p.id = b.patient_id JOIN users u ON u.id = b.user_id
                           WHERE date(b.at) BETWEEN ? AND ? ORDER BY b.at DESC""", (start, end)).fetchall()
    views = db.execute("""SELECT a.at, a.entity, a.entity_id AS pid, p.mrn, p.full_name, p.restricted, u.full_name AS user_name
                          FROM audit_log a JOIN patients p ON p.id = a.entity_id JOIN users u ON u.id = a.user_id
                          WHERE a.action = 'view' AND ((a.entity = 'patient' AND p.restricted IS NOT NULL) OR a.entity = 'patient_other_facilities')
                          AND date(a.at) BETWEEN ? AND ? ORDER BY a.at DESC LIMIT 1000""", (start, end)).fetchall()
    if request.args.get("format") == "csv":
        from .security import csv_writer
        buf = io.StringIO()
        w = csv_writer(buf)
        w.writerow(["When", "Kind", "MRN", "Patient", "User", "Reason", "Note"])
        for b in breaks:
            w.writerow([b["at"], "Break the glass", b["mrn"], b["full_name"], b["user_name"], b["reason"], f"{b['scope']}: {b['note']}"])
        for v in views:
            w.writerow([v["at"], "View" if v["entity"] == "patient" else "View of other facilities", v["mrn"], v["full_name"], v["user_name"], "", ""])
        audit("export", "restricted_access", None, f"{start}..{end}")
        db.commit()
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=restricted-access.csv"})
    return render_template("frontdesk/access_report.html", breaks=breaks, views=views, start=start, end=end)


# ---------------- FO-6 referrals and no-shows ----------------

@bp.route("/referrals")
@requires("appointment_referrals", "view")
def referrals():
    db = get_db()
    rows = db.execute("""SELECT r.*, p.mrn, p.full_name, d.full_name AS to_doctor, rd.full_name AS from_doctor,
                                (SELECT COUNT(*) FROM appointments a WHERE a.referral_id = r.id AND a.status NOT IN ('Cancelled', 'No-show')) AS used
                         FROM appointment_referrals r JOIN patients p ON p.id = r.patient_id
                         LEFT JOIN doctors d ON d.id = r.to_doctor_id LEFT JOIN doctors rd ON rd.id = r.referring_doctor_id
                         ORDER BY r.id DESC LIMIT 300""").fetchall()
    from .appointments import active_doctors
    return render_template("frontdesk/referrals.html", rows=rows, doctors=active_doctors(), sources=REFERRAL_SOURCES,
                           today=date.today().isoformat())


@bp.route("/referrals/new", methods=("POST",))
@requires("appointment_referrals", "create")
def referral_new():
    db = get_db()
    f = request.form
    patient = db.execute("SELECT id FROM patients WHERE mrn = ? AND deleted = 0", (_text(f, "mrn", 20),)).fetchone()
    source = f.get("source")
    valid = (f.get("valid_until") or "").strip()
    problems = []
    if not patient:
        problems.append("No patient has that MRN.")
    if source not in REFERRAL_SOURCES:
        problems.append("Choose internal or external.")
    if source == "Internal" and not f.get("referring_doctor_id", type=int):
        problems.append("Choose the referring doctor.")
    if source == "External" and not (_text(f, "referring_facility", 160) and _text(f, "external_ref", 60)):
        problems.append("Enter the referring facility and its referral number.")
    if not _text(f, "reason", 500):
        problems.append("Enter the reason for the referral.")
    try:
        if date.fromisoformat(valid) < date.today():
            problems.append("The referral has already expired.")
    except ValueError:
        problems.append("Enter the date the referral is valid until.")
    max_b = f.get("max_bookings", type=int) or 1
    if not 1 <= max_b <= 52:
        problems.append("Bookings allowed must be from 1 to 52.")
    letter = None
    up = request.files.get("letter")
    if not problems and up and up.filename:
        from .uploads import check
        ext, why = check(up, FILE_KINDS)
        if why:
            problems.append(why)
        else:
            letter = f"ref-{secrets.token_hex(8)}.{ext}"
            up.save(os.path.join(current_app.config["UPLOAD_DIR"], letter))
    if source == "External" and not problems and not letter:
        problems.append("Upload the referral letter.")
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fo.referrals"))
    rid = db.execute("""INSERT INTO appointment_referrals (referral_no, patient_id, source, referring_doctor_id, referring_facility,
                        referring_doctor_name, external_ref, to_doctor_id, reason, valid_until, max_bookings, letter_file, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (next_no(db, "appointment_referrals", "referral_no", "REF"), patient["id"], source,
                      f.get("referring_doctor_id", type=int) if source == "Internal" else None,
                      _text(f, "referring_facility", 160) or None, _text(f, "referring_doctor_name", 120) or None,
                      _text(f, "external_ref", 60) or None, f.get("to_doctor_id", type=int), _text(f, "reason", 500), valid, max_b,
                      letter, g.user["id"])).lastrowid
    audit("create", "appointment_referral", rid)
    db.commit()
    flash("Referral recorded: book the appointment against it.", "success")
    return redirect(url_for("appointments.create", patient_id=patient["id"], referral_id=rid,
                            doctor_id=f.get("to_doctor_id", type=int) or ""))


@bp.route("/referrals/<int:rid>/cancel", methods=("POST",))
@requires("appointment_referrals", "edit")
def referral_cancel(rid):
    db = get_db()
    reason = _text(request.form, "reason", 300)
    if not reason:
        flash("Give the reason for cancelling the referral.", "error")
    else:
        db.execute("UPDATE appointment_referrals SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, rid))
        audit("cancel", "appointment_referral", rid, reason)
        db.commit()
        flash("Referral cancelled.", "success")
    return redirect(url_for("fo.referrals"))


@bp.route("/referrals/<int:rid>/letter")
def referral_letter(rid):
    """Self-checked: front office (appointments view) or the doctor seeing the patient (emr_patients view)."""
    if not (can("appointments", "view") or can("emr_patients", "view")):
        abort(403)
    r = get_db().execute("SELECT letter_file, patient_id FROM appointment_referrals WHERE id = ?", (rid,)).fetchone()
    if not r or not r["letter_file"]:
        abort(404)
    if not may_open(get_db(), r["patient_id"]):
        abort(403)
    from .uploads import send
    return send(r["letter_file"], FILE_KINDS)


@bp.route("/no-shows", methods=("GET", "POST"))
@requires("noshow_report", "view")
def noshows():
    db = get_db()
    if request.method == "POST":
        from .modules import require
        require("noshow_report", "edit")
        vals = {k: request.form.get(k, type=int) for k in ("cancel_cutoff_hours", "no_show_limit", "no_show_window_days",
                                                          "no_show_block_days", "waitlist_hold_minutes")}
        if any(v is None or v < 0 for v in vals.values()) or not vals["no_show_limit"] or not vals["no_show_window_days"]:
            flash("Enter whole numbers (limit and window at least 1).", "error")
        else:
            db.execute(f"UPDATE frontdesk_settings SET {', '.join(k + ' = ?' for k in vals)} WHERE id = 1", list(vals.values()))
            audit("edit", "frontdesk_settings", 1, str(vals))
            db.commit()
            flash("Rules saved.", "success")
        return redirect(url_for("fo.noshows"))
    end = request.args.get("end") or date.today().isoformat()
    start = request.args.get("start") or (date.fromisoformat(end) - timedelta(days=30)).isoformat()
    by_doctor = db.execute("""SELECT d.full_name AS doctor, COUNT(*) AS booked,
                                     SUM(a.status = 'No-show') AS no_shows, SUM(a.status = 'Cancelled' AND a.late_cancel = 1) AS late
                              FROM appointments a JOIN doctors d ON d.id = a.doctor_id
                              WHERE a.appt_date BETWEEN ? AND ? AND COALESCE(a.cancel_source, 'Patient') = 'Patient'
                              GROUP BY d.id ORDER BY no_shows DESC""", (start, end)).fetchall()
    blocked_pts = []
    for p in db.execute("""SELECT DISTINCT p.id, p.mrn, p.full_name FROM appointments a JOIN patients p ON p.id = a.patient_id
                           WHERE a.status = 'No-show' OR a.late_cancel = 1"""):
        until, n = no_show_block(db, p["id"])
        if until:
            blocked_pts.append({"p": p, "until": until, "n": n})
    if request.args.get("format") == "csv":
        from .security import csv_writer
        buf = io.StringIO()
        w = csv_writer(buf)
        w.writerow(["Doctor", "Booked", "No-shows", "Late cancellations", "No-show rate %"])
        for r in by_doctor:
            w.writerow([r["doctor"], r["booked"], r["no_shows"] or 0, r["late"] or 0,
                        round((r["no_shows"] or 0) * 100 / r["booked"], 1) if r["booked"] else ""])
        audit("export", "no_show_report", None, f"{start}..{end}")
        db.commit()
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=no-shows.csv"})
    return render_template("frontdesk/noshows.html", by_doctor=by_doctor, blocked=blocked_pts, start=start, end=end, st=settings(db))


@bp.route("/no-shows/<int:pid>/lift", methods=("POST",))
@requires("noshow_report", "override")
def noshow_override(pid):
    db = get_db()
    until, _n = no_show_block(db, pid)
    reason = _text(request.form, "reason", 300)
    if not until:
        flash("The patient isn't blocked from booking.", "error")
    elif not reason:
        flash("Give the reason for lifting the block.", "error")
    else:
        db.execute("INSERT INTO no_show_overrides (patient_id, reason, created_by) VALUES (?, ?, ?)", (pid, reason, g.user["id"]))
        audit("no_show_override", "patient", pid, reason)
        db.commit()
        flash("Booking block lifted.", "success")
    from .auth import safe_path
    return redirect(safe_path(request.form.get("back"), url_for("fo.noshows")))
