"""Dietary & Nutrition: inpatient diet orders, 24-hour nutritional screening (CBAHI), dietitian assessments,
meal tray cards with food-allergy warnings and barcodes, kitchen production sheets, and intake tracking.

- Reads currently admitted patients from ADT (`admissions` + `ipd.loc_join()` / `LOC_COLS`).
- Reads active Food allergies from `allergies.patient_allergies()` and snapshots them onto generated meal trays
  so the kitchen and tray card always display the exact allergen warning.
- Nutritional risk screening computes BMI, score (MST / NRS-2002 style: weight loss + poor intake + acute illness),
  and risk level (Low / Moderate / High); Moderate and High automatically flag `needs_dietitian = 1`.
- Menu `dietary` (view / create / edit / print), granted by hand.
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .allergies import patient_allergies
from .barcode import code128_svg
from .db import audit, finite_float, get_db
from .ipd import CURRENT, LOC_COLS, loc_join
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
SCREEN_STATES = ["Overdue", "Due", "Completed"]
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


def _screen_state(admitted_at, has_screen):
    """CBAHI 24-hour nutritional screening status for an admission."""
    if has_screen:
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
    counts = {"All": 0, "Screening due": 0, "No diet order": 0, "High risk": 0, "NPO": 0, "Food allergy": 0}
    for a in admissions:
        order = _active_order(db, a["admission_id"])
        screen = db.execute(
            "SELECT * FROM nutrition_screens WHERE admission_id = ? ORDER BY id DESC LIMIT 1",
            (a["admission_id"],),
        ).fetchone()
        s_state = _screen_state(a["admitted_at"], screen is not None)
        foods = _food_allergies(db, a["patient_id"])
        trays_today = db.execute(
            "SELECT COUNT(*) FROM diet_trays WHERE admission_id = ? AND meal_date = ? AND status != 'Cancelled'",
            (a["admission_id"], today),
        ).fetchone()[0]
        is_npo = bool(order and (order["diet_category"] == "NPO" or order["consistency"] == "NPO"))
        high_risk = bool(screen and screen["risk_level"] in ("Moderate", "High"))

        counts["All"] += 1
        if s_state in ("Overdue", "Due"):
            counts["Screening due"] += 1
        if not order:
            counts["No diet order"] += 1
        if high_risk:
            counts["High risk"] += 1
        if is_npo:
            counts["NPO"] += 1
        if foods:
            counts["Food allergy"] += 1

        if tab == "Screening due" and s_state not in ("Overdue", "Due"):
            continue
        if tab == "No diet order" and order:
            continue
        if tab == "High risk" and not high_risk:
            continue
        if tab == "NPO" and not is_npo:
            continue
        if tab == "Food allergy" and not foods:
            continue
        rows.append({
            "a": a, "order": order, "screen": screen, "screen_state": s_state,
            "foods": foods, "trays_today": trays_today, "is_npo": is_npo,
        })
    return render_template("dietary/index.html", rows=rows, counts=counts, tab=tab, q=q, today=today)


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
    screen_state = _screen_state(adm["admitted_at"], len(screens) > 0)
    return render_template(
        "dietary/patient.html",
        adm=adm, order=order, order_history=order_history,
        screens=screens, screen_state=screen_state, trays=trays,
        diet_types=diet_types, foods=foods,
        consistencies=CONSISTENCIES, weight_loss_opts=WEIGHT_LOSS,
        meal_slots=MEAL_SLOTS, tray_statuses=TRAY_STATUSES,
        intake_pcts=INTAKE_PCTS,
    )


@bp.route("/admission/<int:aid>/order", methods=("POST",))
@requires("dietary", "create")
def order_diet(aid):
    """Place or change the inpatient's active diet order."""
    db = get_db()
    adm = _admission(db, aid)
    back = redirect(url_for("dietary.patient", aid=aid))
    if adm["status"] not in CURRENT:
        flash("This admission is no longer active.", "error")
        return back

    f = request.form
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
    restrictions = (f.get("restrictions") or "").strip()[:300] or None
    notes = (f.get("notes") or "").strip()[:500] or None
    allergen_note = (f.get("allergen_override") or "").strip()[:300] or None

    foods = _food_allergies(db, adm["patient_id"])
    if foods and dt and dt["category"] != "NPO" and not allergen_note:
        errors.append("This patient has active food allergies: confirm diet safety in the allergy note.")

    if errors:
        for m in errors:
            flash(m, "error")
        return back

    # Supersede any previous active diet order
    db.execute(
        """UPDATE diet_orders
           SET status = 'Stopped', stopped_at = datetime('now', 'localtime'),
               stopped_by = ?, stop_reason = 'Changed to new diet order'
           WHERE admission_id = ? AND status = 'Active'""",
        (g.user["id"], aid),
    )
    oid = db.execute(
        """INSERT INTO diet_orders
           (admission_id, patient_id, diet_type_id, diet_name, consistency,
            fluid_limit_ml, kcal_target, restrictions, allergen_override, notes, ordered_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            aid, adm["patient_id"], dt["id"], dt["name"], consistency,
            fluid_limit, kcal_target if kcal_target is not None else dt["default_kcal"],
            restrictions, allergen_note, notes, g.user["id"],
        ),
    ).lastrowid

    # Switching to NPO cancels planned trays for today
    if dt["category"] == "NPO" or consistency == "NPO":
        today = date.today().isoformat()
        db.execute(
            """UPDATE diet_trays
               SET status = 'Cancelled', note = 'Cancelled: patient placed on NPO'
               WHERE admission_id = ? AND meal_date = ? AND status = 'Planned'""",
            (aid, today),
        )
    audit("create", "diet_order", oid, dt["name"])
    db.commit()
    flash("Diet order saved.", "success")
    return back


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
    """Record a nutritional risk screen (CBAHI 24-hour inpatient requirement)."""
    db = get_db()
    adm = _admission(db, aid)
    back = redirect(url_for("dietary.patient", aid=aid) + "#screening")
    f = request.form
    errors = []
    weight = f.get("weight_kg", type=finite_float)
    if (f.get("weight_kg") or "").strip() and (weight is None or not 0.5 <= weight <= 350):
        errors.append("Weight must be between 0.5 and 350 kg.")
    height = f.get("height_cm", type=finite_float)
    if (f.get("height_cm") or "").strip() and (height is None or not 30 <= height <= 250):
        errors.append("Height must be between 30 and 250 cm.")
    wl = f.get("weight_loss") or "No"
    if wl not in WEIGHT_LOSS:
        errors.append("Choose a weight-loss option.")
    poor_intake = 1 if f.get("poor_intake") else 0
    severe_illness = 1 if f.get("severe_illness") else 0
    notes = (f.get("assessment_notes") or "").strip()[:500] or None
    if errors:
        for m in errors:
            flash(m, "error")
        return back

    bmi = compute_bmi(weight, height)
    score, risk_level, needs_dietitian = compute_screen_score(wl, poor_intake, severe_illness, bmi)
    sid = db.execute(
        """INSERT INTO nutrition_screens
           (admission_id, patient_id, weight_kg, height_cm, bmi, weight_loss,
            poor_intake, severe_illness, score, risk_level, needs_dietitian,
            assessment_notes, screened_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            aid, adm["patient_id"], weight, height, bmi, wl,
            poor_intake, severe_illness, score, risk_level, needs_dietitian,
            notes, g.user["id"],
        ),
    ).lastrowid
    audit("create", "nutrition_screen", sid, risk_level)
    db.commit()
    if needs_dietitian:
        flash("Nutritional screen saved. Dietitian assessment is recommended.", "info")
    else:
        flash("Nutritional screen saved.", "success")
    return back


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
                    diet_name, consistency, allergens, restrictions, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Planned')""",
                (
                    o["id"], o["admission_id"], o["patient_id"], tray_no,
                    meal_date, meal_slot, o["diet_name"], o["consistency"],
                    allergens, o["restrictions"],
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
        "dietary/kitchen.html",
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
        "dietary/kitchen_print.html",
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
