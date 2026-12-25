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
    view = request.args.get("view") if request.args.get("view") in ("high", "overdue") else ""
    if view:
        status = "Active"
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
            LIMIT {2000 if view else 300}""",
        params,
    ).fetchall()
    rows = [_list_row(db, r) for r in rows]
    if view == "high":
        rows = [r for r in rows if r["risk"] == "High"]
    elif view == "overdue":
        rows = sorted((r for r in rows if r["overdue"]), key=lambda r: r["overdue"])
    counts = _list_counts(db)
    return render_template("obstetrics/index.html", rows=rows, q=q, status=status, view=view, counts=counts)


def _list_row(db, r):
    """A list row with its risk level and missed next-visit date."""
    v = last_visit(db, r["id"])
    d = dict(r)
    d["risk"] = risk_summary(db, r, r["patient_dob"])["level"]
    d["overdue"] = overdue_since(v, r)
    d["weeks"] = gest_weeks_now(r) if r["status"] == "Active" else None
    return d


def _list_counts(db):
    """{'high': n, 'overdue': n} over the active pregnancies."""
    high = overdue = 0
    for r in db.execute("""SELECT p.*, pt.date_of_birth AS patient_dob FROM ob_pregnancies p
                           JOIN patients pt ON pt.id = p.patient_id AND pt.deleted = 0 WHERE p.status = 'Active'"""):
        d = _list_row(db, r)
        high += d["risk"] == "High"
        overdue += bool(d["overdue"])
    return {"high": high, "overdue": overdue}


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
    risks = {p["id"]: risk_summary(db, p, pt["date_of_birth"])["level"] for p in active}
    return render_template("obstetrics/patient.html", pt=pt, active=active, closed=closed, risks=risks)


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
    from .groupchart import elsewhere
    for f in elsewhere(db, patient_id):
        if f["pregnancy"]:
            flash(f"An active pregnancy is already recorded at {f['name']}. Read that record before you start a new one.", "warning")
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
    from .modules import can
    tests, weeks = schedule(db, p)
    return render_template("obstetrics/pregnancy_view.html", p=p, pt=pt, visits=visits,
                           risk=risk_summary(db, p, pt["date_of_birth"]), risk_factors=RISK_FACTORS,
                           overdue=overdue_since(visits[0] if visits else None, p), tests=tests, weeks=weeks,
                           close_outcomes=CLOSE_OUTCOMES, management=MANAGEMENT, mtps=mtp_requests(db, pid),
                           mtp_indications=[i for i, _l in MTP_INDICATIONS], mtp_methods=MTP_METHODS,
                           gest_days=gest_days_now(p) if p["status"] == "Active" else None,
                           labour_open=(db.execute("SELECT id FROM ob_labours WHERE pregnancy_id = ? AND status = 'In labour'",
                                                   (pid,)).fetchone() or [None])[0],
                           visits_open=open_visits(db, p["patient_id"])
                           if can("anc", "create") and can("emr_patients", "consult") else [])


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
    f = request.form
    reason = (f.get("closed_reason") or "").strip()[:500] or None
    outcome, management = f.get("outcome"), f.get("management") or None
    errors = []
    if outcome not in CLOSE_OUTCOMES:
        errors.append("Choose how the pregnancy ended.")
    if management and management not in MANAGEMENT:
        errors.append("Choose a value from the list.")
    end_date = (f.get("outcome_date") or "").strip()
    try:
        end_date = date.fromisoformat(end_date).isoformat() if end_date else date.today().isoformat()
        if end_date > date.today().isoformat():
            errors.append("The date the pregnancy ended can't be in the future.")
    except ValueError:
        errors.append("Enter a valid date.")
    if outcome in ("Transferred care", "Other") and not reason:
        errors.append("Enter the reason.")
    if errors:
        _flash_errors(errors)
        return redirect(url_for("obstetrics.pregnancy_view", pid=pid))
    weeks = gest_weeks_now(p, date.fromisoformat(end_date))
    db.execute(
        """UPDATE ob_pregnancies SET status='Closed', closed_reason=?, outcome=?, outcome_date=?, end_gest_weeks=?,
                                     management=?, closed_at=datetime('now','localtime'), closed_by=? WHERE id=?""",
        (reason, outcome, end_date, weeks, management, g.user["id"], pid),
    )
    audit("close", "ob_pregnancy", pid, outcome)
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
        vid = db.execute(
            """INSERT INTO ob_anc_visits (pregnancy_id, visit_date, gest_weeks, gest_days, weight_kg,
                                          bp_systolic, bp_diastolic, fundal_height_cm, fetal_heart, complaints, plan,
                                          next_visit_date, recorded_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (pid, data["visit_date"], data["gest_weeks"], data["gest_days"], data["weight_kg"], data["bp_systolic"],
             data["bp_diastolic"], data["fundal_height_cm"], data["fetal_heart"] or None, data["complaints"] or None,
             data["plan"] or None, data["next_visit_date"] or None, g.user["id"]),
        ).lastrowid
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
    tests, _weeks = schedule(db, p)
    return render_template("obstetrics/pregnancy_print.html", p=p, pt=pt, visits=visits,
                           risk=risk_summary(db, p, pt["date_of_birth"]), tests=tests)


# ---------------------------------------------------------------- M2: risk, investigations, overdue visits

# Recorded risk factors (name → level). Saudi MOH / WHO antenatal-care risk lists; the clinician ticks what applies.
RISK_FACTORS = [
    ("Pre-existing diabetes", "High"),
    ("Chronic hypertension", "High"),
    ("Pre-eclampsia in this pregnancy", "High"),
    ("Cardiac disease", "High"),
    ("Renal disease", "High"),
    ("Sickle cell disease", "High"),
    ("Multiple pregnancy", "High"),
    ("Placenta praevia", "High"),
    ("Previous stillbirth or neonatal death", "High"),
    ("Rhesus isoimmunisation", "High"),
    ("Fetal growth restriction", "High"),
    ("Previous caesarean section", "Moderate"),
    ("Previous preterm birth", "Moderate"),
    ("Previous pre-eclampsia", "Moderate"),
    ("Gestational diabetes", "Moderate"),
    ("Recurrent miscarriage (3 or more)", "Moderate"),
    ("Previous postpartum haemorrhage", "Moderate"),
    ("Thyroid disease", "Moderate"),
    ("Epilepsy", "Moderate"),
    ("Anaemia (Hb below 10 g/dL)", "Moderate"),
    ("BMI 35 or more", "Moderate"),
    ("Hepatitis B, HIV or syphilis positive", "Moderate"),
]
RISK_LEVEL = dict(RISK_FACTORS)
RISK_LEVELS = ["High", "Moderate", "Low"]
# Flags worked out from the record (never stored), shown beside the recorded factors.
DERIVED_FLAGS = ["Maternal age under 18", "Maternal age 35 or over", "Maternal age 40 or over", "Para 5 or more",
                 "Raised BP at the last visit (140/90 or more)", "41 weeks or more"]
# Antenatal test statuses on the pregnancy page.
TEST_STATUSES = ["Not due yet", "Due now", "Window passed", "Ordered", "Result ready", "Gestation unknown"]

# Starter antenatal test schedule (MOH / WHO): name, from week, to week. Services are mapped by the hospital.
SEED_TESTS = [
    ("Complete blood count (booking)", 0, 16), ("Blood group and Rh", 0, 16), ("Antibody screen", 0, 16),
    ("Hepatitis B surface antigen", 0, 16), ("HIV screening", 0, 16), ("Syphilis serology", 0, 16),
    ("Rubella IgG", 0, 16), ("Urine analysis and culture", 0, 16), ("Fasting glucose or HbA1c", 0, 16),
    ("Dating ultrasound", 11, 14), ("Anomaly ultrasound", 18, 22), ("Oral glucose tolerance test", 24, 28),
    ("Complete blood count (28 weeks)", 28, 28), ("Growth ultrasound", 32, 36), ("Group B streptococcus swab", 35, 37),
]


def seed_tests(db):
    """The starter antenatal test schedule, once (an empty table only)."""
    if db.execute("SELECT 1 FROM ob_anc_tests LIMIT 1").fetchone():
        return
    for i, (name, lo, hi) in enumerate(SEED_TESTS, 1):
        db.execute("INSERT INTO ob_anc_tests (name, from_week, to_week, sort_order) VALUES (?, ?, ?, ?)",
                   (name, lo, hi, i * 10))


def gest_weeks_now(p, today=None):
    """Completed weeks of gestation today (from the LMP, else the EDD), or None."""
    today = today or date.today()
    start = None
    try:
        if p["lmp_date"]:
            start = date.fromisoformat(p["lmp_date"])
        elif p["edd_date"]:
            start = date.fromisoformat(p["edd_date"]) - timedelta(days=280)
    except ValueError:
        return None
    if start is None or start > today:
        return None
    return (today - start).days // 7


def _age(dob, today):
    try:
        d = date.fromisoformat(dob[:10])
    except (TypeError, ValueError):
        return None
    return today.year - d.year - ((today.month, today.day) < (d.month, d.day))


def derived_flags(p, dob, last_bp, today=None):
    """[(flag, level)] worked out from the record: maternal age, parity, BP at the last visit, post-dates."""
    today = today or date.today()
    out = []
    age = _age(dob, today) if dob else None
    if age is not None:
        if age < 18:
            out.append(("Maternal age under 18", "Moderate"))
        elif age >= 40:
            out.append(("Maternal age 40 or over", "High"))
        elif age >= 35:
            out.append(("Maternal age 35 or over", "Moderate"))
    if p["para"] is not None and p["para"] >= 5:
        out.append(("Para 5 or more", "Moderate"))
    if last_bp and ((last_bp[0] or 0) >= 140 or (last_bp[1] or 0) >= 90):
        out.append(("Raised BP at the last visit (140/90 or more)", "High"))
    weeks = gest_weeks_now(p, today)
    if p["status"] == "Active" and weeks is not None and weeks >= 41:
        out.append(("41 weeks or more", "Moderate"))
    return out


def recorded_factors(assessment):
    import json
    if assessment is None:
        return []
    try:
        names = json.loads(assessment["factors"] or "[]")
    except ValueError:
        names = []
    return [(n, RISK_LEVEL[n]) for n in names if n in RISK_LEVEL]


def risk_level(factors):
    """High if any High factor, else Moderate if any factor, else Low."""
    levels = {lvl for _n, lvl in factors}
    return "High" if "High" in levels else "Moderate" if levels else "Low"


def latest_assessment(db, pid):
    return db.execute("""SELECT a.*, u.full_name AS assessed_by_name FROM ob_risk_assessments a
                         LEFT JOIN users u ON u.id = a.assessed_by WHERE a.pregnancy_id = ?
                         ORDER BY a.id DESC LIMIT 1""", (pid,)).fetchone()


def last_visit(db, pid):
    return db.execute("""SELECT * FROM ob_anc_visits WHERE pregnancy_id = ? ORDER BY visit_date DESC, id DESC
                         LIMIT 1""", (pid,)).fetchone()


def risk_summary(db, p, dob):
    """{'level', 'recorded', 'derived', 'assessment'} for a pregnancy."""
    a = latest_assessment(db, p["id"])
    v = last_visit(db, p["id"])
    recorded = recorded_factors(a)
    derived = derived_flags(p, dob, (v["bp_systolic"], v["bp_diastolic"]) if v else None)
    extra = [("Other", "Moderate")] if a is not None and a["other"] else []
    return {"level": risk_level(recorded + derived + extra), "recorded": recorded, "derived": derived,
            "assessment": a}


def overdue_since(v, p, today=None):
    """The missed next-visit date when an active pregnancy's latest visit asked for a return before today."""
    today = (today or date.today()).isoformat()
    if p["status"] == "Active" and v is not None and v["next_visit_date"] and v["next_visit_date"] < today:
        return v["next_visit_date"]
    return None


def schedule(db, p):
    """Each active antenatal test with its status for this pregnancy (latest non-cancelled order wins)."""
    weeks = gest_weeks_now(p)
    orders = {}
    for r in db.execute("""SELECT i.test_id, o.id AS order_id, o.order_no, o.status, o.work_status, o.ordered_at,
                                  r.status AS result_status, r.authorised_at
                           FROM ob_investigations i JOIN service_orders o ON o.id = i.service_order_id
                           LEFT JOIN diag_results r ON r.order_id = o.id
                           WHERE i.pregnancy_id = ? AND o.status != 'Cancelled' ORDER BY i.id""", (p["id"],)):
        orders[r["test_id"]] = r
    rows = []
    for t in db.execute("""SELECT t.*, s.name AS service_name FROM ob_anc_tests t LEFT JOIN services s ON s.id = t.service_id
                           WHERE t.active = 1 ORDER BY t.sort_order, t.id"""):
        o = orders.get(t["id"])
        if o is not None:
            status = "Result ready" if o["result_status"] == "Authorised" else "Ordered"
        elif weeks is None:
            status = "Gestation unknown"  # no LMP / EDD: orderable by hand, never pre-ticked
        elif weeks < t["from_week"]:
            status = "Not due yet"
        elif weeks <= t["to_week"]:
            status = "Due now"
        else:
            status = "Window passed"
        rows.append({"test": t, "order": o, "status": status,
                     "orderable": o is None and bool(t["service_id"]) and p["status"] == "Active"})
    return rows, weeks


def open_visits(db, patient_id):
    """The patient's visits that can still take orders (open, or closed today), newest first."""
    from .encounters import editable
    sql, params = """SELECT e.*, d.full_name AS doctor_name FROM encounters e JOIN doctors d ON d.id = e.doctor_id
                      WHERE e.patient_id = ? AND (e.status = 'Open'
                            OR (e.status = 'Closed' AND date(COALESCE(e.closed_at, e.encounter_at)) = date('now', 'localtime')))""", [patient_id]
    if g.user["role"] == "doctor":  # a doctor orders on their own visits only (get_encounter refuses the others)
        sql += " AND e.doctor_id = ?"
        params.append(g.user["doctor_id"])
    rows = db.execute(sql + " ORDER BY e.encounter_at DESC, e.id DESC LIMIT 20", params).fetchall()
    return [e for e in rows if editable(e)]


@bp.route("/pregnancy/<int:pid>/risk", methods=("POST",))
@requires("anc", "edit")
def risk_save(pid):
    """Record a risk assessment: the ticked factors (the latest assessment counts; earlier ones are kept)."""
    import json
    db = get_db()
    p = _pregnancy(db, pid)
    if p["status"] != "Active":
        flash("This pregnancy episode is closed.", "error")
        return redirect(url_for("obstetrics.pregnancy_view", pid=pid))
    factors = [n for n in request.form.getlist("factor") if n in RISK_LEVEL]
    other = (request.form.get("other") or "").strip()[:300] or None
    note = (request.form.get("note") or "").strip()[:500] or None
    aid = db.execute("""INSERT INTO ob_risk_assessments (pregnancy_id, factors, other, note, assessed_by)
                        VALUES (?, ?, ?, ?, ?)""", (pid, json.dumps(factors), other, note, g.user["id"])).lastrowid
    audit("create", "ob_risk_assessment", aid)
    db.commit()
    flash("Risk assessment recorded.", "success")
    return redirect(url_for("obstetrics.pregnancy_view", pid=pid) + "#risk")


@bp.route("/pregnancy/<int:pid>/investigations", methods=("POST",))
@requires("anc", "create")
def order_tests(pid):
    """Order the ticked antenatal tests on the patient's open visit, through the EMR order engine."""
    from . import orders
    from .encounters import EDIT_CLOSED, editable, get_encounter
    from .ipd import can_order, post_orders
    from .modules import can
    db = get_db()
    p = _pregnancy(db, pid)
    back = redirect(url_for("obstetrics.pregnancy_view", pid=pid) + "#investigations")
    if not can("emr_patients", "consult"):
        abort(403)  # ordering investigations is a doctor's act
    if p["status"] != "Active":
        flash("This pregnancy episode is closed.", "error")
        return back
    eid = request.form.get("encounter_id", type=int)
    if not eid:
        flash("Check the patient in first: antenatal tests are ordered on her open visit.", "error")
        return back
    e = get_encounter(eid)
    if e["patient_id"] != p["patient_id"]:
        abort(404)
    if not editable(e):
        flash("Services can only be ordered while the visit is open. " + EDIT_CLOSED, "error")
        return back
    ok, msg = can_order(db, e)
    if not ok:
        flash(msg, "error")
        return back
    wanted = {int(x) for x in request.form.getlist("test_id") if x.isdigit()}
    tests = [t for t in schedule(db, p)[0] if t["test"]["id"] in wanted and t["orderable"]]
    if not tests:
        flash("Tick at least one test that can be ordered.", "error")
        return back
    order_no, placed, errors = orders.place_services(
        db, e, [(t["test"]["service_id"], 1, "Routine", "ANC: " + t["test"]["name"]) for t in tests])
    if errors or not placed:
        db.rollback()
        for m in errors or ["Tick at least one test that can be ordered."]:
            flash(m, "error")
        return back
    by_service = {}
    for t in tests:
        by_service.setdefault(t["test"]["service_id"], t["test"]["id"])
    weeks = gest_weeks_now(p)
    for o in db.execute(f"SELECT id, service_id FROM service_orders WHERE id IN ({','.join('?' * len(placed))})", placed):
        iid = db.execute("""INSERT INTO ob_investigations (pregnancy_id, test_id, service_order_id, gest_weeks, ordered_by)
                            VALUES (?, ?, ?, ?, ?)""",
                         (pid, by_service[o["service_id"]], o["id"], weeks, g.user["id"])).lastrowid
        audit("create", "ob_investigation", iid)
    if e["encounter_type"] == "IP":
        post_orders(db, e, placed)
    db.commit()
    n = len(placed)
    flash((f"Order {order_no} placed: 1 antenatal test, to be billed at the front office." if n == 1 else
           f"Order {order_no} placed: {n} antenatal tests, to be billed at the front office.")
          if e["encounter_type"] != "IP" else f"Order {order_no} placed and charged to the IP account.", "success")
    return back


@bp.route("/test-schedule", methods=("GET", "POST"))
@requires("anc", "view")
def test_schedule():
    """The antenatal test schedule: each test's gestational window and the Service Master service it orders."""
    from .modules import require
    db = get_db()
    if request.method == "POST":
        require("anc", "edit")
        f = request.form
        tid = f.get("test_id", type=int)
        name = " ".join((f.get("name") or "").split())[:120]
        sid = f.get("service_id", type=int)
        lo, hi = f.get("from_week", type=int), f.get("to_week", type=int)
        errors = []
        if not name:
            errors.append("Enter the test name.")
        if lo is None or hi is None or not 0 <= lo <= hi <= 42:
            errors.append("Weeks: from 0 to 42, and the start not after the end.")
        if sid and db.execute("""SELECT 1 FROM services v JOIN service_categories c ON c.id = v.category_id
                                 WHERE v.id = ? AND v.active = 1 AND c.name != 'Surgery'""", (sid,)).fetchone() is None:
            errors.append("Choose an active service that is not a surgery.")
        dup = db.execute("SELECT id FROM ob_anc_tests WHERE name = ? COLLATE NOCASE AND id != ?", (name, tid or 0)).fetchone()
        if dup:
            errors.append("A test with this name is already in the schedule.")
        if errors:
            _flash_errors(errors)
            return redirect(url_for("obstetrics.test_schedule"))
        active = 1 if f.get("active") else 0
        if tid:
            if db.execute("SELECT 1 FROM ob_anc_tests WHERE id = ?", (tid,)).fetchone() is None:
                abort(404)
            db.execute("""UPDATE ob_anc_tests SET name = ?, service_id = ?, from_week = ?, to_week = ?, active = ?
                          WHERE id = ?""", (name, sid or None, lo, hi, active, tid))
            audit("edit", "ob_anc_test", tid)
        else:
            nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM ob_anc_tests").fetchone()[0]
            tid = db.execute("""INSERT INTO ob_anc_tests (name, service_id, from_week, to_week, sort_order, active)
                                VALUES (?, ?, ?, ?, ?, 1)""", (name, sid or None, lo, hi, nxt)).lastrowid
            audit("create", "ob_anc_test", tid)
        db.commit()
        flash("Antenatal test schedule saved.", "success")
        return redirect(url_for("obstetrics.test_schedule"))
    tests = db.execute("""SELECT t.*, s.name AS service_name, s.code AS service_code FROM ob_anc_tests t
                          LEFT JOIN services s ON s.id = t.service_id ORDER BY t.sort_order, t.id""").fetchall()
    services = db.execute("""SELECT v.id, v.code, v.name, c.name AS category FROM services v
                             JOIN service_categories c ON c.id = v.category_id
                             WHERE v.active = 1 AND c.name != 'Surgery' ORDER BY c.name, v.name""").fetchall()
    return render_template("obstetrics/test_schedule.html", tests=tests, services=services)


# ---------------------------------------------------------------- M3-3: early pregnancy loss and MTP

# How a pregnancy episode closes by hand. "Delivered" comes from a delivery (M3-2); "Termination (MTP)" only from a
# performed, committee-approved MTP request.
CLOSE_OUTCOMES = ["Complete miscarriage", "Incomplete miscarriage", "Missed miscarriage", "Ectopic pregnancy",
                  "Molar pregnancy", "Transferred care", "Other"]
OUTCOMES = CLOSE_OUTCOMES + ["Delivered", "Termination (MTP)"]
MANAGEMENT = ["Expectant", "Medical", "Surgical (evacuation)", "Surgical (laparoscopy / laparotomy)"]
MTP_STATUSES = ["Requested", "Approved", "Rejected", "Performed", "Cancelled"]
MTP_METHODS = ["Medical", "Surgical"]
# Indications and the gestation (days) up to which each may be approved (MOH, Law of Practicing Healthcare
# Professions, Art. 22 and implementing regulation 22-1): first 40 days – a legitimate reason; up to 120 days – a
# serious threat to the mother's health; after 120 days – only to save the mother's life.
MTP_INDICATIONS = [
    ("To save the mother's life", None),
    ("Serious threat to the mother's health", 120),
    ("Other legitimate reason (first 40 days)", 40),
]
MTP_LIMIT = dict(MTP_INDICATIONS)
COMMITTEE_MIN = 3


def mtp_problem(indication, gest_days):
    """Why an MTP with this indication can't be approved / performed at this gestation (None when it can)."""
    if indication not in MTP_LIMIT:
        return "Choose the indication."
    if gest_days is None:
        return "Enter the gestation in days."
    limit = MTP_LIMIT[indication]
    if limit is not None and gest_days > limit:
        return ("After 120 days a termination is allowed only to save the mother's life." if limit == 120 else
                "After the first 40 days a termination needs a threat to the mother's health or life.")
    return None


def gest_days_now(p, today=None):
    """Days of gestation today (from the LMP, else the EDD), or None."""
    today = today or date.today()
    try:
        start = (date.fromisoformat(p["lmp_date"]) if p["lmp_date"] else
                 date.fromisoformat(p["edd_date"]) - timedelta(days=280) if p["edd_date"] else None)
    except ValueError:
        return None
    return (today - start).days if start and start <= today else None


def _mtp(db, mid):
    m = db.execute("""SELECT m.*, ru.full_name AS requested_by_name, du.full_name AS decided_by_name,
                             pu.full_name AS performed_by_name
                      FROM ob_mtp_requests m LEFT JOIN users ru ON ru.id = m.requested_by
                      LEFT JOIN users du ON du.id = m.decided_by LEFT JOIN users pu ON pu.id = m.performed_by
                      WHERE m.id = ?""", (mid,)).fetchone()
    if m is None:
        abort(404)
    return m


def mtp_requests(db, pid):
    import json
    out = []
    for m in db.execute("SELECT id FROM ob_mtp_requests WHERE pregnancy_id = ? ORDER BY id DESC", (pid,)):
        r = dict(_mtp(db, m["id"]))
        r["members"] = json.loads(r["committee"] or "[]")
        out.append(r)
    return out


def _mtp_back(pid):
    return redirect(url_for("obstetrics.pregnancy_view", pid=pid) + "#mtp")


@bp.route("/pregnancy/<int:pid>/mtp", methods=("POST",))
@requires("anc", "edit")
def mtp_request(pid):
    """Ask the medical committee for a termination (one open request per pregnancy)."""
    db = get_db()
    p = _pregnancy(db, pid)
    f = request.form
    errors = []
    if p["status"] != "Active":
        errors.append("This pregnancy episode is closed.")
    elif db.execute("SELECT 1 FROM ob_mtp_requests WHERE pregnancy_id = ? AND status IN ('Requested', 'Approved')",
                    (pid,)).fetchone():
        errors.append("This pregnancy already has an open MTP request.")
    days = f.get("gest_days", "").strip()
    days = int(days) if days.isdigit() else gest_days_now(p)
    indication = f.get("indication")
    summary = (f.get("clinical_summary") or "").strip()[:2000]
    if not errors:
        msg = mtp_problem(indication, days)
        if msg:
            errors.append(msg)
        elif not summary:
            errors.append("Enter the clinical summary for the committee.")
        elif days > 300:
            errors.append("Enter the gestation in days.")
    if errors:
        _flash_errors(errors)
        return _mtp_back(pid)
    mid = db.execute("""INSERT INTO ob_mtp_requests (pregnancy_id, gest_days, indication, clinical_summary, requested_by)
                        VALUES (?, ?, ?, ?, ?)""", (pid, days, indication, summary, g.user["id"])).lastrowid
    audit("create", "ob_mtp_request", mid)
    db.commit()
    flash("MTP request sent to the medical committee.", "success")
    return _mtp_back(pid)


@bp.route("/mtp/<int:mid>/decide", methods=("POST",))
@requires("anc", "approve")
def mtp_decide(mid):
    """Record the medical committee's decision: at least three members, the decision date and the director (or
    designee) who authenticated it. The person recording it can't be the one who asked."""
    import json
    db = get_db()
    m = _mtp(db, mid)
    f = request.form
    decision = f.get("decision")
    members = [{"name": " ".join((n or "").split())[:100], "specialty": " ".join((s or "").split())[:100]}
               for n, s in zip(f.getlist("member_name"), f.getlist("member_specialty"))]
    members = [x for x in members if x["name"]]
    director = " ".join((f.get("director") or "").split())[:100]
    note = (f.get("decision_note") or "").strip()[:1000]
    decided = (f.get("decision_date") or "").strip()
    errors = []
    if m["status"] != "Requested":
        errors.append("This request has already been decided.")
    elif m["requested_by"] == g.user["id"]:
        errors.append("The committee's decision must be recorded by someone other than the requester.")
    elif decision not in ("Approved", "Rejected"):
        errors.append("Choose approve or reject.")
    else:
        if len(members) < COMMITTEE_MIN or any(not x["specialty"] for x in members):
            errors.append("Name at least three committee members with their specialty.")
        if not director:
            errors.append("Enter the hospital director (or designee) who authenticated the decision.")
        try:
            if not decided or date.fromisoformat(decided) > date.today():
                raise ValueError
        except ValueError:
            errors.append("Enter the committee's decision date (not in the future).")
        if decision == "Rejected" and not note:
            errors.append("Enter the reason for rejecting.")
        if decision == "Approved":
            msg = mtp_problem(m["indication"], m["gest_days"])
            if msg:
                errors.append(msg)
    if errors:
        _flash_errors(errors)
        return _mtp_back(m["pregnancy_id"])
    db.execute("""UPDATE ob_mtp_requests SET status = ?, committee = ?, decision_date = ?, director = ?, decision_note = ?,
                  decided_at = datetime('now', 'localtime'), decided_by = ? WHERE id = ?""",
               (decision, json.dumps(members), decided, director, note or None, g.user["id"], mid))
    audit("decide", "ob_mtp_request", mid, decision)
    db.commit()
    flash("Committee decision recorded: approved." if decision == "Approved" else
          "Committee decision recorded: rejected.", "success")
    return _mtp_back(m["pregnancy_id"])


@bp.route("/mtp/<int:mid>/consent", methods=("POST",))
@requires("anc", "edit")
def mtp_consent(mid):
    """Record the woman's consent and her husband's / guardian's (both needed before the termination)."""
    db = get_db()
    m = _mtp(db, mid)
    f = request.form
    name = " ".join((f.get("guardian_name") or "").split())[:100]
    relation = " ".join((f.get("guardian_relation") or "").split())[:50]
    errors = []
    if m["status"] != "Approved":
        errors.append("Consents are recorded after the committee approves.")
    elif not f.get("woman_consent"):
        errors.append("Confirm the woman's informed consent.")
    elif not name or not relation:
        errors.append("Enter the husband's or guardian's name and relation.")
    if errors:
        _flash_errors(errors)
        return _mtp_back(m["pregnancy_id"])
    db.execute("""UPDATE ob_mtp_requests SET woman_consent_at = datetime('now', 'localtime'), guardian_name = ?,
                  guardian_relation = ?, guardian_consent_at = datetime('now', 'localtime'), consent_by = ? WHERE id = ?""",
               (name, relation, g.user["id"], mid))
    audit("consent", "ob_mtp_request", mid)
    db.commit()
    flash("Consents recorded.", "success")
    return _mtp_back(m["pregnancy_id"])


@bp.route("/mtp/<int:mid>/perform", methods=("POST",))
@requires("anc", "edit")
def mtp_perform(mid):
    """Record the termination: approved, both consents in place and the gestation still within the approved band.
    The pregnancy closes with the outcome 'Termination (MTP)'."""
    db = get_db()
    m = _mtp(db, mid)
    p = _pregnancy(db, m["pregnancy_id"])
    method = request.form.get("method")
    note = (request.form.get("performed_note") or "").strip()[:500] or None
    days = m["gest_days"] + (date.today() - date.fromisoformat(m["requested_at"][:10])).days
    errors = []
    if m["status"] != "Approved":
        errors.append("Only an approved request can be performed.")
    elif not m["woman_consent_at"] or not m["guardian_consent_at"]:
        errors.append("Record the woman's and the husband's / guardian's consent first.")
    elif method not in MTP_METHODS:
        errors.append("Choose the method.")
    else:
        msg = mtp_problem(m["indication"], days)
        if msg:
            errors.append(msg + " Ask the committee again.")
    if p["status"] != "Active":
        errors.append("This pregnancy episode is closed.")
    if errors:
        _flash_errors(errors)
        return _mtp_back(m["pregnancy_id"])
    db.execute("""UPDATE ob_mtp_requests SET status = 'Performed', method = ?, performed_note = ?,
                  performed_at = datetime('now', 'localtime'), performed_by = ? WHERE id = ?""",
               (method, note, g.user["id"], mid))
    db.execute("""UPDATE ob_pregnancies SET status = 'Closed', outcome = 'Termination (MTP)', closed_reason = ?,
                  outcome_date = date('now', 'localtime'), end_gest_weeks = ?, management = ?,
                  closed_at = datetime('now', 'localtime'), closed_by = ? WHERE id = ?""",
               (m["indication"], days // 7, "Medical" if method == "Medical" else "Surgical (evacuation)",
                g.user["id"], p["id"]))
    audit("perform", "ob_mtp_request", mid)
    audit("close", "ob_pregnancy", p["id"], "Termination (MTP)")
    db.commit()
    flash("Termination recorded; the pregnancy episode is closed.", "success")
    return _mtp_back(m["pregnancy_id"])


@bp.route("/mtp/<int:mid>/cancel", methods=("POST",))
@requires("anc", "edit")
def mtp_cancel(mid):
    db = get_db()
    m = _mtp(db, mid)
    reason = (request.form.get("cancel_reason") or "").strip()[:300]
    if m["status"] not in ("Requested", "Approved"):
        flash("This request can no longer be cancelled.", "error")
    elif not reason:
        flash("Enter the reason.", "error")
    else:
        db.execute("UPDATE ob_mtp_requests SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, mid))
        audit("cancel", "ob_mtp_request", mid)
        db.commit()
        flash("MTP request cancelled.", "success")
    return _mtp_back(m["pregnancy_id"])


@bp.route("/mtp/<int:mid>/print")
@requires("anc", "print")
def mtp_print(mid):
    """The medical committee report with signature lines (audited)."""
    import json
    db = get_db()
    m = _mtp(db, mid)
    p = _pregnancy(db, m["pregnancy_id"])
    pt = _patient(db, p["patient_id"])
    audit("print", "ob_mtp_request", mid)
    db.commit()
    return render_template("obstetrics/mtp_print.html", m=m, p=p, pt=pt, members=json.loads(m["committee"] or "[]"))
