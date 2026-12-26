import functools
import hashlib
import math
import secrets
import time
from urllib.parse import urlsplit

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import audit, get_db
from .errors import json_endpoint

bp = Blueprint("auth", __name__)
_DUMMY_HASH = generate_password_hash("not-a-real-password")


def _password_ok(user, password):
    """Check the password; for an unknown username a dummy hash is checked anyway, so the response takes as long
    and doesn't tell which usernames exist."""
    if user is None or not user["password_hash"]:
        check_password_hash(_DUMMY_HASH, password)
        return False
    return check_password_hash(user["password_hash"], password)


@bp.before_app_request
def load_user():
    uid = session.get("user_id")
    g.user = None
    if uid is not None:
        g.user = get_db().execute(
            "SELECT * FROM users WHERE id = ? AND active = 1 AND can_login = 1", (uid,)
        ).fetchone()
        # the session ends when the user is deactivated or the password / two-step key changes (e.g. an admin reset),
        # or when its server-side record has ended (signed out, idle timeout, 8 hours since sign-in)
        if g.user is None or session.get("pw") != user_stamp(g.user) or not session_alive(get_db(), session.get("sid"), uid):
            g.user = None
            session.clear()
        elif request.endpoint != "static":
            from .security import idle_minutes
            now, last = time.time(), session.get("last_seen")
            limit = idle_minutes(get_db()) * 60
            if last and now - last > limit:  # idle timeout (NCA ECC): sign out, come back to this page after
                audit("idle_logout", "user", g.user["id"])
                get_db().commit()
                code = g.user["language"]
                end_session(get_db(), session.get("sid"), "idle")
                get_db().commit()
                g.user = None
                session.clear()
                session["lang"] = code
                flash(f"You were signed out after {limit // 60} minutes without activity. Sign in again.", "warning")
            elif not request.args.get("auto"):  # automatic reloads (ER board) are not activity
                session["last_seen"] = now


def session_alive(db, sid, uid):
    """True while the session's server record is open and younger than the session lifetime; refreshes last_seen
    at most once a minute."""
    if not sid:
        return False
    row = db.execute("""SELECT id, created_at, last_seen FROM user_sessions WHERE sid = ? AND user_id = ? AND ended_at IS NULL""",
                     (sid, uid)).fetchone()
    if row is None:
        return False
    from datetime import datetime, timedelta
    from flask import current_app
    now = datetime.now()
    life = current_app.config.get("PERMANENT_SESSION_LIFETIME") or 8 * 3600
    life = life.total_seconds() if hasattr(life, "total_seconds") else life
    if now - datetime.strptime(row["created_at"][:19], "%Y-%m-%d %H:%M:%S") > timedelta(seconds=life):
        end_session(db, sid, "expired")
        db.commit()
        return False
    if not row["last_seen"] or now - datetime.strptime(row["last_seen"][:19], "%Y-%m-%d %H:%M:%S") > timedelta(seconds=60):
        db.execute("UPDATE user_sessions SET last_seen = datetime('now', 'localtime') WHERE id = ?", (row["id"],))
        if request.method != "POST":  # a POST holds its BEGIN IMMEDIATE transaction: the view's commit saves this
            db.commit()
    return True


TAB_KEYS_KEPT = 30


def add_tab():
    """A new tab key for the tab that just signed in: kept in the session (the signed cookie) and handed to the page
    once (`take_new_tab`), which stores it in that tab only (sessionStorage, static/tab_guard.js)."""
    tok = secrets.token_urlsafe(24)
    session["tabs"] = (session.get("tabs") or [])[-(TAB_KEYS_KEPT - 1):] + [tok]
    session["tab_new"] = tok
    return tok


def take_new_tab():
    """The key for the page that is being rendered right after sign-in (once)."""
    return session.pop("tab_new", None) or ""


def tab_ok(tok):
    return bool(tok) and tok in (session.get("tabs") or [])


def end_session(db, sid, reason):
    if sid:
        db.execute("""UPDATE user_sessions SET ended_at = datetime('now', 'localtime'), ended_reason = ?
                      WHERE sid = ? AND ended_at IS NULL""", (reason, sid))


def password_stamp(password_hash):
    """A short fingerprint of the stored hash, kept in the session to notice password changes."""
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:16]


def user_stamp(user):
    """The session stamp: password hash and two-step key (enrolling, or an admin reset, ends the other sessions)."""
    secret = user["mfa_secret"] if "mfa_secret" in user.keys() else None
    return password_stamp((user["password_hash"] or "") + "|" + (secret or ""))


def safe_path(url, default=""):
    """url if it is a path on this site, else default. Rejects other hosts, schemes, protocol-relative
    "//host", any backslash (browsers read "/" + backslash + "host" as another host) and control characters
    (open-redirect guard)."""
    url = (url or "").strip()
    if not url.startswith("/") or url.startswith("//") or "\\" in url or any(ord(c) < 32 for c in url):
        return default
    parts = urlsplit(url)
    return default if parts.scheme or parts.netloc else url


def password_problem(password, username=""):
    """Why a new password is not acceptable, or None (ARCHITECTURE.md 7.1: at least 10 characters,
    not containing the username)."""
    if len(password) < 10:
        return "The password must be at least 10 characters."
    if username and len(username) >= 3 and username.lower() in password.lower():
        return "The password must not contain the username."
    return None


def login_required(view):
    @functools.wraps(view)
    def wrapped(**kwargs):
        if g.user is None:
            from .errors import signed_out_response
            return signed_out_response()
        return view(**kwargs)
    return wrapped


def _cfg(key, default):
    return current_app.config.get(key, default)


def whole_minutes(left):
    """Minutes left, rounded up, at least 1. Julian day arithmetic gives 15.0000004 for exactly 15 minutes,
    which must not become 16."""
    return max(1, math.ceil(round(left, 3)))


def locked_minutes(db, username, ip):
    """Minutes left of a sign-in lockout, or 0. A username is locked after LOGIN_MAX_FAILURES failures
    (since its last successful sign-in) within LOGIN_LOCK_MINUTES; an address after LOGIN_MAX_IP_FAILURES.
    The lock ends LOGIN_LOCK_MINUTES after the last failure. Unknown usernames are treated the same,
    so the message doesn't reveal which accounts exist."""
    window = int(_cfg("LOGIN_LOCK_MINUTES", 15))
    since = f"-{window} minutes"
    checks = (
        ("""SELECT COUNT(*) n, MAX(at) last FROM login_attempts
            WHERE lower(username) = lower(?) AND ok = 0 AND at > datetime('now', 'localtime', ?)
              AND at > COALESCE((SELECT MAX(at) FROM login_attempts
                                 WHERE lower(username) = lower(?) AND ok = 1), '')""",
         (username, since, username), int(_cfg("LOGIN_MAX_FAILURES", 5))),
        ("""SELECT COUNT(*) n, MAX(at) last FROM login_attempts
            WHERE ip = ? AND ok = 0 AND at > datetime('now', 'localtime', ?)""",
         (ip, since), int(_cfg("LOGIN_MAX_IP_FAILURES", 20))),
    )
    wait = 0
    for sql, args, limit in checks:
        row = db.execute(sql, args).fetchone()
        if row["n"] >= limit:
            left = db.execute("SELECT (julianday(?, ?) - julianday('now', 'localtime')) * 1440",
                              (row["last"], f"+{window} minutes")).fetchone()[0]
            wait = max(wait, whole_minutes(left))
    return wait


def record_attempt(db, username, ip, ok):
    db.execute("INSERT INTO login_attempts (username, ip, ok) VALUES (?, ?, ?)", (username[:150], ip, 1 if ok else 0))
    db.execute("DELETE FROM login_attempts WHERE at < datetime('now', 'localtime', '-30 days')")


def clear_failures(db, username):
    """Unlock a username (an administrator set a new password)."""
    db.execute("DELETE FROM login_attempts WHERE lower(username) = lower(?) AND ok = 0", (username,))


def landing_page(user):
    """Where a sign-in goes without `next`: a nurse with assigned patients starts on My Patients."""
    from .modules import can
    from .nursing_shift import has_patients
    if can("nursing_my") and has_patients(get_db(), user["id"]):
        return url_for("wardnursing.my_patients")
    return url_for("dashboard.index")


@bp.route("/login", methods=("GET", "POST"))
def login():
    # ?tab=1: a tab without its tab key (new / duplicated / pasted address) signs in again, even though the browser is
    # still signed in
    if g.user is not None and request.method == "GET" and not request.args.get("tab"):
        return redirect(url_for("dashboard.index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        db = get_db()
        ip = request.remote_addr or ""
        wait = locked_minutes(db, username, ip)
        user = db.execute(
            "SELECT * FROM users WHERE username = ? AND active = 1 AND can_login = 1", (username,)
        ).fetchone()
        if wait:
            flash(f"Too many failed sign-in attempts. Try again in {wait} minute{'s' if wait != 1 else ''}.", "error")
        elif not _password_ok(user, password):
            record_attempt(db, username, ip, False)
            audit("login_failed", "user", user["id"] if user else None)
            db.commit()
            flash("Incorrect username or password.", "error")
        else:
            from .security import mfa_required
            nxt = safe_path(request.args.get("next"), "")
            if g.user is not None and session.get("user_id") == user["id"]:
                # the same user signing in again in another tab: this tab gets its own key, the other tabs stay
                record_attempt(db, username, ip, True)
                add_tab()
                audit("tab_signin", "user", user["id"])
                db.commit()
                return redirect(safe_path(nxt, landing_page(user)))
            if user["mfa_secret"] or mfa_required(db, user):
                # password right: the second step (or enrolment) comes next; no session yet
                csrf, chosen = session.get("_csrf"), session.get("lang_chosen")
                code = session.get("lang") if chosen else user["language"]
                session.clear()
                if csrf:
                    session["_csrf"] = csrf
                session["lang"] = code  # the verify page in the chosen (or the user's) language
                if chosen:
                    session["lang_chosen"] = True  # still adopted at start_session
                session["mfa_pending"] = {"uid": user["id"], "at": time.time(), "next": nxt}
                audit("login_password_ok", "user", user["id"])
                db.commit()
                return redirect(url_for("auth.mfa"))
            record_attempt(db, username, ip, True)
            return start_session(db, user, nxt)
    return render_template("login.html")


def start_session(db, user, nxt=""):
    """Sign the user in (after the password, and the code when two-step sign-in applies)."""
    from .i18n import adopt_session_language
    code = adopt_session_language(db, user)
    csrf = session.get("_csrf")
    session.clear()
    session.permanent = False  # the cookie ends when the browser closes (the server still ends it 8 h after sign-in)
    session["lang"] = code
    session["user_id"] = user["id"]
    session["pw"] = user_stamp(user)
    session["last_seen"] = time.time()
    sid = secrets.token_urlsafe(32)
    db.execute("""INSERT INTO user_sessions (sid, user_id, last_seen, ip, user_agent)
                  VALUES (?, ?, datetime('now', 'localtime'), ?, ?)""",
               (sid, user["id"], request.remote_addr, (request.headers.get("User-Agent") or "")[:200]))
    session["sid"] = sid
    add_tab()
    if csrf:
        session["_csrf"] = csrf
    g.user = user
    audit("login", "user", user["id"])
    db.commit()
    from .sites import start
    start(db, user)
    return redirect(safe_path(nxt, landing_page(user)))


MFA_PENDING_SECONDS = 300


@bp.route("/login/verify", methods=("GET", "POST"))
def mfa():
    """Second step of sign-in: the authenticator code, or enrolment when the policy requires it."""
    from . import security as S
    pend = session.get("mfa_pending")
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE id = ? AND active = 1 AND can_login = 1",
                      (pend["uid"],)).fetchone() if pend else None
    if user is None or time.time() - pend["at"] > MFA_PENDING_SECONDS:
        session.pop("mfa_pending", None)
        session.pop("mfa_new_secret", None)
        flash("Sign in again (the verification step expired).", "error")
        return redirect(url_for("auth.login"))
    enrolling = not user["mfa_secret"]
    if enrolling and not session.get("mfa_new_secret"):
        session["mfa_new_secret"] = S.new_secret()
    secret = user["mfa_secret"] or session["mfa_new_secret"]
    if request.method == "POST":
        ip = request.remote_addr or ""
        wait = locked_minutes(db, user["username"], ip)
        code = (request.form.get("code") or "").strip()
        step = None if wait else S.check_code(secret, code, user["mfa_last_step"])
        recovery = False
        if not wait and step is None and not enrolling:  # a one-time recovery code works instead of the app code
            recovery = S.use_recovery_code(db, user["id"], code)
            if recovery:
                audit("mfa_recovery_used", "user", user["id"])
        if wait:
            flash(f"Too many failed sign-in attempts. Try again in {wait} minute{'s' if wait != 1 else ''}.", "error")
        elif step is None and not recovery:
            record_attempt(db, user["username"], ip, False)
            audit("mfa_failed", "user", user["id"])
            db.commit()
            flash("That code is not right (or was already used). Enter the current 6-digit code from the app, "
                  "or a recovery code.", "error")
        else:
            record_attempt(db, user["username"], ip, True)
            if enrolling:
                db.execute("UPDATE users SET mfa_secret = ?, mfa_enabled_at = datetime('now', 'localtime') WHERE id = ?",
                           (secret, user["id"]))
                audit("mfa_enrol", "user", user["id"])
                codes = S.new_recovery_codes(db, user["id"])
                audit("mfa_recovery_codes", "user", user["id"], "8 codes")
            if step is not None:
                db.execute("UPDATE users SET mfa_last_step = ? WHERE id = ?", (step, user["id"]))
            user = db.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
            resp = start_session(db, user, pend.get("next") or "")
            if enrolling:  # the codes are shown on this page only – never in a flash message (the session cookie)
                g.user = user
                return render_template("mfa_codes.html", codes=codes, next=resp.location)
            return resp
    return render_template("mfa.html", enrolling=enrolling, key=S.grouped(secret) if enrolling else None,
                           uri=S.otpauth_uri(secret, user["username"]) if enrolling else None)


@bp.route("/account/two-step", methods=("GET", "POST"))
@login_required
def mfa_setup():
    """Turn on two-step sign-in from the account page (or replace the authenticator)."""
    from . import security as S
    db = get_db()
    if request.method == "GET" or not session.get("mfa_new_secret"):
        session["mfa_new_secret"] = S.new_secret()
    secret = session["mfa_new_secret"]
    if request.method == "POST":
        step = S.check_code(secret, request.form.get("code"))
        if step is None:
            audit("mfa_failed", "user", g.user["id"])
            db.commit()
            flash("That code is not right. Enter the current 6-digit code shown by the app.", "error")
        else:
            db.execute("""UPDATE users SET mfa_secret = ?, mfa_last_step = ?, mfa_enabled_at = datetime('now', 'localtime')
                          WHERE id = ?""", (secret, step, g.user["id"]))
            audit("mfa_enrol", "user", g.user["id"])
            codes = S.new_recovery_codes(db, g.user["id"])
            audit("mfa_recovery_codes", "user", g.user["id"], "8 codes")
            db.commit()
            session.pop("mfa_new_secret", None)
            user = db.execute("SELECT * FROM users WHERE id = ?", (g.user["id"],)).fetchone()
            session["pw"] = user_stamp(user)  # this session continues; others end
            # shown on this page only – a flash message would carry the codes in the session cookie
            return render_template("mfa_codes.html", codes=codes, next=url_for("auth.account"))
    return render_template("mfa_setup.html", key=S.grouped(secret), uri=S.otpauth_uri(secret, g.user["username"]))


@bp.route("/account/two-step/off", methods=("POST",))
@login_required
def mfa_disable():
    from .security import mfa_required
    db = get_db()
    if mfa_required(db, g.user):
        flash("Two-step sign-in is required for your account by the hospital policy.", "error")
    elif not check_password_hash(g.user["password_hash"], request.form.get("current_password", "")):
        flash("Current password is incorrect.", "error")
    else:
        db.execute("UPDATE users SET mfa_secret = NULL, mfa_last_step = NULL, mfa_enabled_at = NULL WHERE id = ?",
                   (g.user["id"],))
        audit("mfa_disable", "user", g.user["id"])
        db.commit()
        user = db.execute("SELECT * FROM users WHERE id = ?", (g.user["id"],)).fetchone()
        session["pw"] = user_stamp(user)
        flash("Two-step sign-in is off.", "success")
    return redirect(url_for("auth.account"))


@bp.route("/keepalive")
@login_required
def keepalive():
    """Typing or clicking on a page without loading another one: keeps the session from timing out."""
    return ("", 204)


@bp.route("/logout", methods=("POST",))
def logout():
    if g.get("user") is not None:
        end_session(get_db(), session.get("sid"), "signed out")
        audit("logout", "user", g.user["id"])
        get_db().commit()
    code = session.get("lang") or (g.user["language"] if g.get("user") is not None else None)
    session.clear()
    if code:
        session["lang"] = code  # the sign-in page stays in the user's language
    return redirect(url_for("auth.login"))


@bp.route("/account", methods=("GET", "POST"))
@login_required
def account():
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")
        if not check_password_hash(g.user["password_hash"], current):
            flash("Current password is incorrect.", "error")
        elif password_problem(new, g.user["username"]):
            flash(password_problem(new, g.user["username"]), "error")
        elif new != confirm:
            flash("New passwords don't match.", "error")
        else:
            db = get_db()
            new_hash = generate_password_hash(new)
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, g.user["id"]))
            session["pw"] = user_stamp(db.execute("SELECT * FROM users WHERE id = ?", (g.user["id"],)).fetchone())  # others end
            audit("change_password", "user", g.user["id"])
            db.commit()
            flash("Password updated.", "success")
            return redirect(url_for("dashboard.index"))
    return render_template("account.html")


@bp.route("/tab-check")
@login_required
@json_endpoint
def tab_check():
    """Is this tab's key one of this sign-in's tab keys? (called by every page of a signed-in tab)"""
    from flask import jsonify
    return jsonify({"ok": tab_ok(request.headers.get("X-Tab-Token"))})
