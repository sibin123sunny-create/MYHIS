"""Personnel → Users. Every staff member is a user with a type (Doctor, Non MD, Nurse,
Normal User) and a set of modules they may open. A Doctor user also has a doctor profile
(clinic, OPD hours, fee) that appointments are booked against."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from . import doctors as D
from .auth import login_required
from .db import audit, get_db
from .modules import MODULES, USER_TYPES

bp = Blueprint("users", __name__, url_prefix="/users")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def is_admin():
    return g.user["role"] == "admin"


def unlinked_doctors(keep_id=None):
    return get_db().execute(
        """SELECT id, full_name FROM doctors d
           WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.doctor_id = d.id) OR d.id = ?
           ORDER BY full_name""", (keep_id or -1,)).fetchall()


@bp.route("/")
@login_required
def index():
    t = request.args.get("type", "")
    where, params = "", []
    if t in USER_TYPES:
        where, params = "WHERE u.user_type = ?", [t]
    rows = get_db().execute(
        f"""SELECT u.*, d.full_name AS doctor_name, c.name AS clinic FROM users u
            LEFT JOIN doctors d ON d.id = u.doctor_id LEFT JOIN clinics c ON c.id = d.clinic_id
            {where} ORDER BY u.active DESC, u.full_name""", params).fetchall()
    return render_template("users/index.html", users=rows, user_types=USER_TYPES, type_filter=t)


def read_form(editing, existing=None):
    f = request.form
    data = {
        "username": f.get("username", "").strip().lower(),
        "full_name": f.get("full_name", "").strip()[:100],
        "user_type": f.get("user_type"),
        "employee_no": f.get("employee_no", "").strip()[:30] or None,
        "designation": f.get("designation", "").strip()[:80] or None,
        "phone": f.get("phone", "").strip()[:20] or None,
        "email": f.get("email", "").strip()[:120] or None,
        "active": 1 if f.get("active") else 0,
        "modules": ",".join(m for m in MODULES if f.get(f"mod_{m}")),
        "password": f.get("password", ""),
    }
    # Only an administrator can grant or remove administrator rights.
    if is_admin():
        data["is_admin"] = 1 if f.get("is_admin") else 0
    else:
        data["is_admin"] = 1 if existing and existing["role"] == "admin" else 0
    if data["is_admin"]:
        data["modules"] = ",".join(MODULES)
    errors = []
    if not re.fullmatch(r"[a-z0-9_.-]{3,30}", data["username"]):
        errors.append("Username: 3–30 letters, digits, dot, dash or underscore.")
    if not data["full_name"]:
        errors.append("Full name is required.")
    if data["user_type"] not in USER_TYPES:
        errors.append("Choose a user type.")
    if data["email"] and not EMAIL_RE.fullmatch(data["email"]):
        errors.append("Email doesn't look valid.")
    if not data["is_admin"] and not data["modules"]:
        errors.append("Give the user access to at least one module.")
    if (not editing or data["password"]) and len(data["password"]) < 8:
        errors.append("Password must be at least 8 characters.")
    profile = None
    if data["user_type"] == "Doctor":
        profile, perr = D.read_profile(f)
        errors += perr
    data["role"] = "admin" if data["is_admin"] else ("doctor" if data["user_type"] == "Doctor" else "receptionist")
    return data, profile, errors


def save_user(db, uid, data, profile, existing=None):
    """Write the user (insert when uid is None) and its doctor profile. Returns the user id."""
    doctor_id = existing["doctor_id"] if existing else None
    if data["user_type"] == "Doctor":
        if not doctor_id:
            link = request.form.get("doctor_link", type=int)
            if link and any(r["id"] == link for r in unlinked_doctors()):
                doctor_id = link
        doctor_id = D.save_profile(db, doctor_id, data["full_name"], data["phone"], data["email"],
                                   data["active"], profile)
    elif doctor_id:  # no longer a doctor: stop taking appointments, keep history linked
        db.execute("UPDATE doctors SET active = 0 WHERE id = ?", (doctor_id,))
    cols = {k: data[k] for k in ("username", "full_name", "role", "user_type", "employee_no", "designation",
                                 "phone", "email", "active", "modules")}
    cols["doctor_id"] = doctor_id
    if data["password"]:
        cols["password_hash"] = generate_password_hash(data["password"])
    if uid:
        db.execute(f"UPDATE users SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?",
                   list(cols.values()) + [uid])
        audit("update", "user", uid)
    else:
        uid = db.execute(f"INSERT INTO users ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
        audit("create", "user", uid)
    return uid


def render_form(u, d, editing, uid=None):
    return render_template("users/form.html", u=u, d=d, editing=editing, uid=uid, user_types=USER_TYPES,
                           modules=MODULES, unlinked=unlinked_doctors(u.get("doctor_id")),
                           can_grant_admin=is_admin(), **D.choices())


@bp.route("/new", methods=("GET", "POST"))
@login_required
def create():
    db = get_db()
    utype = request.args.get("type") if request.args.get("type") in USER_TYPES else "Normal User"
    u = {"user_type": utype, "active": 1, "modules": "front_office"}
    d = dict(D.PROFILE_DEFAULTS)
    link = request.args.get("doctor_id", type=int)
    if link:  # creating a login for an existing doctor profile
        doc = db.execute("SELECT * FROM doctors WHERE id = ?", (link,)).fetchone()
        if doc:
            d = dict(doc)
            u.update(full_name=doc["full_name"], phone=doc["phone"], email=doc["email"], doctor_link=link)
    if request.method == "POST":
        data, profile, errors = read_form(editing=False)
        if not errors and db.execute("SELECT 1 FROM users WHERE username = ?", (data["username"],)).fetchone():
            errors.append("That username is taken.")
        if errors:
            for e in errors:
                flash(e, "error")
            u = {**data, "doctor_link": request.form.get("doctor_link", type=int)}
            d = {**d, **(profile or {})}
        else:
            save_user(db, None, data, profile)
            db.commit()
            flash(f"{data['user_type']} user '{data['username']}' created.", "success")
            return redirect(url_for("doctors.index" if data["user_type"] == "Doctor" else "users.index"))
    return render_form(u, d, editing=False)


@bp.route("/<int:uid>/edit", methods=("GET", "POST"))
@login_required
def edit(uid):
    db = get_db()
    row = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        abort(404)
    if row["role"] == "admin" and not is_admin():
        abort(403)  # only administrators can change administrator accounts
    u = dict(row)
    d = dict(D.PROFILE_DEFAULTS)
    if row["doctor_id"]:
        doc = db.execute("SELECT * FROM doctors WHERE id = ?", (row["doctor_id"],)).fetchone()
        if doc:
            d = dict(doc)
    if request.method == "POST":
        data, profile, errors = read_form(editing=True, existing=row)
        if not errors and db.execute("SELECT 1 FROM users WHERE username = ? AND id != ?",
                                     (data["username"], uid)).fetchone():
            errors.append("That username is taken.")
        if uid == g.user["id"] and (not data["active"] or (row["role"] == "admin" and not data["is_admin"])):
            errors.append("You can't disable your own account or remove your own administrator rights.")
        if errors:
            for e in errors:
                flash(e, "error")
            u = {**u, **data}
            d = {**d, **(profile or {})}
        else:
            save_user(db, uid, data, profile, existing=row)
            db.commit()
            flash("User saved.", "success")
            return redirect(url_for("users.index"))
    u["is_admin"] = 1 if u.get("role") == "admin" else 0
    return render_form(u, d, editing=True, uid=uid)
