"""Self check-in kiosk (front office).

A staff member with `kiosk:view` opens kiosk mode on a screen (`/kiosk/start`); the browser then shows only the kiosk
pages (every other page redirects back) until the same staff member ends it with their password.
A patient identifies with two identifiers (CBAHI / JCI patient identification): MRN or Saudi ID / Iqama number, and the
date of birth; 5 wrong tries pause the kiosk for 2 minutes. The patient's Scheduled bookings for today are listed;
check-in is open from 60 minutes before to 30 minutes after the booked time and runs the front desk's own check-in
(`encounters.read_form` + `create_encounter`: the doctor's encounter type, Insurance when the patient has an eligible
policy, else Self pay). The token is printed; a self-pay visit, or an insured visit with a patient share, is sent to the
cashier with the amount (no payment gateway yet). Unregistered bookings, the ER, late or early arrivals and anything
refused go to the reception desk.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.datastructures import MultiDict

from .db import audit, get_db
from .errors import RuleError
from .modules import requires

bp = Blueprint("kiosk", __name__, url_prefix="/kiosk")

KIOSK_ENDPOINTS = {"kiosk.home", "kiosk.identify", "kiosk.checkin", "kiosk.token", "kiosk.exit", "kiosk.reset", "static",
                   "i18n.set_language", "auth.tab_check", "auth.keepalive"}
EARLY_MIN, LATE_MIN = 60, 30
MAX_TRIES, PAUSE_MIN = 5, 2
IDLE_SECONDS = 120


def _state():
    return session.get("kiosk") or {}


def _save(st):
    session["kiosk"] = st


@bp.before_app_request
def confine():
    """In kiosk mode only the kiosk pages open (a patient can't reach staff pages from the kiosk screen)."""
    if session.get("kiosk") and request.endpoint not in KIOSK_ENDPOINTS and request.endpoint != "auth.logout":
        return redirect(url_for("kiosk.home"))


@bp.route("/start", methods=("POST",))
@requires("kiosk", "view")
def start():
    _save({"by": g.user["id"], "started": datetime.now().isoformat(timespec="seconds"), "tries": 0})
    audit("kiosk_start", "kiosk", None)
    get_db().commit()
    return redirect(url_for("kiosk.home"))


def _patient(st):
    """The identified patient, while the identification is fresh (2 minutes)."""
    if not st.get("pid") or not st.get("at"):
        return None
    if datetime.now() - datetime.fromisoformat(st["at"]) > timedelta(seconds=IDLE_SECONDS):
        return None
    return get_db().execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (st["pid"],)).fetchone()


@bp.route("/")
@requires("kiosk", "view")
def home():
    st = _state()
    if not st:
        return render_template("kiosk/start.html")
    p = _patient(st)
    bookings = []
    if p:
        bookings = [{"a": a, "window": window(a)} for a in get_db().execute(
            """SELECT a.*, d.full_name AS doctor_name FROM appointments a JOIN doctors d ON d.id = a.doctor_id
               WHERE a.patient_id = ? AND a.appt_date = ? AND a.status = 'Scheduled' ORDER BY a.appt_time""",
            (p["id"], date.today().isoformat()))]
    return render_template("kiosk/home.html", p=p, bookings=bookings)


def window(a):
    """None when check-in is open now, else the reason to see the desk."""
    at = datetime.strptime(f"{a['appt_date']} {a['appt_time'][:5]}", "%Y-%m-%d %H:%M")
    now = datetime.now()
    if now < at - timedelta(minutes=EARLY_MIN):
        return "Too early: check in from 60 minutes before your appointment."
    if now > at + timedelta(minutes=LATE_MIN):
        return "You are late for this appointment: please see the reception desk."
    return None


@bp.route("/identify", methods=("POST",))
@requires("kiosk", "view")
def identify():
    st = _state()
    if not st:
        return redirect(url_for("kiosk.home"))
    if st.get("paused_until") and datetime.now() < datetime.fromisoformat(st["paused_until"]):
        flash("Too many tries: please wait 2 minutes or see the reception desk.", "error")
        return redirect(url_for("kiosk.home"))
    ident = "".join((request.form.get("identifier") or "").split()).upper()
    dob = (request.form.get("date_of_birth") or "").strip()
    db = get_db()
    p = None
    if ident and dob:
        p = db.execute("""SELECT * FROM patients p WHERE p.deleted = 0 AND substr(p.date_of_birth, 1, 10) = ?
                          AND (upper(p.mrn) = ? OR EXISTS (SELECT 1 FROM patient_documents d WHERE d.patient_id = p.id AND d.deleted = 0
                               AND REPLACE(REPLACE(UPPER(TRIM(d.doc_value)), ' ', ''), '-', '') = ?))""", (dob, ident, ident)).fetchone()
    if p is None:
        st["tries"] = st.get("tries", 0) + 1
        if st["tries"] >= MAX_TRIES:
            st["paused_until"] = (datetime.now() + timedelta(minutes=PAUSE_MIN)).isoformat(timespec="seconds")
            st["tries"] = 0
        st.pop("pid", None)
        _save(st)
        audit("kiosk_identify_failed", "kiosk", None)
        db.commit()
        flash("We couldn't find you with these details: check them or see the reception desk.", "error")
        return redirect(url_for("kiosk.home"))
    st.update(pid=p["id"], at=datetime.now().isoformat(timespec="seconds"), tries=0)
    st.pop("paused_until", None)
    _save(st)
    return redirect(url_for("kiosk.home"))


@bp.route("/reset", methods=("POST",))
@requires("kiosk", "view")
def reset():
    st = _state()
    for k in ("pid", "at", "token_eid"):
        st.pop(k, None)
    _save(st)
    return redirect(url_for("kiosk.home"))


@bp.route("/checkin/<int:aid>", methods=("POST",))
@requires("kiosk", "view")
def checkin(aid):
    from .encounter_types import offered, suggest
    from .encounters import create_encounter, patient_insurance, read_form, suggested_visit_types
    db = get_db()
    st = _state()
    p = _patient(st)
    a = db.execute("SELECT * FROM appointments WHERE id = ?", (aid,)).fetchone()
    if p is None or a is None or a["patient_id"] != p["id"] or a["appt_date"] != date.today().isoformat() or a["status"] != "Scheduled":
        flash("Please identify yourself again.", "error")
        return redirect(url_for("kiosk.home"))
    why = window(a)
    if why:
        flash(why, "error")
        return redirect(url_for("kiosk.home"))
    form = {"doctor_id": a["doctor_id"], "referral_source": "Self", "payer_type": "Self pay", "chief_complaint": a["reason"] or ""}
    follow_up = a["doctor_id"] in suggested_visit_types(db, p["id"])
    form["encounter_type_id"] = suggest(offered(db, a["doctor_id"]).get(a["doctor_id"], []), follow_up)
    ins = patient_insurance(db, p["id"])
    if ins and ins[0]["eligibility_status"] != "Ineligible":
        form.update(payer_type="Insurance", insurance_id=ins[0]["id"])
    try:
        data, errors = read_form(MultiDict({k: v for k, v in form.items() if v is not None}), db, p["id"], fixed_doctor=a["doctor_id"])
        for k in ("_couple", "_elig_reason", "_share_category"):
            data.pop(k, None)
        if errors:
            raise RuleError(errors[0])
        eid = create_encounter(db, p["id"], data, a)
    except RuleError as e:
        db.rollback()
        audit("kiosk_refused", "appointment", aid, str(e))
        db.commit()
        flash("We can't check you in here: please see the reception desk.", "error")
        return redirect(url_for("kiosk.home"))
    audit("kiosk_checkin", "appointment", aid, f"encounter {eid}")
    db.commit()
    st["token_eid"] = eid
    st.pop("pid", None)
    _save(st)
    return redirect(url_for("kiosk.token"))


@bp.route("/token")
@requires("kiosk", "view")
def token():
    st = _state()
    eid = st.get("token_eid")
    if not eid:
        return redirect(url_for("kiosk.home"))
    db = get_db()
    e = db.execute("""SELECT e.*, p.full_name, d.full_name AS doctor_name FROM encounters e JOIN patients p ON p.id = e.patient_id
                      JOIN doctors d ON d.id = e.doctor_id WHERE e.id = ?""", (eid,)).fetchone()
    b = db.execute("""SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Consultation' AND status != 'Cancelled'""", (eid,)).fetchone()
    due = 0.0
    if b:
        paid = db.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ?", (b["id"],)).fetchone()[0]
        due = round((b["net"] if e["payer_type"] != "Insurance" else (b["patient_share"] or 0)) - paid, 2)
    st.pop("token_eid", None)
    _save(st)
    return render_template("kiosk/token.html", e=e, due=max(due, 0))


@bp.route("/exit", methods=("POST",))
@requires("kiosk", "view")
def exit():
    from werkzeug.security import check_password_hash
    db = get_db()
    st = _state()
    u = db.execute("SELECT * FROM users WHERE id = ?", (st.get("by"),)).fetchone() if st else None
    pw = request.form.get("password") or ""
    if u is None or u["id"] != g.user["id"] or not check_password_hash(u["password_hash"], pw):
        audit("kiosk_exit_refused", "kiosk", None)
        db.commit()
        flash("Only the staff member who started the kiosk can end it, with their password.", "error")
        return redirect(url_for("kiosk.home"))
    session.pop("kiosk", None)
    audit("kiosk_end", "kiosk", None)
    db.commit()
    flash("Kiosk mode ended.", "success")
    return redirect(url_for("dashboard.index"))
