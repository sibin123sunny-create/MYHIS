"""Dietary & Nutrition: inpatient diet orders, 24-hour nutritional screening (CBAHI), dietitian assessments,
meal tray cards with food-allergy warnings and barcodes, kitchen production sheets, and intake tracking.

- Reads currently admitted patients from ADT (`admissions` + `ipd.loc_join()` / `LOC_COLS`).
- Reads active Food allergies from `allergies.patient_allergies()` and snapshots them onto generated meal trays
  so the kitchen and tray card always display the exact allergen warning.
- Nutritional risk screening computes BMI, score (MST / NRS-2002 style: weight loss + poor intake + acute illness),
  and risk level (Low / Moderate / High); Moderate and High automatically flag `needs_dietitian = 1`.
- Menu `dietary` (view / create / edit / print), granted by hand.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .allergies import patient_allergies
from .barcode import code128_svg
from .db import audit, finite_float, get_db
from .ipd import CURRENT, LOC_COLS, loc_join
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("dietary", __name__, url_prefix="/dietary")

CATEGORIES = ["Regular", "Texture", "Therapeutic", "NPO", "Fluid", "Enteral"]
CONSISTENCIES = [
    "Regular", "Soft", "Minced", "Pureed", "Clear liquid", "Full liquid",
    "Nectar-thick", "Honey-thick", "NPO",
]
MEAL_SLOTS = ["Breakfast", "Lunch", "Dinner", "Snack"]
TRAY_STATUSES = ["Planned", "Prepared", "Delivered", "Held", "Cancelled"]
ORDER_STATUSES = ["Active", "Stopped"]
WEIGHT_LOSS = ["No", "Unsure", "1–5 kg", "6–10 kg", "11–15 kg", "> 15 kg"]
WEIGHT_LOSS_POINTS = {"No": 0, "Unsure": 2, "1–5 kg": 1, "6–10 kg": 2, "11–15 kg": 3, "> 15 kg": 4}
RISK_LEVELS = ["Low", "Moderate", "High"]
SCREEN_STATES = ["Overdue", "Due", "Re-screen due", "Completed"]
ORDER_SOURCES = ["Doctor", "Dietitian (protocol)", "Nurse (doctor's order)"]
REQUEST_KINDS = ["Nurse order", "Dietitian change"]
REQUEST_STATUSES = ["Pending", "Accepted", "Rejected", "Confirmed", "Declined", "Cancelled"]
CONSULT_STATUSES = ["Referred", "Completed", "Cancelled"]

# NRS-2002 (Kondrup et al., ESPEN 2003), as published. Initial screening: any "yes" → final screening.
NRS_STATUS = [  # impaired nutritional status
    (0, "Normal nutritional status"),
    (1, "Mild: weight loss > 5% in 3 months, or intake 50–75% of requirement in the preceding week"),
    (2, "Moderate: weight loss > 5% in 2 months, or BMI 18.5–20.5 + impaired general condition, or intake 25–60%"),
    (3, "Severe: weight loss > 5% in 1 month (> 15% in 3 months), or BMI < 18.5 + impaired general condition, or intake 0–25%"),
]
NRS_SEVERITY = [  # severity of disease (increase in requirements)
    (0, "Normal nutritional requirements"),
    (1, "Mild: hip fracture, chronic disease with acute complications (cirrhosis, COPD), chronic haemodialysis, diabetes, oncology"),
    (2, "Moderate: major abdominal surgery, stroke, severe pneumonia, haematological malignancy"),
    (3, "Severe: head injury, bone marrow transplantation, intensive care (APACHE II > 10)"),
]
RESCREEN_DAYS = 7  # NRS-2002: patients not at risk are re-screened weekly

# Food allergens: the patient's food allergies are matched to these groups; a diet order must exclude every matched
# group (SFDA / Codex major allergens). Keywords are matched as words (English and Arabic).
ALLERGEN_GROUPS = {
    "Milk": ["milk", "dairy", "lactose", "cheese", "casein", "whey", "yoghurt", "yogurt", "butter", "حليب", "لبن", "ألبان", "جبن"],
    "Egg": ["egg", "eggs", "بيض"],
    "Gluten": ["gluten", "wheat", "barley", "rye", "oat", "oats", "قمح", "جلوتين", "شعير"],
    "Peanut": ["peanut", "peanuts", "groundnut", "فول سوداني"],
    "Tree nuts": ["nut", "nuts", "tree nut", "tree nuts", "almond", "cashew", "walnut", "pistachio", "hazelnut", "pecan", "مكسرات", "لوز", "فستق", "جوز", "كاجو"],
    "Fish": ["fish", "tuna", "salmon", "sardine", "سمك", "تونة"],
    "Shellfish": ["shellfish", "shrimp", "prawn", "crab", "lobster", "mussel", "oyster", "روبيان", "جمبري", "قشريات"],
    "Soy": ["soy", "soya", "soybean", "صويا"],
    "Sesame": ["sesame", "tahini", "سمسم", "طحينة"],
}
INTAKE_PCTS = ["0", "25", "50", "75", "100"]

SEED_DIETS = [
    ("REG", "Regular diet", "نظام غذائي عادي", "Regular", "Standard balanced hospital diet.", 2000),
    ("NPO", "Nothing by mouth (NPO)", "صيام كامل عن طريق الفم", "NPO", "No food or liquids orally.", 0),
    ("CLR", "Clear liquid diet", "سوائل صافية", "Fluid", "Water, broth, clear juice, jelly.", 600),
    ("FLL", "Full liquid diet", "سوائل كاملة", "Fluid", "Clear liquids plus milk, strained soup, smoothies.", 1400),
    ("SFT", "Soft diet", "طعام طري", "Texture", "Tender, easy-to-chew cooked foods.", 1800),
    ("PUR", "Pureed / Dysphagia diet", "طعام مهروس / عسر بلع", "Texture", "Smooth pureed texture for swallowing difficulty.", 1600),
    ("DM", "Diabetic diet", "نظام مرضى السكري", "Therapeutic", "Controlled carbohydrate, low glycaemic index.", 1800),
    ("LS", "Low-sodium / Cardiac diet", "قليل الصوديوم / القلب", "Therapeutic", "Sodium restricted under 2 g per day.", 1800),
    ("RF", "Renal / Low-potassium diet", "نظام الكلى / قليل البوتاسيوم", "Therapeutic", "Controlled potassium, phosphorus and sodium.", 1800),
    ("HP", "High-protein / High-calorie diet", "عالي البروتين والسعرات", "Therapeutic", "For malnutrition, recovery or wound healing.", 2400),
    ("LF", "Low-fat / Low-cholesterol diet", "قليل الدهون والكوليسترول", "Therapeutic", "Fat-restricted for gallbladder or lipid disorders.", 1700),
    ("BLD", "Bland / Low-residue diet", "طعام خفيف / قليل الألياف", "Therapeutic", "Gentle on the gastrointestinal tract.", 1700),
    ("ENT", "Enteral / Tube feeding", "تغذية أنبوبية", "Enteral", "Formula administered via NG / PEG tube.", 1800),
    ("PED", "Paediatric regular diet", "نظام غذائي للأطفال", "Regular", "Age-appropriate portions for children.", 1500),
]


def seed_dietary(db):
    """Fill starter diet types only when the table is empty."""
    if db.execute("SELECT 1 FROM diet_types LIMIT 1").fetchone() is not None:
        return
    db.executemany(
        """INSERT OR IGNORE INTO diet_types (code, name, name_ar, category, description, default_kcal)
           VALUES (?, ?, ?, ?, ?, ?)""",
        SEED_DIETS,
    )


def _next_tray_no(db):
    year = date.today().year
    row = db.execute(
        "SELECT tray_no FROM diet_trays WHERE tray_no LIKE ? ORDER BY tray_no DESC LIMIT 1",
        (f"DTY{year}%",),
    ).fetchone()
    seq = int(row["tray_no"][-6:]) + 1 if row else 1
    return f"DTY{year}{seq:06d}"


def compute_bmi(weight_kg, height_cm):
    """Return rounded BMI or None if weight or height is missing/invalid."""
    if not weight_kg or not height_cm or weight_kg <= 0 or height_cm <= 0:
        return None
    m = height_cm / 100.0
    return round(weight_kg / (m * m), 1)


def compute_screen_score(weight_loss, poor_intake, severe_illness, bmi=None):
    """MST / NRS-2002 inspired inpatient risk score.
    Returns (score, risk_level, needs_dietitian)."""
    pts = WEIGHT_LOSS_POINTS.get(weight_loss, 0)
    if poor_intake:
        pts += 1
    if severe_illness:
        pts += 1
    if bmi is not None and bmi < 18.5:
        pts += 1
    if pts >= 3:
        return pts, "High", 1
    if pts >= 2:
        return pts, "Moderate", 1
    return pts, "Low", 0


def allergen_groups(foods):
    """(set of allergen groups the patient's food allergies fall in, [allergies that match no group])."""
    import re
    groups, unmatched = set(), []
    for a in foods:
        text = (a["allergen"] or "").lower()
        hit = {g for g, words in ALLERGEN_GROUPS.items()
               if any(re.search(r"(?<![\w])" + re.escape(w) + r"(e?s)?(?![\w])", text) for w in words)}
        if hit:
            groups |= hit
        else:
            unmatched.append(a["allergen"])
    return groups, unmatched


def nrs2002(bmi_under_20, lost_weight, reduced_intake, severely_ill, status, severity, age_years):
    """NRS-2002 total and whether the patient is at nutritional risk (total ≥ 3). When all four initial questions are
    "no" the final screening isn't needed (total 0, re-screen weekly)."""
    if not (bmi_under_20 or lost_weight or reduced_intake or severely_ill):
        return 0, 0, False
    age_point = 1 if age_years is not None and age_years >= 70 else 0
    total = int(status or 0) + int(severity or 0) + age_point
    return total, age_point, total >= 3


def risk_label(s):
    """How a screen's result reads on screen."""
    if s["tool"] == "NRS-2002":
        return "At nutritional risk (NRS-2002 ≥ 3)" if s["risk_level"] == "High" else "Not at risk"
    return s["risk_level"]


def _age(dob):
    try:
        b = date.fromisoformat((dob or "")[:10])
    except ValueError:
        return None
    t = date.today()
    return t.year - b.year - ((t.month, t.day) < (b.month, b.day))


def _screen_state(admitted_at, latest):
    """CBAHI: first nutritional screen within 24 hours of admission; NRS-2002 re-screen weekly when not at risk.
    `latest` is the newest screen row (or None; True / False accepted for the old callers)."""
    if latest is True:
        return "Completed"
    if latest:
        due = latest["next_due"] if "next_due" in latest.keys() else None
        if due and due <= date.today().isoformat():
            return "Re-screen due"
        return "Completed"
    try:
        adm = datetime.strptime(admitted_at[:19], "%Y-%m-%d %H:%M:%S")
        hours = (datetime.now() - adm).total_seconds() / 3600.0
    except (TypeError, ValueError):
        hours = 0
    return "Overdue" if hours > 24 else "Due"


def _food_allergies(db, patient_id):
    return [a for a in patient_allergies(db, patient_id, active=True) if a["allergen_type"] == "Food"]


def _food_allergy_text(db, patient_id):
    foods = _food_allergies(db, patient_id)
    if not foods:
        return None
    return ", ".join(f"{a['allergen']} ({a['severity']})" for a in foods)


def _admission(db, aid):
    placeholders = ",".join("?" * len(CURRENT))
    row = db.execute(
        f"""SELECT a.*, p.full_name AS patient_name, p.full_name_ar AS patient_name_ar,
                   p.mrn, p.gender, p.date_of_birth,
                   b.bed_no, {LOC_COLS}
            FROM admissions a
            JOIN patients p ON p.id = a.patient_id
            LEFT JOIN bed_stays bs ON bs.admission_id = a.id AND bs.to_at IS NULL
                AND COALESCE(bs.transfer_type, '') NOT IN ('Held', 'Temporary')
            LEFT JOIN ip_beds b ON b.id = bs.bed_id
            {loc_join('b', 's')}
            WHERE a.id = ? AND p.deleted = 0""",
        (aid,),
    ).fetchone()
    if row is None:
        abort(404)
    return row


def _active_order(db, aid):
    return db.execute(
        """SELECT o.*, dt.category AS diet_category, dt.code AS diet_code,
                  u.full_name AS ordered_by_name
           FROM diet_orders o
           JOIN diet_types dt ON dt.id = o.diet_type_id
           LEFT JOIN users u ON u.id = o.ordered_by
           WHERE o.admission_id = ? AND o.status = 'Active'
           ORDER BY o.id DESC LIMIT 1""",
        (aid,),
    ).fetchone()


@bp.route("/")
@requires("dietary", "view")
def index():
    """Dietary inpatient board: active admissions with diet order, food allergies, and 24-hour screening status."""
    db = get_db()
    tab = request.args.get("tab") or "All"
    q = (request.args.get("q") or "").strip()
    today = date.today().isoformat()
    placeholders = ",".join("?" * len(CURRENT))
    sql = f"""SELECT a.id AS admission_id, a.patient_id, a.admitted_at, a.status AS admission_status,
                     p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth,
                     b.bed_no, {LOC_COLS}
              FROM admissions a
              JOIN patients p ON p.id = a.patient_id
              LEFT JOIN bed_stays bs ON bs.admission_id = a.id AND bs.to_at IS NULL
                  AND COALESCE(bs.transfer_type, '') NOT IN ('Held', 'Temporary')
              LEFT JOIN ip_beds b ON b.id = bs.bed_id
              {loc_join('b', 's')}
              WHERE a.status IN ({placeholders}) AND p.deleted = 0"""
    params = list(CURRENT)
    if q:
        like = f"%{q}%"
        sql += " AND (p.full_name LIKE ? OR p.mrn LIKE ? OR COALESCE(b.bed_no, '') LIKE ?)"
        params.extend([like, like, like])
    sql += " ORDER BY a.admitted_at DESC LIMIT 300"
    admissions = db.execute(sql, params).fetchall()

    rows = []
    counts = {"All": 0, "Screening due": 0, "No diet order": 0, "High risk": 0, "NPO": 0, "Food allergy": 0,
              "Diet requests": 0}
    waiting = {r[0]: r[1] for r in db.execute("""SELECT admission_id, COUNT(*) FROM diet_order_requests
                                                WHERE status = 'Pending' GROUP BY admission_id""")}
    for a in admissions:
        order = _active_order(db, a["admission_id"])
        screen = db.execute(
            "SELECT * FROM nutrition_screens WHERE admission_id = ? ORDER BY id DESC LIMIT 1",
            (a["admission_id"],),
        ).fetchone()
        s_state = _screen_state(a["admitted_at"], screen)
        foods = _food_allergies(db, a["patient_id"])
        trays_today = db.execute(
            "SELECT COUNT(*) FROM diet_trays WHERE admission_id = ? AND meal_date = ? AND status != 'Cancelled'",
            (a["admission_id"], today),
        ).fetchone()[0]
        is_npo = bool(order and (order["diet_category"] == "NPO" or order["consistency"] == "NPO"))
        high_risk = bool(screen and screen["risk_level"] in ("Moderate", "High"))  # NRS-2002 at risk is stored as High

        counts["All"] += 1
        if s_state in ("Overdue", "Due", "Re-screen due"):
            counts["Screening due"] += 1
        if not order:
            counts["No diet order"] += 1
        if high_risk:
            counts["High risk"] += 1
        if is_npo:
            counts["NPO"] += 1
        if foods:
            counts["Food allergy"] += 1
        if waiting.get(a["admission_id"]):
            counts["Diet requests"] += 1

        if tab == "Screening due" and s_state not in ("Overdue", "Due", "Re-screen due"):
            continue
        if tab == "No diet order" and order:
            continue
        if tab == "High risk" and not high_risk:
            continue
        if tab == "NPO" and not is_npo:
            continue
        if tab == "Food allergy" and not foods:
            continue
        if tab == "Diet requests" and not waiting.get(a["admission_id"]):
            continue
        rows.append({
            "a": a, "order": order, "screen": screen, "screen_state": s_state,
            "foods": foods, "trays_today": trays_today, "is_npo": is_npo, "waiting": waiting.get(a["admission_id"], 0),
        })
    return render_template("dietary/index.html", rows=rows, counts=counts, tab=tab, q=q, today=today, risk_label=risk_label)


@bp.route("/admission/<int:aid>")
@requires("dietary", "view")
def patient(aid):
    """Patient dietary chart: food allergies, active & past diet orders, screening / assessment, and meal trays."""
    db = get_db()
    adm = _admission(db, aid)
    order = _active_order(db, aid)
    order_history = db.execute(
        """SELECT o.*, dt.category AS diet_category, u.full_name AS ordered_by_name,
                  su.full_name AS stopped_by_name
           FROM diet_orders o
           JOIN diet_types dt ON dt.id = o.diet_type_id
           LEFT JOIN users u ON u.id = o.ordered_by
           LEFT JOIN users su ON su.id = o.stopped_by
           WHERE o.admission_id = ? ORDER BY o.id DESC""",
        (aid,),
    ).fetchall()
    screens = db.execute(
        """SELECT s.*, u.full_name AS screened_by_name, au.full_name AS assessed_by_name
           FROM nutrition_screens s
           LEFT JOIN users u ON u.id = s.screened_by
           LEFT JOIN users au ON au.id = s.assessed_by
           WHERE s.admission_id = ? ORDER BY s.id DESC""",
        (aid,),
    ).fetchall()
    trays = db.execute(
        """SELECT t.*, pu.full_name AS prepared_by_name, du.full_name AS delivered_by_name
           FROM diet_trays t
           LEFT JOIN users pu ON pu.id = t.prepared_by
           LEFT JOIN users du ON du.id = t.delivered_by
           WHERE t.admission_id = ? ORDER BY t.meal_date DESC, t.id DESC LIMIT 60""",
        (aid,),
    ).fetchall()
    diet_types = db.execute(
        "SELECT * FROM diet_types WHERE active = 1 ORDER BY category, name"
    ).fetchall()
    foods = _food_allergies(db, adm["patient_id"])
    screen_state = _screen_state(adm["admitted_at"], screens[0] if screens else None)
    groups, unmatched = allergen_groups(foods)
    requests_ = pending_requests(db, aid)
    doctors = db.execute("SELECT id, full_name AS name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall()
    default_doctor = admission_doctor(db, adm)
    return render_template(
        "dietary/patient.html",
        adm=adm, order=order, order_history=order_history,
        screens=screens, screen_state=screen_state, trays=trays,
        diet_types=diet_types, foods=foods,
        consistencies=CONSISTENCIES, weight_loss_opts=WEIGHT_LOSS,
        meal_slots=MEAL_SLOTS, tray_statuses=TRAY_STATUSES,
        intake_pcts=INTAKE_PCTS, allergen_group_names=list(ALLERGEN_GROUPS), patient_groups=groups,
        unmatched_allergies=unmatched, doctors=doctors, nrs_status=NRS_STATUS, nrs_severity=NRS_SEVERITY,
        risk_label=risk_label, age_years=_age(adm["date_of_birth"]), default_doctor=default_doctor, requests=requests_,
    )


def admission_doctor(db, adm):
    """The doctor of the admission's encounter (default responsible doctor)."""
    r = db.execute("SELECT doctor_id FROM encounters WHERE id = ?", (adm["encounter_id"],)).fetchone()
    return r["doctor_id"] if r else None


def _refuse(errors, back):
    """Every problem is shown (each its own translatable message); the first one refuses the action."""
    for m in errors[1:]:
        flash(m, "error")
    raise RuleError(errors[0], back=back)


def check_diet_order(db, adm, f, source, doctor_id, back=None):
    """Validate a diet order from a form (refuses with every problem). Returns the cleaned order."""
    if adm["status"] not in CURRENT:
        raise RuleError("This admission is no longer active.", back=back)
    diet_type_id = f.get("diet_type_id", type=int)
    dt = db.execute("SELECT * FROM diet_types WHERE id = ? AND active = 1", (diet_type_id,)).fetchone()
    errors = []
    if dt is None:
        errors.append("Choose an active diet type.")
    consistency = f.get("consistency") or ("NPO" if dt and dt["category"] == "NPO" else "Regular")
    if consistency not in CONSISTENCIES:
        errors.append("Choose a valid consistency.")
    kcal_target = f.get("kcal_target", type=int)
    if (f.get("kcal_target") or "").strip() and (kcal_target is None or not 0 <= kcal_target <= 6000):
        errors.append("Calorie target must be between 0 and 6000 kcal.")
    fluid_limit = f.get("fluid_limit_ml", type=int)
    if (f.get("fluid_limit_ml") or "").strip() and (fluid_limit is None or not 0 <= fluid_limit <= 5000):
        errors.append("Fluid limit must be between 0 and 5000 mL.")
    if source not in ORDER_SOURCES:
        errors.append("Choose who ordered the diet.")
    if source != "Doctor" and not db.execute("SELECT 1 FROM doctors WHERE id = ?", (doctor_id,)).fetchone():
        errors.append("Name the doctor who ordered the diet (or the responsible doctor for a protocol order).")
    allergen_note = (f.get("allergen_override") or "").strip()[:300] or None
    excluded = {x for x in f.getlist("exclusions") if x in ALLERGEN_GROUPS}
    foods = _food_allergies(db, adm["patient_id"])
    npo = bool(dt and (dt["category"] == "NPO" or consistency == "NPO"))
    if foods and dt and not npo:
        groups, unmatched = allergen_groups(foods)
        missing = sorted(groups - excluded)
        if missing:
            errors.append(f"This patient is allergic to {', '.join(missing)}: tick them under Exclude so the kitchen leaves them out.")
        if unmatched and not allergen_note:
            errors.append(f"Confirm how {', '.join(unmatched)} is kept out of this diet in the allergy note.")
    if errors:
        _refuse(errors, back)
    return {"diet_type_id": dt["id"], "diet_name": dt["name"], "default_kcal": dt["default_kcal"], "consistency": consistency,
            "kcal_target": kcal_target, "fluid_limit_ml": fluid_limit,
            "restrictions": (f.get("restrictions") or "").strip()[:300] or None,
            "notes": (f.get("notes") or "").strip()[:500] or None, "allergen_override": allergen_note,
            "exclusions": ", ".join(sorted(excluded)) or None, "source": source, "doctor_id": doctor_id, "npo": npo}


def save_diet_order(db, adm, d, ordered_by):
    """Start the diet order d (from check_diet_order or a stored request), superseding the active one."""
    db.execute(
        """UPDATE diet_orders
           SET status = 'Stopped', stopped_at = datetime('now', 'localtime'),
               stopped_by = ?, stop_reason = 'Changed to new diet order'
           WHERE admission_id = ? AND status = 'Active'""",
        (ordered_by, adm["id"]),
    )
    oid = db.execute(
        """INSERT INTO diet_orders
           (admission_id, patient_id, diet_type_id, diet_name, consistency, fluid_limit_ml, kcal_target, restrictions,
            allergen_override, notes, ordered_by, source, doctor_id, exclusions)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (adm["id"], adm["patient_id"], d["diet_type_id"], d["diet_name"], d["consistency"], d["fluid_limit_ml"],
         d["kcal_target"] if d["kcal_target"] is not None else d["default_kcal"], d["restrictions"], d["allergen_override"],
         d["notes"], ordered_by, d["source"], d["doctor_id"], d["exclusions"]),
    ).lastrowid
    if d["npo"]:  # switching to NPO cancels today's planned trays
        db.execute(
            """UPDATE diet_trays SET status = 'Cancelled', note = 'Cancelled: patient placed on NPO'
               WHERE admission_id = ? AND meal_date = ? AND status = 'Planned'""",
            (adm["id"], date.today().isoformat()),
        )
    audit("create", "diet_order", oid, f"{d['diet_name']} ({d['source']})")
    return oid


def place_diet_order(db, adm, f, source, doctor_id, ordered_by, back=None):
    """Validate and start a diet order (the doctor's own order)."""
    return save_diet_order(db, adm, check_diet_order(db, adm, f, source, doctor_id, back), ordered_by)


REQUEST_COLS = ("diet_type_id", "diet_name", "default_kcal", "consistency", "kcal_target", "fluid_limit_ml", "restrictions",
                "notes", "allergen_override", "exclusions", "source", "doctor_id", "npo")


def store_request(db, adm, d, kind, user_id, status="Pending", via=None, read_back=0):
    rid = db.execute(
        f"""INSERT INTO diet_order_requests (admission_id, patient_id, kind, status, requested_by, confirmed_via, read_back,
                                            {', '.join(REQUEST_COLS)}) VALUES (?, ?, ?, ?, ?, ?, ?, {', '.join('?' * len(REQUEST_COLS))})""",
        [adm["id"], adm["patient_id"], kind, status, user_id, via, read_back, *(d[c] for c in REQUEST_COLS)]).lastrowid
    audit("create", "diet_order_request", rid, f"{kind} {d['diet_name']}")
    return rid


def apply_request(db, adm, rid, status, user_id, note=None, via=None):
    """Start the requested diet and close the request (Accepted by the dietitian / Confirmed by the doctor)."""
    r = db.execute("SELECT * FROM diet_order_requests WHERE id = ? AND status = 'Pending'", (rid,)).fetchone()
    if r is None:
        raise RuleError("This diet request is no longer waiting.")
    oid = save_diet_order(db, adm, {c: r[c] for c in REQUEST_COLS}, r["requested_by"])
    db.execute("""UPDATE diet_order_requests SET status = ?, decided_by = ?, decided_at = datetime('now', 'localtime'),
                  decision_note = ?, order_id = ?, confirmed_via = COALESCE(?, confirmed_via) WHERE id = ?""",
               (status, user_id, note, oid, via, rid))
    audit(status.lower(), "diet_order_request", rid)
    return oid


def pending_requests(db, aid):
    return db.execute("""SELECT r.*, u.full_name AS requested_by_name, d.full_name AS doctor_name
                         FROM diet_order_requests r LEFT JOIN users u ON u.id = r.requested_by
                         LEFT JOIN doctors d ON d.id = r.doctor_id
                         WHERE r.admission_id = ? AND r.status = 'Pending' ORDER BY r.id""", (aid,)).fetchall()


@bp.route("/admission/<int:aid>/order", methods=("POST",))
@requires("dietary", "create")
def order_diet(aid):
    """The dietitian places or changes the diet under protocol, naming the responsible doctor."""
    db = get_db()
    adm = _admission(db, aid)
    back = url_for("dietary.patient", aid=aid) + "#order"
    f = request.form
    doctor_id = f.get("doctor_id", type=int) or admission_doctor(db, adm)
    d = check_diet_order(db, adm, f, "Dietitian (protocol)", doctor_id, back)
    if _active_order(db, aid) is None:  # no diet yet: the dietitian starts one under protocol
        save_diet_order(db, adm, d, g.user["id"])
        db.commit()
        flash("Diet order saved.", "success")
    elif f.get("phone_confirmed"):  # the doctor agreed by phone: read back, then it starts now
        if not f.get("read_back"):
            raise RuleError("Read the change back to the doctor and tick read-back before applying it.", back=back)
        rid = store_request(db, adm, d, "Dietitian change", g.user["id"], via="Phone", read_back=1)
        apply_request(db, adm, rid, "Confirmed", g.user["id"], "Confirmed by the doctor by phone", "Phone")
        db.commit()
        flash("Diet changed with the doctor's phone confirmation.", "success")
    else:  # changing an existing diet: the doctor confirms it first
        store_request(db, adm, d, "Dietitian change", g.user["id"])
        db.commit()
        flash("Diet change sent to the doctor for confirmation: the current diet stays until then.", "info")
    return redirect(url_for("dietary.patient", aid=aid))


@bp.route("/request/<int:rid>/decide", methods=("POST",))
@requires("dietary", "edit")
def decide_request(rid):
    """The dietitian accepts (starts) or rejects a nurse's diet order."""
    db = get_db()
    r = db.execute("SELECT * FROM diet_order_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    adm = _admission(db, r["admission_id"])
    back = url_for("dietary.patient", aid=r["admission_id"]) + "#requests"
    if r["kind"] != "Nurse order" or r["status"] != "Pending":
        raise RuleError("Only a waiting nurse diet order is accepted or rejected here.", back=back)
    note = (request.form.get("note") or "").strip()[:300] or None
    if request.form.get("decision") == "accept":
        apply_request(db, adm, rid, "Accepted", g.user["id"], note)
        flash("Diet order accepted: it starts now.", "success")
    else:
        if not note:
            raise RuleError("Enter why the diet order is rejected.", back=back)
        db.execute("""UPDATE diet_order_requests SET status = 'Rejected', decided_by = ?, decided_at = datetime('now', 'localtime'),
                      decision_note = ? WHERE id = ?""", (g.user["id"], note, rid))
        audit("reject", "diet_order_request", rid, note)
        flash("Diet order rejected.", "success")
    db.commit()
    return redirect(back)


@bp.route("/order/<int:oid>/stop", methods=("POST",))
@requires("dietary", "edit")
def stop_order(oid):
    """Stop an active diet order with a reason."""
    db = get_db()
    o = db.execute("SELECT * FROM diet_orders WHERE id = ?", (oid,)).fetchone()
    if o is None:
        abort(404)
    back = redirect(url_for("dietary.patient", aid=o["admission_id"]))
    reason = (request.form.get("stop_reason") or "").strip()[:300]
    if o["status"] != "Active":
        flash("This diet order is already stopped.", "error")
    elif not reason:
        flash("Enter a reason for stopping the diet order.", "error")
    else:
        db.execute(
            """UPDATE diet_orders
               SET status = 'Stopped', stopped_at = datetime('now', 'localtime'),
                   stopped_by = ?, stop_reason = ?
               WHERE id = ?""",
            (g.user["id"], reason, oid),
        )
        audit("stop", "diet_order", oid, reason)
        db.commit()
        flash("Diet order stopped.", "success")
    return back


@bp.route("/admission/<int:aid>/screen", methods=("POST",))
@requires("dietary", "create")
def screen(aid):
    """NRS-2002 nutritional risk screen (CBAHI: within 24 hours of admission; weekly re-screen when not at risk)."""
    db = get_db()
    adm = _admission(db, aid)
    back = url_for("dietary.patient", aid=aid) + "#screening"
    f = request.form
    errors = []
    weight = f.get("weight_kg", type=finite_float)
    if (f.get("weight_kg") or "").strip() and (weight is None or not 0.5 <= weight <= 350):
        errors.append("Weight must be between 0.5 and 350 kg.")
    height = f.get("height_cm", type=finite_float)
    if (f.get("height_cm") or "").strip() and (height is None or not 30 <= height <= 250):
        errors.append("Height must be between 30 and 250 cm.")
    bmi = compute_bmi(weight, height)
    q = {k: 1 if f.get(k) else 0 for k in ("bmi_under_20", "lost_weight", "poor_intake", "severe_illness")}
    if bmi is not None and bmi < 20.5:
        q["bmi_under_20"] = 1
    status, severity = f.get("nrs_status", type=int), f.get("nrs_severity", type=int)
    any_yes = any(q.values())
    if any_yes and (status not in (0, 1, 2, 3) or severity not in (0, 1, 2, 3)):
        errors.append("An initial screening question is yes: grade the nutritional status and the disease severity (final screening).")
    if errors:
        _refuse(errors, back)
    total, age_point, at_risk = nrs2002(q["bmi_under_20"], q["lost_weight"], q["poor_intake"], q["severe_illness"],
                                        status, severity, _age(adm["date_of_birth"]))
    next_due = None if at_risk else (date.today() + timedelta(days=RESCREEN_DAYS)).isoformat()
    sid = db.execute(
        """INSERT INTO nutrition_screens
           (admission_id, patient_id, weight_kg, height_cm, bmi, weight_loss, poor_intake, severe_illness, score,
            risk_level, needs_dietitian, assessment_notes, screened_by, tool, bmi_under_20, lost_weight, nrs_status,
            nrs_severity, age_point, next_due)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'NRS-2002', ?, ?, ?, ?, ?, ?)""",
        (aid, adm["patient_id"], weight, height, bmi, "Yes" if q["lost_weight"] else "No", q["poor_intake"],
         q["severe_illness"], total, "High" if at_risk else "Low", 1 if at_risk else 0,
         (f.get("assessment_notes") or "").strip()[:500] or None, g.user["id"], q["bmi_under_20"], q["lost_weight"],
         status if any_yes else None, severity if any_yes else None, age_point if any_yes else None, next_due),
    ).lastrowid
    audit("create", "nutrition_screen", sid, f"NRS-2002 {total}")
    db.commit()
    if at_risk:
        flash(f"NRS-2002 score {total}: at nutritional risk – the dietitian makes a nutrition care plan.", "warning")
    else:
        flash(f"NRS-2002 score {total}: not at risk – re-screen on {next_due}.", "success")
    return redirect(back)


@bp.route("/screen/<int:sid>/assess", methods=("POST",))
@requires("dietary", "edit")
def assess(sid):
    """Record or update the dietitian assessment and nutrition care plan."""
    db = get_db()
    s = db.execute("SELECT * FROM nutrition_screens WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    back = redirect(url_for("dietary.patient", aid=s["admission_id"]) + "#screening")
    f = request.form
    notes = (f.get("assessment_notes") or "").strip()[:1000]
    plan = (f.get("plan") or "").strip()[:1000]
    follow_up = (f.get("follow_up_date") or "").strip()[:10] or None
    if follow_up:
        try:
            date.fromisoformat(follow_up)
        except ValueError:
            flash("Enter a valid follow-up date.", "error")
            return back
    if not notes and not plan:
        flash("Enter assessment notes or a nutrition care plan.", "error")
        return back
    db.execute(
        """UPDATE nutrition_screens
           SET assessment_notes = ?, plan = ?, follow_up_date = ?,
               assessed_at = datetime('now', 'localtime'), assessed_by = ?
           WHERE id = ?""",
        (notes or None, plan or None, follow_up, g.user["id"], sid),
    )
    audit("assess", "nutrition_screen", sid)
    db.commit()
    flash("Dietitian assessment saved.", "success")
    return back


def _kitchen_data(db, meal_date, meal_slot):
    trays = db.execute(
        f"""SELECT t.*, p.full_name AS patient_name, p.mrn,
                   b.bed_no, {LOC_COLS},
                   pu.full_name AS prepared_by_name, du.full_name AS delivered_by_name
            FROM diet_trays t
            JOIN patients p ON p.id = t.patient_id
            JOIN admissions a ON a.id = t.admission_id
            LEFT JOIN bed_stays bs ON bs.admission_id = a.id AND bs.to_at IS NULL
                AND COALESCE(bs.transfer_type, '') NOT IN ('Held', 'Temporary')
            LEFT JOIN ip_beds b ON b.id = bs.bed_id
            {loc_join('b', 's')}
            LEFT JOIN users pu ON pu.id = t.prepared_by
            LEFT JOIN users du ON du.id = t.delivered_by
            WHERE t.meal_date = ? AND t.meal_slot = ? AND p.deleted = 0
            ORDER BY bl.name, fl.sort_order, s.name, COALESCE(w.name, rm.room_no), b.bed_no, t.id""",
        (meal_date, meal_slot),
    ).fetchall()
    summary = {}
    allergy_count = 0
    for t in trays:
        if t["status"] == "Cancelled":
            continue
        key = (t["diet_name"], t["consistency"])
        summary[key] = summary.get(key, 0) + 1
        if t["allergens"]:
            allergy_count += 1
    summary_rows = sorted(
        [{"diet_name": k[0], "consistency": k[1], "count": v} for k, v in summary.items()],
        key=lambda x: (-x["count"], x["diet_name"]),
    )
    return trays, summary_rows, allergy_count


@bp.route("/kitchen", methods=("GET", "POST"))
@requires("dietary", "view")
def kitchen():
    """Kitchen production sheet: generate trays for active non-NPO diet orders and track preparation / delivery."""
    db = get_db()
    meal_date = (request.values.get("meal_date") or date.today().isoformat()).strip()[:10]
    try:
        date.fromisoformat(meal_date)
    except ValueError:
        meal_date = date.today().isoformat()
    meal_slot = request.values.get("meal_slot") or "Lunch"
    if meal_slot not in MEAL_SLOTS:
        meal_slot = "Lunch"

    if request.method == "POST":
        if not can("dietary", "create"):
            abort(403)
        placeholders = ",".join("?" * len(CURRENT))
        orders = db.execute(
            f"""SELECT o.*, dt.category AS diet_category
                FROM diet_orders o
                JOIN diet_types dt ON dt.id = o.diet_type_id
                JOIN admissions a ON a.id = o.admission_id
                JOIN patients p ON p.id = o.patient_id
                WHERE o.status = 'Active'
                  AND a.status IN ({placeholders})
                  AND p.deleted = 0
                  AND dt.category != 'NPO'
                  AND o.consistency != 'NPO'""",
            list(CURRENT),
        ).fetchall()
        created = 0
        for o in orders:
            exists = db.execute(
                "SELECT 1 FROM diet_trays WHERE admission_id = ? AND meal_date = ? AND meal_slot = ?",
                (o["admission_id"], meal_date, meal_slot),
            ).fetchone()
            if exists:
                continue
            allergens = _food_allergy_text(db, o["patient_id"])
            tray_no = _next_tray_no(db)
            db.execute(
                """INSERT INTO diet_trays
                   (order_id, admission_id, patient_id, tray_no, meal_date, meal_slot,
                    diet_name, consistency, allergens, restrictions, status, exclusions)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Planned', ?)""",
                (
                    o["id"], o["admission_id"], o["patient_id"], tray_no,
                    meal_date, meal_slot, o["diet_name"], o["consistency"],
                    allergens, o["restrictions"], o["exclusions"],
                ),
            )
            created += 1
        audit("generate_trays", "diet_tray", None, f"{meal_date} {meal_slot}: {created}")
        db.commit()
        if created:
            flash(f"Generated {created} meal trays.", "success")
        else:
            flash("No new trays to generate.", "info")
        return redirect(url_for("dietary.kitchen", meal_date=meal_date, meal_slot=meal_slot))

    trays, summary_rows, allergy_count = _kitchen_data(db, meal_date, meal_slot)
    return render_template(
        "dietary/kitchen.html", extra=meal_requests_for(db, meal_date, meal_slot),
        meal_date=meal_date, meal_slot=meal_slot, meal_slots=MEAL_SLOTS,
        trays=trays, summary_rows=summary_rows, allergy_count=allergy_count,
        tray_statuses=TRAY_STATUSES, intake_pcts=INTAKE_PCTS,
    )


@bp.route("/tray/<int:tid>/status", methods=("POST",))
@requires("dietary", "edit")
def tray_status(tid):
    """Update a tray's status (Prepared / Delivered / Held / Cancelled) and bedside intake %."""
    db = get_db()
    t = db.execute("SELECT * FROM diet_trays WHERE id = ?", (tid,)).fetchone()
    if t is None:
        abort(404)
    back = request.form.get("back") or ""
    if back == "patient":
        dest = redirect(url_for("dietary.patient", aid=t["admission_id"]) + "#trays")
    else:
        dest = redirect(url_for("dietary.kitchen", meal_date=t["meal_date"], meal_slot=t["meal_slot"]))

    status = request.form.get("status")
    if status not in TRAY_STATUSES:
        flash("Choose a valid tray status.", "error")
        return dest
    intake_raw = (request.form.get("intake_pct") or "").strip()
    intake_pct = None
    if intake_raw:
        if intake_raw not in INTAKE_PCTS:
            flash("Choose a valid intake percentage.", "error")
            return dest
        intake_pct = int(intake_raw)
    intake_note = (request.form.get("intake_note") or "").strip()[:300] or None
    note = (request.form.get("note") or "").strip()[:300] or None

    sets = ["status = ?", "note = COALESCE(?, note)"]
    params = [status, note]
    if status == "Prepared" and not t["prepared_at"]:
        sets.extend(["prepared_at = datetime('now', 'localtime')", "prepared_by = ?"])
        params.append(g.user["id"])
    if status == "Delivered" and not t["delivered_at"]:
        sets.extend(["delivered_at = datetime('now', 'localtime')", "delivered_by = ?"])
        params.append(g.user["id"])
    if intake_pct is not None or intake_note is not None:
        sets.extend([
            "intake_pct = ?", "intake_note = ?",
            "recorded_at = datetime('now', 'localtime')", "recorded_by = ?",
        ])
        params.extend([intake_pct, intake_note, g.user["id"]])
    params.append(tid)
    db.execute(f"UPDATE diet_trays SET {', '.join(sets)} WHERE id = ?", params)
    audit("update", "diet_tray", tid, status)
    db.commit()
    flash("Meal tray updated.", "success")
    return dest


@bp.route("/kitchen/print")
@requires("dietary", "print")
def kitchen_print():
    """Printable kitchen production sheet (audited)."""
    db = get_db()
    meal_date = (request.args.get("meal_date") or date.today().isoformat()).strip()[:10]
    try:
        date.fromisoformat(meal_date)
    except ValueError:
        meal_date = date.today().isoformat()
    meal_slot = request.args.get("meal_slot") or "Lunch"
    if meal_slot not in MEAL_SLOTS:
        meal_slot = "Lunch"
    trays, summary_rows, allergy_count = _kitchen_data(db, meal_date, meal_slot)
    audit("print", "diet_kitchen", None, f"{meal_date} {meal_slot}")
    db.commit()
    return render_template(
        "dietary/kitchen_print.html", extra=meal_requests_for(db, meal_date, meal_slot),
        meal_date=meal_date, meal_slot=meal_slot,
        trays=trays, summary_rows=summary_rows, allergy_count=allergy_count,
    )


@bp.route("/tray/<int:tid>/card")
@requires("dietary", "print")
def tray_card(tid):
    """Printable meal tray card with Code 128 barcode and allergen warning (audited)."""
    db = get_db()
    t = db.execute(
        f"""SELECT t.*, p.full_name AS patient_name, p.full_name_ar AS patient_name_ar,
                   p.mrn, p.date_of_birth, p.gender,
                   b.bed_no, {LOC_COLS}
            FROM diet_trays t
            JOIN patients p ON p.id = t.patient_id
            JOIN admissions a ON a.id = t.admission_id
            LEFT JOIN bed_stays bs ON bs.admission_id = a.id AND bs.to_at IS NULL
                AND COALESCE(bs.transfer_type, '') NOT IN ('Held', 'Temporary')
            LEFT JOIN ip_beds b ON b.id = bs.bed_id
            {loc_join('b', 's')}
            WHERE t.id = ? AND p.deleted = 0""",
        (tid,),
    ).fetchone()
    if t is None:
        abort(404)
    barcode_svg = code128_svg(t["tray_no"], height=36, module=1.1, label=True)
    audit("print", "diet_tray", tid, t["tray_no"])
    db.commit()
    return render_template("dietary/tray_card.html", t=t, barcode_svg=barcode_svg)


@bp.route("/setup", methods=("GET", "POST"))
@requires("dietary", "view")
def setup():
    """Diet types master (add, edit, activate/deactivate)."""
    db = get_db()
    if request.method == "POST":
        if not can("dietary", "edit"):
            abort(403)
        f = request.form
        did = f.get("id", type=int)
        code = (f.get("code") or "").strip().upper()[:20]
        name = (f.get("name") or "").strip()[:100]
        name_ar = (f.get("name_ar") or "").strip()[:100] or None
        category = f.get("category") or "Regular"
        description = (f.get("description") or "").strip()[:300] or None
        kcal = f.get("default_kcal", type=int)
        active = 1 if f.get("active") else 0
        errors = []
        if not code:
            errors.append("Enter a diet code.")
        if not name:
            errors.append("Enter a diet name.")
        if category not in CATEGORIES:
            errors.append("Choose a valid diet category.")
        if (f.get("default_kcal") or "").strip() and (kcal is None or not 0 <= kcal <= 6000):
            errors.append("Default calories must be between 0 and 6000 kcal.")
        dup = db.execute(
            "SELECT id FROM diet_types WHERE code = ? COLLATE NOCASE AND (? IS NULL OR id != ?)",
            (code, did, did),
        ).fetchone()
        if code and dup:
            errors.append("A diet type with that code already exists.")
        if errors:
            for m in errors:
                flash(m, "error")
        elif did:
            db.execute(
                """UPDATE diet_types
                   SET code = ?, name = ?, name_ar = ?, category = ?, description = ?,
                       default_kcal = ?, active = ?
                   WHERE id = ?""",
                (code, name, name_ar, category, description, kcal, active, did),
            )
            audit("edit", "diet_type", did, code)
            db.commit()
            flash("Diet type updated.", "success")
        else:
            new_id = db.execute(
                """INSERT INTO diet_types (code, name, name_ar, category, description, default_kcal, active)
                   VALUES (?, ?, ?, ?, ?, ?, 1)""",
                (code, name, name_ar, category, description, kcal),
            ).lastrowid
            audit("create", "diet_type", new_id, code)
            db.commit()
            flash("Diet type added.", "success")
        return redirect(url_for("dietary.setup"))

    diets = db.execute("SELECT * FROM diet_types ORDER BY active DESC, category, name").fetchall()
    return render_template("dietary/setup.html", diets=diets, categories=CATEGORIES)


# ---------------- ward view, doctor ordering (EMR), admission orders ----------------

def active_diets():
    """{admission id: active diet order} for the current request (one query; nursing lists, EMR chart)."""
    if "_diets" not in g:
        g._diets = {r["admission_id"]: r for r in get_db().execute(
            """SELECT o.admission_id, o.diet_name, o.consistency, o.fluid_limit_ml, o.exclusions, dt.category
               FROM diet_orders o JOIN diet_types dt ON dt.id = o.diet_type_id WHERE o.status = 'Active'""")}
    return g._diets


def diet_of(admission_id):
    return active_diets().get(admission_id) if admission_id else None


@bp.app_context_processor
def _diet_helpers():
    return {"diet_of": diet_of}


doc = Blueprint("dietdoc", __name__, url_prefix="/emr/diet")


@doc.route("/admission/<int:aid>", methods=("GET", "POST"))
@requires("emr_patients", "view")
def order(aid):
    """The doctor orders, changes or stops the inpatient's diet from the EMR chart (a physician order)."""
    from .emr import chart_patient
    db = get_db()
    adm = _admission(db, aid)
    chart_patient(adm["patient_id"])  # the doctor's own patients only (as the chart)
    back = url_for("dietdoc.order", aid=aid)
    if request.method == "POST":
        if not can("emr_patients", "consult"):
            abort(403)
        if request.form.get("what") in ("confirm", "decline"):
            rid = request.form.get("id", type=int)
            r = db.execute("SELECT * FROM diet_order_requests WHERE id = ? AND admission_id = ?", (rid, aid)).fetchone()
            if r is None or r["status"] != "Pending" or r["kind"] != "Dietitian change":
                raise RuleError("This diet change is no longer waiting for confirmation.", back=back)
            if request.form.get("what") == "confirm":
                apply_request(db, adm, rid, "Confirmed", g.user["id"], None, "EMR")
                flash("Diet change confirmed: it starts now.", "success")
            else:
                note = (request.form.get("note") or "").strip()[:300]
                if not note:
                    raise RuleError("Enter why the diet change is declined.", back=back)
                db.execute("""UPDATE diet_order_requests SET status = 'Declined', decided_by = ?,
                              decided_at = datetime('now', 'localtime'), decision_note = ? WHERE id = ?""", (g.user["id"], note, rid))
                audit("decline", "diet_order_request", rid, note)
                flash("Diet change declined.", "success")
            db.commit()
            return redirect(back)
        if request.form.get("what") == "stop":
            o = _active_order(db, aid)
            reason = (request.form.get("stop_reason") or "").strip()[:300]
            if o is None:
                raise RuleError("There is no active diet order to stop.", back=back)
            if not reason:
                raise RuleError("Enter a reason for stopping the diet order.", back=back)
            db.execute("""UPDATE diet_orders SET status = 'Stopped', stopped_at = datetime('now', 'localtime'),
                          stopped_by = ?, stop_reason = ? WHERE id = ?""", (g.user["id"], reason, o["id"]))
            audit("stop", "diet_order", o["id"], reason)
            db.commit()
            flash("Diet order stopped.", "success")
            return redirect(back)
        place_diet_order(db, adm, request.form, "Doctor", g.user["doctor_id"] or admission_doctor(db, adm),
                         g.user["id"], back=back)
        db.commit()
        flash("Diet order saved: the kitchen and the ward see it now.", "success")
        return redirect(back)
    foods = _food_allergies(db, adm["patient_id"])
    groups, unmatched = allergen_groups(foods)
    latest = db.execute("SELECT * FROM nutrition_screens WHERE admission_id = ? ORDER BY id DESC LIMIT 1", (aid,)).fetchone()
    return render_template(
        "dietary/emr_order.html", adm=adm, order=_active_order(db, aid),
        diet_types=db.execute("SELECT * FROM diet_types WHERE active = 1 ORDER BY category, name").fetchall(),
        consistencies=CONSISTENCIES, foods=foods, patient_groups=groups, unmatched_allergies=unmatched,
        allergen_group_names=list(ALLERGEN_GROUPS), latest=latest, risk_label=risk_label, requests=pending_requests(db, aid),
        screen_state=_screen_state(adm["admitted_at"], latest), can_write=can("emr_patients", "consult"))


@doc.route("/request/<int:rid>", methods=("POST",))
@requires("emr_patients", "consult")
def request_diet(rid):
    """Admission orders: the diet the patient starts on when admitted (applied by ADT at admission)."""
    db = get_db()
    r = db.execute("SELECT * FROM admission_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    back = url_for("ipemr.request_orders", rid=rid) + "#diet"
    if r["status"] != "Requested":
        raise RuleError("The admission request is no longer open.", back=back)
    f = request.form
    if f.get("what") == "clear":
        db.execute("""UPDATE admission_requests SET diet_type_id = NULL, diet_consistency = NULL, diet_exclusions = NULL,
                      diet_note = NULL WHERE id = ?""", (rid,))
    else:
        dt = db.execute("SELECT * FROM diet_types WHERE id = ? AND active = 1", (f.get("diet_type_id", type=int),)).fetchone()
        consistency = f.get("consistency") or "Regular"
        if dt is None or consistency not in CONSISTENCIES:
            raise RuleError("Choose an active diet type and a valid consistency.", back=back)
        excluded = sorted({x for x in f.getlist("exclusions") if x in ALLERGEN_GROUPS})
        groups, _unmatched = allergen_groups(_food_allergies(db, r["patient_id"]))
        missing = sorted(groups - set(excluded)) if dt["category"] != "NPO" and consistency != "NPO" else []
        if missing:
            raise RuleError(f"This patient is allergic to {', '.join(missing)}: tick them under Exclude so the kitchen leaves them out.", back=back)
        db.execute("""UPDATE admission_requests SET diet_type_id = ?, diet_consistency = ?, diet_exclusions = ?, diet_note = ?
                      WHERE id = ?""", (dt["id"], consistency, ", ".join(excluded) or None,
                                        (f.get("diet_note") or "").strip()[:300] or None, rid))
    audit("request_diet", "admission_request", rid)
    db.commit()
    flash("Admission diet saved.", "success")
    return redirect(back)


def apply_request_diet(db, aid, rid, user_id):
    """At admission (ADT): start the diet the doctor put in the admission orders. Returns a note or None."""
    r = db.execute("SELECT * FROM admission_requests WHERE id = ?", (rid,)).fetchone() if rid else None
    if r is None or not r["diet_type_id"]:
        return None
    dt = db.execute("SELECT * FROM diet_types WHERE id = ?", (r["diet_type_id"],)).fetchone()
    if dt is None:
        return None
    oid = db.execute(
        """INSERT INTO diet_orders (admission_id, patient_id, diet_type_id, diet_name, consistency, kcal_target, notes,
                                    ordered_by, source, doctor_id, exclusions)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Doctor', ?, ?)""",
        (aid, r["patient_id"], dt["id"], dt["name"], r["diet_consistency"] or "Regular", dt["default_kcal"], r["diet_note"],
         r["requested_by"] or user_id, r["doctor_id"], r["diet_exclusions"])).lastrowid
    audit("create", "diet_order", oid, f"{dt['name']} (admission orders)")
    return f"Diet started from the admission orders: {dt['name']}."


# ---------------- outpatient nutrition counselling ----------------

@doc.route("/encounter/<int:eid>/refer", methods=("POST",))
@requires("emr_patients", "consult")
def refer(eid):
    """The doctor refers an outpatient / ER visit to the dietitian."""
    db = get_db()
    from .emr import chart_patient
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
    if e is None:
        abort(404)
    chart_patient(e["patient_id"])
    back = url_for("emr.chart", pid=e["patient_id"], eid=eid)
    reason = (request.form.get("reason") or "").strip()[:300]
    if e["status"] == "Cancelled":
        raise RuleError("This visit was cancelled.", back=back)
    if not reason:
        raise RuleError("Enter the reason for the nutrition referral (e.g. new diabetes, weight management).", back=back)
    if db.execute("SELECT 1 FROM nutrition_consults WHERE encounter_id = ? AND status = 'Referred'", (eid,)).fetchone():
        raise RuleError("This visit already has an open nutrition referral.", back=back)
    cid = db.execute("""INSERT INTO nutrition_consults (encounter_id, patient_id, reason, referred_by) VALUES (?, ?, ?, ?)""",
                     (eid, e["patient_id"], reason, g.user["id"])).lastrowid
    audit("create", "nutrition_consult", cid)
    db.commit()
    flash("Referred to the dietitian.", "success")
    return redirect(back)


def consults_of(eid):
    """Nutrition referrals of a visit (EMR chart panel)."""
    if not eid:
        return []
    return get_db().execute("""SELECT * FROM nutrition_consults WHERE encounter_id = ? AND status != 'Cancelled'
                               ORDER BY id DESC""", (eid,)).fetchall()


@bp.app_context_processor
def _consult_helpers():
    return {"nutrition_consults_of": consults_of}


CONSULT_SQL = """SELECT c.*, p.full_name AS patient_name, p.mrn, p.date_of_birth, p.gender, e.encounter_no,
                        e.encounter_type, d.full_name AS doctor_name, ru.full_name AS referred_by_name,
                        cu.full_name AS counselled_by_name
                 FROM nutrition_consults c JOIN patients p ON p.id = c.patient_id
                 JOIN encounters e ON e.id = c.encounter_id LEFT JOIN doctors d ON d.id = e.doctor_id
                 LEFT JOIN users ru ON ru.id = c.referred_by LEFT JOIN users cu ON cu.id = c.counselled_by"""


@bp.route("/outpatients")
@requires("dietary", "view")
def outpatients():
    """Outpatient nutrition counselling: referrals waiting and the last 30 days' counselling."""
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in CONSULT_STATUSES else "Referred"
    rows = db.execute(CONSULT_SQL + """ WHERE c.status = ? AND (c.status = 'Referred'
                       OR c.referred_at >= datetime('now', 'localtime', '-30 days')) AND p.deleted = 0
                       ORDER BY c.referred_at""", (tab,)).fetchall()
    counts = {s: db.execute("SELECT COUNT(*) FROM nutrition_consults WHERE status = ?", (s,)).fetchone()[0]
              for s in CONSULT_STATUSES}
    return render_template("dietary/outpatients.html", rows=rows, tab=tab, counts=counts, statuses=CONSULT_STATUSES)


def _consult(db, cid):
    c = db.execute(CONSULT_SQL + " WHERE c.id = ? AND p.deleted = 0", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


@bp.route("/consult/<int:cid>", methods=("GET", "POST"))
@requires("dietary", "view")
def consult(cid):
    """The dietitian's counselling: measurements, assessment, diet advice, goals, follow-up."""
    db = get_db()
    c = _consult(db, cid)
    back = url_for("dietary.consult", cid=cid)
    if request.method == "POST":
        if not can("dietary", "create"):
            abort(403)
        f = request.form
        if f.get("what") == "cancel":
            reason = (f.get("cancel_reason") or "").strip()[:300]
            if c["status"] != "Referred" or not reason:
                raise RuleError("Enter why the referral is cancelled (only an open referral can be cancelled).", back=back)
            db.execute("UPDATE nutrition_consults SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, cid))
            audit("cancel", "nutrition_consult", cid, reason)
            db.commit()
            flash("Referral cancelled.", "success")
            return redirect(url_for("dietary.outpatients"))
        errors = []
        weight = f.get("weight_kg", type=finite_float)
        if (f.get("weight_kg") or "").strip() and (weight is None or not 0.5 <= weight <= 350):
            errors.append("Weight must be between 0.5 and 350 kg.")
        height = f.get("height_cm", type=finite_float)
        if (f.get("height_cm") or "").strip() and (height is None or not 30 <= height <= 250):
            errors.append("Height must be between 30 and 250 cm.")
        advice = (f.get("diet_advice") or "").strip()[:2000]
        if not advice:
            errors.append("Enter the diet advice given to the patient.")
        follow = (f.get("follow_up_date") or "").strip()[:10] or None
        if follow:
            try:
                date.fromisoformat(follow)
            except ValueError:
                errors.append("Enter a valid follow-up date.")
        if c["status"] == "Cancelled":
            errors.append("This referral was cancelled.")
        if errors:
            _refuse(errors, back)
        db.execute("""UPDATE nutrition_consults SET status = 'Completed', weight_kg = ?, height_cm = ?, bmi = ?, assessment = ?,
                      diet_advice = ?, goals = ?, follow_up_date = ?, counselled_by = ?,
                      counselled_at = datetime('now', 'localtime') WHERE id = ?""",
                   (weight, height, compute_bmi(weight, height), (f.get("assessment") or "").strip()[:2000] or None,
                    advice, (f.get("goals") or "").strip()[:1000] or None, follow, g.user["id"], cid))
        audit("counsel", "nutrition_consult", cid)
        db.commit()
        flash("Nutrition counselling saved.", "success")
        return redirect(back)
    foods = _food_allergies(db, c["patient_id"])
    return render_template("dietary/consult.html", c=c, foods=foods)


@bp.route("/consult/<int:cid>/print")
@requires("dietary", "print")
def consult_print(cid):
    """The patient's diet advice sheet (bilingual headings)."""
    db = get_db()
    c = _consult(db, cid)
    if c["status"] != "Completed":
        abort(404)
    audit("print", "nutrition_consult", cid)
    db.commit()
    return render_template("dietary/consult_print.html", c=c)


# ---------------- extra food and companion meals (doctor or nurse) ----------------

MEAL_KINDS = ["Extra for patient", "Companion"]
MEAL_REQUEST_STATUSES = ["Requested", "Prepared", "Delivered", "Cancelled"]
meals_bp = Blueprint("dietmeal", __name__, url_prefix="/nursing/meals")


def requester_role():
    """'Doctor' (EMR consult) or 'Nurse' (nursing vitals), or None: who may ask the kitchen for extra / companion meals."""
    if can("emr_patients", "consult"):
        return "Doctor"
    if can("nursing_triage", "create"):
        return "Nurse"
    return None


@meals_bp.route("/admission/<int:aid>", methods=("GET", "POST"))
def meals(aid):
    """Extra food for the patient (follows the diet order: not while NPO, allergen groups excluded) and companion
    meals, for a meal of today or a later day. Requested by the patient's doctor or a nurse."""
    role = requester_role()
    if role is None:
        abort(403)
    db = get_db()
    adm = _admission(db, aid)
    back = url_for("dietmeal.meals", aid=aid)
    if request.method == "POST":
        f = request.form
        if f.get("what") == "cancel":
            rid = f.get("id", type=int)
            reason = (f.get("cancel_reason") or "").strip()[:300]
            if not reason:
                raise RuleError("Enter why the meal request is cancelled.", back=back)
            if not db.execute("""UPDATE meal_requests SET status = 'Cancelled', cancel_reason = ?, updated_by = ?,
                                 updated_at = datetime('now', 'localtime') WHERE id = ? AND admission_id = ?
                                 AND status = 'Requested'""", (reason, g.user["id"], rid, aid)).rowcount:
                raise RuleError("Only a request the kitchen hasn't prepared yet can be cancelled.", back=back)
            audit("cancel", "meal_request", rid, reason)
            db.commit()
            flash("Meal request cancelled.", "success")
            return redirect(back)
        errors = []
        if adm["status"] not in CURRENT:
            errors.append("This admission is no longer active.")
        kind = f.get("kind")
        if kind not in MEAL_KINDS:
            errors.append("Choose extra food for the patient or a companion meal.")
        day = (f.get("meal_date") or date.today().isoformat())[:10]
        try:
            if date.fromisoformat(day) < date.today():
                errors.append("The meal date can't be in the past.")
        except ValueError:
            errors.append("Enter a valid meal date.")
        slot = f.get("meal_slot")
        if slot not in MEAL_SLOTS:
            errors.append("Choose the meal.")
        qty = f.get("qty", type=int) or 1
        if not 1 <= qty <= (3 if kind == "Companion" else 5):
            errors.append("Quantity: 1 to 5 for the patient, 1 to 3 for companions.")
        item = (f.get("item") or "").strip()[:200]
        if not item:
            errors.append("Enter what is needed (e.g. extra snack, full meal, high-protein supplement).")
        order = _active_order(db, aid)
        diet_name = exclusions = None
        if kind == "Extra for patient":
            if order is None:
                errors.append("The patient has no diet order: order the diet first, extra food follows it.")
            elif order["diet_category"] == "NPO" or order["consistency"] == "NPO":
                errors.append("The patient is NPO (nothing by mouth): no extra food.")
            else:
                diet_name, exclusions = order["diet_name"], order["exclusions"]
        if errors:
            _refuse(errors, back)
        rid = db.execute(
            """INSERT INTO meal_requests (admission_id, patient_id, kind, meal_date, meal_slot, qty, item, companion_name,
                                         chargeable, diet_name, exclusions, allergens, note, requested_by, requester_role)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (aid, adm["patient_id"], kind, day, slot, qty, item,
             (f.get("companion_name") or "").strip()[:100] or None if kind == "Companion" else None,
             1 if kind == "Companion" and f.get("chargeable") else 0, diet_name, exclusions,
             _food_allergy_text(db, adm["patient_id"]) if kind == "Extra for patient" else None,
             (f.get("note") or "").strip()[:300] or None, g.user["id"], role)).lastrowid
        audit("create", "meal_request", rid, f"{kind} {day} {slot}")
        db.commit()
        flash("Sent to the kitchen.", "success")
        return redirect(back)
    rows = db.execute("""SELECT m.*, u.full_name AS requested_by_name FROM meal_requests m LEFT JOIN users u ON u.id = m.requested_by
                         WHERE m.admission_id = ? ORDER BY m.meal_date DESC, m.id DESC LIMIT 60""", (aid,)).fetchall()
    return render_template("dietary/meals.html", adm=adm, rows=rows, order=_active_order(db, aid), kinds=MEAL_KINDS,
                           slots=MEAL_SLOTS, today=date.today().isoformat(), foods=_food_allergies(db, adm["patient_id"]),
                           role=role)


def meal_requests_for(db, meal_date, meal_slot):
    """The kitchen's list of extra and companion meals for a meal."""
    return db.execute(f"""SELECT m.*, p.full_name AS patient_name, p.mrn, b.bed_no, {LOC_COLS}, u.full_name AS requested_by_name
                          FROM meal_requests m JOIN patients p ON p.id = m.patient_id
                          LEFT JOIN bed_stays bs ON bs.admission_id = m.admission_id AND bs.to_at IS NULL
                              AND COALESCE(bs.transfer_type, '') NOT IN ('Held', 'Temporary')
                          LEFT JOIN ip_beds b ON b.id = bs.bed_id {loc_join('b', 's')}
                          LEFT JOIN users u ON u.id = m.requested_by
                          WHERE m.meal_date = ? AND m.meal_slot = ? ORDER BY m.status = 'Cancelled', m.kind, b.bed_no""",
                      (meal_date, meal_slot)).fetchall()


@bp.route("/meal-request/<int:rid>/status", methods=("POST",))
@requires("dietary", "edit")
def meal_request_status(rid):
    """The kitchen marks an extra / companion meal prepared or delivered."""
    db = get_db()
    m = db.execute("SELECT * FROM meal_requests WHERE id = ?", (rid,)).fetchone()
    if m is None:
        abort(404)
    back = url_for("dietary.kitchen", meal_date=m["meal_date"], meal_slot=m["meal_slot"]) + "#extra"
    status = request.form.get("status")
    if status not in ("Prepared", "Delivered") or m["status"] in ("Delivered", "Cancelled"):
        raise RuleError("This meal request can't change to that status.", back=back)
    db.execute("""UPDATE meal_requests SET status = ?, updated_by = ?, updated_at = datetime('now', 'localtime')
                  WHERE id = ?""", (status, g.user["id"], rid))
    audit("status", "meal_request", rid, status)
    db.commit()
    flash("Meal request updated.", "success")
    return redirect(back)


@meals_bp.route("/admission/<int:aid>/diet", methods=("GET", "POST"))
def nurse_diet(aid):
    """The nurse writes the diet a doctor ordered (admitting or other doctor, named); it waits for the dietitian, who
    accepts (it starts) or rejects it."""
    if not can("nursing_triage", "create"):
        abort(403)
    db = get_db()
    adm = _admission(db, aid)
    back = url_for("dietmeal.nurse_diet", aid=aid)
    if request.method == "POST":
        if request.form.get("what") == "cancel":
            rid = request.form.get("id", type=int)
            if not db.execute("""UPDATE diet_order_requests SET status = 'Cancelled', decided_by = ?,
                                 decided_at = datetime('now', 'localtime') WHERE id = ? AND admission_id = ? AND status = 'Pending'
                                 AND kind = 'Nurse order'""", (g.user["id"], rid, aid)).rowcount:
                raise RuleError("This diet order is no longer waiting.", back=back)
            audit("cancel", "diet_order_request", rid)
            db.commit()
            flash("Diet order withdrawn.", "success")
            return redirect(back)
        d = check_diet_order(db, adm, request.form, "Nurse (doctor's order)", request.form.get("doctor_id", type=int), back)
        store_request(db, adm, d, "Nurse order", g.user["id"])
        db.commit()
        flash("Diet order sent to the dietitian: it starts when the dietitian accepts it.", "success")
        return redirect(back)
    foods = _food_allergies(db, adm["patient_id"])
    groups, unmatched = allergen_groups(foods)
    return render_template(
        "dietary/nurse_diet.html", adm=adm, order=_active_order(db, aid), requests=pending_requests(db, aid),
        diet_types=db.execute("SELECT * FROM diet_types WHERE active = 1 ORDER BY category, name").fetchall(),
        consistencies=CONSISTENCIES, foods=foods, patient_groups=groups, unmatched_allergies=unmatched,
        allergen_group_names=list(ALLERGEN_GROUPS), default_doctor=admission_doctor(db, adm),
        doctors=db.execute("SELECT id, full_name AS name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall())
