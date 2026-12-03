"""Personnel → Doctors. A doctor is a user (type 'Doctor') with a doctor profile holding
scheduling details. Profiles are created/edited from the user form; a profile without a
login (e.g. a visiting consultant) can still be edited here."""
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .auth import login_required
from .db import audit, get_db

bp = Blueprint("doctors", __name__, url_prefix="/doctors")

PROFILE_FIELDS = ["department_id", "clinic_id", "specialization", "slot_minutes",
                  "work_start", "work_end", "consultation_fee"]
SLOT_CHOICES = (5, 10, 15, 20, 30, 45, 60)
TIME_RE = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
PROFILE_DEFAULTS = {"slot_minutes": 15, "work_start": "09:00", "work_end": "17:00", "consultation_fee": 0}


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
        "consultation_fee": form.get("consultation_fee", 0, type=float),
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
    if data["consultation_fee"] is None or data["consultation_fee"] < 0:
        errors.append("Consultation fee must be zero or more.")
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
@login_required
def index():
    db = get_db()
    clinic_filter = request.args.get("clinic_id", type=int)
    rows = db.execute(
        f"""SELECT d.*, dep.name AS department, c.name AS clinic,
                   u.id AS user_id, u.username, u.active AS user_active,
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
    clinics = db.execute("SELECT id, name FROM clinics ORDER BY name").fetchall()
    return render_template("doctors/index.html", doctors=rows, clinics=clinics, clinic_filter=clinic_filter)


@bp.route("/new")
@login_required
def create():
    # Doctors are users: add one through the user form with type "Doctor".
    return redirect(url_for("users.create", type="Doctor"))


@bp.route("/<int:did>/edit", methods=("GET", "POST"))
@login_required
def edit(did):
    d = get_doctor(did)
    user = get_db().execute("SELECT id FROM users WHERE doctor_id = ?", (did,)).fetchone()
    if user:  # has a login: edit everything in one place
        return redirect(url_for("users.edit", uid=user["id"]))
    if request.method == "POST":
        profile, errors = read_profile(request.form)
        full_name = request.form.get("full_name", "").strip()[:100]
        if not full_name:
            errors.insert(0, "Name is required.")
        if errors:
            for e in errors:
                flash(e, "error")
            d = {**dict(d), **profile, "full_name": full_name}
        else:
            db = get_db()
            save_profile(db, did, full_name, request.form.get("phone", "").strip() or None,
                         request.form.get("email", "").strip() or None,
                         1 if request.form.get("active") else 0, profile)
            db.commit()
            flash("Doctor saved.", "success")
            return redirect(url_for("doctors.index"))
    return render_template("doctors/form.html", d=d, **choices())
