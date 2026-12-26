"""Personnel → Doctors: doctor profiles (clinic, OPD hours, slot length, encounter types and fees) that
appointments are booked against. A profile belongs to an employee of type Doctor or Non MD
(social workers, dietitians, physiotherapists, ...). Older profiles without an employee show
as "Not linked" and can be linked to one."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .encounter_types import all_types, doctor_fees, read_fees, save_fees
from .modules import CLINICIAN_TYPES, group_editor, requires

bp = Blueprint("doctors", __name__, url_prefix="/doctors")

PROFILE_FIELDS = ["department_id", "clinic_id", "specialization", "slot_minutes",
                  "work_start", "work_end"]
SLOT_CHOICES = (5, 10, 15, 20, 30, 45, 60)
TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
PROFILE_DEFAULTS = {"slot_minutes": 15, "work_start": "09:00", "work_end": "17:00"}


def get_doctor(did):
    d = get_db().execute("SELECT * FROM doctors WHERE id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    return d


def choices():
    db = get_db()
    return {
        "departments": db.execute("SELECT * FROM departments WHERE active = 1 ORDER BY name").fetchall(),
        "clinics": db.execute("SELECT * FROM clinics WHERE active = 1 ORDER BY name").fetchall(),
        "slot_choices": SLOT_CHOICES,
        "enc_types": all_types(db),
    }


def read_profile(form):
    """Doctor scheduling fields from a form. Returns (data, errors)."""
    db = get_db()
    data = {
        "department_id": form.get("department_id", type=int),
        "clinic_id": form.get("clinic_id", type=int),
        "specialization": form.get("specialization", "").strip()[:150] or None,
        "slot_minutes": form.get("slot_minutes", type=int),
        "work_start": form.get("work_start", ""),
        "work_end": form.get("work_end", ""),
    }
    errors = []
    if data["clinic_id"]:
        clinic = db.execute("SELECT * FROM clinics WHERE id = ?", (data["clinic_id"],)).fetchone()
        if clinic is None:
            errors.append("Choose a valid clinic.")
        else:
            data["department_id"] = clinic["department_id"]  # clinic decides the department
    if not data["department_id"]:
        errors.append("Choose the doctor's department or clinic.")
    elif not db.execute("SELECT 1 FROM departments WHERE id = ?", (data["department_id"],)).fetchone():
        errors.append("Choose a valid department.")
    if data["slot_minutes"] not in SLOT_CHOICES:
        errors.append("Choose a valid appointment slot length.")
    if not (TIME_RE.fullmatch(data["work_start"]) and TIME_RE.fullmatch(data["work_end"])):
        errors.append("OPD hours must be valid times.")
    elif data["work_start"] >= data["work_end"]:
        errors.append("OPD hours must end after they start.")
    return data, errors


def save_profile(db, doctor_id, full_name, phone, email, active, profile):
    """Insert (doctor_id None) or update a doctor profile. Returns its id."""
    cols = {"full_name": full_name, "phone": phone, "email": email, "active": active, **profile}
    if doctor_id:
        db.execute(f"UPDATE doctors SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?",
                   list(cols.values()) + [doctor_id])
        audit("update", "doctor", doctor_id)
        return doctor_id
    cur = db.execute(f"INSERT INTO doctors ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values()))
    audit("create", "doctor", cur.lastrowid)
    return cur.lastrowid


@bp.route("/")
@requires("doctors", "view")
def index():
    db = get_db()
    clinic_filter = request.args.get("clinic_id", type=int)
    rows = db.execute(
        f"""SELECT d.*, dep.name AS department, c.name AS clinic,
                   u.id AS user_id, u.username, u.can_login, u.full_name AS employee_name,
                   u.user_type, u.active AS user_active,
                   (SELECT COUNT(*) FROM appointments a WHERE a.doctor_id = d.id
                      AND a.appt_date = date('now', 'localtime') AND a.status != 'Cancelled') AS today_count
            FROM doctors d
            LEFT JOIN departments dep ON dep.id = d.department_id
            LEFT JOIN clinics c ON c.id = d.clinic_id
            LEFT JOIN users u ON u.doctor_id = d.id
            {'WHERE d.clinic_id = ?' if clinic_filter else ''}
            ORDER BY d.active DESC, d.full_name""",
        [clinic_filter] if clinic_filter else [],
    ).fetchall()
    fees = {}
    for f in db.execute("""SELECT f.doctor_id, t.name, f.fee FROM doctor_fees f JOIN encounter_types t ON t.id = f.encounter_type_id
                           WHERE t.active = 1 ORDER BY t.sort_order, t.name"""):
        fees.setdefault(f["doctor_id"], []).append(f"{f['name']} {f['fee']:.2f}")
    clinics = db.execute("SELECT id, name FROM clinics ORDER BY name").fetchall()
    return render_template("doctors/index.html", doctors=rows, fees=fees, clinics=clinics, clinic_filter=clinic_filter)


def clinician_employees():
    """Active Doctor / Non MD employees without a doctor profile."""
    return get_db().execute(
        f"""SELECT id, full_name, user_type, employee_no, designation, phone, email, role FROM users
            WHERE doctor_id IS NULL AND active = 1 AND user_type IN ({', '.join('?' * len(CLINICIAN_TYPES))})
            ORDER BY full_name""", CLINICIAN_TYPES).fetchall()


def attach(db, did, emp):
    """Link doctor profile `did` to employee `emp`; the profile takes the employee's name."""
    db.execute("""UPDATE users SET doctor_id = ?, role = CASE role WHEN 'admin' THEN 'admin' ELSE 'doctor' END
                  WHERE id = ?""", (did, emp["id"]))
    db.execute("""UPDATE doctors SET full_name = ?, phone = COALESCE(?, phone), email = COALESCE(?, email)
                  WHERE id = ?""", (emp["full_name"], emp["phone"], emp["email"], did))


@bp.route("/new", methods=("GET", "POST"))
@requires("doctors", "create")
def create():
    """Add a doctor: pick a Doctor / Non MD employee (or enter a new one) and fill in the schedule."""
    from .employees import picker_context, pick_employee, read_form
    db = get_db()
    candidates = clinician_employees()
    d = {**PROFILE_DEFAULTS, "active": 1}
    selected, new, fees = request.args.get("employee_id", ""), None, {}
    if request.method == "POST":
        f = request.form
        selected = f.get("employee_id", "")
        profile, errors = read_profile(f)
        fees, fee_errors = read_fees(f, db)
        errors += fee_errors
        emp, emp_errors = pick_employee(db, f, candidates, CLINICIAN_TYPES, insert=not errors)
        errors = emp_errors + errors
        if emp and emp["role"] == "admin" and g.user["role"] != "admin":
            abort(403)
        if errors:
            db.rollback()
            for e in errors:
                flash(e, "error")
            d = {**d, **profile}
            new = read_form(f, "emp_", CLINICIAN_TYPES)[0]
        else:
            did = save_profile(db, None, emp["full_name"], emp["phone"], emp["email"], 1, profile)
            save_fees(db, did, fees)
            attach(db, did, emp)
            db.commit()
            flash(f"Doctor profile for {emp['full_name']} ({emp['user_type']}) created.", "success")
            return redirect(url_for("doctors.index"))
    return render_template("doctors/new.html", d=d, **picker_context(candidates, CLINICIAN_TYPES, selected, new),
                           fees=fees, **choices())


@bp.route("/<int:did>/link", methods=("GET", "POST"))
@requires("doctors", "edit")
def link(did):
    """Attach an older, unlinked doctor profile to a Doctor / Non MD employee."""
    d = get_doctor(did)
    db = get_db()
    if db.execute("SELECT 1 FROM users WHERE doctor_id = ?", (did,)).fetchone():
        flash("This doctor is already linked to an employee.", "error")
        return redirect(url_for("doctors.index"))
    candidates = clinician_employees()
    if request.method == "POST":
        emp = next((e for e in candidates if e["id"] == request.form.get("user_id", type=int)), None)
        if emp is None:
            flash("Choose an employee to link.", "error")
        else:
            if emp["role"] == "admin" and g.user["role"] != "admin":
                abort(403)
            attach(db, did, emp)
            db.execute("UPDATE doctors SET active = 1 WHERE id = ?", (did,))
            audit("link_employee", "doctor", did)
            db.commit()
            flash(f"{d['full_name']} is now linked to employee {emp['full_name']}.", "success")
            return redirect(url_for("doctors.index"))
    return render_template("doctors/link.html", d=d, candidates=candidates)


@bp.route("/<int:did>/edit", methods=("GET", "POST"))
@requires("doctors", "edit")
def edit(did):
    d = get_doctor(did)
    db = get_db()
    emp = db.execute("SELECT * FROM users WHERE doctor_id = ?", (did,)).fetchone()
    fees = doctor_fees(db, did)
    if request.method == "POST":
        profile, errors = read_profile(request.form)
        if group_editor():  # the common fees apply everywhere; without the group right only the own locations' (`local_fees`)
            fees, fee_errors = read_fees(request.form, db)
            errors += fee_errors
        if emp:  # name and contact details come from the employee record
            full_name, phone, email = emp["full_name"], emp["phone"], emp["email"]
        else:
            full_name = request.form.get("full_name", "").strip()[:100]
            phone = request.form.get("phone", "").strip() or None
            email = request.form.get("email", "").strip() or None
            if not full_name:
                errors.insert(0, "Name is required.")
        if errors:
            for e in errors:
                flash(e, "error")
            d = {**dict(d), **profile, "full_name": full_name}
        else:
            save_profile(db, did, full_name, phone, email, 1 if request.form.get("active") else 0, profile)
            save_fees(db, did, fees)
            audit("fees", "doctor", did)
            db.commit()
            flash("Doctor saved.", "success")
            return redirect(url_for("doctors.index"))
    return render_template("doctors/form.html", d=d, emp=emp, fees=fees, fees_locked=not group_editor(), **choices())


@bp.route("/<int:did>/local-fees", methods=("GET", "POST"))
@requires("doctors", "view")
def local_fees(did):
    """The doctor's fees at one, several or all locations (stage SM)."""
    from . import site_masters
    db = get_db()
    d = get_doctor(did)
    rows = db.execute("""SELECT t.id, t.name, f.fee FROM doctor_fees f JOIN encounter_types t ON t.id = f.encounter_type_id
                         WHERE f.doctor_id = ? ORDER BY t.sort_order, t.name""", (did,)).fetchall()
    return site_masters.values_page(db, "doctors", did, [(f"fee:{r['id']}", r["name"], r["fee"]) for r in rows], "doctors", d["full_name"],
                                    url_for("doctors.index"), "doctor")
