"""Dialysis & Nephrology (HD): haemodialysis chair scheduling with CBAHI serology isolation,
vascular access tracking, pre/intra/post-dialysis flowsheets, dialyser/consumable lot tracking,
monthly Kt/V & URR adequacy trending, and RO water-quality QC logs.

Menu `dialysis` (view / create / edit / print), granted by hand.
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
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
    """Fill starter haemodialysis chairs only when empty."""
    if db.execute("SELECT 1 FROM dialysis_chairs LIMIT 1").fetchone() is not None:
        return
    db.executemany(
        "INSERT OR IGNORE INTO dialysis_chairs (code, name, zone, machine_no) VALUES (?, ?, ?, ?)",
        SEED_CHAIRS,
    )


def _next_session_no(db):
    year = date.today().year
    row = db.execute(
        "SELECT session_no FROM dialysis_sessions WHERE session_no LIKE ? ORDER BY session_no DESC LIMIT 1",
        (f"HD{year}%",),
    ).fetchone()
    seq = int(row["session_no"][-6:]) + 1 if row else 1
    return f"HD{year}{seq:06d}"


def chair_problem(serology_status, zone):
    """Enforce CBAHI serology isolation: Hep B / Hep C / HIV patients must use their matching isolation chair;
    Negative / Unknown patients must use a General chair."""
    required = ISOLATION_ZONE.get(serology_status)
    if required and zone != required:
        return f"A {serology_status} patient must be assigned to a {required} chair."
    if not required and zone != "General":
        return f"Isolation chair ({zone}) is reserved for matching serology-positive patients only."
    return None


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
                  d.heparin_protocol,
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
    return render_template(
        "dialysis/index.html",
        day=day, shift=shift, shifts=SHIFTS,
        chairs=chairs, by_chair=by_chair,
        active_patients=active_patients, last_qc=last_qc,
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
                prob = chair_problem(serology, ch["zone"])
                if prob:
                    errors.append(prob)
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("dialysis.patients"))
        dp_id = db.execute(
            """INSERT INTO dialysis_patients
               (patient_id, diagnosis, serology_status, serology_checked_on, dry_weight_kg,
                sessions_per_week, duration_min, dialyser, heparin_protocol, default_chair_id, notes, enrolled_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                pt["id"], (f.get("diagnosis") or "").strip()[:300] or None,
                serology, (f.get("serology_checked_on") or "").strip()[:10] or None,
                dry_w, spw, dur,
                (f.get("dialyser") or "").strip()[:100] or None,
                (f.get("heparin_protocol") or "").strip()[:200] or None,
                chair_id, (f.get("notes") or "").strip()[:500] or None,
                g.user["id"],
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
    return render_template(
        "dialysis/patient.html",
        dp=dp, access_rows=access_rows, sessions=sessions, ktv_rows=ktv_rows,
        chairs=chairs, serology_opts=SEROLOGY, patient_statuses=PATIENT_STATUSES,
        access_kinds=ACCESS_KINDS, access_statuses=ACCESS_STATUSES, shifts=SHIFTS,
        today=date.today().isoformat(),
    )


@bp.route("/patient/<int:dp_id>/update", methods=("POST",))
@requires("dialysis", "edit")
def update_patient(dp_id):
    db = get_db()
    dp = _dp(db, dp_id)
    back = redirect(url_for("dialysis.patient", dp_id=dp_id))
    f = request.form
    serology = f.get("serology_status") or dp["serology_status"]
    status = f.get("status") or dp["status"]
    errors = []
    if serology not in SEROLOGY:
        errors.append("Choose a valid serology status.")
    if status not in PATIENT_STATUSES:
        errors.append("Choose a valid patient status.")
    dry_w = f.get("dry_weight_kg", type=finite_float)
    if (f.get("dry_weight_kg") or "").strip() and (dry_w is None or not 5 <= dry_w <= 250):
        errors.append("Dry weight must be between 5 and 250 kg.")
    spw = f.get("sessions_per_week", type=int) or dp["sessions_per_week"]
    if not 1 <= spw <= 7:
        errors.append("Sessions per week must be between 1 and 7.")
    dur = f.get("duration_min", type=int) or dp["duration_min"]
    if not 60 <= dur <= 480:
        errors.append("Session duration must be between 60 and 480 minutes.")
    chair_id = f.get("default_chair_id", type=int)
    if chair_id:
        ch = db.execute("SELECT * FROM dialysis_chairs WHERE id = ? AND active = 1", (chair_id,)).fetchone()
        if ch is None:
            errors.append("Choose an active chair.")
        else:
            prob = chair_problem(serology, ch["zone"])
            if prob:
                errors.append(prob)
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    db.execute(
        """UPDATE dialysis_patients
           SET diagnosis = ?, serology_status = ?, serology_checked_on = ?, dry_weight_kg = ?,
               sessions_per_week = ?, duration_min = ?, dialyser = ?, heparin_protocol = ?,
               default_chair_id = ?, status = ?, notes = ?,
               updated_at = datetime('now', 'localtime'), updated_by = ?
           WHERE id = ?""",
        (
            (f.get("diagnosis") or "").strip()[:300] or None,
            serology, (f.get("serology_checked_on") or "").strip()[:10] or None,
            dry_w, spw, dur,
            (f.get("dialyser") or "").strip()[:100] or None,
            (f.get("heparin_protocol") or "").strip()[:200] or None,
            chair_id, status, (f.get("notes") or "").strip()[:500] or None,
            g.user["id"], dp_id,
        ),
    )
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

    dp = db.execute("SELECT * FROM dialysis_patients WHERE id = ?", (dp_id,)).fetchone()
    ch = db.execute("SELECT * FROM dialysis_chairs WHERE id = ? AND active = 1", (chair_id,)).fetchone()
    errors = []
    if dp is None or dp["status"] != "Active":
        errors.append("Choose an active dialysis patient.")
    if ch is None:
        errors.append("Choose an active dialysis chair.")
    try:
        date.fromisoformat(day)
    except ValueError:
        errors.append("Enter a valid session date.")
    if shift not in SHIFTS:
        errors.append("Choose a valid shift.")
    if dp and ch:
        prob = chair_problem(dp["serology_status"], ch["zone"])
        if prob:
            errors.append(prob)
    if not errors:
        clash = db.execute(
            """SELECT 1 FROM dialysis_sessions
               WHERE chair_id = ? AND session_date = ? AND shift = ?
                 AND status IN ('Scheduled', 'In progress', 'Completed')""",
            (chair_id, day, shift),
        ).fetchone()
        if clash:
            errors.append("That chair is already booked for the selected date and shift.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back

    acc = db.execute(
        "SELECT id FROM dialysis_access WHERE dp_id = ? AND status = 'Active' ORDER BY id DESC LIMIT 1",
        (dp_id,),
    ).fetchone()
    sno = _next_session_no(db)
    sid = db.execute(
        """INSERT INTO dialysis_sessions
           (session_no, dp_id, patient_id, chair_id, access_id, session_date, shift, status, created_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'Scheduled', ?)""",
        (sno, dp_id, dp["patient_id"], chair_id, acc["id"] if acc else None, day, shift, g.user["id"]),
    ).lastrowid
    audit("create", "dialysis_session", sid, sno)
    db.commit()
    flash("Dialysis session scheduled.", "success")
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
    return render_template(
        "dialysis/session.html",
        s=s, obs_rows=obs_rows, access_rows=access_rows,
        access_checks=ACCESS_CHECKS, now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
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
    if (f.get("ktv") or "").strip() and (ktv is None or not 0 <= ktv <= 5):
        flash("Kt/V must be between 0 and 5.", "error")
        return back
    urr = f.get("urr_pct", type=finite_float)
    if (f.get("urr_pct") or "").strip() and (urr is None or not 0 <= urr <= 100):
        flash("URR must be between 0 and 100%.", "error")
        return back
    db.execute(
        """UPDATE dialysis_sessions
           SET status = 'Completed',
               post_weight_kg = ?, actual_uf_ml = ?,
               post_bp_sys = ?, post_bp_dia = ?, post_pulse = ?,
               ktv = ?, urr_pct = ?, complications = ?, notes = ?,
               ended_at = datetime('now', 'localtime'), completed_by = ?
           WHERE id = ?""",
        (
            f.get("post_weight_kg", type=finite_float), f.get("actual_uf_ml", type=int),
            f.get("post_bp_sys", type=int), f.get("post_bp_dia", type=int), f.get("post_pulse", type=int),
            ktv, urr,
            (f.get("complications") or "").strip()[:400] or None,
            (f.get("notes") or "").strip()[:500] or None,
            g.user["id"], sid,
        ),
    )
    audit("complete", "dialysis_session", sid)
    db.commit()
    if ktv is not None and ktv < 1.2:
        flash("Session completed. Kt/V is below the 1.2 target.", "info")
    else:
        flash("Dialysis session completed.", "success")
    return back


@bp.route("/session/<int:sid>/status", methods=("POST",))
@requires("dialysis", "edit")
def session_status(sid):
    db = get_db()
    s = _session(db, sid)
    status = request.form.get("status")
    if status not in ("Missed", "Cancelled"):
        flash("Choose Missed or Cancelled.", "error")
    elif s["status"] == "Completed":
        flash("A completed session cannot be changed.", "error")
    else:
        db.execute(
            "UPDATE dialysis_sessions SET status = ?, notes = COALESCE(?, notes) WHERE id = ?",
            (status, (request.form.get("notes") or "").strip()[:500] or None, sid),
        )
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
        action = (f.get("action_taken") or "").strip()[:400] or None
        if status == "Fail" and not action:
            flash("Water QC failed limits: enter the corrective action taken.", "error")
            return redirect(url_for("dialysis.water_qc"))
        qid = db.execute(
            """INSERT INTO dialysis_water_qc
               (sample_point, hardness_ppm, chlorine_ppm, conductivity, endotoxin_eu_ml, bacteria_cfu_ml,
                status, action_taken, tested_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (sp, hardness, chlorine, conductivity, endotoxin, bacteria, status, action, g.user["id"]),
        ).lastrowid
        audit("create", "dialysis_water_qc", qid, status)
        db.commit()
        if status == "Fail":
            flash("Water QC recorded as Fail.", "error")
        else:
            flash("Water QC recorded as Pass.", "success")
        return redirect(url_for("dialysis.water_qc"))

    rows = db.execute(
        """SELECT q.*, u.full_name AS tested_by_name
           FROM dialysis_water_qc q LEFT JOIN users u ON u.id = q.tested_by
           ORDER BY q.id DESC LIMIT 60"""
    ).fetchall()
    return render_template("dialysis/water_qc.html", rows=rows, sample_points=SAMPLE_POINTS, limits=WATER_LIMITS)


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
