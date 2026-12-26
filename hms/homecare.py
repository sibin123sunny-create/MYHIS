"""Home Healthcare & Telemedicine (HHC-1): enrolment, care plan and home visits.

An enrolled patient has an episode (HHC number), a signed consent, a care level, a coordinator and a doctor, and
one active care plan (goal, frequency, optional Service Master service). Visits are scheduled per clinician and
completed with a note and vital signs scored by the existing NEWS2 engine; a Medium / High risk reading is shown
as an alert. A discharged (or held) enrolment stops further visits and closes its plan.

Menu `homecare` (view / create / edit / print), granted by hand.
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import next_no
from .encounters import open_visit
from .ews import CONSCIOUSNESS, OXYGEN, news2
from .modules import can, require, requires
from . import site_masters

bp = Blueprint("homecare", __name__, url_prefix="/homecare")

CARE_LEVELS = ("Skilled nursing", "Physiotherapy", "Palliative", "Medical", "Postpartum")
ENROLMENT_STATUSES = ("Active", "On hold", "Discharged")
VISIT_KINDS = ("Nurse", "Doctor", "Physiotherapist", "Laboratory", "Other")
VISIT_STATUSES = ("Scheduled", "In progress", "Completed", "Missed", "Cancelled")
VISIT_OPEN = ("Scheduled", "In progress")
GENDER_PREFS = ("No preference", "Female", "Male")
CONSENT_RELATIONS = ("Self", "Guardian", "Family", "Next of kin")
CONSENT_METHODS = ("In person", "Phone read-back", "Nafath (pending integration)")
# HHC-4
MISSED_REASONS = ("Patient not home", "Refused", "Hospitalised", "Staff unavailable", "Other")
BAG_STATES = ("OK", "Missing")
MED_SOURCES = ("Prescription", "Patient's own (over the counter)", "Herbal / supplement", "Other hospital")
MED_ACTIONS = ("Continue", "Stop", "Change", "New")
COVERAGE_KM = 50  # MOH home healthcare: patients within about 50 km / 30 minutes of the hospital
# starter visit-bag checklist (CBAHI home care: the visit bag); kind None = every visit kind
BAG_SEED = [("Hand sanitiser", None), ("PPE (gloves, mask, apron)", None), ("Sharps container", None),
            ("Patient ID and consent copy", None), ("BP monitor and cuff", None), ("Pulse oximeter", None),
            ("Thermometer", None), ("Glucometer and strips", "Nurse"), ("Wound dressing pack", "Nurse"),
            ("Sample tubes, labels and request", "Laboratory"), ("Cold box with thermometer", "Laboratory"),
            ("Exercise bands and walking aid check", "Physiotherapist"), ("Emergency medicines kit", "Doctor")]


def seed_bag(db):
    """Fill the visit-bag master once (only when empty)."""
    if db.execute("SELECT COUNT(*) FROM hc_bag_items").fetchone()[0]:
        return
    for i, (item, kind) in enumerate(BAG_SEED, 1):
        db.execute("INSERT INTO hc_bag_items (item, kind, sort) VALUES (?, ?, ?)", (item, kind, i))


def bag_items(db, kind):
    return db.execute("""SELECT * FROM hc_bag_items WHERE active = 1 AND (kind IS NULL OR kind = ?)
                         ORDER BY sort, id""", (kind,)).fetchall()


def _clash(db, assigned, scheduled, ignore_id=None):
    """Another open visit of the same clinician at the same planned time, or None."""
    if not assigned or not scheduled:
        return None
    return db.execute("""SELECT v.visit_no FROM hc_visits v WHERE v.assigned_to = ? AND v.scheduled_at = ?
                         AND v.status IN ('Scheduled', 'In progress') AND v.id != ?""",
                      (assigned, scheduled, ignore_id or -1)).fetchone()


def _first_visit(db, v):
    """True when no earlier visit of the enrolment was completed (home medication reconciliation is due)."""
    return db.execute("""SELECT 1 FROM hc_visits WHERE enrolment_id = ? AND status = 'Completed' AND id != ?""",
                      (v["enrolment_id"], v["id"])).fetchone() is None


def med_lines(db, vid):
    return db.execute("""SELECT r.*, u.full_name AS by_name, d.full_name AS decided_name, m.drug AS rx_drug
                         FROM hc_med_reconciliation r LEFT JOIN users u ON u.id = r.recorded_by
                         LEFT JOIN users d ON d.id = r.decided_by LEFT JOIN medications m ON m.id = r.medication_id
                         WHERE r.visit_id = ? ORDER BY r.id""", (vid,)).fetchall()


def review_problem(db, vid):
    """Why the doctor can't mark the reconciliation reviewed (None when fine)."""
    lines = med_lines(db, vid)
    if not lines:
        return "List the home medicines (or tick 'No home medicines') before the review."
    if any(r["action"] is None for r in lines):
        return "Decide every home medicine (Continue / Stop / Change / New) before the review."
    if any(r["action"] in ("Change", "New") and not r["medication_id"] for r in lines):
        return "Prescribe each new or changed medicine from this visit before the review."
    return None


# ---------------- small form helpers ----------------

def _text(form, name, limit):
    return (form.get(name) or "").strip()[:limit]


def _number(raw, label, errors, low, high, default=None):
    raw = (raw or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        errors.append(f"{label} must be a whole number from {low} to {high}.")
        return raw
    if not low <= value <= high:
        errors.append(f"{label} must be a whole number from {low} to {high}.")
        return raw
    return value


def _decimal(raw, label, errors, low, high):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        value = round(float(raw), 1)
    except ValueError:
        errors.append(f"{label} must be a number from {low} to {high}.")
        return None
    if not low <= value <= high:
        errors.append(f"{label} must be a number from {low} to {high}.")
        return None
    return value


def _date(raw, label, errors):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw).isoformat()
    except ValueError:
        errors.append(f"Enter a valid {label}.")
        return None


def _stamp_now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _gps(raw, label, errors):
    """A 'lat, lng' pin pasted from a map or WhatsApp → (lat, lng), or (None, None). No device dependency."""
    raw = (raw or "").strip()
    if not raw:
        return None, None
    parts = [p.strip() for p in raw.replace(";", ",").split(",")]
    try:
        lat, lng = round(float(parts[0]), 6), round(float(parts[1]), 6)
    except (ValueError, IndexError):
        errors.append(f"Enter {label} as latitude, longitude (for example 24.7136, 46.6753).")
        return None, None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):
        errors.append(f"The {label} is out of range.")
        return None, None
    return lat, lng


# ---------------- enrolment ----------------

def _enrolment(db, eid):
    row = db.execute("""SELECT h.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.phone AS patient_phone,
                               d.full_name AS doctor_name, u.full_name AS coordinator_name,
                               c.full_name AS created_by_name
                        FROM hc_enrolments h JOIN patients p ON p.id = h.patient_id
                        LEFT JOIN doctors d ON d.id = h.doctor_id LEFT JOIN users u ON u.id = h.coordinator_id
                        LEFT JOIN users c ON c.id = h.created_by WHERE h.id = ? AND p.deleted = 0""", (eid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _active_plan(db, eid):
    return db.execute("""SELECT cp.*, s.code AS service_code, u.full_name AS approved_by_name
                         FROM hc_care_plans cp LEFT JOIN services s ON s.id = cp.service_id
                         LEFT JOIN users u ON u.id = cp.approved_by
                         WHERE cp.enrolment_id = ? AND cp.active = 1 ORDER BY cp.id DESC LIMIT 1""", (eid,)).fetchone()


def _visits(db, eid):
    return db.execute("""SELECT v.*, u.full_name AS assigned_name FROM hc_visits v
                         LEFT JOIN users u ON u.id = v.assigned_to
                         WHERE v.enrolment_id = ? ORDER BY v.scheduled_at DESC, v.id DESC""", (eid,)).fetchall()


def _patient_by_mrn(db, mrn):
    return db.execute("SELECT * FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0", (mrn,)).fetchone()


@bp.route("/")
@requires("homecare", "view")
def index():
    db = get_db()
    status = request.args.get("status", "Active")
    q = (request.args.get("q") or "").strip()
    where, params = ["p.deleted = 0"], []
    if status in ENROLMENT_STATUSES:
        where.append("h.status = ?")
        params.append(status)
    if q:
        where.append("(p.full_name LIKE ? OR p.mrn LIKE ? OR h.episode_no LIKE ?)")
        params += [f"%{q}%"] * 3
    rows = db.execute(f"""SELECT h.*, p.full_name AS patient_name, p.mrn,
                                 (SELECT COUNT(*) FROM hc_visits v WHERE v.enrolment_id = h.id
                                   AND v.status IN ('Scheduled', 'In progress')) AS open_visits
                          FROM hc_enrolments h JOIN patients p ON p.id = h.patient_id
                          WHERE {' AND '.join(where)} ORDER BY h.status = 'Active' DESC, h.enrolled_at DESC
                          LIMIT 300""", params).fetchall()
    counts = {s: db.execute("SELECT COUNT(*) FROM hc_enrolments WHERE status = ?", (s,)).fetchone()[0]
              for s in ENROLMENT_STATUSES}
    return render_template("homecare/index.html", rows=rows, status=status, q=q, statuses=ENROLMENT_STATUSES,
                           counts=counts)


@bp.route("/new", methods=("GET", "POST"))
@requires("homecare", "create")
def enrol():
    db = get_db()
    pid = request.values.get("patient_id", type=int)
    mrn = (request.values.get("mrn") or "").strip()
    patient = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None
    if patient is None and mrn:
        patient = _patient_by_mrn(db, mrn)
    doctors = db.execute("SELECT id, full_name FROM doctors ORDER BY full_name").fetchall()
    staff = db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall()
    form = {"care_level": "Skilled nursing", "phone": patient["phone"] if patient else "",
            "preferred_clinician_gender": "No preference", "consent_relation": "Self", "consent_method": "In person"}
    if request.method == "POST":
        require("homecare", "create")
        errors = []
        care_level = request.form.get("care_level")
        consent = 1 if request.form.get("consent_signed") else 0
        consent_by = _text(request.form, "consent_by", 120)
        relation = request.form.get("consent_relation")
        method = request.form.get("consent_method")
        guardian_id_no = _text(request.form, "guardian_id_no", 40)
        prefer = request.form.get("preferred_clinician_gender") or "No preference"
        doctor_id = request.form.get("doctor_id", type=int) or None
        coordinator_id = request.form.get("coordinator_id", type=int) or None
        if patient is None:
            errors.append("Choose a patient (search by MRN) before enrolling.")
        if care_level not in CARE_LEVELS:
            errors.append("Choose a valid care level.")
        if prefer not in GENDER_PREFS:
            errors.append("Choose the clinician gender preference.")
        if not consent:
            errors.append("Record the signed consent before home care starts.")
        if consent and not consent_by:
            errors.append("Say who signed the consent (patient, guardian or next of kin).")
        if consent and relation not in CONSENT_RELATIONS:
            errors.append("Choose who gave the consent.")
        if consent and method not in CONSENT_METHODS:
            errors.append("Choose how the consent was taken.")
        if consent and relation not in (None, "Self") and not guardian_id_no:
            errors.append("For a guardian or family consent, record the guardian's ID number.")
        if doctor_id and db.execute("SELECT 1 FROM doctors WHERE id = ?", (doctor_id,)).fetchone() is None:
            errors.append("Choose a valid doctor.")
        if coordinator_id and db.execute("SELECT 1 FROM users WHERE id = ?", (coordinator_id,)).fetchone() is None:
            errors.append("Choose a valid coordinator.")
        distance = None
        raw_km = (request.form.get("distance_km") or "").strip()
        if raw_km:
            try:
                distance = float(raw_km)
                if not 0 <= distance <= 1000:
                    raise ValueError
            except ValueError:
                errors.append("Enter the distance from the hospital in km (0 to 1000).")
                distance = None
        distance_reason = _text(request.form, "distance_reason", 300)
        if distance is not None and distance > COVERAGE_KM and not distance_reason:
            errors.append(f"The home is more than {COVERAGE_KM} km from the hospital (MOH coverage radius): "
                          "record why home care is still provided.")
        data = {"patient_id": patient["id"] if patient else None, "care_level": care_level,
                "referral_source": _text(request.form, "referral_source", 120) or None,
                "diagnosis": _text(request.form, "diagnosis", 500) or None,
                "address": _text(request.form, "address", 500) or None,
                "national_address": _text(request.form, "national_address", 300) or None,
                "phone": _text(request.form, "phone", 40) or None,
                "consent_signed": consent, "consent_by": consent_by or None,
                "consent_relation": relation, "consent_method": method,
                "guardian_id_type": _text(request.form, "guardian_id_type", 40) or None,
                "guardian_id_no": guardian_id_no or None,
                "preferred_clinician_gender": prefer,
                "doctor_id": doctor_id, "coordinator_id": coordinator_id,
                "zone": _text(request.form, "zone", 60) or None, "distance_km": distance,
                "distance_reason": distance_reason or None,
                "notes": _text(request.form, "notes", 1000) or None}
        form = {**request.form.to_dict(), "patient_name": patient["full_name"] if patient else ""}
        if errors:
            for message in errors:
                flash(message, "error")
        else:
            data["episode_no"] = next_no(db, "hc_enrolments", "episode_no", "HHC")
            data["created_by"] = g.user["id"]
            eid = db.execute(f"INSERT INTO hc_enrolments ({', '.join(data)}) "
                             f"VALUES ({', '.join('?' * len(data))})", list(data.values())).lastrowid
            audit("create", "hc_enrolment", eid)
            db.commit()
            flash(f"Home care episode {data['episode_no']} opened.", "success")
            return redirect(url_for("homecare.enrolment", eid=eid))
    from .fields import lookups
    return render_template("homecare/enrol_form.html", patient=patient, doctors=doctors, staff=staff,
                           care_levels=CARE_LEVELS, form=form, gender_prefs=GENDER_PREFS, zones=lookups()["hc_zone"],
                           consent_relations=CONSENT_RELATIONS, consent_methods=CONSENT_METHODS)


@bp.route("/<int:eid>")
@requires("homecare", "view")
def enrolment(eid):
    db = get_db()
    h = _enrolment(db, eid)
    plan = _active_plan(db, eid)
    visits = _visits(db, eid)
    services = db.execute(f"""SELECT v.id, v.name FROM services v WHERE v.active = 1
                              AND {site_masters.applies('services', 'v', site_masters.place(db))} ORDER BY v.name LIMIT 500""").fetchall()
    staff = db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall()
    pharmacy_bills = db.execute("""SELECT b.*, (SELECT d.id FROM hc_deliveries d WHERE d.bill_id = b.id
                                        AND d.status != 'Cancelled' ORDER BY d.id DESC LIMIT 1) AS delivery_id
                                   FROM bills b WHERE b.patient_id = ? AND b.bill_type = 'Pharmacy'
                                     AND b.status != 'Cancelled' ORDER BY b.id DESC LIMIT 50""",
                                (h["patient_id"],)).fetchall()
    deliveries = db.execute("""SELECT d.*, b.bill_no FROM hc_deliveries d JOIN bills b ON b.id = d.bill_id
                               WHERE d.enrolment_id = ? ORDER BY d.id DESC LIMIT 50""", (eid,)).fetchall()
    return render_template("homecare/enrolment.html", h=h, plan=plan, visits=visits, services=services,
                           staff=staff, visit_kinds=VISIT_KINDS, visit_open=VISIT_OPEN,
                           pharmacy_bills=pharmacy_bills, deliveries=deliveries)


@bp.route("/<int:eid>/plan", methods=("POST",))
@requires("homecare", "edit")
def save_plan(eid):
    db = get_db()
    h = _enrolment(db, eid)
    if h["status"] != "Active":
        flash("The care plan can only be changed while the enrolment is active.", "error")
        return redirect(url_for("homecare.enrolment", eid=eid))
    errors = []
    goal = _text(request.form, "goal", 500)
    freq = _number(request.form.get("frequency_per_week"), "Visits per week", errors, 1, 14, default=1)
    start = _date(request.form.get("start_date"), "start date", errors)
    end = _date(request.form.get("end_date"), "end date", errors)
    service_id = request.form.get("service_id", type=int) or None
    service_name = None
    if service_id:
        s = db.execute(f"""SELECT v.* FROM services v WHERE v.id = ? AND v.active = 1
                           AND {site_masters.applies('services', 'v', site_masters.place(db))}""", (service_id,)).fetchone()
        if s is None:
            errors.append("Choose a valid service.")
        else:
            service_name = s["name"]
    if not goal:
        errors.append("Enter the plan goal.")
    if start and end and end < start:
        errors.append("The plan end date can't be before its start.")
    if errors:
        for message in errors:
            flash(message, "error")
        return redirect(url_for("homecare.enrolment", eid=eid))
    db.execute("UPDATE hc_care_plans SET active = 0 WHERE enrolment_id = ? AND active = 1", (eid,))
    pid = db.execute("""INSERT INTO hc_care_plans (enrolment_id, goal, frequency_per_week, service_id, service_name,
                                instructions, start_date, end_date, approved_by, approved_at, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (eid, goal, freq, service_id, service_name, _text(request.form, "instructions", 1000) or None,
                      start, end, g.user["id"], _stamp_now(), g.user["id"])).lastrowid
    audit("create", "hc_care_plan", pid, f"enrolment={eid}")
    db.commit()
    flash("Care plan saved.", "success")
    return redirect(url_for("homecare.enrolment", eid=eid))


def _preauth_problem(db, h):
    """Why the insurer's prior approval is still needed for the plan service (None when it is not)."""
    from .contracts import contract_for, rule_for
    pol = db.execute("""SELECT * FROM patient_insurance WHERE patient_id = ? AND deleted = 0
                        AND (ins_valid_to IS NULL OR ins_valid_to >= date('now', 'localtime'))
                        ORDER BY sort, id LIMIT 1""", (h["patient_id"],)).fetchone()
    if pol is None:
        return None
    plan = _active_plan(db, h["id"])
    if plan is None or plan["service_id"] is None:
        return None
    c = contract_for(db, pol["ins_company"], pol["ins_plan"])
    svc = db.execute("SELECT * FROM services WHERE id = ?", (plan["service_id"],)).fetchone()
    rule = rule_for(db, c, {"encounter_type": "OP"}, service=svc)
    if not rule or rule["action"] != "Approval required":
        return None
    approved = db.execute("""SELECT 1 FROM insurance_preauths pa WHERE pa.patient_id = ? AND pa.insurance_id = ?
                             AND pa.status IN ('Approved', 'Partly approved')
                             AND (pa.valid_from IS NULL OR pa.valid_from <= date('now', 'localtime'))
                             AND (pa.valid_to IS NULL OR pa.valid_to >= date('now', 'localtime')) LIMIT 1""",
                          (h["patient_id"], pol["id"])).fetchone()
    return None if approved else ("The insurer requires prior approval for the plan service: request a preauth "
                                  "first (Insurance → Pre-authorisation).")


@bp.route("/<int:eid>/visit", methods=("POST",))
@requires("homecare", "edit")
def schedule_visit(eid):
    db = get_db()
    h = _enrolment(db, eid)
    if h["status"] != "Active":
        flash("No new visit can be scheduled on a held or discharged enrolment.", "error")
        return redirect(url_for("homecare.enrolment", eid=eid))
    problem = _preauth_problem(db, h)
    if problem:
        flash(problem, "error")
        return redirect(url_for("homecare.enrolment", eid=eid))
    errors = []
    kind = request.form.get("kind")
    when = (request.form.get("scheduled_at") or "").strip().replace("T", " ")
    try:
        scheduled = datetime.strptime(when, "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        scheduled = None
        errors.append("Enter a valid visit date and time.")
    assigned = request.form.get("assigned_to", type=int) or None
    if kind not in VISIT_KINDS:
        errors.append("Choose a valid visit kind.")
    if assigned:
        u = db.execute("SELECT id, full_name, gender FROM users WHERE id = ?", (assigned,)).fetchone()
        if u is None:
            errors.append("Choose a valid clinician.")
        elif (h["preferred_clinician_gender"] in ("Female", "Male") and u["gender"]
              and u["gender"] != h["preferred_clinician_gender"]):
            errors.append(f"The patient asked for a {h['preferred_clinician_gender']} clinician: "
                          f"{u['full_name']} is recorded as {u['gender']}.")
    other = _clash(db, assigned, scheduled)
    if other:
        errors.append(f"The clinician already has visit {other['visit_no']} at that time. Choose another time.")
    if errors:
        for message in errors:
            flash(message, "error")
        return redirect(url_for("homecare.enrolment", eid=eid))
    vno = next_no(db, "hc_visits", "visit_no", "HCV")
    order = db.execute("""SELECT COALESCE(MAX(route_order), 0) + 1 FROM hc_visits WHERE assigned_to IS NOT DISTINCT FROM ?
                          AND date(scheduled_at) = date(?)""", (assigned, scheduled)).fetchone()[0]
    vid = db.execute("""INSERT INTO hc_visits (enrolment_id, visit_no, kind, scheduled_at, assigned_to, route_order,
                            created_by) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (eid, vno, kind, scheduled, assigned, order, g.user["id"])).lastrowid
    audit("create", "hc_visit", vid, f"enrolment={eid}")
    db.commit()
    flash(f"Visit {vno} scheduled.", "success")
    return redirect(url_for("homecare.enrolment", eid=eid))


@bp.route("/<int:eid>/status", methods=("POST",))
@requires("homecare", "edit")
def change_status(eid):
    db = get_db()
    h = _enrolment(db, eid)
    status = request.form.get("status")
    reason = _text(request.form, "reason", 500)
    if status not in ENROLMENT_STATUSES:
        flash("Choose a valid status.", "error")
    elif status == h["status"]:
        flash("The enrolment is already in that state.", "error")
    elif status == "Discharged" and not reason:
        flash("Enter the discharge reason.", "error")
    else:
        now = _stamp_now()
        if status == "Discharged":
            db.execute("UPDATE hc_enrolments SET status = ?, closed_at = ?, close_reason = ?, updated_at = ?, "
                       "updated_by = ? WHERE id = ?", (status, now, reason, now, g.user["id"], eid))
            db.execute("UPDATE hc_care_plans SET active = 0 WHERE enrolment_id = ? AND active = 1", (eid,))
            db.execute("""UPDATE hc_visits SET status = 'Cancelled', updated_at = ?, updated_by = ?
                          WHERE enrolment_id = ? AND status IN ('Scheduled', 'In progress')""",
                       (now, g.user["id"], eid))
        else:
            hold = (reason or None) if status == "On hold" else None
            db.execute("UPDATE hc_enrolments SET status = ?, closed_at = NULL, close_reason = NULL, hold_reason = ?, "
                       "updated_at = ?, updated_by = ? WHERE id = ?", (status, hold, now, g.user["id"], eid))
        audit("update", "hc_enrolment", eid, f"status={status}")
        db.commit()
        flash(f"Enrolment {h['episode_no']}: {status}.", "success")
    return redirect(url_for("homecare.enrolment", eid=eid))


# ---------------- visits ----------------

def _visit(db, vid):
    row = db.execute("""SELECT v.*, h.episode_no, h.patient_id, h.status AS enrolment_status,
                               p.full_name AS patient_name, p.mrn, p.date_of_birth, p.gender,
                               u.full_name AS assigned_name
                        FROM hc_visits v JOIN hc_enrolments h ON h.id = v.enrolment_id
                        JOIN patients p ON p.id = h.patient_id LEFT JOIN users u ON u.id = v.assigned_to
                        WHERE v.id = ?""", (vid,)).fetchone()
    if row is None:
        abort(404)
    return row


@bp.route("/visits")
@requires("homecare", "view")
def visits():
    db = get_db()
    day = request.args.get("date") or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    kind = request.args.get("kind", "")
    where, params = ["date(v.scheduled_at) = ?"], [day]
    if kind in VISIT_KINDS:
        where.append("v.kind = ?")
        params.append(kind)
    rows = db.execute(f"""SELECT v.*, p.full_name AS patient_name, p.mrn, u.full_name AS assigned_name
                          FROM hc_visits v JOIN hc_enrolments h ON h.id = v.enrolment_id
                          JOIN patients p ON p.id = h.patient_id LEFT JOIN users u ON u.id = v.assigned_to
                          WHERE {' AND '.join(where)} ORDER BY v.scheduled_at, v.id""", params).fetchall()
    return render_template("homecare/visits.html", rows=rows, day=day, kind=kind, kinds=VISIT_KINDS)


@bp.route("/visit/<int:vid>", methods=("GET", "POST"))
@requires("homecare", "view")
def visit(vid):
    db = get_db()
    v = _visit(db, vid)
    if request.method == "POST":
        require("homecare", "edit")
        action = request.form.get("action")
        now = _stamp_now()
        if action == "checkin":
            if v["status"] != "Scheduled":
                flash("Only a scheduled visit can be checked in.", "error")
            else:
                errors = []
                lat, lng = _gps(request.form.get("gps_pin"), "GPS pin", errors)
                bag, missing = [], []
                for item in bag_items(db, v["kind"]):
                    state = request.form.get(f"bag_{item['id']}")
                    note = _text(request.form, f"bag_note_{item['id']}", 200)
                    if state not in BAG_STATES:
                        errors.append("Tick every visit-bag item (OK or Missing) before checking in.")
                        break
                    if state == "Missing":
                        if not note:
                            errors.append(f"Say what is done about the missing item: {item['item']}.")
                        missing.append(item["item"])
                    bag.append((item["id"], item["item"], state, note or None))
                if errors:
                    for message in dict.fromkeys(errors):
                        flash(message, "error")
                else:
                    db.execute("""UPDATE hc_visits SET status = 'In progress', checked_in_at = ?, checkin_note = ?,
                                  checkin_lat = ?, checkin_lng = ?, updated_at = ?, updated_by = ? WHERE id = ?""",
                               (now, _text(request.form, "checkin_note", 300) or None, lat, lng, now, g.user["id"], vid))
                    for item_id, item, state, note in bag:
                        db.execute("""INSERT INTO hc_visit_bag (visit_id, item_id, item, state, note, checked_by)
                                      VALUES (?, ?, ?, ?, ?, ?)""", (vid, item_id, item, state, note, g.user["id"]))
                    audit("checkin", "hc_visit", vid, f"bag missing: {', '.join(missing)}" if missing else None)
                    db.commit()
                    flash("Visit checked in.", "success")
                    if missing:
                        flash(f"Visit bag incomplete: {', '.join(missing)}.", "warning")
        elif action == "checkout":
            errors = []
            lat_out, lng_out = _gps(request.form.get("gps_pin_out"), "check-out GPS pin", errors)
            if v["status"] != "In progress" or not v["checked_in_at"]:
                flash("Check the visit in before checking out.", "error")
            elif v["checked_out_at"]:
                flash("The visit is already checked out.", "error")
            elif errors:
                for message in errors:
                    flash(message, "error")
            else:
                db.execute("""UPDATE hc_visits SET checked_out_at = ?, checkout_lat = ?, checkout_lng = ?,
                              updated_at = ?, updated_by = ? WHERE id = ?""",
                           (now, lat_out, lng_out, now, g.user["id"], vid))
                audit("checkout", "hc_visit", vid)
                db.commit()
                flash("Visit checked out.", "success")
        elif action == "complete":
            if v["status"] not in VISIT_OPEN:
                flash("This visit is not open any more.", "error")
                return redirect(url_for("homecare.visit", vid=vid))
            if v["status"] != "In progress" or not v["checked_in_at"]:
                flash("Check the visit in before completing it.", "error")
                return redirect(url_for("homecare.visit", vid=vid))
            if _first_visit(db, v) and not v["no_home_meds"] and not db.execute(
                    "SELECT 1 FROM hc_med_reconciliation WHERE visit_id = ?", (vid,)).fetchone():
                flash("This is the first visit: list the home medicines (or tick 'No home medicines') "
                      "before completing it.", "error")
                return redirect(url_for("homecare.visit", vid=vid))
            errors = []
            values = {"resp_rate": _number(request.form.get("resp_rate"), "Respiration", errors, 0, 120),
                      "spo2": _number(request.form.get("spo2"), "SpO2", errors, 0, 100),
                      "oxygen": request.form.get("oxygen") or None,
                      "bp_systolic": _number(request.form.get("bp_systolic"), "Systolic BP", errors, 0, 400),
                      "pulse": _number(request.form.get("pulse"), "Pulse", errors, 0, 400),
                      "consciousness": request.form.get("consciousness") or None,
                      "temperature": _decimal(request.form.get("temperature"), "Temperature", errors, 25, 45)}
            diastolic = _number(request.form.get("bp_diastolic"), "Diastolic BP", errors, 0, 300)
            weight = _decimal(request.form.get("weight_kg"), "Weight", errors, 0, 500)
            lat_out, lng_out = _gps(request.form.get("gps_pin_out"), "check-out GPS pin", errors)
            if v["checked_out_at"]:  # checked out earlier: keep that time and pin
                lat_out, lng_out = v["checkout_lat"], v["checkout_lng"]
            if values["oxygen"] and values["oxygen"] not in OXYGEN:
                errors.append("Choose Air or Oxygen.")
            if values["consciousness"] and values["consciousness"] not in CONSCIOUSNESS:
                errors.append("Choose a valid consciousness level.")
            note = _text(request.form, "note", 2000)
            if not note:
                errors.append("Enter the visit note.")
            next_visit = _date(request.form.get("next_visit"), "next visit date", errors)
            if errors:
                for message in errors:
                    flash(message, "error")
                return redirect(url_for("homecare.visit", vid=vid))
            res = news2(values)
            score, risk = res["score"], res["risk"]
            db.execute("""UPDATE hc_visits SET status = 'Completed', completed_at = ?,
                          bp_systolic = ?, bp_diastolic = ?, pulse = ?, temperature = ?, resp_rate = ?, spo2 = ?,
                          oxygen = ?, consciousness = ?, weight_kg = ?, news2_score = ?, news2_risk = ?,
                          checkout_lat = ?, checkout_lng = ?, checked_out_at = COALESCE(checked_out_at, ?),
                          note = ?, next_visit = ?, updated_at = ?, updated_by = ? WHERE id = ?""",
                       (now, values["bp_systolic"], diastolic, values["pulse"], values["temperature"],
                        values["resp_rate"], values["spo2"], values["oxygen"], values["consciousness"], weight,
                        score, risk, lat_out, lng_out, now, note, next_visit, now, g.user["id"], vid))
            audit("complete", "hc_visit", vid, f"NEWS2={score} {risk}")
            if risk in ("Medium", "High"):
                # escalation: hold the enrolment and point the team at the transfer path
                db.execute("""UPDATE hc_enrolments SET status = 'On hold', hold_reason = ?, updated_at = ?, updated_by = ?
                              WHERE id = ? AND status = 'Active'""",
                           (f"NEWS2 {score} {risk} on {date.today().isoformat()}: on-call physician alert, "
                            "ER / Red Crescent transfer protocol.", now, g.user["id"], v["enrolment_id"]))
                audit("escalate", "hc_enrolment", v["enrolment_id"], f"NEWS2 {score} {risk}")
                flash(f"NEWS2 {score} {risk}: the enrolment is On hold (possible hospitalization). Alert the on-call "
                      "physician and arrange the ER / Red Crescent transfer.", "warning")
            db.commit()
            flash(f"Visit completed (NEWS2 {score if score is not None else '–'} {risk}).", "success")
        elif action in ("miss", "cancel"):
            reason = request.form.get("missed_reason")
            note = _text(request.form, "missed_note", 300)
            if v["status"] not in VISIT_OPEN:
                flash("This visit is not open any more.", "error")
            elif action == "miss" and (reason not in MISSED_REASONS or (reason == "Other" and not note)):
                flash("Choose why the visit was missed (and explain 'Other').", "error")
            else:
                text = (f"{reason}{': ' + note if note else ''}" if action == "miss" else None)
                db.execute("UPDATE hc_visits SET status = ?, missed_reason = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                           ("Missed" if action == "miss" else "Cancelled", text, now, g.user["id"], vid))
                audit("update", "hc_visit", vid, f"{action}{': ' + text if text else ''}")
                db.commit()
                flash("Visit closed.", "success")
        elif action == "med_add":  # HHC-4c: the nurse lists what the patient takes at home
            medicine = _text(request.form, "medicine", 200)
            source = request.form.get("source")
            if v["status"] not in VISIT_OPEN:
                flash("This visit is not open any more.", "error")
            elif not medicine or source not in MED_SOURCES:
                flash("Enter the medicine and where it comes from.", "error")
            else:
                rid = db.execute("""INSERT INTO hc_med_reconciliation (visit_id, enrolment_id, medicine, dose, frequency,
                                        source, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                                 (vid, v["enrolment_id"], medicine, _text(request.form, "dose", 100) or None,
                                  _text(request.form, "frequency", 100) or None, source, g.user["id"])).lastrowid
                db.execute("UPDATE hc_visits SET no_home_meds = 0, meds_reviewed_at = NULL, meds_reviewed_by = NULL "
                           "WHERE id = ?", (vid,))
                audit("create", "hc_med_reconciliation", rid, medicine)
                db.commit()
                flash("Home medicine added.", "success")
        elif action == "no_meds":
            if db.execute("SELECT 1 FROM hc_med_reconciliation WHERE visit_id = ?", (vid,)).fetchone():
                flash("Home medicines are already listed for this visit.", "error")
            else:
                db.execute("UPDATE hc_visits SET no_home_meds = 1, updated_at = ?, updated_by = ? WHERE id = ?",
                           (now, g.user["id"], vid))
                audit("update", "hc_visit", vid, "no home medicines")
                db.commit()
                flash("Recorded: no home medicines.", "success")
        elif action in ("med_decide", "med_review"):
            if not can("emr_patients", "consult"):  # the decision on each medicine is the doctor's
                abort(403)
            if action == "med_decide":
                line = db.execute("SELECT * FROM hc_med_reconciliation WHERE id = ? AND visit_id = ?",
                                  (request.form.get("line_id", type=int), vid)).fetchone()
                decision = request.form.get("decision")
                if line is None or decision not in MED_ACTIONS:
                    flash("Choose the decision for the medicine.", "error")
                else:
                    db.execute("""UPDATE hc_med_reconciliation SET action = ?, decision_note = ?, decided_by = ?,
                                  decided_at = ? WHERE id = ?""",
                               (decision, _text(request.form, "decision_note", 300) or None, g.user["id"], now,
                                line["id"]))
                    db.execute("UPDATE hc_visits SET meds_reviewed_at = NULL, meds_reviewed_by = NULL WHERE id = ?", (vid,))
                    audit("update", "hc_med_reconciliation", line["id"], decision)
                    db.commit()
                    flash("Decision saved." if decision in ("Continue", "Stop") else
                          "Decision saved: prescribe the medicine from this visit.", "success")
            else:
                problem = review_problem(db, vid)
                if problem:
                    flash(problem, "error")
                else:
                    db.execute("UPDATE hc_visits SET meds_reviewed_at = ?, meds_reviewed_by = ? WHERE id = ?",
                               (now, g.user["id"], vid))
                    audit("review", "hc_med_reconciliation", vid)
                    db.commit()
                    flash("Home medication reconciliation reviewed.", "success")
        return redirect(url_for("homecare.visit", vid=vid))
    from . import lab
    pending_orders = [o for o in lab.billed_orders(db, lab.LAB, " AND o.work_status IS NULL")
                      if o["patient_id"] == v["patient_id"]]
    sample = db.execute("SELECT * FROM lab_samples WHERE id = ?", (v["sample_id"],)).fetchone() if v["sample_id"] else None
    from .fields import lookups
    lk = lookups()
    bag = db.execute("SELECT * FROM hc_visit_bag WHERE visit_id = ? ORDER BY id", (vid,)).fetchall()
    minutes = None
    if v["checked_in_at"] and v["checked_out_at"]:
        minutes = int((datetime.fromisoformat(v["checked_out_at"]) -
                       datetime.fromisoformat(v["checked_in_at"])).total_seconds() // 60)
    return render_template("homecare/visit.html", v=v, oxygen=OXYGEN, consciousness=CONSCIOUSNESS,
                           pending_orders=pending_orders, sample=sample, visit_encounter=open_visit(db, v["patient_id"]),
                           routes=lk["med_route"], frequencies=lk["med_frequency"],
                           bag_items=bag_items(db, v["kind"]), bag=bag, minutes=minutes,
                           missed_reasons=MISSED_REASONS, med_sources=MED_SOURCES, med_actions=MED_ACTIONS,
                           meds=med_lines(db, vid), first_visit=_first_visit(db, v),
                           may_decide=can("emr_patients", "consult"))


# ---------------- pharmacy delivery (HHC-3) ----------------

DELIVERY_STATUSES = ("Prepared", "Out for delivery", "Delivered", "Failed", "Cancelled")


def _delivery(db, did):
    row = db.execute("""SELECT d.*, h.episode_no, h.patient_id, p.full_name AS patient_name, p.mrn,
                               b.bill_no, b.net, b.paid, b.status AS bill_status, b.payer_type,
                               c.full_name AS courier_name, u.full_name AS created_by_name
                        FROM hc_deliveries d JOIN hc_enrolments h ON h.id = d.enrolment_id
                        JOIN patients p ON p.id = h.patient_id JOIN bills b ON b.id = d.bill_id
                        LEFT JOIN users c ON c.id = d.courier_id LEFT JOIN users u ON u.id = d.created_by
                        WHERE d.id = ?""", (did,)).fetchone()
    if row is None:
        abort(404)
    return row


def _delivery_items(db, bid):
    """(controlled item names, refrigerated item names) on a dispensed invoice."""
    rows = db.execute("""SELECT DISTINCT i.brand_name, COALESCE(gen.controlled, '') AS controlled, i.requires_cold
                         FROM dispense_batches d JOIN bill_items bi ON bi.id = d.bill_item_id
                         JOIN stock_batches sb ON sb.id = d.batch_id JOIN drug_items i ON i.id = sb.item_id
                         LEFT JOIN drug_doses ds ON ds.id = i.dose_id
                         LEFT JOIN drug_generics gen ON gen.id = ds.generic_id
                         WHERE bi.bill_id = ?""", (bid,)).fetchall()
    return ([r["brand_name"] for r in rows if r["controlled"]],
            [r["brand_name"] for r in rows if r["requires_cold"]])


def _balance(b):
    return round((b["net"] or 0) - (b["paid"] or 0), 2)


@bp.route("/<int:eid>/delivery", methods=("POST",))
@requires("homecare", "edit")
def create_delivery(eid):
    db = get_db()
    h = _enrolment(db, eid)
    if h["status"] != "Active":
        flash("A delivery can only be prepared for an active enrolment.", "error")
        return redirect(url_for("homecare.enrolment", eid=eid))
    bid = request.form.get("bill_id", type=int)
    courier = request.form.get("courier_id", type=int) or None
    b = db.execute("SELECT * FROM bills WHERE id = ? AND patient_id = ? AND status != 'Cancelled'",
                   (bid, h["patient_id"])).fetchone() if bid else None
    if b is None or b["bill_type"] != "Pharmacy":
        flash("Choose an open pharmacy invoice of this patient.", "error")
        return redirect(url_for("homecare.enrolment", eid=eid))
    did = db.execute("""INSERT INTO hc_deliveries (delivery_no, enrolment_id, bill_id, courier_id, prepared_by, created_by)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (next_no(db, "hc_deliveries", "delivery_no", "HCD"), eid, bid, courier,
                      g.user["id"], g.user["id"])).lastrowid
    audit("create", "hc_delivery", did, f"bill={bid}")
    db.commit()
    flash("Delivery prepared.", "success")
    return redirect(url_for("homecare.delivery", did=did))


@bp.route("/delivery/<int:did>", methods=("GET", "POST"))
@requires("homecare", "view")
def delivery(did):
    db = get_db()
    d = _delivery(db, did)
    controlled, cold = _delivery_items(db, d["bill_id"])
    if request.method == "POST":
        require("homecare", "edit")
        action = request.form.get("action")
        now = _stamp_now()
        if d["status"] not in ("Prepared", "Out for delivery"):
            flash("This delivery is closed.", "error")
        elif action == "flags" and d["status"] == "Prepared":
            db.execute("""UPDATE hc_deliveries SET cold_chain = ?, id_verified = ?, collect_on_delivery = ?,
                          updated_at = ?, updated_by = ? WHERE id = ?""",
                       (1 if request.form.get("cold_chain") else 0, 1 if request.form.get("id_verified") else 0,
                        1 if request.form.get("collect_on_delivery") else 0, now, g.user["id"], did))
            db.commit()
            flash("Delivery options saved.", "success")
        elif action == "dispatch":
            from .cashier import collect_problem
            problem = None
            if controlled and not d["id_verified"]:
                problem = ("The invoice has controlled medicine: the pharmacist must verify the recipient's ID "
                           "before the handover.")
            elif cold and not d["cold_chain"]:
                problem = "The invoice has refrigerated items: use a temperature-monitored bag."
            elif _balance(d) > 0.005 and not d["collect_on_delivery"]:
                problem = f"Collect {_balance(d):.2f} before dispatch, or tick collect on delivery."
            elif d["collect_on_delivery"]:
                problem = collect_problem(db)
            if problem:
                flash(problem, "error")
            else:
                db.execute("""UPDATE hc_deliveries SET status = 'Out for delivery', dispatched_at = ?,
                              tracking_no = ?, updated_at = ?, updated_by = ? WHERE id = ?""",
                           (now, _text(request.form, 'tracking_no', 60) or d['tracking_no'], now, g.user["id"], did))
                audit("dispatch", "hc_delivery", did)
                db.commit()
                flash("Delivery dispatched.", "success")
        elif action == "delivered":
            received = _text(request.form, "received_by", 120)
            b = db.execute("SELECT * FROM bills WHERE id = ?", (d["bill_id"],)).fetchone()
            bal = _balance(b)
            amount = request.form.get("amount", type=float)
            mode = request.form.get("mode")
            problem = None
            if not received:
                problem = "Enter who received the medicines."
            elif bal > 0.005:
                from .cashier import collect_problem
                from .fields import lookups
                if collect_problem(db):
                    problem = collect_problem(db)
                elif not amount or amount <= 0 or amount > bal + 0.005:
                    problem = f"Enter the amount received (up to {bal:.2f})."
                elif mode not in lookups()["payment_mode"]:
                    problem = "Choose the payment mode."
            if problem:
                flash(problem, "error")
            else:
                if bal > 0.005:
                    from .billing import recalc
                    db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by) "
                               "VALUES (?, ?, ?, ?, ?)",
                               (b["id"], round(amount, 2), mode, "Home delivery collection", g.user["id"]))
                    recalc(db, b["id"])
                    audit("payment", "bill", b["id"], "home delivery")
                db.execute("""UPDATE hc_deliveries SET status = 'Delivered', delivered_at = ?, received_by = ?,
                              updated_at = ?, updated_by = ? WHERE id = ?""",
                           (now, received, now, g.user["id"], did))
                audit("deliver", "hc_delivery", did)
                db.commit()
                flash("Delivery completed.", "success")
        elif action == "failed":
            reason = _text(request.form, "failure_reason", 500)
            if not reason:
                flash("Enter why the delivery failed.", "error")
            else:
                from .billing import cancel
                b = db.execute("SELECT * FROM bills WHERE id = ?", (d["bill_id"],)).fetchone()
                db.execute("""UPDATE hc_deliveries SET status = 'Failed', failure_reason = ?, updated_at = ?,
                              updated_by = ? WHERE id = ?""", (reason, now, g.user["id"], did))
                if b["status"] != "Cancelled":
                    cancel(db, b, f"Home delivery failed: {reason}")
                audit("fail", "hc_delivery", did, reason)
                db.commit()
                flash("Delivery failed: the invoice was cancelled (credit note, refund and stock returned).",
                      "success")
        elif action == "cancel":
            db.execute("UPDATE hc_deliveries SET status = 'Cancelled', updated_at = ?, updated_by = ? WHERE id = ?",
                       (now, g.user["id"], did))
            audit("cancel", "hc_delivery", did)
            db.commit()
            flash("Delivery cancelled.", "success")
        return redirect(url_for("homecare.delivery", did=did))
    return render_template("homecare/delivery.html", d=d, controlled=controlled, cold=cold,
                           balance=_balance(d))


@bp.route("/visit/<int:vid>/sample", methods=("POST",))
@requires("homecare", "edit")
def visit_sample(vid):
    """Home sample collection and dispatch on a visit, reusing the laboratory engine."""
    from . import lab
    db = get_db()
    v = _visit(db, vid)
    if v["status"] not in VISIT_OPEN:
        flash("This visit is not open any more.", "error")
        return redirect(url_for("homecare.visit", vid=vid))
    action = request.form.get("action")
    errors = []
    temp = _decimal(request.form.get("cold_box_temp_c"), "Cold-box temperature", errors, -20, 40)
    if not errors and temp is not None and not 2 <= temp <= 8:
        flash("The cold-box temperature is outside 2–8 °C: check the samples before sending them.", "warning")
    if errors:
        for message in errors:
            flash(message, "error")
        return redirect(url_for("homecare.visit", vid=vid))
    if action == "collect":
        chosen = {int(x) for x in request.form.getlist("order_id") if x.isdigit()}
        rows = [o for o in lab.billed_orders(db, lab.LAB, " AND o.work_status IS NULL")
                if o["id"] in chosen and o["patient_id"] == v["patient_id"]]
        if not chosen:
            flash("Tick the tests whose sample is collected.", "error")
        elif len(rows) != len(chosen):
            flash("Some tests were collected or cancelled meanwhile; check the list again.", "error")
        else:
            made = lab.collect_orders(db, rows, g.user["id"])
            db.execute("UPDATE hc_visits SET sample_id = ?, cold_box_temp_c = ? WHERE id = ?",
                       (made[0][0], temp, vid))
            audit("collect", "hc_visit", vid, f"sample={made[0][1]}")
            db.commit()
            flash(f"Sample {made[0][1]} collected at home. Dispatch it to the laboratory once it is packed.",
                  "success")
    elif action == "dispatch":
        s = db.execute("SELECT status FROM lab_samples WHERE id = ?", (v["sample_id"],)).fetchone() if v["sample_id"] else None
        if s is None:
            flash("Collect the sample first.", "error")
        elif s["status"] != "Collected":
            flash("This sample is not waiting for dispatch.", "error")
        else:
            lab.move_samples(db, [v["sample_id"]], "Collected", "Dispatched", "dispatched_by", "dispatched_at")
            db.execute("UPDATE hc_visits SET cold_box_handoff_c = ? WHERE id = ?", (temp, vid))
            audit("dispatch", "hc_visit", vid, f"sample={v['sample_id']}")
            db.commit()
            flash("Sample dispatched to the laboratory.", "success")
    return redirect(url_for("homecare.visit", vid=vid))


def _route_day(db, day, clinician=None):
    """({clinician name: [open visits in route order]}, [missed / cancelled visits]) for a day."""
    where, params = ["date(v.scheduled_at) = ?"], [day]
    if clinician:
        where.append("v.assigned_to = ?")
        params.append(clinician)
    rows = db.execute(f"""SELECT v.*, h.address, h.national_address, h.zone, h.distance_km, h.phone AS enrol_phone,
                                 p.full_name AS patient_name, p.mrn, p.phone AS patient_phone,
                                 u.full_name AS assigned_name
                          FROM hc_visits v JOIN hc_enrolments h ON h.id = v.enrolment_id
                          JOIN patients p ON p.id = h.patient_id LEFT JOIN users u ON u.id = v.assigned_to
                          WHERE {' AND '.join(where)}
                          ORDER BY COALESCE(u.full_name, ''), v.route_order IS NULL, v.route_order, v.scheduled_at, v.id""",
                      params).fetchall()
    routes, closed = {}, []
    for r in rows:
        if r["status"] in VISIT_OPEN:
            routes.setdefault(r["assigned_name"] or "Unassigned", []).append(r)
        elif r["status"] in ("Missed", "Cancelled"):
            closed.append(r)
    return routes, closed


def _day_arg():
    day = request.args.get("date") or request.form.get("date") or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    return day


@bp.route("/route")
@requires("homecare", "view")
def route():
    """Route planner (HHC-4a): the day's open visits per clinician in route order, with address, zone and the
    check-in pin; missed / cancelled visits listed under it."""
    db = get_db()
    day = _day_arg()
    clinician = request.args.get("user_id", type=int)
    routes, closed = _route_day(db, day, clinician)
    staff = db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall()
    return render_template("homecare/route.html", routes=routes, closed=closed, day=day, clinician=clinician,
                           staff=staff)


@bp.route("/route/move", methods=("POST",))
@requires("homecare", "edit")
def route_move():
    """Move a visit up or down its clinician's route for that day (the planned time doesn't change)."""
    db = get_db()
    v = db.execute("SELECT * FROM hc_visits WHERE id = ?", (request.form.get("vid", type=int),)).fetchone()
    if v is None:
        abort(404)
    back = redirect(url_for("homecare.route", date=v["scheduled_at"][:10], user_id=request.form.get("user_id") or None))
    if v["status"] not in VISIT_OPEN:
        flash("Only scheduled or open visits are on the route.", "error")
        return back
    same = db.execute("""SELECT id FROM hc_visits WHERE assigned_to IS NOT DISTINCT FROM ? AND date(scheduled_at) = date(?)
                         AND status IN ('Scheduled', 'In progress')
                         ORDER BY route_order IS NULL, route_order, scheduled_at, id""",
                      (v["assigned_to"], v["scheduled_at"])).fetchall()
    ids = [r["id"] for r in same]
    i = ids.index(v["id"])
    j = i - 1 if request.form.get("direction") == "up" else i + 1
    if not 0 <= j < len(ids):
        flash("The visit is already at that end of the route.", "error")
        return back
    ids[i], ids[j] = ids[j], ids[i]
    for n, vid in enumerate(ids, 1):
        db.execute("UPDATE hc_visits SET route_order = ? WHERE id = ?", (n, vid))
    audit("update", "hc_visit", v["id"], f"route position {i + 1} → {j + 1}")
    db.commit()
    flash("Route updated.", "success")
    return back


@bp.route("/route/print")
@requires("homecare", "print")
def route_print():
    """Printable route sheet for a day (one clinician or all), audited."""
    db = get_db()
    day = _day_arg()
    clinician = request.args.get("user_id", type=int)
    routes, _closed = _route_day(db, day, clinician)
    audit("print", "hc_route", clinician, day)
    db.commit()
    return render_template("homecare/route_print.html", routes=routes, day=day)


@bp.route("/visit/<int:vid>/prescribe", methods=("POST",))
@requires("homecare", "edit")
def visit_prescribe(vid):
    """Prescribe from the visit with the EMR engine: the medicine goes to the pharmacy of the patient's open visit."""
    from .emr import check_prescription, insert_medication
    from .allergies import record_overrides
    from . import interactions as ix
    if not can("emr_patients", "consult"):  # prescribing stays a doctor's act (EMR consult privilege)
        abort(403)
    db = get_db()
    v = _visit(db, vid)
    if v["status"] not in VISIT_OPEN:
        flash("This visit is not open any more.", "error")
        return redirect(url_for("homecare.visit", vid=vid))
    e = open_visit(db, v["patient_id"])
    if e is None:
        flash("The patient has no open visit today: check them in at the front office to send a prescription to "
              "the pharmacy.", "error")
        return redirect(url_for("homecare.visit", vid=vid))
    data, found, rx_alerts, error = check_prescription(db, v["patient_id"], request.form)
    if error:
        flash(error, "error")
    else:
        mid = insert_medication(db, v["patient_id"], e, data)
        if found:
            record_overrides(db, v["patient_id"], found, "Prescribe", data["drug"],
                             request.form["allergy_reason"].strip(), medication_id=mid)
        if rx_alerts:
            ix.record_overrides(db, v["patient_id"], rx_alerts, data["drug"],
                                request.form["interaction_reason"].strip()[:300], mid)
        line_id = request.form.get("rec_line_id", type=int)
        if line_id:
            db.execute("""UPDATE hc_med_reconciliation SET medication_id = ? WHERE id = ? AND visit_id = ?
                          AND action IN ('Change', 'New')""", (mid, line_id, vid))
        audit("prescribe", "hc_visit", vid, f"medication={mid}")
        db.commit()
        flash("Prescription sent to the pharmacy.", "success")
    return redirect(url_for("homecare.visit", vid=vid))


@bp.route("/<int:eid>/print")
@requires("homecare", "print")
def print_plan(eid):
    db = get_db()
    h = _enrolment(db, eid)
    plan = _active_plan(db, eid)
    visits = _visits(db, eid)[:20]
    audit("print", "hc_enrolment", eid)
    db.commit()
    meds = db.execute("""SELECT r.*, m.drug AS rx_drug FROM hc_med_reconciliation r
                         LEFT JOIN medications m ON m.id = r.medication_id
                         WHERE r.enrolment_id = ? ORDER BY r.visit_id, r.id""", (eid,)).fetchall()
    return render_template("homecare/print_plan.html", h=h, plan=plan, visits=visits, meds=meds, patient_print=True)
