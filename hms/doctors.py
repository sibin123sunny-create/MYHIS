import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .auth import login_required, roles_required
from .db import audit, get_db

bp = Blueprint("doctors", __name__, url_prefix="/doctors")

FIELDS = ["full_name", "department_id", "specialization", "phone", "email",
          "slot_minutes", "work_start", "work_end", "consultation_fee", "active"]


def get_doctor(did):
    d = get_db().execute("SELECT * FROM doctors WHERE id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    return d


def departments():
    return get_db().execute("SELECT * FROM departments ORDER BY name").fetchall()


def read_form():
    f = request.form
    data = {
        "full_name": f.get("full_name", "").strip(),
        "department_id": f.get("department_id", type=int),
        "specialization": f.get("specialization", "").strip() or None,
        "phone": f.get("phone", "").strip() or None,
        "email": f.get("email", "").strip() or None,
        "slot_minutes": f.get("slot_minutes", type=int),
        "work_start": f.get("work_start", ""),
        "work_end": f.get("work_end", ""),
        "consultation_fee": f.get("consultation_fee", 0, type=float),
        "active": 1 if f.get("active") else 0,
    }
    errors = []
    if not data["full_name"]:
        errors.append("Name is required.")
    if data["slot_minutes"] not in (5, 10, 15, 20, 30, 45, 60):
        errors.append("Choose a valid slot length.")
    tm = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
    if not (tm.fullmatch(data["work_start"]) and tm.fullmatch(data["work_end"])):
        errors.append("Working hours must be valid times.")
    elif data["work_start"] >= data["work_end"]:
        errors.append("Working hours must end after they start.")
    if data["consultation_fee"] is None or data["consultation_fee"] < 0:
        errors.append("Fee must be zero or more.")
    return data, errors


@bp.route("/")
@login_required
def index():
    rows = get_db().execute(
        """SELECT d.*, dep.name AS department,
                  (SELECT COUNT(*) FROM appointments a WHERE a.doctor_id = d.id
                     AND a.appt_date = date('now', 'localtime') AND a.status != 'Cancelled') AS today_count
           FROM doctors d LEFT JOIN departments dep ON dep.id = d.department_id
           ORDER BY d.active DESC, d.full_name"""
    ).fetchall()
    return render_template("doctors/index.html", doctors=rows)


@bp.route("/new", methods=("GET", "POST"))
@roles_required("admin")
def create():
    d = {"slot_minutes": 15, "work_start": "09:00", "work_end": "17:00", "active": 1}
    if request.method == "POST":
        d, errors = read_form()
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            db = get_db()
            cur = db.execute(
                f"INSERT INTO doctors ({', '.join(FIELDS)}) VALUES ({', '.join('?' * len(FIELDS))})",
                [d[k] for k in FIELDS],
            )
            audit("create", "doctor", cur.lastrowid)
            db.commit()
            flash("Doctor added.", "success")
            return redirect(url_for("doctors.index"))
    return render_template("doctors/form.html", d=d, departments=departments(), editing=False)


@bp.route("/<int:did>/edit", methods=("GET", "POST"))
@roles_required("admin")
def edit(did):
    d = get_doctor(did)
    if request.method == "POST":
        data, errors = read_form()
        if errors:
            for e in errors:
                flash(e, "error")
            d = {**dict(d), **data}
        else:
            db = get_db()
            db.execute(f"UPDATE doctors SET {', '.join(k + ' = ?' for k in FIELDS)} WHERE id = ?",
                       [data[k] for k in FIELDS] + [did])
            audit("update", "doctor", did)
            db.commit()
            flash("Doctor saved.", "success")
            return redirect(url_for("doctors.index"))
    return render_template("doctors/form.html", d=d, departments=departments(), editing=True)
