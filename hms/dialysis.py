"""Dialysis & Nephrology (HD): haemodialysis chair scheduling with CBAHI serology isolation,
vascular access tracking, pre/intra/post-dialysis flowsheets, dialyser/consumable lot tracking,
monthly Kt/V & URR adequacy trending, and RO water-quality QC logs.

Menu `dialysis` (view / create / edit / print), granted by hand.
"""
import math
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("dialysis", __name__, url_prefix="/dialysis")

ZONES = ["General", "Hep B isolation", "Hep C isolation", "HIV isolation"]
SEROLOGY = ["Negative", "Hep B positive", "Hep C positive", "HIV positive", "Unknown"]
PATIENT_STATUSES = ["Active", "On hold", "Transplanted", "Transferred", "Deceased"]
ACCESS_KINDS = ["AV fistula", "AV graft", "Tunnelled catheter", "Temporary catheter"]
ACCESS_STATUSES = ["Active", "Maturing", "Failed", "Removed"]
ACCESS_CHECKS = ["Good", "Weak thrill", "Redness", "Swelling", "Clotted"]
SHIFTS = ["Morning", "Afternoon", "Evening"]
SESSION_STATUSES = ["Scheduled", "In progress", "Completed", "Missed", "Cancelled"]
SAMPLE_POINTS = ["RO outlet", "Loop return", "Dialyser feed", "Carbon tank"]
QC_STATUSES = ["Pass", "Fail"]
HBV_STATUSES = ["Unknown", "Susceptible", "Vaccine immune", "Naturally immune", "HBsAg positive"]
SERVICE_CODE = "HD01"  # Haemodialysis session (Service Master, OP Procedures → Dialysis)

# MOH / GDIPC "Guidelines for Infection Prevention and Control in Dialysis Settings": hepatitis B results known before
# the first session (unknown → the unknown-viral-status machine); HBV-susceptible patients HBsAg monthly; vaccine-immune
# (anti-HBs > 10 only) anti-HBs yearly; naturally immune (anti-HBc + anti-HBs) no further HBV tests; anti-HCV negative
# patients ALT monthly and anti-HCV every 6 months.
SEROLOGY_DAYS = {"hbsag": 31, "anti_hbs": 365, "alt": 31, "anti_hcv": 183}
# AAMI / ISO 23500 dialysis water: maximum and action levels (action = 50 % of the maximum, act before it fails)
WATER_ACTION = {"endotoxin_eu_ml": 0.125, "bacteria_cfu_ml": 50.0}
WATER_DUE_DAYS = {"chlorine_ppm": 1, "bacteria_cfu_ml": 31, "endotoxin_eu_ml": 31}

SEED_CHAIRS = [
    ("HD-01", "Chair 1 (General)", "General", "M-101"),
    ("HD-02", "Chair 2 (General)", "General", "M-102"),
    ("HD-03", "Chair 3 (General)", "General", "M-103"),
    ("HD-04", "Chair 4 (General)", "General", "M-104"),
    ("HBV-01", "Isolation Chair B1", "Hep B isolation", "M-201"),
    ("HCV-01", "Isolation Chair C1", "Hep C isolation", "M-202"),
]

# CBAHI / AAMI water-quality limits for dialysis RO water
WATER_LIMITS = {
    "hardness_ppm": 17.0,
    "chlorine_ppm": 0.1,
    "endotoxin_eu_ml": 0.25,
    "bacteria_cfu_ml": 100.0,
}

ISOLATION_ZONE = {
    "Hep B positive": "Hep B isolation",
    "Hep C positive": "Hep C isolation",
    "HIV positive": "HIV isolation",
}


def seed_dialysis(db):
    """Starter haemodialysis chairs when empty; the unknown-viral-status chair and the session service when missing."""
    if db.execute("SELECT 1 FROM dialysis_chairs LIMIT 1").fetchone() is None:
        db.executemany(
            "INSERT OR IGNORE INTO dialysis_chairs (code, name, zone, machine_no) VALUES (?, ?, ?, ?)",
            SEED_CHAIRS,
        )
    if not db.execute("SELECT 1 FROM dialysis_chairs WHERE unknown_status = 1").fetchone():
        db.execute("""INSERT OR IGNORE INTO dialysis_chairs (code, name, zone, machine_no, unknown_status)
                      VALUES ('UNK-01', 'Unknown viral status chair', 'General', 'M-301', 1)""")
    cat = db.execute("SELECT id FROM service_categories WHERE name = 'OP Procedures'").fetchone()
    if cat and not db.execute("SELECT 1 FROM services WHERE code = ?", (SERVICE_CODE,)).fetchone():
        sub = db.execute("SELECT id FROM service_subcategories WHERE category_id = ? AND name = 'Dialysis'", (cat["id"],)).fetchone()
        sub_id = sub["id"] if sub else db.execute(
            "INSERT INTO service_subcategories (category_id, name, sort_order) VALUES (?, 'Dialysis', 80)", (cat["id"],)).lastrowid
        db.execute("""INSERT OR IGNORE INTO services (code, name, category_id, subcategory_id, price)
                      VALUES (?, 'Haemodialysis session', ?, ?, 900)""", (SERVICE_CODE, cat["id"], sub_id))


def _next_session_no(db):
    year = date.today().year
    row = db.execute(
        "SELECT session_no FROM dialysis_sessions WHERE session_no LIKE ? ORDER BY session_no DESC LIMIT 1",
        (f"HD{year}%",),
    ).fetchone()
    seq = int(row["session_no"][-6:]) + 1 if row else 1
    return f"HD{year}{seq:06d}"


def chair_problem(serology_status, zone, unknown_chair=0):
    """Serology isolation: Hep B / Hep C / HIV patients only on their matching isolation chair; a patient whose status
    is Unknown only on the unknown-viral-status chair (MOH dialysis IPC guideline); Negative patients on General chairs."""
    if serology_status == "Unknown":
        return None if unknown_chair else "A patient with unknown serology dialyses on the unknown viral status chair until the results are known."
    if unknown_chair:
        return "The unknown viral status chair is only for patients whose serology is not known yet."
    required = ISOLATION_ZONE.get(serology_status)
    if required and zone != required:
        return f"A {serology_status} patient must be assigned to a {required} chair."
    if not required and zone != "General":
        return f"Isolation chair ({zone}) is reserved for matching serology-positive patients only."
    return None


def serology_due(dp, today=None):
    """Tests due for a dialysis patient by the guideline schedule (list of texts)."""
    today = today or date.today()
    due = []
    def older(d, days):
        try:
            return d is None or (today - date.fromisoformat(d[:10])).days > days
        except ValueError:
            return True
    keys = dp.keys()
    hbv = dp["hbv_status"] if "hbv_status" in keys else None
    if dp["serology_status"] == "Unknown" or not hbv or hbv == "Unknown":
        due.append("Admission serology: HBsAg, anti-HBc, anti-HBs, anti-HCV, ALT")
        return due
    if hbv == "Susceptible" and older(dp["last_hbsag"], SEROLOGY_DAYS["hbsag"]):
        due.append("HBsAg (monthly – HBV susceptible)")
    if hbv == "Vaccine immune" and older(dp["last_anti_hbs"], SEROLOGY_DAYS["anti_hbs"]):
        due.append("Anti-HBs (yearly)")
    if dp["serology_status"] != "Hep C positive":
        if older(dp["last_alt"], SEROLOGY_DAYS["alt"]):
            due.append("ALT (monthly – anti-HCV negative)")
        if older(dp["last_anti_hcv"], SEROLOGY_DAYS["anti_hcv"]):
            due.append("Anti-HCV (every 6 months)")
    return due


def spktv(pre_urea, post_urea, hours, uf_litres, post_weight):
    """Single-pool Kt/V by Daugirdas second generation and URR %; None, None when the values don't allow it."""
    try:
        r = post_urea / pre_urea
        if not 0 < r < 1 or hours <= 0 or post_weight <= 0 or r - 0.008 * hours <= 0:
            return None, None
        ktv = -math.log(r - 0.008 * hours) + (4 - 3.5 * r) * (uf_litres or 0) / post_weight
        return round(ktv, 2), round((1 - r) * 100, 1)
    except (TypeError, ZeroDivisionError, ValueError):
        return None, None


def water_warnings(endotoxin=None, bacteria=None):
    """Action-level warnings (below the maximum, but act now)."""
    out = []
    if endotoxin is not None and WATER_ACTION["endotoxin_eu_ml"] <= endotoxin < WATER_LIMITS["endotoxin_eu_ml"]:
        out.append("Endotoxin at the action level (0.125 EU/mL)")
    if bacteria is not None and WATER_ACTION["bacteria_cfu_ml"] <= bacteria < WATER_LIMITS["bacteria_cfu_ml"]:
        out.append("Bacteria at the action level (50 CFU/mL)")
    return out


def water_due(db):
    """Water tests that are due: total chlorine daily (before the first shift), cultures and endotoxin monthly."""
    out = []
    labels = {"chlorine_ppm": "Total chlorine (daily)", "bacteria_cfu_ml": "Bacterial culture (monthly)",
              "endotoxin_eu_ml": "Endotoxin (monthly)"}
    for col, days in WATER_DUE_DAYS.items():
        last = db.execute(f"SELECT MAX(tested_at) FROM dialysis_water_qc WHERE {col} IS NOT NULL").fetchone()[0]
        if last is None or (date.today() - date.fromisoformat(last[:10])).days >= days:
            out.append(labels[col])
    return out


def evaluate_water_qc(hardness=None, chlorine=None, endotoxin=None, bacteria=None):
    """Return ('Pass' | 'Fail', [reasons]) against AAMI / CBAHI haemodialysis water limits."""
    reasons = []
    if hardness is not None and hardness > WATER_LIMITS["hardness_ppm"]:
        reasons.append("Hardness above 17 ppm")
    if chlorine is not None and chlorine > WATER_LIMITS["chlorine_ppm"]:
        reasons.append("Chlorine above 0.1 ppm")
    if endotoxin is not None and endotoxin >= WATER_LIMITS["endotoxin_eu_ml"]:
        reasons.append("Endotoxin 0.25 EU/mL or higher")
    if bacteria is not None and bacteria >= WATER_LIMITS["bacteria_cfu_ml"]:
        reasons.append("Bacteria 100 CFU/mL or higher")
    return ("Fail" if reasons else "Pass"), reasons


def obs_alerts(o):
    """Computed intra-dialysis flowsheet alerts."""
    out = []
    if o["bp_sys"] is not None and o["bp_sys"] < 90:
        out.append("Hypotension (SBP below 90)")
    if o["bp_sys"] is not None and o["bp_sys"] > 180:
        out.append("Severe hypertension (SBP above 180)")
    if o["pulse"] is not None and (o["pulse"] < 50 or o["pulse"] > 120):
        out.append("Heart rate out of range")
    if o["vp_mmhg"] is not None and o["vp_mmhg"] > 250:
        out.append("High venous pressure")
    if o["tmp_mmhg"] is not None and o["tmp_mmhg"] > 300:
        out.append("High transmembrane pressure")
    return out


def _dp(db, dp_id):
    row = db.execute(
        """SELECT d.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth,
                  c.code AS chair_code, c.name AS chair_name, c.zone AS chair_zone
           FROM dialysis_patients d
           JOIN patients p ON p.id = d.patient_id
           LEFT JOIN dialysis_chairs c ON c.id = d.default_chair_id
           WHERE d.id = ? AND p.deleted = 0""",
        (dp_id,),
    ).fetchone()
    if row is None:
        abort(404)
    return row


def _session(db, sid):
    row = db.execute(
        """SELECT s.*, d.dry_weight_kg, d.serology_status, d.duration_min, d.dialyser AS default_dialyser,
                  d.heparin_protocol, d.presc_signed_at, d.blood_flow_ml_min, d.dialysate,
                  p.full_name AS patient_name, p.full_name_ar AS patient_name_ar, p.mrn, p.gender, p.date_of_birth,
                  c.code AS chair_code, c.name AS chair_name, c.zone AS chair_zone, c.machine_no,
                  a.kind AS access_kind, a.site AS access_site
           FROM dialysis_sessions s
           JOIN dialysis_patients d ON d.id = s.dp_id
           JOIN patients p ON p.id = s.patient_id
           JOIN dialysis_chairs c ON c.id = s.chair_id
           LEFT JOIN dialysis_access a ON a.id = s.access_id
           WHERE s.id = ? AND p.deleted = 0""",
        (sid,),
    ).fetchone()
    if row is None:
        abort(404)
    return row


@bp.route("/")
@requires("dialysis", "view")
def index():
    """Daily haemodialysis chair board by date and shift, plus RO water-quality QC status."""
    db = get_db()
    day = (request.args.get("date") or date.today().isoformat()).strip()[:10]
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    shift = request.args.get("shift") or "Morning"
    if shift not in SHIFTS:
        shift = "Morning"

    chairs = db.execute(
        "SELECT * FROM dialysis_chairs WHERE active = 1 ORDER BY zone != 'General', code"
    ).fetchall()
    sessions = db.execute(
        """SELECT s.*, p.full_name AS patient_name, p.mrn, d.serology_status, d.dry_weight_kg
           FROM dialysis_sessions s
           JOIN dialysis_patients d ON d.id = s.dp_id
           JOIN patients p ON p.id = s.patient_id
           WHERE s.session_date = ? AND s.shift = ? AND s.status != 'Cancelled' AND p.deleted = 0""",
        (day, shift),
    ).fetchall()
    by_chair = {s["chair_id"]: s for s in sessions}
    active_patients = db.execute(
        """SELECT d.id, d.serology_status, p.full_name, p.mrn
           FROM dialysis_patients d JOIN patients p ON p.id = d.patient_id
           WHERE d.status = 'Active' AND p.deleted = 0 ORDER BY p.full_name"""
    ).fetchall()
    last_qc = db.execute("SELECT * FROM dialysis_water_qc ORDER BY id DESC LIMIT 1").fetchone()
    serology_overdue = sum(1 for d in db.execute("""SELECT d.* FROM dialysis_patients d JOIN patients p ON p.id = d.patient_id
                                                    WHERE d.status = 'Active' AND p.deleted = 0""") if serology_due(d))
    return render_template(
        "dialysis/index.html",
        day=day, shift=shift, shifts=SHIFTS,
        chairs=chairs, by_chair=by_chair,
        active_patients=active_patients, last_qc=last_qc, water_due=water_due(db), serology_overdue=serology_overdue,
        new_orders=db.execute("SELECT COUNT(*) FROM dialysis_orders WHERE status = 'Active' AND dp_id IS NULL").fetchone()[0],
    )


@bp.route("/patients", methods=("GET", "POST"))
@requires("dialysis", "view")
def patients():
    """Dialysis patient registry and enrolment by MRN."""
    db = get_db()
    if request.method == "POST":
        if not can("dialysis", "create"):
            abort(403)
        f = request.form
        mrn = (f.get("mrn") or "").strip()
        pt = db.execute("SELECT * FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0", (mrn,)).fetchone()
        errors = []
        if pt is None:
            errors.append("Patient not found for that MRN.")
        elif db.execute("SELECT 1 FROM dialysis_patients WHERE patient_id = ? AND status = 'Active'", (pt["id"],)).fetchone():
            errors.append("This patient is already enrolled in dialysis.")
        serology = f.get("serology_status") or "Unknown"
        if serology not in SEROLOGY:
            errors.append("Choose a valid serology status.")
        dry_w = f.get("dry_weight_kg", type=finite_float)
        if (f.get("dry_weight_kg") or "").strip() and (dry_w is None or not 5 <= dry_w <= 250):
            errors.append("Dry weight must be between 5 and 250 kg.")
        spw = f.get("sessions_per_week", type=int) or 3
        if not 1 <= spw <= 7:
            errors.append("Sessions per week must be between 1 and 7.")
        dur = f.get("duration_min", type=int) or 240
        if not 60 <= dur <= 480:
            errors.append("Session duration must be between 60 and 480 minutes.")
        chair_id = f.get("default_chair_id", type=int)
        if chair_id:
            ch = db.execute("SELECT * FROM dialysis_chairs WHERE id = ? AND active = 1", (chair_id,)).fetchone()
            if ch is None:
                errors.append("Choose an active chair.")
            else:
                prob = chair_problem(serology, ch["zone"], ch["unknown_status"])
                if prob:
                    errors.append(prob)
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("dialysis.patients"))
        dp_id = db.execute(
            """INSERT INTO dialysis_patients
               (patient_id, diagnosis, serology_status, serology_checked_on, dry_weight_kg,
                sessions_per_week, duration_min, dialyser, heparin_protocol, default_chair_id, notes, enrolled_by, hbv_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pt["id"], (f.get("diagnosis") or "").strip()[:300] or None,
                serology, (f.get("serology_checked_on") or "").strip()[:10] or None,
                dry_w, spw, dur,
                (f.get("dialyser") or "").strip()[:100] or None,
                (f.get("heparin_protocol") or "").strip()[:200] or None,
                chair_id, (f.get("notes") or "").strip()[:500] or None,
                g.user["id"], "HBsAg positive" if serology == "Hep B positive" else "Unknown",
            ),
        ).lastrowid
        audit("create", "dialysis_patient", dp_id)
        db.commit()
        flash("Patient enrolled in dialysis.", "success")
        return redirect(url_for("dialysis.patient", dp_id=dp_id))

    status = request.args.get("status") or "Active"
    if status not in PATIENT_STATUSES + ["All"]:
        status = "Active"
    sql = """SELECT d.*, p.full_name AS patient_name, p.mrn, p.gender,
                    c.code AS chair_code, c.zone AS chair_zone
             FROM dialysis_patients d
             JOIN patients p ON p.id = d.patient_id
             LEFT JOIN dialysis_chairs c ON c.id = d.default_chair_id
             WHERE p.deleted = 0"""
    params = []
    if status != "All":
        sql += " AND d.status = ?"
        params.append(status)
    sql += " ORDER BY p.full_name"
    rows = db.execute(sql, params).fetchall()
    chairs = db.execute("SELECT * FROM dialysis_chairs WHERE active = 1 ORDER BY zone != 'General', code").fetchall()
    return render_template(
        "dialysis/patients.html",
        rows=rows, status=status, statuses=PATIENT_STATUSES,
        serology_opts=SEROLOGY, chairs=chairs,
    )


@bp.route("/patient/<int:dp_id>")
@requires("dialysis", "view")
def patient(dp_id):
    """Dialysis patient chart: prescription, serology, vascular access history, Kt/V & session history."""
    db = get_db()
    dp = _dp(db, dp_id)
    access_rows = db.execute(
        "SELECT * FROM dialysis_access WHERE dp_id = ? ORDER BY status = 'Active' DESC, id DESC",
        (dp_id,),
    ).fetchall()
    sessions = db.execute(
        """SELECT s.*, c.code AS chair_code, c.zone AS chair_zone
           FROM dialysis_sessions s
           JOIN dialysis_chairs c ON c.id = s.chair_id
           WHERE s.dp_id = ? ORDER BY s.session_date DESC, s.id DESC LIMIT 60""",
        (dp_id,),
    ).fetchall()
    chairs = db.execute("SELECT * FROM dialysis_chairs WHERE active = 1 ORDER BY zone != 'General', code").fetchall()
    ktv_rows = [s for s in sessions if s["ktv"] is not None]
    signer = db.execute("SELECT full_name FROM users WHERE id = ?", (dp["presc_signed_by"],)).fetchone() if dp["presc_signed_by"] else None
    from .dialysis_orders import MAX_WEEKS, active_order, days_of, order_meds
    from .dialysis_billing import usable_approval
    order = active_order(db, dp["patient_id"])
    ahead = db.execute("""SELECT COUNT(*) FROM dialysis_sessions WHERE dp_id = ? AND status = 'Scheduled'
                          AND session_date >= date('now', 'localtime')""", (dp_id,)).fetchone()[0]
    return render_template(
        "dialysis/patient.html", due=serology_due(dp), hbv_statuses=HBV_STATUSES, signer=signer,
        order=order, order_days=days_of(order), order_meds=order_meds(db, order["id"]) if order else [], ahead=ahead,
        max_weeks=MAX_WEEKS, approval=usable_approval(db, dp_id, None),
        dp=dp, access_rows=access_rows, sessions=sessions, ktv_rows=ktv_rows,
        chairs=chairs, serology_opts=SEROLOGY, patient_statuses=PATIENT_STATUSES,
        access_kinds=ACCESS_KINDS, access_statuses=ACCESS_STATUSES, shifts=SHIFTS,
        today=date.today().isoformat(),
    )


@bp.route("/patient/<int:dp_id>/update", methods=("POST",))
@requires("dialysis", "edit")
def update_patient(dp_id):
    """Profile: diagnosis, usual chair, status, notes. (Serology and the signed prescription have their own forms.)"""
    db = get_db()
    dp = _dp(db, dp_id)
    back = redirect(url_for("dialysis.patient", dp_id=dp_id))
    f = request.form
    status = f.get("status") or dp["status"]
    errors = []
    if status not in PATIENT_STATUSES:
        errors.append("Choose a valid patient status.")
    chair_id = f.get("default_chair_id", type=int)
    if chair_id:
        ch = db.execute("SELECT * FROM dialysis_chairs WHERE id = ? AND active = 1", (chair_id,)).fetchone()
        if ch is None:
            errors.append("Choose an active chair.")
        else:
            prob = chair_problem(dp["serology_status"], ch["zone"], ch["unknown_status"])
            if prob:
                errors.append(prob)
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    db.execute(
        """UPDATE dialysis_patients SET diagnosis = ?, default_chair_id = ?, status = ?, notes = ?,
                  updated_at = datetime('now', 'localtime'), updated_by = ? WHERE id = ?""",
        ((f.get("diagnosis") or "").strip()[:300] or None, chair_id, status, (f.get("notes") or "").strip()[:500] or None,
         g.user["id"], dp_id),
    )
    if status in ("Transplanted", "Transferred", "Deceased") and status != dp["status"]:
        from .dialysis_orders import cancel_future
        n = cancel_future(db, dp_id, date.today().isoformat(), f"Patient {status.lower()}")
        if n:
            flash(f"Booked sessions cancelled: {n}", "info")
    audit("edit", "dialysis_patient", dp_id)
    db.commit()
    flash("Dialysis profile updated.", "success")
    return back


@bp.route("/patient/<int:dp_id>/access", methods=("POST",))
@requires("dialysis", "create")
def add_access(dp_id):
    db = get_db()
    dp = _dp(db, dp_id)
    back = redirect(url_for("dialysis.patient", dp_id=dp_id) + "#access")
    f = request.form
    kind = f.get("kind")
    site = (f.get("site") or "").strip()[:120]
    status = f.get("status") or "Active"
    errors = []
    if kind not in ACCESS_KINDS:
        errors.append("Choose a valid vascular access type.")
    if not site:
        errors.append("Enter the vascular access site.")
    if status not in ACCESS_STATUSES:
        errors.append("Choose a valid access status.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    acc_id = db.execute(
        """INSERT INTO dialysis_access (dp_id, patient_id, kind, site, placed_on, status, note, recorded_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            dp_id, dp["patient_id"], kind, site,
            (f.get("placed_on") or "").strip()[:10] or None,
            status, (f.get("note") or "").strip()[:300] or None, g.user["id"],
        ),
    ).lastrowid
    audit("create", "dialysis_access", acc_id)
    db.commit()
    flash("Vascular access recorded.", "success")
    return back


@bp.route("/access/<int:acc_id>/status", methods=("POST",))
@requires("dialysis", "edit")
def access_status(acc_id):
    db = get_db()
    acc = db.execute("SELECT * FROM dialysis_access WHERE id = ?", (acc_id,)).fetchone()
    if acc is None:
        abort(404)
    back = redirect(url_for("dialysis.patient", dp_id=acc["dp_id"]) + "#access")
    status = request.form.get("status")
    if status not in ACCESS_STATUSES:
        flash("Choose a valid access status.", "error")
        return back
    removed_on = date.today().isoformat() if status == "Removed" else acc["removed_on"]
    db.execute(
        "UPDATE dialysis_access SET status = ?, removed_on = ?, note = COALESCE(?, note) WHERE id = ?",
        (status, removed_on, (request.form.get("note") or "").strip()[:300] or None, acc_id),
    )
    audit("edit", "dialysis_access", acc_id, status)
    db.commit()
    flash("Vascular access updated.", "success")
    return back


@bp.route("/schedule", methods=("POST",))
@requires("dialysis", "create")
def schedule():
    """Schedule a haemodialysis session enforcing serology isolation and no chair double-booking."""
    db = get_db()
    f = request.form
    dp_id = f.get("dp_id", type=int)
    chair_id = f.get("chair_id", type=int)
    day = (f.get("session_date") or date.today().isoformat()).strip()[:10]
    shift = f.get("shift") or "Morning"
    back_dest = url_for("dialysis.index", date=day, shift=shift)
    if f.get("back") == "patient" and dp_id:
        back_dest = url_for("dialysis.patient", dp_id=dp_id)
    back = redirect(back_dest)

    from .dialysis_orders import active_order, insert_session, slot_problems
    dp = db.execute("SELECT * FROM dialysis_patients WHERE id = ?", (dp_id,)).fetchone()
    ch = db.execute("SELECT * FROM dialysis_chairs WHERE id = ?", (chair_id,)).fetchone()
    errors = slot_problems(db, dp, ch, day, shift)
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    sid = insert_session(db, dp, chair_id, day, shift, active_order(db, dp["patient_id"]))
    db.commit()
    flash("Dialysis session scheduled.", "success")
    for t in serology_due(dp):
        flash(f"Serology due: {t}", "warning")
    return redirect(url_for("dialysis.session", sid=sid))


@bp.route("/session/<int:sid>")
@requires("dialysis", "view")
def session(sid):
    db = get_db()
    s = _session(db, sid)
    obs = db.execute(
        """SELECT o.*, u.full_name AS recorded_by_name
           FROM dialysis_obs o LEFT JOIN users u ON u.id = o.recorded_by
           WHERE o.session_id = ? ORDER BY o.observed_at, o.id""",
        (sid,),
    ).fetchall()
    obs_rows = [{"o": o, "alerts": obs_alerts(o)} for o in obs]
    access_rows = db.execute(
        "SELECT * FROM dialysis_access WHERE dp_id = ? ORDER BY status = 'Active' DESC, id DESC",
        (s["dp_id"],),
    ).fetchall()
    meds = db.execute("""SELECT m.*, (SELECT given_at FROM dialysis_session_meds g WHERE g.session_id = ? AND g.medication_id = m.id) AS given_at
                         FROM medications m WHERE m.encounter_id = ? AND m.status = 'Active' ORDER BY m.id""",
                      (sid, s["encounter_id"])).fetchall() if s["encounter_id"] else []
    from .dialysis_billing import SECTIONS, bill_sections, store_items
    items = db.execute("""SELECT x.*, i.brand_name, i.uom, u.full_name AS issued_by_name FROM dialysis_session_items x
                          JOIN drug_items i ON i.id = x.item_id LEFT JOIN users u ON u.id = x.issued_by
                          WHERE x.session_id = ? ORDER BY x.id""", (sid,)).fetchall()
    secs, bill = bill_sections(db, s)
    visit = db.execute("""SELECT e.*, i.ins_company FROM encounters e LEFT JOIN patient_insurance i ON i.id = e.insurance_id
                          WHERE e.id = ?""", (s["encounter_id"],)).fetchone() if s["encounter_id"] else None
    approval = db.execute("SELECT * FROM dialysis_approvals WHERE id = ?", (s["approval_id"],)).fetchone() if s["approval_id"] else None
    chairs = db.execute("SELECT * FROM dialysis_chairs WHERE active = 1 ORDER BY zone != 'General', code").fetchall()
    return render_template(
        "dialysis/session.html", meds=meds,
        s=s, obs_rows=obs_rows, access_rows=access_rows,
        access_checks=ACCESS_CHECKS, now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
        items=items, secs=secs, bill=bill, sections=SECTIONS, stock=store_items(db), visit=visit, approval=approval,
        chairs=chairs, shifts=SHIFTS, today_iso=date.today().isoformat(),
        can_arrive=can("dialysis", "create") or can("encounters", "create"),
    )


@bp.route("/session/<int:sid>/pre", methods=("POST",))
@requires("dialysis", "edit")
def save_pre(sid):
    db = get_db()
    s = _session(db, sid)
    back = redirect(url_for("dialysis.session", sid=sid))
    if s["status"] in ("Completed", "Cancelled", "Missed"):
        flash("This session can no longer be started.", "error")
        return back
    if not s["presc_signed_at"]:
        raise RuleError("The nephrologist must sign the dialysis prescription before the first session.",
                        back=url_for("dialysis.session", sid=sid))
    from .dialysis_billing import session_visit
    session_visit(db, db.execute("SELECT * FROM dialysis_sessions WHERE id = ?", (sid,)).fetchone(),
                  self_pay=bool(request.form.get("self_pay")), required=False)
    f = request.form
    pre_w = f.get("pre_weight_kg", type=finite_float)
    target_uf = f.get("target_uf_ml", type=int)
    if target_uf is None and pre_w is not None and s["dry_weight_kg"] is not None:
        target_uf = max(0, round((pre_w - s["dry_weight_kg"]) * 1000))
    acc_check = f.get("access_check") or None
    if acc_check and acc_check not in ACCESS_CHECKS:
        flash("Choose a valid access check result.", "error")
        return back
    db.execute(
        """UPDATE dialysis_sessions
           SET status = 'In progress',
               access_id = COALESCE(?, access_id),
               dialyser_lot = ?, consumables = ?,
               pre_weight_kg = ?, target_uf_ml = ?,
               pre_bp_sys = ?, pre_bp_dia = ?, pre_pulse = ?, pre_temp = ?,
               access_check = ?,
               started_at = COALESCE(started_at, datetime('now', 'localtime'))
           WHERE id = ?""",
        (
            f.get("access_id", type=int),
            (f.get("dialyser_lot") or "").strip()[:80] or None,
            (f.get("consumables") or "").strip()[:300] or None,
            pre_w, target_uf,
            f.get("pre_bp_sys", type=int), f.get("pre_bp_dia", type=int),
            f.get("pre_pulse", type=int), f.get("pre_temp", type=finite_float),
            acc_check, sid,
        ),
    )
    audit("start", "dialysis_session", sid)
    db.commit()
    flash("Pre-dialysis assessment saved. Session in progress.", "success")
    return back


@bp.route("/session/<int:sid>/obs", methods=("POST",))
@requires("dialysis", "create")
def add_obs(sid):
    db = get_db()
    s = _session(db, sid)
    back = redirect(url_for("dialysis.session", sid=sid) + "#flowsheet")
    if s["status"] not in ("Scheduled", "In progress"):
        flash("Cannot add observations to a closed session.", "error")
        return back
    f = request.form
    raw_at = (f.get("observed_at") or "").strip().replace("T", " ")
    try:
        at = datetime.strptime(raw_at[:16], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:00")
    except ValueError:
        flash("Enter a valid observation time.", "error")
        return back
    oid = db.execute(
        """INSERT INTO dialysis_obs
           (session_id, observed_at, bp_sys, bp_dia, pulse, bfr_ml_min, dfr_ml_min,
            uf_rate_ml_h, vp_mmhg, tmp_mmhg, heparin_given, note, recorded_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            sid, at,
            f.get("bp_sys", type=int), f.get("bp_dia", type=int), f.get("pulse", type=int),
            f.get("bfr_ml_min", type=int), f.get("dfr_ml_min", type=int),
            f.get("uf_rate_ml_h", type=int), f.get("vp_mmhg", type=int), f.get("tmp_mmhg", type=int),
            (f.get("heparin_given") or "").strip()[:80] or None,
            (f.get("note") or "").strip()[:300] or None,
            g.user["id"],
        ),
    ).lastrowid
    if s["status"] == "Scheduled":
        db.execute(
            "UPDATE dialysis_sessions SET status = 'In progress', started_at = COALESCE(started_at, datetime('now', 'localtime')) WHERE id = ?",
            (sid,),
        )
    audit("create", "dialysis_obs", oid)
    db.commit()
    new = db.execute("SELECT * FROM dialysis_obs WHERE id = ?", (oid,)).fetchone()
    if obs_alerts(new):
        flash("Observation saved. Check the flagged values.", "error")
    else:
        flash("Observation saved.", "success")
    return back


@bp.route("/session/<int:sid>/complete", methods=("POST",))
@requires("dialysis", "edit")
def complete(sid):
    db = get_db()
    s = _session(db, sid)
    back = redirect(url_for("dialysis.session", sid=sid))
    if s["status"] in ("Completed", "Cancelled", "Missed"):
        flash("This session is already closed.", "error")
        return back
    f = request.form
    ktv = f.get("ktv", type=finite_float)
    urr = f.get("urr_pct", type=finite_float)
    pre_urea, post_urea = f.get("pre_urea", type=finite_float), f.get("post_urea", type=finite_float)
    post_w = f.get("post_weight_kg", type=finite_float)
    uf_ml = f.get("actual_uf_ml", type=int)
    if pre_urea and post_urea:  # calculated (Daugirdas II) when the urea values are given
        try:
            started = datetime.strptime((s["started_at"] or "")[:19], "%Y-%m-%d %H:%M:%S")
            hours = max((datetime.now() - started).total_seconds() / 3600, 0)
        except ValueError:
            hours = 0
        hours = hours if 0.5 <= hours <= 8 else (s["duration_min"] or 240) / 60
        if uf_ml is None and post_w is not None and s["pre_weight_kg"] is not None:
            uf_ml = max(0, round((s["pre_weight_kg"] - post_w) * 1000))
        ktv_c, urr_c = spktv(pre_urea, post_urea, hours, (uf_ml or 0) / 1000, post_w)
        if ktv_c is None:
            flash("Kt/V could not be calculated: check the urea values (post below pre) and the post-dialysis weight.", "error")
            return back
        ktv, urr = ktv_c, urr_c
    if ktv is not None and not 0 <= ktv <= 5:
        flash("Kt/V must be between 0 and 5.", "error")
        return back
    if urr is not None and not 0 <= urr <= 100:
        flash("URR must be between 0 and 100%.", "error")
        return back
    db.execute(
        """UPDATE dialysis_sessions
           SET status = 'Completed',
               post_weight_kg = ?, actual_uf_ml = ?,
               post_bp_sys = ?, post_bp_dia = ?, post_pulse = ?,
               ktv = ?, urr_pct = ?, complications = ?, notes = ?, pre_urea = ?, post_urea = ?,
               ended_at = datetime('now', 'localtime'), completed_by = ?
           WHERE id = ?""",
        (
            post_w, uf_ml,
            f.get("post_bp_sys", type=int), f.get("post_bp_dia", type=int), f.get("post_pulse", type=int),
            ktv, urr,
            (f.get("complications") or "").strip()[:400] or None,
            (f.get("notes") or "").strip()[:500] or None, pre_urea, post_urea,
            g.user["id"], sid,
        ),
    )
    charge_note = post_charge(db, sid)
    audit("complete", "dialysis_session", sid)
    db.commit()
    if ktv is not None and ktv < 1.2:
        flash("Session completed. Kt/V is below the 1.2 target.", "info")
    else:
        flash("Dialysis session completed.", "success")
    if charge_note:
        flash(charge_note, "warning")
    return back


@bp.route("/session/<int:sid>/status", methods=("POST",))
@requires("dialysis", "edit")
def session_status(sid):
    db = get_db()
    s = _session(db, sid)
    status = request.form.get("status")
    note = (request.form.get("notes") or "").strip()[:500]
    if status not in ("Missed", "Cancelled"):
        flash("Choose Missed or Cancelled.", "error")
    elif s["status"] == "Completed":
        flash("A completed session cannot be changed.", "error")
    elif not note:
        flash("Enter the reason.", "error")
    elif db.execute("""SELECT 1 FROM dialysis_session_items i JOIN bills b ON b.id = i.bill_id
                       WHERE i.session_id = ? AND b.status != 'Cancelled'""", (sid,)).fetchone():
        flash("Items are issued to this session: cancel its bill first (Billing), then close the session.", "error")
    else:
        db.execute("UPDATE dialysis_sessions SET status = ?, change_note = ?, notes = COALESCE(notes, ?) WHERE id = ?",
                   (status, note, note, sid))
        audit("update", "dialysis_session", sid, status)
        db.commit()
        flash("Session status updated.", "success")
    return redirect(url_for("dialysis.session", sid=sid))


@bp.route("/session/<int:sid>/print")
@requires("dialysis", "print")
def session_print(sid):
    db = get_db()
    s = _session(db, sid)
    obs = db.execute("SELECT * FROM dialysis_obs WHERE session_id = ? ORDER BY observed_at, id", (sid,)).fetchall()
    audit("print", "dialysis_session", sid, s["session_no"])
    db.commit()
    return render_template("dialysis/session_print.html", s=s, obs=obs)


@bp.route("/water-qc", methods=("GET", "POST"))
@requires("dialysis", "view")
def water_qc():
    db = get_db()
    if request.method == "POST":
        if not can("dialysis", "create"):
            abort(403)
        f = request.form
        sp = f.get("sample_point")
        if sp not in SAMPLE_POINTS:
            flash("Choose a valid sample point.", "error")
            return redirect(url_for("dialysis.water_qc"))
        hardness = f.get("hardness_ppm", type=finite_float)
        chlorine = f.get("chlorine_ppm", type=finite_float)
        conductivity = f.get("conductivity", type=finite_float)
        endotoxin = f.get("endotoxin_eu_ml", type=finite_float)
        bacteria = f.get("bacteria_cfu_ml", type=finite_float)
        status, reasons = evaluate_water_qc(hardness, chlorine, endotoxin, bacteria)
        warns = water_warnings(endotoxin, bacteria)
        action = (f.get("action_taken") or "").strip()[:400] or None
        if status == "Fail" and not action:
            flash("Water QC failed limits: enter the corrective action taken.", "error")
            return redirect(url_for("dialysis.water_qc"))
        qid = db.execute(
            """INSERT INTO dialysis_water_qc
               (sample_point, hardness_ppm, chlorine_ppm, conductivity, endotoxin_eu_ml, bacteria_cfu_ml,
                status, action_taken, tested_by, warnings)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sp, hardness, chlorine, conductivity, endotoxin, bacteria, status, action, g.user["id"], "; ".join(warns) or None),
        ).lastrowid
        audit("create", "dialysis_water_qc", qid, status)
        db.commit()
        if status == "Fail":
            flash("Water QC recorded as Fail.", "error")
        else:
            flash("Water QC recorded as Pass.", "success")
        for w in warns:
            flash(f"Action level: {w}. Disinfect / investigate before it reaches the maximum.", "warning")
        return redirect(url_for("dialysis.water_qc"))

    rows = db.execute(
        """SELECT q.*, u.full_name AS tested_by_name
           FROM dialysis_water_qc q LEFT JOIN users u ON u.id = q.tested_by
           ORDER BY q.id DESC LIMIT 60"""
    ).fetchall()
    return render_template("dialysis/water_qc.html", rows=rows, sample_points=SAMPLE_POINTS, limits=WATER_LIMITS,
                           action=WATER_ACTION, due=water_due(db))


@bp.route("/chairs", methods=("GET", "POST"))
@requires("dialysis", "view")
def chairs():
    db = get_db()
    if request.method == "POST":
        if not can("dialysis", "edit"):
            abort(403)
        f = request.form
        cid = f.get("id", type=int)
        code = (f.get("code") or "").strip().upper()[:20]
        name = (f.get("name") or "").strip()[:100]
        zone = f.get("zone") or "General"
        machine_no = (f.get("machine_no") or "").strip()[:40] or None
        active = 1 if f.get("active") else 0
        errors = []
        if not code:
            errors.append("Enter a chair code.")
        if not name:
            errors.append("Enter a chair name.")
        if zone not in ZONES:
            errors.append("Choose a valid isolation zone.")
        dup = db.execute(
            "SELECT id FROM dialysis_chairs WHERE code = ? COLLATE NOCASE AND (? IS NULL OR id != ?)",
            (code, cid, cid),
        ).fetchone()
        if code and dup:
            errors.append("A chair with that code already exists.")
        if errors:
            for m in errors:
                flash(m, "error")
        elif cid:
            db.execute(
                "UPDATE dialysis_chairs SET code = ?, name = ?, zone = ?, machine_no = ?, active = ? WHERE id = ?",
                (code, name, zone, machine_no, active, cid),
            )
            audit("edit", "dialysis_chair", cid, code)
            db.commit()
            flash("Dialysis chair updated.", "success")
        else:
            new_id = db.execute(
                "INSERT INTO dialysis_chairs (code, name, zone, machine_no, active) VALUES (?, ?, ?, ?, 1)",
                (code, name, zone, machine_no),
            ).lastrowid
            audit("create", "dialysis_chair", new_id, code)
            db.commit()
            flash("Dialysis chair added.", "success")
        return redirect(url_for("dialysis.chairs"))

    rows = db.execute("SELECT * FROM dialysis_chairs ORDER BY active DESC, zone != 'General', code").fetchall()
    return render_template("dialysis/chairs.html", rows=rows, zones=ZONES)


# ---------------- visit, charge, prescription, medicines ----------------

def open_visit(db, patient_id):
    """The patient's open outpatient / ER visit of today (the front office checks dialysis patients in)."""
    return db.execute("""SELECT * FROM encounters WHERE patient_id = ? AND status = 'Open' AND encounter_type IN ('OP', 'ER')
                         AND date(encounter_at) = date('now', 'localtime') ORDER BY id DESC LIMIT 1""", (patient_id,)).fetchone()


def post_charge(db, sid):
    """Charge a completed session once (`dialysis_billing.charge_session`: session visit, bill with sections, approvals)."""
    from .dialysis_billing import charge_session
    return charge_session(db, sid)


@bp.route("/session/<int:sid>/charge", methods=("POST",))
@requires("dialysis", "edit")
def charge(sid):
    db = get_db()
    s = _session(db, sid)
    back = url_for("dialysis.session", sid=sid)
    if s["status"] != "Completed":
        raise RuleError("Only a completed session is charged.", back=back)
    note = post_charge(db, sid)
    if note:
        raise RuleError(note, back=back)
    db.commit()
    flash("Session charge posted on the session bill: the front office / cashier takes the payment.", "success")
    return redirect(back)


@bp.route("/patient/<int:dp_id>/prescription", methods=("POST",))
@requires("dialysis", "view")
def prescribe(dp_id):
    """The nephrologist writes and signs the dialysis prescription (doctor privilege: EMR consult)."""
    if not can("emr_patients", "consult"):
        abort(403)
    db = get_db()
    dp = _dp(db, dp_id)
    back = url_for("dialysis.patient", dp_id=dp_id) + "#prescription"
    f = request.form
    errors = []
    dur = f.get("duration_min", type=int)
    if dur is None or not 60 <= dur <= 480:
        errors.append("Session duration must be between 60 and 480 minutes.")
    spw = f.get("sessions_per_week", type=int)
    if spw is None or not 1 <= spw <= 7:
        errors.append("Sessions per week must be between 1 and 7.")
    bfr = f.get("blood_flow_ml_min", type=int)
    if bfr is None or not 100 <= bfr <= 600:
        errors.append("Blood flow must be between 100 and 600 mL/min.")
    dry = f.get("dry_weight_kg", type=finite_float)
    if dry is None or not 5 <= dry <= 250:
        errors.append("Dry weight must be between 5 and 250 kg.")
    dialyser = (f.get("dialyser") or "").strip()[:100]
    dialysate = (f.get("dialysate") or "").strip()[:200]
    if not dialyser or not dialysate:
        errors.append("Enter the dialyser and the dialysate (e.g. K 2, Ca 1.25, Na 138, HCO3 32).")
    if errors:
        for m in errors[1:]:
            flash(m, "error")
        raise RuleError(errors[0], back=back)
    from .dialysis_orders import DEFAULT_DAYS, active_order, create_order
    cur = active_order(db, dp["patient_id"])
    keep_days = cur and cur["days"] and len(cur["days"].split(",")) == spw
    create_order(db, dp["patient_id"], None, {
        "modality": cur["modality"] if cur else "HD", "setting": cur["setting"] if cur else "OP", "sessions_per_week": spw,
        "days": cur["days"] if keep_days else DEFAULT_DAYS[spw], "shift": cur["shift"] if cur else None,
        "duration_min": dur, "blood_flow_ml_min": bfr, "dialysate_flow_ml_min": cur["dialysate_flow_ml_min"] if cur else None,
        "dry_weight_kg": dry, "dialyser": dialyser, "dialysate": dialysate,
        "anticoagulation": (f.get("heparin_protocol") or "").strip()[:200] or None, "reason": cur["reason"] if cur else None,
        "valid_from": date.today().isoformat(), "valid_to": None})
    audit("prescribe", "dialysis_patient", dp_id)
    db.commit()
    flash("Dialysis prescription signed.", "success")
    return redirect(back)


@bp.route("/patient/<int:dp_id>/serology", methods=("POST",))
@requires("dialysis", "edit")
def serology(dp_id):
    """Record serology results: overall status (chair zone), HBV immunity and the test dates."""
    db = get_db()
    dp = _dp(db, dp_id)
    back = url_for("dialysis.patient", dp_id=dp_id) + "#serology"
    f = request.form
    status, hbv = f.get("serology_status"), f.get("hbv_status")
    if status not in SEROLOGY or hbv not in HBV_STATUSES:
        raise RuleError("Choose the serology status and the hepatitis B immunity.", back=back)
    if (status == "Hep B positive") != (hbv == "HBsAg positive"):
        raise RuleError("Hepatitis B positive serology and HBsAg positive immunity status go together.", back=back)
    dates = {}
    for k in ("last_hbsag", "last_anti_hbs", "last_anti_hcv", "last_alt"):
        v = (f.get(k) or "").strip()[:10] or dp[k]
        if v:
            try:
                if date.fromisoformat(v) > date.today():
                    raise ValueError
            except ValueError:
                raise RuleError("Test dates must be valid and not in the future.", back=back)
        dates[k] = v
    if status != dp["serology_status"] and dp["default_chair_id"]:
        ch = db.execute("SELECT * FROM dialysis_chairs WHERE id = ?", (dp["default_chair_id"],)).fetchone()
        if ch and chair_problem(status, ch["zone"], ch["unknown_status"]):
            flash("The usual chair no longer fits this serology: choose another chair for the next sessions.", "warning")
    db.execute("""UPDATE dialysis_patients SET serology_status = ?, hbv_status = ?, last_hbsag = ?, last_anti_hbs = ?,
                  last_anti_hcv = ?, last_alt = ?, serology_checked_on = date('now', 'localtime'),
                  updated_at = datetime('now', 'localtime'), updated_by = ? WHERE id = ?""",
               (status, hbv, dates["last_hbsag"], dates["last_anti_hbs"], dates["last_anti_hcv"], dates["last_alt"],
                g.user["id"], dp_id))
    audit("serology", "dialysis_patient", dp_id, status)
    db.commit()
    flash("Serology saved.", "success")
    return redirect(back)


@bp.route("/session/<int:sid>/med", methods=("POST",))
@requires("dialysis", "edit")
def give_med(sid):
    """Record a medicine given during the session (EPO, iron …) from the visit's active prescriptions."""
    db = get_db()
    s = _session(db, sid)
    back = url_for("dialysis.session", sid=sid) + "#meds"
    if s["status"] != "In progress":
        raise RuleError("Medicines are recorded while the session is in progress.", back=back)
    m = db.execute("""SELECT * FROM medications WHERE id = ? AND patient_id = ? AND status = 'Active' AND encounter_id = ?""",
                   (request.form.get("medication_id", type=int), s["patient_id"], s["encounter_id"])).fetchone()
    if m is None:
        raise RuleError("Choose an active medicine prescribed on this visit.", back=back)
    if db.execute("SELECT 1 FROM dialysis_session_meds WHERE session_id = ? AND medication_id = ?", (sid, m["id"])).fetchone():
        raise RuleError("This medicine is already recorded for the session.", back=back)
    item_id = request.form.get("item_id", type=int)
    if item_id:
        from .dialysis_billing import issue_item
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (s["encounter_id"],)).fetchone()
        issue_item(db, s, e, item_id, request.form.get("qty", type=finite_float) or 1, "Medicine", medication_id=m["id"])
    db.execute("""INSERT INTO dialysis_session_meds (session_id, medication_id, drug, dose, route, given_by, order_med_id)
                  VALUES (?, ?, ?, ?, ?, ?, ?)""", (sid, m["id"], m["drug"], m["dose"], m["route"], g.user["id"],
                                                    m["dialysis_order_med_id"]))
    audit("give", "dialysis_session", sid, m["drug"])
    db.commit()
    flash(f"{m['drug']} recorded as given.", "success")
    return redirect(back)
