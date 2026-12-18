"""Obstetrics (ANC): pregnancy episodes and antenatal visits (M1)."""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("obstetrics", __name__, url_prefix="/obstetrics")


def _patient(db, patient_id):
    return db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (patient_id,)).fetchone()


def _pregnancy(db, pid):
    p = db.execute("SELECT * FROM ob_pregnancies WHERE id = ?", (pid,)).fetchone()
    if p is None:
        abort(404)
    return p


def _active_pregnancy(db, patient_id):
    return db.execute(
        "SELECT * FROM ob_pregnancies WHERE patient_id = ? AND status = 'Active' ORDER BY id DESC LIMIT 1",
        (patient_id,),
    ).fetchone()


def _edd_from_lmp(lmp_str):
    if not lmp_str:
        return None
    try:
        d = date.fromisoformat(lmp_str)
    except ValueError:
        return None
    return (d + timedelta(days=280)).isoformat()


def _gest_age(visit_date_str, lmp_str):
    """Return (weeks, days) or (None, None) if they cannot be computed."""
    if not visit_date_str or not lmp_str:
        return (None, None)
    try:
        vd = date.fromisoformat(visit_date_str)
        ld = date.fromisoformat(lmp_str)
    except ValueError:
        return (None, None)
    delta = (vd - ld).days
    if delta < 0:
        return (None, None)
    return (delta // 7, delta % 7)


def _date_field(form, name, errors, invalid_message, required=False, required_message=None):
    value = (form.get(name) or "").strip()
    if not value:
        if required:
            errors.append(required_message or f"{name} is required.")
        return ""
    try:
        date.fromisoformat(value)
    except ValueError:
        errors.append(invalid_message)
    return value


def _int_field(form, name, label, errors, maximum):
    value = (form.get(name) or "").strip()
    if not value:
        return None
    if not value.isdigit():
        errors.append(f"{label} must be a whole number.")
        return value
    number = int(value)
    if number > maximum:
        errors.append(f"{label} must be between 0 and {maximum}.")
        return value
    return number


def _float_field(form, name, label, errors, maximum):
    value = (form.get(name) or "").strip()
    if not value:
        return None
    try:
        number = float(value)
    except ValueError:
        errors.append(f"{label} must be a number between 0 and {maximum}.")
        return value
    if number < 0 or number > maximum:
        errors.append(f"{label} must be a number between 0 and {maximum}.")
        return value
    return round(number, 2)


def _pregnancy_form(form):
    errors = []
    data = {
        "lmp_date": _date_field(form, "lmp_date", errors, "Enter a valid last menstrual period (LMP) date."),
        "edd_date": _date_field(form, "edd_date", errors, "Enter a valid expected delivery date (EDD)."),
        "gravida": _int_field(form, "gravida", "Gravida", errors, 50),
        "para": _int_field(form, "para", "Para", errors, 50),
        "abortus": _int_field(form, "abortus", "Abortus", errors, 50),
        "living": _int_field(form, "living", "Living children", errors, 50),
        "notes": (form.get("notes") or "").strip()[:2000],
    }
    if data["lmp_date"] and not data["edd_date"]:
        data["edd_date"] = _edd_from_lmp(data["lmp_date"]) or ""
    return data, errors


def _visit_form(form, pregnancy):
    errors = []
    data = {
        "visit_date": _date_field(form, "visit_date", errors, "Enter a valid visit date.", required=True,
                                  required_message="Visit date is required."),
        "gest_weeks": _int_field(form, "gest_weeks", "Gestational age (weeks)", errors, 60),
        "gest_days": _int_field(form, "gest_days", "Gestational age (days)", errors, 6),
        "weight_kg": _float_field(form, "weight_kg", "Weight (kg)", errors, 300),
        "bp_systolic": _int_field(form, "bp_systolic", "Systolic BP", errors, 300),
        "bp_diastolic": _int_field(form, "bp_diastolic", "Diastolic BP", errors, 200),
        "fundal_height_cm": _float_field(form, "fundal_height_cm", "Fundal height (cm)", errors, 60),
        "fetal_heart": (form.get("fetal_heart") or "").strip()[:120],
        "complaints": (form.get("complaints") or "").strip()[:2000],
        "plan": (form.get("plan") or "").strip()[:2000],
        "next_visit_date": _date_field(form, "next_visit_date", errors, "Enter a valid next visit date."),
    }
    if not data["gest_weeks"] and pregnancy["lmp_date"] and data["visit_date"]:
        weeks, days = _gest_age(data["visit_date"], pregnancy["lmp_date"])
        if weeks is not None:
            data["gest_weeks"], data["gest_days"] = weeks, days
    return data, errors


def _flash_errors(errors):
    for error in errors:
        flash(error, "error")


@bp.route("/")
@requires("anc", "view")
def index():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    status = (request.args.get("status") or "Active").strip()
    where, params = [], []
    if status in ("Active", "Closed"):
        where.append("p.status = ?")
        params.append(status)
    if q:
        where.append("(pt.full_name LIKE ? OR pt.mrn LIKE ? OR pt.phone LIKE ?)")
        like = f"%{q}%"
        params.extend([like, like, like])
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    rows = db.execute(
        f"""SELECT p.*, pt.full_name AS patient_name, pt.mrn AS patient_mrn, pt.gender AS patient_gender,
                   pt.date_of_birth AS patient_dob
            FROM ob_pregnancies p
            JOIN patients pt ON pt.id = p.patient_id AND pt.deleted = 0
            {where_sql}
            ORDER BY p.created_at DESC, p.id DESC
            LIMIT 300""",
        params,
    ).fetchall()
    return render_template("obstetrics/index.html", rows=rows, q=q, status=status)


@bp.route("/find-patient")
@requires("anc", "view")
def find_patient():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    rows = []
    if len(q) >= 2:
        like = f"%{q}%"
        rows = db.execute("""SELECT id, full_name, mrn, gender, phone FROM patients
                              WHERE deleted = 0 AND (full_name LIKE ? OR mrn LIKE ? OR phone LIKE ?)
                              ORDER BY full_name LIMIT 30""", (like, like, like)).fetchall()
    return render_template("obstetrics/find_patient.html", rows=rows, q=q)


@bp.route("/patient/<int:patient_id>")
@requires("anc", "view")
def patient_page(patient_id):
    db = get_db()
    pt = _patient(db, patient_id)
    if pt is None:
        abort(404)
    preg = db.execute("SELECT * FROM ob_pregnancies WHERE patient_id = ? ORDER BY id DESC", (patient_id,)).fetchall()
    active = [p for p in preg if p["status"] == "Active"]
    closed = [p for p in preg if p["status"] != "Active"]
    return render_template("obstetrics/patient.html", pt=pt, active=active, closed=closed)


@bp.route("/patient/<int:patient_id>/new", methods=("GET", "POST"))
@requires("anc", "create")
def new_pregnancy(patient_id):
    db = get_db()
    pt = _patient(db, patient_id)
    if pt is None:
        abort(404)
    existing = _active_pregnancy(db, patient_id)
    if existing is not None and request.method == "GET":
        flash("This patient already has an active pregnancy episode. Close it before starting a new one.", "error")
        return redirect(url_for("obstetrics.pregnancy_view", pid=existing["id"]))
    if request.method == "POST":
        if existing is not None:
            flash("This patient already has an active pregnancy episode.", "error")
            return redirect(url_for("obstetrics.patient_page", patient_id=patient_id))
        data, errors = _pregnancy_form(request.form)
        if errors:
            _flash_errors(errors)
            return render_template("obstetrics/pregnancy_new.html", pt=pt, form=data, today=date.today().isoformat())
        cur = db.execute(
            """INSERT INTO ob_pregnancies (patient_id, status, lmp_date, edd_date, gravida, para, abortus, living,
                                            notes, created_by)
               VALUES (?, 'Active', ?, ?, ?, ?, ?, ?, ?, ?)""",
            (patient_id, data["lmp_date"] or None, data["edd_date"] or None, data["gravida"], data["para"],
             data["abortus"], data["living"], data["notes"] or None, g.user["id"]),
        )
        pid = cur.lastrowid
        audit("create", "ob_pregnancy", pid)
        db.commit()
        flash("Pregnancy episode created.", "success")
        return redirect(url_for("obstetrics.pregnancy_view", pid=pid))
    empty = {k: "" for k in ("lmp_date", "edd_date", "gravida", "para", "abortus", "living", "notes")}
    return render_template("obstetrics/pregnancy_new.html", pt=pt, form=empty, today=date.today().isoformat())


@bp.route("/pregnancy/<int:pid>")
@requires("anc", "view")
def pregnancy_view(pid):
    db = get_db()
    p = _pregnancy(db, pid)
    pt = _patient(db, p["patient_id"])
    if pt is None:
        abort(404)
    visits = db.execute(
        """SELECT v.*, u.full_name AS recorded_by_name
           FROM ob_anc_visits v
           LEFT JOIN users u ON u.id = v.recorded_by
           WHERE v.pregnancy_id = ?
           ORDER BY v.visit_date DESC, v.id DESC""",
        (pid,),
    ).fetchall()
    return render_template("obstetrics/pregnancy_view.html", p=p, pt=pt, visits=visits)


@bp.route("/pregnancy/<int:pid>/edit", methods=("GET", "POST"))
@requires("anc", "edit")
def pregnancy_edit(pid):
    db = get_db()
    p = _pregnancy(db, pid)
    pt = _patient(db, p["patient_id"])
    if pt is None:
        abort(404)
    if request.method == "POST":
        data, errors = _pregnancy_form(request.form)
        if errors:
            _flash_errors(errors)
            return render_template("obstetrics/pregnancy_edit.html", p=p, pt=pt, form=data)
        db.execute(
            """UPDATE ob_pregnancies SET lmp_date=?, edd_date=?, gravida=?, para=?, abortus=?, living=?, notes=?
               WHERE id=?""",
            (data["lmp_date"] or None, data["edd_date"] or None, data["gravida"], data["para"], data["abortus"],
             data["living"], data["notes"] or None, pid),
        )
        audit("update", "ob_pregnancy", pid)
        db.commit()
        flash("Pregnancy details saved.", "success")
        return redirect(url_for("obstetrics.pregnancy_view", pid=pid))
    return render_template("obstetrics/pregnancy_edit.html", p=p, pt=pt, form=dict(p))


@bp.route("/pregnancy/<int:pid>/close", methods=("POST",))
@requires("anc", "edit")
def pregnancy_close(pid):
    db = get_db()
    p = _pregnancy(db, pid)
    if p["status"] != "Active":
        flash("This pregnancy episode is already closed.", "error")
        return redirect(url_for("obstetrics.pregnancy_view", pid=pid))
    reason = (request.form.get("closed_reason") or "").strip()[:500] or None
    db.execute(
        """UPDATE ob_pregnancies SET status='Closed', closed_reason=?, closed_at=datetime('now','localtime'),
                                     closed_by=? WHERE id=?""",
        (reason, g.user["id"], pid),
    )
    audit("close", "ob_pregnancy", pid)
    db.commit()
    flash("Pregnancy episode closed.", "success")
    return redirect(url_for("obstetrics.pregnancy_view", pid=pid))


@bp.route("/pregnancy/<int:pid>/visit/new", methods=("GET", "POST"))
@requires("anc", "create")
def visit_new(pid):
    db = get_db()
    p = _pregnancy(db, pid)
    pt = _patient(db, p["patient_id"])
    if pt is None:
        abort(404)
    if p["status"] != "Active":
        flash("This pregnancy episode is closed. Reopen is not supported in M1.", "error")
        return redirect(url_for("obstetrics.pregnancy_view", pid=pid))
    today = date.today().isoformat()
    if request.method == "POST":
        data, errors = _visit_form(request.form, p)
        if errors:
            _flash_errors(errors)
            return render_template("obstetrics/visit_new.html", p=p, pt=pt, form=data, today=today)
        db.execute(
            """INSERT INTO ob_anc_visits (pregnancy_id, visit_date, gest_weeks, gest_days, weight_kg,
                                          bp_systolic, bp_diastolic, fundal_height_cm, fetal_heart, complaints, plan,
                                          next_visit_date, recorded_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (pid, data["visit_date"], data["gest_weeks"], data["gest_days"], data["weight_kg"], data["bp_systolic"],
             data["bp_diastolic"], data["fundal_height_cm"], data["fetal_heart"] or None, data["complaints"] or None,
             data["plan"] or None, data["next_visit_date"] or None, g.user["id"]),
        )
        vid = db.execute("SELECT last_insert_rowid()").fetchone()[0]
        audit("create", "ob_anc_visit", vid)
        db.commit()
        flash("ANC visit recorded.", "success")
        return redirect(url_for("obstetrics.pregnancy_view", pid=pid))
    empty = {"visit_date": today}
    return render_template("obstetrics/visit_new.html", p=p, pt=pt, form=empty, today=today)


@bp.route("/visit/<int:vid>/edit", methods=("GET", "POST"))
@requires("anc", "edit")
def visit_edit(vid):
    db = get_db()
    v = db.execute("SELECT * FROM ob_anc_visits WHERE id = ?", (vid,)).fetchone()
    if v is None:
        abort(404)
    p = _pregnancy(db, v["pregnancy_id"])
    pt = _patient(db, p["patient_id"])
    if pt is None:
        abort(404)
    if p["status"] != "Active":
        flash("This pregnancy episode is closed.", "error")
        return redirect(url_for("obstetrics.pregnancy_view", pid=p["id"]))
    if request.method == "POST":
        data, errors = _visit_form(request.form, p)
        if errors:
            _flash_errors(errors)
            return render_template("obstetrics/visit_edit.html", p=p, pt=pt, v=v, form=data)
        db.execute(
            """UPDATE ob_anc_visits SET visit_date=?, gest_weeks=?, gest_days=?, weight_kg=?, bp_systolic=?,
                                         bp_diastolic=?, fundal_height_cm=?, fetal_heart=?, complaints=?, plan=?,
                                         next_visit_date=?, updated_at=datetime('now','localtime'), updated_by=?
               WHERE id=?""",
            (data["visit_date"], data["gest_weeks"], data["gest_days"], data["weight_kg"], data["bp_systolic"],
             data["bp_diastolic"], data["fundal_height_cm"], data["fetal_heart"] or None, data["complaints"] or None,
             data["plan"] or None, data["next_visit_date"] or None, g.user["id"], vid),
        )
        audit("update", "ob_anc_visit", vid)
        db.commit()
        flash("ANC visit updated.", "success")
        return redirect(url_for("obstetrics.pregnancy_view", pid=p["id"]))
    return render_template("obstetrics/visit_edit.html", p=p, pt=pt, v=v, form=dict(v))


@bp.route("/pregnancy/<int:pid>/print")
@requires("anc", "print")
def pregnancy_print(pid):
    db = get_db()
    p = _pregnancy(db, pid)
    pt = _patient(db, p["patient_id"])
    if pt is None:
        abort(404)
    visits = db.execute(
        """SELECT v.*, u.full_name AS recorded_by_name
           FROM ob_anc_visits v
           LEFT JOIN users u ON u.id = v.recorded_by
           WHERE v.pregnancy_id = ?
           ORDER BY v.visit_date ASC, v.id ASC""",
        (pid,),
    ).fetchall()
    audit("print", "ob_pregnancy", pid)
    db.commit()
    return render_template("obstetrics/pregnancy_print.html", p=p, pt=pt, visits=visits)
