import functools
import hashlib
import math
from urllib.parse import urlsplit

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import audit, get_db

bp = Blueprint("auth", __name__)


@bp.before_app_request
def load_user():
    uid = session.get("user_id")
    g.user = None
    if uid is not None:
        g.user = get_db().execute(
            "SELECT * FROM users WHERE id = ? AND active = 1 AND can_login = 1", (uid,)
        ).fetchone()
        # the session ends when the user is deactivated or the password changes (e.g. reset by an administrator)
        if g.user is None or session.get("pw") != password_stamp(g.user["password_hash"]):
            g.user = None
            session.clear()


def password_stamp(password_hash):
    """A short fingerprint of the stored hash, kept in the session to notice password changes."""
    return hashlib.sha256((password_hash or "").encode()).hexdigest()[:16]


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
            wait = max(wait, max(1, math.ceil(left)))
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
    if g.user is not None and request.method == "GET":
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
        elif user is None or not user["password_hash"] or not check_password_hash(user["password_hash"], password):
            record_attempt(db, username, ip, False)
            audit("login_failed", "user", user["id"] if user else None)
            db.commit()
            flash("Incorrect username or password.", "error")
        else:
            record_attempt(db, username, ip, True)
            csrf = session.get("_csrf")
            session.clear()
            session.permanent = True
            session["user_id"] = user["id"]
            session["pw"] = password_stamp(user["password_hash"])
            if csrf:
                session["_csrf"] = csrf
            g.user = user
            audit("login", "user", user["id"])
            get_db().commit()
            return redirect(safe_path(request.args.get("next"), landing_page(user)))
    return render_template("login.html")


@bp.route("/logout", methods=("POST",))
def logout():
    session.clear()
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
            session["pw"] = password_stamp(new_hash)  # this session continues; others end
            audit("change_password", "user", g.user["id"])
            db.commit()
            flash("Password updated.", "success")
            return redirect(url_for("dashboard.index"))
    return render_template("account.html")
