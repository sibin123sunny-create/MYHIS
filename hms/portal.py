"""Patient portal (P-1 … P-6): the hospital's own patients see and manage their care on the web and on a phone.

Saudi alignment: national identity sign-in is Nafath (needs the hospital's Nafath agreement) – until then an account is
opened with a one-time activation code the front desk hands to the patient after checking the ID in person
(`portal_settings.identity_mode`). Online card / mada / Apple Pay / STC Pay payment needs a payment-gateway agreement:
the portal creates a payment link (`payment_links`) that the cashier confirms. Results are released after a delay and
sensitive sections (histopathology / cytology by default) are held until the doctor discusses them (CBAHI / MOH
practice); every view is audited (PDPL), and the privacy notice is accepted at activation.

The portal has its own sign-in (session["portal"]), separate from staff logins and staff menus: its endpoints are
public to the staff access check (`modules.PUBLIC_ENDPOINTS`) and each one checks the portal session itself.
"""
import secrets
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import audit, get_db
from .modules import requires

bp = Blueprint("portal", __name__, url_prefix="/portal")
admin_bp = Blueprint("portaladmin", __name__, url_prefix="/front-office/portal")

CODE_HOURS = 72
MAX_FAILS, LOCK_MINUTES, IDLE_MINUTES = 5, 15, 15
PROXY_AGE = 18
CHANNELS = ("mada", "Apple Pay", "STC Pay")
PORTAL_ENDPOINTS = {"portal.login", "portal.activate", "portal.logout", "portal.home", "portal.appointments",
                    "portal.book", "portal.cancel", "portal.results", "portal.medications", "portal.bills", "portal.pay",
                    "portal.profile", "portal.switch"}


def settings(db):
    r = db.execute("SELECT * FROM portal_settings WHERE id = 1").fetchone()
    return r or {"result_delay_hours": 24, "hold_subcategories": "Histopathology, Cytology", "allow_booking": 1,
                 "identity_mode": "Activation code"}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _age(dob):
    try:
        b = date.fromisoformat(dob[:10])
    except (TypeError, ValueError):
        return None
    t = date.today()
    return t.year - b.year - ((t.month, t.day) < (b.month, b.day))


# ---------------- staff side: activation codes and accounts ----------------

@admin_bp.route("/", methods=("GET", "POST"))
@requires("portal_admin", "view")
def admin():
    db = get_db()
    code = None
    if request.method == "POST":
        from .modules import require
        require("portal_admin", "create")
        p = db.execute("SELECT * FROM patients WHERE mrn = ? AND deleted = 0", ((request.form.get("mrn") or "").strip(),)).fetchone()
        if p is None:
            flash("No patient has that MRN.", "error")
        elif p["patient_status"] == "Deceased":
            flash("A deceased patient's record can't get a portal account.", "error")
        elif not request.form.get("id_checked"):
            flash("Check the patient's ID document in person before giving the code.", "error")
        else:
            code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
            db.execute("UPDATE portal_activation_codes SET used_at = ? WHERE patient_id = ? AND used_at IS NULL", (_now(), p["id"]))
            cid = db.execute("""INSERT INTO portal_activation_codes (patient_id, code_hash, expires_at, created_by)
                                VALUES (?, ?, datetime('now', 'localtime', ?), ?)""",
                             (p["id"], generate_password_hash(code), f"+{CODE_HOURS} hours", g.user["id"])).lastrowid
            audit("issue_code", "portal_account", cid, f"patient {p['id']}")
            db.commit()
            code = {"code": code, "mrn": p["mrn"], "name": p["full_name"]}   # shown once on this page, never flashed
    accounts = db.execute("""SELECT a.*, p.mrn, p.full_name FROM portal_accounts a JOIN patients p ON p.id = a.patient_id
                             ORDER BY a.id DESC LIMIT 300""").fetchall()
    return render_template("portal/admin.html", accounts=accounts, code=code, st=settings(db), hours=CODE_HOURS)


@admin_bp.route("/<int:aid>/status", methods=("POST",))
@requires("portal_admin", "edit")
def admin_status(aid):
    db = get_db()
    new = request.form.get("status")
    reason = " ".join((request.form.get("reason") or "").split())[:200]
    if new not in ("Active", "Locked", "Closed") or not reason:
        flash("Choose the status and give the reason.", "error")
    else:
        db.execute("UPDATE portal_accounts SET status = ?, failed_count = 0, locked_until = NULL WHERE id = ?", (new, aid))
        audit("status", "portal_account", aid, f"{new}: {reason}")
        db.commit()
        flash("Portal account updated.", "success")
    return redirect(url_for("portaladmin.admin"))


@admin_bp.route("/settings", methods=("POST",))
@requires("portal_admin", "edit")
def admin_settings():
    db = get_db()
    hours = request.form.get("result_delay_hours", type=int)
    if hours is None or not 0 <= hours <= 720:
        flash("The result release delay must be 0 to 720 hours.", "error")
    else:
        hold = ", ".join(x.strip() for x in (request.form.get("hold_subcategories") or "").split(",") if x.strip())[:300]
        db.execute("UPDATE portal_settings SET result_delay_hours = ?, hold_subcategories = ?, allow_booking = ? WHERE id = 1",
                   (hours, hold, 1 if request.form.get("allow_booking") else 0))
        audit("edit", "portal_settings", 1, f"{hours} h; hold {hold}")
        db.commit()
        flash("Portal settings saved.", "success")
    return redirect(url_for("portaladmin.admin"))


# ---------------- portal session ----------------

def _account(db):
    """The signed-in portal account (idle timeout), or None."""
    s = session.get("portal")
    if not s:
        return None
    try:
        seen = datetime.fromisoformat(s.get("seen", ""))
    except ValueError:
        seen = datetime.min
    if datetime.now() - seen > timedelta(minutes=IDLE_MINUTES):
        session.pop("portal", None)
        return None
    acc = db.execute("SELECT * FROM portal_accounts WHERE id = ? AND status = 'Active'", (s.get("aid"),)).fetchone()
    if acc is None:
        session.pop("portal", None)
        return None
    s["seen"] = datetime.now().isoformat(timespec="seconds")
    session["portal"] = s
    return acc


def place(db):
    """(facility,) that new rows of this portal request belong to (E2 rule 10): of the booking, bill or visit it is about; for a new
    booking the hospital chosen from the open ones; else where the patient was last. Called before the sign-in is checked, so it only decides
    where, never whether."""
    s = session.get("portal") or {}
    acc = db.execute("SELECT patient_id FROM portal_accounts WHERE id = ?", (s.get("aid"),)).fetchone()
    if acc is None:
        return None
    pid, args = s.get("act_as") or acc["patient_id"], request.view_args or {}
    for table, rid in (("appointments", args.get("aid")), ("bills", args.get("bid")), ("encounters", request.form.get("encounter_id", type=int))):
        if rid:
            return db.execute(f"SELECT facility_id FROM {table} WHERE id = ? AND patient_id = ?", (rid, pid)).fetchone()
    if request.blueprint == "portalpd":
        r = db.execute("SELECT facility_id FROM dialysis_patients WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        if r:
            return r
    wanted = request.values.get("hospital", type=int) if request.endpoint == "portal.book" else None
    return (db.execute("SELECT id FROM facilities WHERE id = ? AND active = 1", (wanted,)).fetchone()
            or db.execute("""SELECT f.id FROM encounters e JOIN facilities f ON f.id = e.facility_id AND f.active = 1
                             WHERE e.patient_id = ? ORDER BY e.encounter_at DESC, e.id DESC LIMIT 1""", (pid,)).fetchone()
            or db.execute("SELECT MIN(id) FROM facilities WHERE active = 1").fetchone())


def proxies(db, pid):
    """The account holder's own children under 18 linked on the family record (parent ↔ Son / Daughter)."""
    from .frontdesk import family
    out = []
    for f in family(db, pid):
        if f["relation"] in ("Son", "Daughter"):
            o = f["link"]
            age = _age(o["date_of_birth"])
            if age is not None and age < PROXY_AGE and not o["restricted"]:
                out.append({"id": o["oid"], "name": o["full_name"], "mrn": o["mrn"], "age": age})
    return out


def portal_required(view):
    from functools import wraps

    @wraps(view)
    def wrapped(*a, **kw):
        db = get_db()
        acc = _account(db)
        if acc is None:
            flash("Please sign in to the patient portal.", "info")
            return redirect(url_for("portal.login"))
        g.portal_account = acc
        allowed = {acc["patient_id"]} | {p["id"] for p in proxies(db, acc["patient_id"])}
        acting = session["portal"].get("act_as") or acc["patient_id"]
        if acting not in allowed:                     # a child turned 18, or the link was removed
            acting = acc["patient_id"]
            s = session["portal"]
            s["act_as"] = acting
            session["portal"] = s
        g.portal_pid = acting
        g.portal_patient = db.execute("SELECT * FROM patients WHERE id = ?", (acting,)).fetchone()
        g.portal_proxies = proxies(db, acc["patient_id"])
        return view(*a, **kw)
    return wrapped


def _log(what, entity_id=None):
    audit(f"portal_{what}", "patient", g.portal_pid, f"portal account {g.portal_account['id']}")


@bp.route("/login", methods=("GET", "POST"))
def login():
    db = get_db()
    if request.method == "POST":
        login_id = (request.form.get("login_id") or "").strip().upper()
        pw = request.form.get("password") or ""
        acc = db.execute("""SELECT a.* FROM portal_accounts a JOIN patients p ON p.id = a.patient_id
                            WHERE upper(p.mrn) = ? OR a.login_id = ?""", (login_id, login_id)).fetchone()
        if acc and acc["locked_until"] and acc["locked_until"] > _now():
            flash(f"Too many failed attempts. Try again after {acc['locked_until'][11:16]}.", "error")
        elif acc is None or acc["status"] != "Active" or not check_password_hash(acc["password_hash"], pw):
            if acc is not None:
                fails = (acc["failed_count"] or 0) + 1
                until = (datetime.now() + timedelta(minutes=LOCK_MINUTES)).strftime("%Y-%m-%d %H:%M:%S") if fails >= MAX_FAILS else None
                db.execute("UPDATE portal_accounts SET failed_count = ?, locked_until = ? WHERE id = ?", (0 if until else fails, until, acc["id"]))
                audit("portal_login_failed", "portal_account", acc["id"])
                db.commit()
            flash("Incorrect sign-in details.", "error")
        else:
            session["portal"] = {"aid": acc["id"], "act_as": acc["patient_id"], "seen": datetime.now().isoformat(timespec="seconds")}
            db.execute("UPDATE portal_accounts SET failed_count = 0, locked_until = NULL, last_login_at = ? WHERE id = ?", (_now(), acc["id"]))
            audit("portal_login", "portal_account", acc["id"])
            db.commit()
            return redirect(url_for("portal.home"))
    return render_template("portal/login.html", st=settings(db))


@bp.route("/activate", methods=("GET", "POST"))
def activate():
    """Open an account: MRN + date of birth + the front desk's one-time code, a password, the privacy notice."""
    db = get_db()
    notice = db.execute("SELECT * FROM privacy_notices WHERE active = 1 ORDER BY version DESC LIMIT 1").fetchone()
    if request.method == "POST":
        from .auth import password_problem
        f = request.form
        mrn = (f.get("mrn") or "").strip().upper()
        p = db.execute("SELECT * FROM patients WHERE upper(mrn) = ? AND deleted = 0", (mrn,)).fetchone()
        codes = db.execute("""SELECT * FROM portal_activation_codes WHERE patient_id = ? AND used_at IS NULL
                              AND expires_at > datetime('now', 'localtime')""", (p["id"] if p else -1,)).fetchall()
        code = next((c for c in codes if check_password_hash(c["code_hash"], (f.get("code") or "").strip().upper())), None)
        problems = []
        if p is None or code is None or (p["date_of_birth"] or "")[:10] != (f.get("date_of_birth") or "").strip():
            problems.append("The MRN, date of birth and activation code don't match, or the code has expired. Ask the front desk for a new code.")
        elif db.execute("SELECT 1 FROM portal_accounts WHERE patient_id = ? AND status != 'Closed'", (p["id"],)).fetchone():
            problems.append("This patient already has a portal account. Sign in, or ask the front desk to reset it.")
        if not problems:
            pp = password_problem(f.get("password") or "", mrn)
            if pp:
                problems.append(pp)
            elif f.get("password") != f.get("confirm_password"):
                problems.append("The passwords don't match.")
        if notice and not f.get("accept_privacy"):
            problems.append("Read and accept the privacy notice.")
        if problems:
            for m in problems:
                flash(m, "error")
        else:
            db.execute("DELETE FROM portal_accounts WHERE patient_id = ? AND status = 'Closed'", (p["id"],))
            aid = db.execute("""INSERT INTO portal_accounts (patient_id, login_id, password_hash, identity_method, privacy_notice_id, accepted_at)
                                VALUES (?, ?, ?, 'Activation code', ?, ?)""",
                             (p["id"], mrn, generate_password_hash(f["password"]), notice["id"] if notice else None, _now())).lastrowid
            db.execute("UPDATE portal_activation_codes SET used_at = ? WHERE id = ?", (_now(), code["id"]))
            audit("portal_activate", "portal_account", aid, f"patient {p['id']}")
            db.commit()
            flash("Your portal account is ready. Sign in.", "success")
            return redirect(url_for("portal.login"))
    return render_template("portal/activate.html", notice=notice)


@bp.route("/logout", methods=("POST",))
def logout():
    session.pop("portal", None)
    flash("You have signed out of the portal.", "success")
    return redirect(url_for("portal.login"))


@bp.route("/switch", methods=("POST",))
@portal_required
def switch():
    pid = request.form.get("pid", type=int)
    allowed = {g.portal_account["patient_id"]} | {p["id"] for p in g.portal_proxies}
    if pid not in allowed:
        abort(403)
    s = session["portal"]
    s["act_as"] = pid
    session["portal"] = s
    audit("portal_switch", "patient", pid, f"portal account {g.portal_account['id']}")
    get_db().commit()
    return redirect(url_for("portal.home"))


@bp.route("/")
@portal_required
def home():
    db = get_db()
    nxt = db.execute("""SELECT a.*, d.full_name AS doctor_name FROM appointments a JOIN doctors d ON d.id = a.doctor_id
                        WHERE a.patient_id = ? AND a.status = 'Scheduled' AND a.appt_date >= date('now', 'localtime')
                        ORDER BY a.appt_date, a.appt_time LIMIT 3""", (g.portal_pid,)).fetchall()
    due = db.execute("SELECT COALESCE(SUM(net - paid), 0) FROM bills WHERE patient_id = ? AND status != 'Cancelled' AND net > paid AND payer_type = 'Self pay'",
                     (g.portal_pid,)).fetchone()[0]
    return render_template("portal/home.html", nxt=nxt, due=due, results=len(released_results(db, g.portal_pid)))


# ---------------- P-2 appointments ----------------

@bp.route("/appointments")
@portal_required
def appointments():
    db = get_db()
    rows = db.execute("""SELECT a.*, d.full_name AS doctor_name FROM appointments a JOIN doctors d ON d.id = a.doctor_id
                         WHERE a.patient_id = ? ORDER BY a.appt_date DESC, a.appt_time DESC LIMIT 100""", (g.portal_pid,)).fetchall()
    from .frontdesk import no_show_block
    until, _n = no_show_block(db, g.portal_pid)
    _log("view_appointments")
    db.commit()
    return render_template("portal/appointments.html", rows=rows, today=date.today().isoformat(), blocked_until=until)


@bp.route("/appointments/book", methods=("GET", "POST"))
@portal_required
def book():
    db = get_db()
    st = settings(db)
    if not st["allow_booking"]:
        flash("Online booking is not open. Call the hospital to book.", "error")
        return redirect(url_for("portal.appointments"))
    from .frontdesk import booking_problems, slot_table
    doctors = db.execute("""SELECT d.id, d.full_name, d.specialization FROM doctors d WHERE d.active = 1 ORDER BY d.full_name""").fetchall()
    did = request.values.get("doctor_id", type=int)
    day = (request.values.get("appt_date") or "").strip()
    slots = sorted(slot_table(did, day)) if did and day else []
    if request.method == "POST":
        hhmm = (request.form.get("appt_time") or "").strip()
        reason = " ".join((request.form.get("reason") or "").split())[:200] or None
        problems = booking_problems(db, g.portal_pid, did, day, hhmm, telemedicine=bool(request.form.get("telemedicine"))) if did and day and hhmm \
            else ["Choose the doctor, the date and a time."]
        if not problems:
            from .identity import licence_problem
            lp = licence_problem(db, did, day)
            if lp:
                problems.append(lp)
        if problems:
            for m in problems:
                flash(m, "error")
        else:
            aid = db.execute("""INSERT INTO appointments (patient_id, doctor_id, appt_date, appt_time, reason, telemedicine)
                                VALUES (?, ?, ?, ?, ?, ?)""", (g.portal_pid, did, day, hhmm, reason,
                                                              1 if request.form.get("telemedicine") else 0)).lastrowid
            audit("portal_book", "appointment", aid, f"portal account {g.portal_account['id']}")
            db.commit()
            flash("Appointment booked.", "success")
            return redirect(url_for("portal.appointments"))
    hospitals = db.execute("SELECT id, name, name_ar FROM facilities WHERE active = 1 AND kind != 'Warehouse' ORDER BY name").fetchall()
    return render_template("portal/book.html", doctors=doctors, did=did, day=day, slots=slots, today=date.today().isoformat(),
                           hospitals=hospitals if g.get("several_facilities") else [], hospital=(g.get("facility") or {}).get("id"))


@bp.route("/appointments/<int:aid>/cancel", methods=("POST",))
@portal_required
def cancel(aid):
    db = get_db()
    a = db.execute("SELECT * FROM appointments WHERE id = ? AND patient_id = ?", (aid, g.portal_pid)).fetchone()
    if a is None:
        abort(404)
    when = datetime.strptime(f"{a['appt_date']} {a['appt_time']}", "%Y-%m-%d %H:%M")
    if a["status"] != "Scheduled" or when <= datetime.now():
        flash("Only a future scheduled appointment can be cancelled here.", "error")
        return redirect(url_for("portal.appointments"))
    from .frontdesk import cancel_kind
    late = cancel_kind(db, a)
    db.execute("""UPDATE appointments SET status = 'Cancelled', cancel_source = 'Patient', late_cancel = ?, cancelled_at = ?,
                  cancel_reason = 'Cancelled by the patient in the portal' WHERE id = ?""", (late, _now(), aid))
    audit("portal_cancel", "appointment", aid, f"portal account {g.portal_account['id']}{' late' if late else ''}")
    db.commit()
    flash("Appointment cancelled. Cancelling this close to the time counts as a late cancellation." if late else "Appointment cancelled.",
          "warning" if late else "success")
    return redirect(url_for("portal.appointments"))


# ---------------- P-3 results ----------------

def released_results(db, pid):
    """Authorised results past the release delay, sensitive sub-categories held for the doctor."""
    st = settings(db)
    held = {x.strip().lower() for x in (st["hold_subcategories"] or "").split(",") if x.strip()}
    rows = db.execute("""SELECT r.*, o.service_name, o.subcategory_name, o.ordered_at FROM diag_results r
                         JOIN service_orders o ON o.id = r.order_id
                         WHERE o.patient_id = ? AND r.status = 'Authorised' AND r.authorised_at IS NOT NULL
                         AND r.authorised_at <= datetime('now', 'localtime', ?) ORDER BY r.authorised_at DESC LIMIT 200""",
                      (pid, f"-{int(st['result_delay_hours'])} hours")).fetchall()
    return [r for r in rows if (r["subcategory_name"] or "").lower() not in held]


@bp.route("/results")
@portal_required
def results():
    db = get_db()
    rows = released_results(db, g.portal_pid)
    values = {r["id"]: db.execute("SELECT * FROM diag_result_values WHERE result_id = ? ORDER BY sort_order, id", (r["id"],)).fetchall()
              for r in rows}
    _log("view_results")
    db.commit()
    return render_template("portal/results.html", rows=rows, values=values, st=settings(db))


# ---------------- P-4 medicines ----------------

@bp.route("/medications")
@portal_required
def medications():
    db = get_db()
    rows = db.execute("""SELECT m.* FROM medications m WHERE m.patient_id = ? AND m.status = 'Active'
                         ORDER BY m.created_at DESC LIMIT 100""", (g.portal_pid,)).fetchall()
    _log("view_medications")
    db.commit()
    return render_template("portal/medications.html", rows=rows)


# ---------------- P-5 bills and payment links ----------------

@bp.route("/bills")
@portal_required
def bills():
    db = get_db()
    rows = db.execute("""SELECT b.*, (SELECT l.link_no FROM payment_links l WHERE l.bill_id = b.id AND l.status = 'Pending' LIMIT 1) AS pending_link
                         FROM bills b WHERE b.patient_id = ? AND b.status != 'Cancelled' ORDER BY b.bill_at DESC LIMIT 100""",
                      (g.portal_pid,)).fetchall()
    _log("view_bills")
    db.commit()
    return render_template("portal/bills.html", rows=rows, channels=CHANNELS)


@bp.route("/bills/<int:bid>/pay", methods=("POST",))
@portal_required
def pay(bid):
    db = get_db()
    b = db.execute("SELECT * FROM bills WHERE id = ? AND patient_id = ?", (bid, g.portal_pid)).fetchone()
    if b is None:
        abort(404)
    channel = request.form.get("channel")
    due = round((b["net"] or 0) - (b["paid"] or 0), 2)
    if b["status"] == "Cancelled" or due <= 0:
        flash("Nothing is due on this bill.", "error")
    elif b["payer_type"] != "Self pay":
        flash("Insurance and company bills are settled with the payer; pay your share at the hospital.", "error")
    elif channel not in CHANNELS:
        flash("Choose how to pay.", "error")
    elif db.execute("SELECT 1 FROM payment_links WHERE bill_id = ? AND status = 'Pending'", (bid,)).fetchone():
        flash("A payment request for this bill is already waiting.", "error")
    else:
        from .diagnostics import next_no
        lid = db.execute("""INSERT INTO payment_links (link_no, bill_id, amount, channel, phone, text)
                            VALUES (?, ?, ?, ?, ?, ?)""", (next_no(db, "payment_links", "link_no", "PL"), bid, due, channel,
                                                          g.portal_patient["phone"], "Requested in the patient portal")).lastrowid
        audit("portal_pay_request", "payment_link", lid, f"{due:.2f} {channel} portal account {g.portal_account['id']}")
        db.commit()
        flash("Payment request sent. Online payment opens once the hospital's payment gateway is connected; the cashier confirms it.", "success")
    return redirect(url_for("portal.bills"))


# ---------------- P-6 profile ----------------

@bp.route("/profile", methods=("GET", "POST"))
@portal_required
def profile():
    db = get_db()
    acc = g.portal_account
    if request.method == "POST":
        from .auth import password_problem
        f = request.form
        if not check_password_hash(acc["password_hash"], f.get("current_password") or ""):
            flash("The current password is wrong.", "error")
        else:
            pp = password_problem(f.get("new_password") or "", acc["login_id"] or "")
            if pp or f.get("new_password") != f.get("confirm_password"):
                flash(pp or "The passwords don't match.", "error")
            else:
                db.execute("UPDATE portal_accounts SET password_hash = ? WHERE id = ?", (generate_password_hash(f["new_password"]), acc["id"]))
                audit("portal_password", "portal_account", acc["id"])
                db.commit()
                flash("Password changed.", "success")
        return redirect(url_for("portal.profile"))
    _log("view_profile")
    db.commit()
    return render_template("portal/profile.html", p=g.portal_patient, acc=acc)
