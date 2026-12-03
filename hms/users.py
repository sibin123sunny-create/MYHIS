import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from .auth import roles_required
from .db import audit, get_db

bp = Blueprint("users", __name__, url_prefix="/users")
ROLES = ["admin", "receptionist", "doctor"]


def doctors():
    return get_db().execute("SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall()


@bp.route("/")
@roles_required("admin")
def index():
    rows = get_db().execute(
        """SELECT u.*, d.full_name AS doctor_name FROM users u
           LEFT JOIN doctors d ON d.id = u.doctor_id ORDER BY u.active DESC, u.username"""
    ).fetchall()
    return render_template("users/index.html", users=rows)


def read_form(editing):
    f = request.form
    data = {
        "username": f.get("username", "").strip().lower(),
        "full_name": f.get("full_name", "").strip(),
        "role": f.get("role"),
        "doctor_id": f.get("doctor_id", type=int),
        "active": 1 if f.get("active") else 0,
        "password": f.get("password", ""),
    }
    errors = []
    if not re.fullmatch(r"[a-z0-9_.-]{3,30}", data["username"]):
        errors.append("Username: 3–30 letters, digits, dot, dash or underscore.")
    if not data["full_name"]:
        errors.append("Full name is required.")
    if data["role"] not in ROLES:
        errors.append("Choose a role.")
    if data["role"] == "doctor" and not data["doctor_id"]:
        errors.append("Link a doctor login to a doctor profile.")
    if data["role"] != "doctor":
        data["doctor_id"] = None
    if (not editing or data["password"]) and len(data["password"]) < 8:
        errors.append("Password must be at least 8 characters.")
    return data, errors


@bp.route("/new", methods=("GET", "POST"))
@roles_required("admin")
def create():
    u = {"role": "receptionist", "active": 1}
    if request.method == "POST":
        u, errors = read_form(editing=False)
        db = get_db()
        if not errors and db.execute("SELECT 1 FROM users WHERE username = ?", (u["username"],)).fetchone():
            errors.append("That username is taken.")
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            cur = db.execute(
                """INSERT INTO users (username, full_name, password_hash, role, doctor_id, active)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (u["username"], u["full_name"], generate_password_hash(u["password"]),
                 u["role"], u["doctor_id"], u["active"]),
            )
            audit("create", "user", cur.lastrowid)
            db.commit()
            flash("User created.", "success")
            return redirect(url_for("users.index"))
    return render_template("users/form.html", u=u, roles=ROLES, doctors=doctors(), editing=False)


@bp.route("/<int:uid>/edit", methods=("GET", "POST"))
@roles_required("admin")
def edit(uid):
    db = get_db()
    u = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if u is None:
        abort(404)
    if request.method == "POST":
        data, errors = read_form(editing=True)
        if not errors and db.execute(
            "SELECT 1 FROM users WHERE username = ? AND id != ?", (data["username"], uid)
        ).fetchone():
            errors.append("That username is taken.")
        if uid == g.user["id"] and (data["role"] != "admin" or not data["active"]):
            errors.append("You can't remove your own admin access.")
        if errors:
            for e in errors:
                flash(e, "error")
            u = {**dict(u), **data}
        else:
            db.execute(
                "UPDATE users SET username = ?, full_name = ?, role = ?, doctor_id = ?, active = ? WHERE id = ?",
                (data["username"], data["full_name"], data["role"], data["doctor_id"], data["active"], uid),
            )
            if data["password"]:
                db.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                           (generate_password_hash(data["password"]), uid))
            audit("update", "user", uid)
            db.commit()
            flash("User saved.", "success")
            return redirect(url_for("users.index"))
    return render_template("users/form.html", u=u, roles=ROLES, doctors=doctors(), editing=True)
