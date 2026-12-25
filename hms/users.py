"""User Management → Users: HIS logins. Each login belongs to an employee and has
privileges per side menu and action (view, create, edit, delete, print, ...)."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from .auth import clear_failures, password_problem
from .db import audit, get_db
from . import sites
from .modules import ALL_PRIVILEGES, MODULES, MENUS, USER_TYPES, requires, user_privileges

bp = Blueprint("users", __name__, url_prefix="/users")
USERNAME_RE = re.compile(r"[a-z0-9_.-]{3,30}")


def is_admin():
    return g.user["role"] == "admin"


def privileges_of(uid):
    return {(r["menu"], r["action"]) for r in get_db().execute(
        "SELECT menu, action FROM user_privileges WHERE user_id = ?", (uid,))}


def read_privileges(form):
    privs = {(m, a) for m, a in ALL_PRIVILEGES if form.get(f"p:{m}:{a}")}
    return privs | {(m, "view") for m, _ in privs}  # any action on a menu needs its view


def save_privileges(db, uid, wanted, old):
    """Store privileges. A non-administrator can only grant or take away privileges they hold."""
    mine = user_privileges(g.user)
    final = (wanted & mine) | (old - mine)
    db.execute("DELETE FROM user_privileges WHERE user_id = ?", (uid,))
    db.executemany("INSERT INTO user_privileges (user_id, menu, action) VALUES (?, ?, ?)",
                   [(uid, m, a) for m, a in sorted(final)])
    return final


def module_summary(privs, admin):
    if admin:
        return ["Administrator"]
    return [m["title"] for m in MODULES.values() if any((i["key"], "view") in privs for i in m["menu"])]


@bp.route("/")
@requires("users", "view")
def index():
    db = get_db()
    rows = db.execute(
        """SELECT * FROM users WHERE username IS NOT NULL ORDER BY can_login DESC, active DESC, full_name""").fetchall()
    access = {r["id"]: module_summary(privileges_of(r["id"]), r["role"] == "admin") for r in rows}
    no_login = db.execute("SELECT COUNT(*) FROM users WHERE username IS NULL AND active = 1").fetchone()[0]
    return render_template("users/index.html", users=rows, access=access, no_login=no_login)


def copy_sources(exclude=None):
    """Other non-admin logins whose privileges can be copied, with their privileges."""
    rows = get_db().execute(
        """SELECT id, username, full_name FROM users WHERE username IS NOT NULL AND role != 'admin'
           AND id != ? ORDER BY full_name""", (exclude or -1,)).fetchall()
    return [{"id": r["id"], "label": f"{r['full_name']} ({r['username']})",
             "privs": [f"{m}:{a}" for m, a in sorted(privileges_of(r["id"]))]} for r in rows]


def render_form(u, privs, editing, uid=None, **extra):
    return render_template("users/form.html", u=u, privs=privs, editing=editing, uid=uid,
                           MENUS=MENUS, places=sites.places(get_db(), uid), can_grant_admin=is_admin(), my_privs=user_privileges(g.user),
                           sources=copy_sources(uid), **extra)


def read_login(form, need_password):
    username = form.get("username", "").strip().lower()
    password, confirm = form.get("password", ""), form.get("confirm_password", "")
    errors = []
    if not USERNAME_RE.fullmatch(username):
        errors.append("Username: 3–30 letters, digits, dot, dash or underscore.")
    if need_password or password:
        problem = password_problem(password, username)
        if problem:
            errors.append(problem)
        elif password != confirm:
            errors.append("Passwords don't match.")
    return username, password, errors


@bp.route("/new", methods=("GET", "POST"))
@requires("users", "create")
def create():
    from .employees import picker_context, pick_employee, read_form
    db = get_db()
    employees = [{**dict(e), "clinic": e["clinic"] or ("Linked" if e["doctor_id"] else "None")}
                 for e in db.execute(
        """SELECT u.id, u.full_name, u.user_type, u.employee_no, u.designation, u.phone, u.email, u.role,
                  u.doctor_id, c.name AS clinic
           FROM users u LEFT JOIN doctors d ON d.id = u.doctor_id LEFT JOIN clinics c ON c.id = d.clinic_id
           WHERE u.username IS NULL AND u.active = 1 ORDER BY u.full_name""")]
    u = {"can_login": 1}
    selected, new = request.args.get("employee_id", ""), {"user_type": "Normal User"}
    privs = {("fo_dashboard", "view"), ("patients", "view"), ("appointments", "view")}
    if request.method == "POST":
        f = request.form
        selected = f.get("employee_id", "")
        username, password, errors = read_login(f, need_password=True)
        admin = bool(f.get("is_admin")) and is_admin()
        privs = read_privileges(f)
        if not admin and not privs:
            errors.append("Give the login at least one privilege.")
        if not errors and db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            errors.append("That username is taken.")
        emp, emp_errors = pick_employee(db, f, employees, USER_TYPES, insert=not errors)
        errors = emp_errors + errors
        if emp and emp["role"] == "admin" and not is_admin():
            abort(403)
        if errors:
            db.rollback()
            for e in errors:
                flash(e, "error")
            u = {"username": username, "is_admin": admin, "can_login": 1}
            new = read_form(f, "emp_")[0]
        else:
            role = "admin" if admin else ("doctor" if emp.get("doctor_id") else "receptionist")
            db.execute("UPDATE users SET username = ?, password_hash = ?, can_login = 1, role = ? WHERE id = ?",
                       (username, generate_password_hash(password), role, emp["id"]))
            save_privileges(db, emp["id"], set() if admin else privs, set())
            sites.save_places(db, emp["id"], f)
            audit("create_login", "user", emp["id"])
            db.commit()
            flash(f"Login '{username}' created for {emp['full_name']}.", "success")
            return redirect(url_for("users.index"))
    return render_form(u, privs, editing=False, **picker_context(employees, USER_TYPES, selected, new))


@bp.route("/<int:uid>/edit", methods=("GET", "POST"))
@requires("users", "edit")
def edit(uid):
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE id = ? AND username IS NOT NULL", (uid,)).fetchone()
    if row is None:
        abort(404)
    if row["role"] == "admin" and not is_admin():
        abort(403)  # only administrators can change an administrator's login
    old = privileges_of(uid)
    u, privs = {**dict(row), "is_admin": row["role"] == "admin"}, old
    if request.method == "POST":
        f = request.form
        username, password, errors = read_login(f, need_password=not row["password_hash"])
        admin = bool(f.get("is_admin")) if is_admin() else row["role"] == "admin"
        can_login = 1 if f.get("can_login") else 0
        privs = read_privileges(f)
        if uid == g.user["id"] and (not can_login or (row["role"] == "admin" and not admin)):
            errors.append("You can't disable your own login or remove your own administrator rights.")
        # Setting another login's password or username lets you sign in as that person, so a non-administrator
        # may do it only for logins whose privileges they hold themselves (no privilege escalation).
        if (not is_admin() and uid != g.user["id"] and (password or username != row["username"])
                and not old <= user_privileges(g.user)):
            errors.append("You can only change the username or password of a login whose privileges you hold "
                          "yourself. Ask an administrator.")
        # privileges at other facilities aren't visible here, so they count as privileges nobody but an administrator holds
        if not is_admin() and uid != g.user["id"] and (password or username != row["username"]) and sites.elsewhere(db, uid):
            errors.append("This login also works at another facility. Ask an administrator to change its username or password.")
        if not errors and db.execute("SELECT 1 FROM users WHERE username = ? AND id != ?",
                                     (username, uid)).fetchone():
            errors.append("That username is taken.")
        if errors:
            for e in errors:
                flash(e, "error")
            u = {**u, "username": username, "is_admin": admin, "can_login": can_login}
        else:
            role = "admin" if admin else ("doctor" if row["doctor_id"] else "receptionist")
            sets = {"username": username, "can_login": can_login, "role": role}
            if password:
                sets["password_hash"] = generate_password_hash(password)
                clear_failures(db, row["username"])  # a new password also lifts a sign-in lockout
            db.execute(f"UPDATE users SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
                       list(sets.values()) + [uid])
            save_privileges(db, uid, set() if admin else privs, old)
            sites.save_places(db, uid, f)
            audit("update_login", "user", uid)
            db.commit()
            flash(f"Login '{username}' saved.", "success")
            return redirect(url_for("users.index"))
    return render_form(u, privs, editing=True, uid=uid)


@bp.route("/<int:uid>/two-step/reset", methods=("POST",))
@requires("users", "edit")
def mfa_reset(uid):
    """The user lost the authenticator: clear the key; their sessions end and they enrol again at the next sign-in
    (when the policy requires it) or from My account."""
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE id = ? AND username IS NOT NULL", (uid,)).fetchone()
    if row is None:
        abort(404)
    if row["role"] == "admin" and not is_admin():
        abort(403)
    db.execute("UPDATE users SET mfa_secret = NULL, mfa_last_step = NULL, mfa_enabled_at = NULL WHERE id = ?", (uid,))
    audit("mfa_reset", "user", uid)
    db.commit()
    flash(f"Two-step sign-in reset for {row['full_name']}: their sessions have ended.", "success")
    return redirect(url_for("users.edit", uid=uid))
