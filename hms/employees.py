"""Personnel → Employees: staff records. Every staff member is an employee with a type
(Doctor, Non MD, Nurse, Normal User). A Doctor or Non MD employee can have a doctor profile
(Personnel → Doctors) that appointments are booked against. Logins for employees are made in
User Management."""
import re
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import CLINICIAN_TYPES, USER_TYPES, can, requires

bp = Blueprint("employees", __name__, url_prefix="/employees")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
FIELDS = ("full_name", "user_type", "employee_no", "designation", "phone", "email", "active")
AUTHORITY_ROLES = ("Medical director", "Technical supervisor")


def unlinked_doctors():
    return get_db().execute(
        """SELECT id, full_name FROM doctors d
           WHERE NOT EXISTS (SELECT 1 FROM users u WHERE u.doctor_id = d.id) ORDER BY full_name""").fetchall()


def role_for(is_admin, doctor_id):
    return "admin" if is_admin else ("doctor" if doctor_id else "receptionist")


@bp.route("/")
@requires("employees", "view")
def index():
    t = request.args.get("type", "")
    where, params = "", []
    if t in USER_TYPES:
        where, params = "WHERE u.user_type = ?", [t]
    rows = get_db().execute(
        f"""SELECT u.*, d.full_name AS doctor_name, d.active AS doctor_active, c.name AS clinic FROM users u
            LEFT JOIN doctors d ON d.id = u.doctor_id LEFT JOIN clinics c ON c.id = d.clinic_id
            {where} ORDER BY u.active DESC, u.full_name""", params).fetchall()
    return render_template("employees/index.html", employees=rows, user_types=USER_TYPES, type_filter=t)


def read_form(form=None, prefix="", types=USER_TYPES):
    """Employee fields from a form (fields named `prefix` + column). Returns (data, errors)."""
    f = form if form is not None else request.form
    get = lambda k: f.get(prefix + k, "").strip()
    data = {
        "full_name": get("full_name")[:100],
        "user_type": get("user_type"),
        "employee_no": get("employee_no")[:30] or None,
        "designation": get("designation")[:80] or None,
        "phone": get("phone")[:20] or None,
        "email": get("email")[:120] or None,
        "gender": get("gender") or None,
        "authority_role": get("authority_role") or None,
        "secondment_until": get("secondment_until") or None,
        "active": 1 if (f.get(prefix + "active") or prefix) else 0,  # inline new employees are active
    }
    errors = []
    if not data["full_name"]:
        errors.append("Employee full name is required." if prefix else "Full name is required.")
    if data["gender"] not in (None, "", "Male", "Female"):
        errors.append("Choose the employee gender (Male or Female).")
    if data["authority_role"] not in (None, "") + AUTHORITY_ROLES:
        errors.append("Choose the authority role (Medical director or Technical supervisor) or leave it empty.")
    if data["secondment_until"]:
        try:
            date.fromisoformat(data["secondment_until"])
        except ValueError:
            errors.append("Enter a valid secondment end date.")
    if data["user_type"] not in types:
        errors.append("Choose the employee type" + (f" ({' or '.join(types)})." if types != USER_TYPES else "."))
    if data["email"] and not EMAIL_RE.fullmatch(data["email"]):
        errors.append("Email doesn't look valid.")
    return data, errors


def insert_employee(db, data, doctor_id=None):
    cols = {**data, "doctor_id": doctor_id, "role": role_for(False, doctor_id), "can_login": 0}
    eid = db.execute(f"INSERT INTO users ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values())).lastrowid
    audit("create", "employee", eid)
    return eid


def pick_employee(db, form, candidates, types, insert=True):
    """The employee chosen on a form ("employee_id"), or a new one entered inline (fields
    named emp_*). A valid new employee is inserted (not committed) only when `insert` is true,
    so pass insert=False while the rest of the form still has errors.
    Returns (employee dict | None, errors)."""
    if form.get("employee_id") == "new":
        if not can("employees", "create"):
            abort(403)
        data, errors = read_form(form, "emp_", types)
        if errors or not insert:
            return None, errors
        return {**data, "id": insert_employee(db, data), "role": "receptionist"}, []
    eid = form.get("employee_id", type=int)
    emp = next((dict(e) for e in candidates if e["id"] == eid), None)
    if emp is None:
        return None, ["Choose an employee" + (f" ({' or '.join(types)})." if types != USER_TYPES else ".")]
    return emp, []


def picker_context(candidates, types, selected=None, new=None):
    """Template values for employees/_picker.html."""
    return {"pick": {"candidates": [dict(e) for e in candidates], "types": list(types),
                     "selected": str(selected or ""), "new": new or {"user_type": types[0]},
                     "allow_new": can("employees", "create")}}


def render_form(e, editing, eid=None):
    from . import identity
    lic = {}
    if editing and eid:
        db = get_db()
        st = identity.settings(db)
        rows = db.execute("""SELECT l.*, v.full_name AS verified_name FROM practitioner_licences l
                             LEFT JOIN users v ON v.id = l.verified_by WHERE l.user_id = ? AND l.active = 1
                             ORDER BY COALESCE(l.valid_to, '9999') DESC, l.id DESC""", (eid,)).fetchall()
        cur = identity.current_licence(db, eid)
        lic = {"rows": rows, "current": cur, "status": identity.licence_status(cur, st["licence_warn_days"]),
               "authorities": identity.LICENCE_AUTHORITIES, "classes": identity.LICENCE_CLASSES,
               "note": identity.specialty_note(db, e["doctor_id"]) if e.get("doctor_id") else None,
               "licensed": e.get("user_type") in identity.LICENSED_TYPES}
    return render_template("employees/form.html", e=e, editing=editing, eid=eid, user_types=USER_TYPES,
                           clinician_types=CLINICIAN_TYPES, lic=lic)


def after_save(eid, data, doctor_id):
    """Where to go next: set up a doctor profile for a new clinician, else the list."""
    if (data["user_type"] in CLINICIAN_TYPES and not doctor_id and request.form.get("setup_doctor")
            and can("doctors", "create")):
        return redirect(url_for("doctors.create", employee_id=eid))
    return redirect(url_for("employees.index"))


@bp.route("/new", methods=("GET", "POST"))
@requires("employees", "create")
def create():
    db = get_db()
    utype = request.args.get("type") if request.args.get("type") in USER_TYPES else "Normal User"
    e = {"user_type": utype, "active": 1, "setup_doctor": utype in CLINICIAN_TYPES}
    link = request.args.get("doctor_id", type=int) or request.form.get("doctor_link", type=int)
    doc = None
    if link and any(r["id"] == link for r in unlinked_doctors()):
        doc = db.execute("SELECT * FROM doctors WHERE id = ?", (link,)).fetchone()
        e.update(full_name=doc["full_name"], phone=doc["phone"], email=doc["email"], doctor_link=doc["id"],
                 doctor_name=doc["full_name"], user_type="Doctor" if utype not in CLINICIAN_TYPES else utype)
    if request.method == "POST":
        data, errors = read_form()
        if doc and data["user_type"] not in CLINICIAN_TYPES:
            errors.append("Only a Doctor or Non MD employee can take over a doctor profile.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            e = {**e, **data, "setup_doctor": bool(request.form.get("setup_doctor"))}
        else:
            doctor_id = doc["id"] if doc else None
            eid = insert_employee(db, data, doctor_id)
            if doctor_id:
                db.execute("UPDATE doctors SET full_name = ?, phone = ?, email = ? WHERE id = ?",
                           (data["full_name"], data["phone"], data["email"], doctor_id))
            db.commit()
            flash(f"Employee '{data['full_name']}' ({data['user_type']}) created.", "success")
            return after_save(eid, data, doctor_id)
    return render_form(e, editing=False)


@bp.route("/<int:eid>/edit", methods=("GET", "POST"))
@requires("employees", "edit")
def edit(eid):
    db = get_db()
    row = db.execute(
        """SELECT u.*, d.full_name AS doctor_name FROM users u LEFT JOIN doctors d ON d.id = u.doctor_id
           WHERE u.id = ?""", (eid,)).fetchone()
    if row is None:
        abort(404)
    if row["role"] == "admin" and g.user["role"] != "admin":
        abort(403)  # only administrators can change an administrator
    e = dict(row)
    if request.method == "POST":
        data, errors = read_form()
        if eid == g.user["id"] and not data["active"]:
            errors.append("You can't deactivate yourself.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            e = {**e, **data}
        else:
            doctor_id = row["doctor_id"]
            if doctor_id and data["user_type"] not in CLINICIAN_TYPES:
                # no longer a clinician: the profile stops taking appointments and is unlinked
                db.execute("UPDATE doctors SET active = 0 WHERE id = ?", (doctor_id,))
                flash(f"Doctor profile '{row['doctor_name']}' was deactivated and unlinked.", "success")
                doctor_id = None
            elif doctor_id:
                db.execute("UPDATE doctors SET full_name = ?, phone = ?, email = ? WHERE id = ?",
                           (data["full_name"], data["phone"], data["email"], doctor_id))
            cols = {**data, "doctor_id": doctor_id, "role": role_for(row["role"] == "admin", doctor_id)}
            db.execute(f"UPDATE users SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?",
                       list(cols.values()) + [eid])
            audit("update", "employee", eid)
            db.commit()
            flash("Employee saved.", "success")
            return after_save(eid, data, doctor_id)
    e["setup_doctor"] = True
    return render_form(e, editing=True, eid=eid)
