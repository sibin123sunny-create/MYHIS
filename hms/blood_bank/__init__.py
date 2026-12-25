"""Blood Bank (phase 58a): ISBT products, conditional questionnaires, blood bags, donors, blocking and physical exams.

Shared helpers, eligibility thresholds, deferral / block management and starter seed data for the
`hms/blood_bank/` package. Collection, component processing, TTI/ABO release, external stock and EMR
transfusion requests follow in phase 58c. Phase 58b adds the ISBT 128 donation identification number (DIN),
collection outcomes and blood units (`bb_units`) below.
"""
import re
from datetime import date, datetime, timedelta

from ..diagnostics import next_no

PRODUCT_CATEGORIES = ["Whole Blood", "Red Cells", "Plasma", "Platelets", "Cryoprecipitate", "Other"]
BAG_SYSTEMS = ["Single", "Double", "Triple", "Quadruple", "Apheresis"]
ANSWER_TYPES = ["Yes/No", "Text", "Choice"]
DEFERRAL_TYPES = ["None", "Temporary", "Permanent"]
DONOR_TYPES = ["Voluntary", "Replacement", "Directed", "Autologous"]
DONOR_STATUSES = ["Eligible", "Temporary block", "Permanent block"]
DONATION_STATUSES = [
    "Registered", "Questionnaire sent", "Questionnaire filled",
    "Questionnaire verified", "Exam passed", "Deferred", "Collected", "Cancelled",
]
ARM_INSPECTIONS = ["Clear", "Lesions", "Scars"]

# Phase 58b: collection and units
COLLECTION_OUTCOMES = ["Complete", "Incomplete", "Failed"]
DONOR_REACTIONS = ["None", "Mild", "Moderate", "Severe"]
UNIT_STATUSES = ["Quarantine", "Available", "Processed", "Discarded", "Reserved", "Issued", "Transfused", "Returned"]
PLACEHOLDER_FIN = "W0000"
# Phase 58b-2: processing, testing, release and stock
ABO_GROUPS = ["A", "B", "AB", "O"]
RH_TYPES = ["Positive", "Negative"]
TTI_RESULTS = ["Non-reactive", "Reactive", "Indeterminate"]
BAG_COUNTS = {"Single": 1, "Double": 2, "Triple": 3, "Quadruple": 4, "Apheresis": 1}
DISCARD_REASONS = ["Expired", "Damaged bag", "Leakage", "Haemolysed", "Lipaemic", "Clots", "Temperature excursion",
                   "Low volume", "Other"]
MANUAL_STATUSES = ["Pending", "Verified", "Rejected", "Withdrawn"]
RESULT_SOURCES = ["Laboratory", "Blood Bank"]    # where donor test results are entered (58b-3)
RESULT_STATUSES = ["Entered", "Authorised", "Returned"]
# Phase 58c: requests, patient samples, cross-match
REQUEST_PRIORITIES = ["Routine", "Urgent", "Emergency"]
REQUEST_CATEGORIES = ["Red Cells", "Plasma", "Platelets", "Cryoprecipitate", "Whole Blood"]
ANTIBODY_SCREENS = ["Negative", "Positive"]
XM_METHODS = ["Immediate spin", "IAT", "Electronic"]
XM_RESULTS = ["Compatible", "Incompatible"]
SAMPLE_STATUSES = ["Received", "Entered", "Authorised", "Returned", "Rejected"]
# Phase 58c-2: issue and transfusion
ISSUE_STATUSES = ["Issued", "In progress", "Completed", "Stopped", "Returned"]
VITAL_STAGES = ["Pre", "15 min", "During", "Post"]
REACTION_TYPES = ["Febrile non-haemolytic", "Allergic (mild)", "Anaphylaxis", "Acute haemolytic",
                  "Transfusion-associated circulatory overload (TACO)", "Transfusion-related acute lung injury (TRALI)",
                  "Septic / bacterial contamination", "Hypotensive", "Other"]
REACTION_SEVERITIES = ["Mild", "Moderate", "Severe", "Life-threatening"]
XM_STATUSES = ["Pending", "Entered", "Authorised", "Cancelled"]
# red cells: which donor ABO groups a recipient can receive; plasma is the reverse
RED_CELL_ABO = {"O": {"O"}, "A": {"A", "O"}, "B": {"B", "O"}, "AB": {"A", "B", "AB", "O"}}
PLASMA_ABO = {"O": {"O", "A", "B", "AB"}, "A": {"A", "AB"}, "B": {"B", "AB"}, "AB": {"AB"}}
SEED_TTI = [("HIV", "HIV-1/2 Ag/Ab", "فيروس نقص المناعة 1/2 (مستضد/أجسام مضادة)", "CMIA", 10),
            ("HBSAG", "HBsAg", "المستضد السطحي لالتهاب الكبد B", "CMIA", 20),
            ("HBC", "Anti-HBc", "الأجسام المضادة للبّ التهاب الكبد B", "CMIA", 30),
            ("HCV", "Anti-HCV", "الأجسام المضادة لالتهاب الكبد C", "CMIA", 40),
            ("SYPH", "Syphilis (T. pallidum antibodies)", "الزهري (أجسام مضادة للّولبية الشاحبة)", "CMIA", 50),
            ("HTLV", "HTLV-I/II antibodies", "الأجسام المضادة لفيروس HTLV-I/II", "CMIA", 60),
            ("NAT", "NAT HIV / HBV / HCV", "اختبار الحمض النووي HIV / HBV / HCV", "NAT", 70)]
FIN_RE = re.compile(r"[A-Z][0-9]{4}")
ISO7064_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ*"

MIN_DONATION_INTERVAL_DAYS = 56
MIN_AGE = 18
MAX_AGE = 65
MIN_WEIGHT_KG = 50.0
MIN_HB_FEMALE = 12.5
MIN_HB_MALE = 13.0
BP_SYS_MIN, BP_SYS_MAX = 90, 180
BP_DIA_MIN, BP_DIA_MAX = 50, 100
PULSE_MIN, PULSE_MAX = 50, 100
TEMP_MAX_C = 37.5

SEED_PRODUCTS = [
    ("E0312", "Whole Blood", "دم كامل", "Whole Blood", 1, 35, 0, 2.0, 6.0, 450, 10),
    ("E0154", "Packed Red Blood Cells (PRBC)", "خلايا دم حمراء مكدسة", "Red Cells", 0, 42, 0, 2.0, 6.0, 280, 20),
    ("E0664", "Fresh Frozen Plasma (FFP)", "بلازما طازجة مجمدة", "Plasma", 0, 365, 0, -30.0, -18.0, 220, 30),
    ("E0758", "Platelet Concentrate", "صفائح دموية مركزة", "Platelets", 0, 5, 0, 20.0, 24.0, 60, 40),
    ("E0956", "Cryoprecipitate", "الراسب القري", "Cryoprecipitate", 0, 365, 0, -30.0, -18.0, 20, 50),
]


def doc_no(db, table, col, prefix):
    return next_no(db, table, col, prefix)


def blood_bank_stores(db):
    return db.execute("""SELECT s.*, (SELECT COALESCE(SUM(b.qty), 0) FROM stock_batches b WHERE b.store_id = s.id AND b.qty > 0) AS total_qty
                         FROM inv_stores s WHERE s.is_blood_bank = 1 AND s.active = 1 ORDER BY s.name""").fetchall()


def bag_stock(db, item_id):
    """Total usable quantity of an empty blood bag item across active Blood Bank sub-stores."""
    return db.execute("""SELECT COALESCE(SUM(b.qty), 0) FROM stock_batches b
                         JOIN inv_stores s ON s.id = b.store_id
                         WHERE b.item_id = ? AND s.is_blood_bank = 1 AND s.active = 1 AND b.qty > 0
                           AND (b.expiry_date IS NULL OR b.expiry_date >= date('now', 'localtime'))""",
                      (item_id,)).fetchone()[0]


def refresh_donor_block(db, donor_id, today_str=None):
    """Sync `bb_donors.status` with active `bb_donor_blocks`; auto-close expired temporary blocks."""
    today_s = today_str or date.today().isoformat()
    db.execute("""UPDATE bb_donor_blocks
                  SET active = 0,
                      unblocked_at = COALESCE(unblocked_at, datetime('now', 'localtime')),
                      unblock_reason = COALESCE(unblock_reason, 'Temporary deferral period ended')
                  WHERE donor_id = ? AND active = 1 AND block_type = 'Temporary'
                    AND blocked_until IS NOT NULL AND blocked_until < ?""", (donor_id, today_s))
    perm = db.execute("""SELECT * FROM bb_donor_blocks WHERE donor_id = ? AND active = 1 AND block_type = 'Permanent'
                         ORDER BY id DESC LIMIT 1""", (donor_id,)).fetchone()
    if perm:
        db.execute("""UPDATE bb_donors SET status = 'Permanent block', block_reason = ?, blocked_until = NULL,
                      blocked_at = ?, blocked_by = ? WHERE id = ?""",
                   (perm["reason"], perm["blocked_at"], perm["blocked_by"], donor_id))
        return "Permanent block"
    temp = db.execute("""SELECT * FROM bb_donor_blocks WHERE donor_id = ? AND active = 1 AND block_type = 'Temporary'
                         ORDER BY COALESCE(blocked_until, '9999-12-31') DESC, id DESC LIMIT 1""",
                      (donor_id,)).fetchone()
    if temp:
        db.execute("""UPDATE bb_donors SET status = 'Temporary block', block_reason = ?, blocked_until = ?,
                      blocked_at = ?, blocked_by = ? WHERE id = ?""",
                   (temp["reason"], temp["blocked_until"], temp["blocked_at"], temp["blocked_by"], donor_id))
        return "Temporary block"
    db.execute("""UPDATE bb_donors SET status = 'Eligible', block_reason = NULL, blocked_until = NULL,
                  blocked_at = NULL, blocked_by = NULL WHERE id = ?""", (donor_id,))
    return "Eligible"


def apply_block(db, donor_id, block_type, reason, days=None, source="Manual", donation_id=None, user_id=None):
    """Apply a permanent or temporary deferral/block onto the donor and refresh donor status."""
    until = None
    if block_type == "Temporary":
        d = max(1, int(days or 1))
        until = (date.today() + timedelta(days=d)).isoformat()
    bid = db.execute("""INSERT INTO bb_donor_blocks (donor_id, donation_id, block_type, reason, blocked_until,
                                                     source, active, blocked_by)
                        VALUES (?, ?, ?, ?, ?, ?, 1, ?)""",
                     (donor_id, donation_id, block_type, reason, until, source, user_id)).lastrowid
    refresh_donor_block(db, donor_id)
    return bid, until


def unblock_donor(db, donor_id, reason, user_id=None):
    """Clear active blocks on a donor with an audited reason."""
    db.execute("""UPDATE bb_donor_blocks
                  SET active = 0, unblocked_at = datetime('now', 'localtime'), unblocked_by = ?, unblock_reason = ?
                  WHERE donor_id = ? AND active = 1""", (user_id, reason, donor_id))
    return refresh_donor_block(db, donor_id)


def eligibility_problems(db, donor, today_str=None):
    """Reasons this donor cannot start a new donation today (empty list when eligible)."""
    today_s = today_str or date.today().isoformat()
    status = refresh_donor_block(db, donor["id"], today_s)
    d = db.execute("SELECT * FROM bb_donors WHERE id = ?", (donor["id"],)).fetchone()
    out = []
    if status == "Permanent block":
        out.append(f"Donor is permanently blocked: {d['block_reason'] or 'see block history'}.")
    elif status == "Temporary block":
        until = f" until {d['blocked_until']}" if d["blocked_until"] else ""
        out.append(f"Donor is temporarily blocked{until}: {d['block_reason'] or 'see block history'}.")
    if d["date_of_birth"]:
        try:
            dob = date.fromisoformat(d["date_of_birth"][:10])
            t = date.fromisoformat(today_s)
            age_yrs = t.year - dob.year - ((t.month, t.day) < (dob.month, dob.day))
            if age_yrs < MIN_AGE or age_yrs > MAX_AGE:
                out.append(f"Donor age ({age_yrs}) must be between {MIN_AGE} and {MAX_AGE} years.")
        except ValueError:
            pass
    if d["last_donation_at"]:
        try:
            last_d = date.fromisoformat(d["last_donation_at"][:10])
            days_since = (date.fromisoformat(today_s) - last_d).days
            if days_since < MIN_DONATION_INTERVAL_DAYS:
                wait_until = (last_d + timedelta(days=MIN_DONATION_INTERVAL_DAYS)).isoformat()
                out.append(f"Minimum {MIN_DONATION_INTERVAL_DAYS}-day interval not met (last donation {d['last_donation_at'][:10]}; eligible on {wait_until}).")
        except ValueError:
            pass
    return out


def evaluate_exam(gender, bp_sys, bp_dia, pulse, temp, weight, hb, arm):
    """MOH/CBAHI physical exam rules: returns (fit, reasons, suggested_deferral_days)."""
    reasons = []
    days = []
    if weight < MIN_WEIGHT_KG:
        reasons.append(f"Weight {weight:g} kg is below minimum {MIN_WEIGHT_KG:g} kg.")
        days.append(30)
    min_hb = MIN_HB_FEMALE if gender == "Female" else MIN_HB_MALE
    if hb < min_hb:
        reasons.append(f"Haemoglobin {hb:g} g/dL is below minimum {min_hb:g} g/dL for {gender.lower()} donors.")
        days.append(28)
    if not (BP_SYS_MIN <= bp_sys <= BP_SYS_MAX) or not (BP_DIA_MIN <= bp_dia <= BP_DIA_MAX) or bp_sys <= bp_dia:
        reasons.append(f"Blood pressure {bp_sys}/{bp_dia} mmHg is outside acceptable donor range ({BP_SYS_MIN}-{BP_SYS_MAX}/{BP_DIA_MIN}-{BP_DIA_MAX}).")
        days.append(7)
    if not (PULSE_MIN <= pulse <= PULSE_MAX):
        reasons.append(f"Pulse {pulse} bpm is outside {PULSE_MIN}-{PULSE_MAX} bpm.")
        days.append(7)
    if temp > TEMP_MAX_C:
        reasons.append(f"Temperature {temp:g} °C exceeds {TEMP_MAX_C:g} °C.")
        days.append(14)
    if arm != "Clear":
        reasons.append(f"Venipuncture site inspection is {arm}.")
        days.append(14)
    return (not reasons), reasons, (max(days) if days else None)


def seed(db):
    """Seed starter ISBT products, conditional questionnaire + sub-questions and empty blood bag when empty."""
    if db.execute("SELECT 1 FROM bb_isbt_products LIMIT 1").fetchone() is not None:
        return
    pids = {}
    for code, name, name_ar, cat, whole, days, hours, tmin, tmax, vol, order in SEED_PRODUCTS:
        pids[code] = db.execute("""INSERT INTO bb_isbt_products
                                     (product_code, name, name_ar, category, is_whole_blood, shelf_life_days,
                                      shelf_life_hours, temp_min, temp_max, default_volume_ml, sort_order)
                                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                  (code, name, name_ar, cat, whole, days, hours, tmin, tmax, vol, order)).lastrowid
    wb_id = pids["E0312"]
    # Starter questionnaire for Whole Blood (including permanent and temporary block rules + sub-questions)
    q1 = db.execute("""INSERT INTO bb_questions
                       (isbt_product_id, question_text, question_text_ar, answer_type, deferral_answer,
                        deferral_type, deferral_days, deferral_reason, sort_order)
                       VALUES (?, ?, ?, 'Yes/No', 'No', 'Temporary', 14, ?, 10)""",
                    (wb_id, "Are you feeling well and healthy today?", "هل تشعر بصحة جيدة اليوم؟",
                     "Unwell on day of donation")).lastrowid
    q2 = db.execute("""INSERT INTO bb_questions
                       (isbt_product_id, question_text, question_text_ar, answer_type, deferral_answer,
                        deferral_type, deferral_reason, sort_order)
                       VALUES (?, ?, ?, 'Yes/No', 'Yes', 'Permanent', ?, 20)""",
                    (wb_id, "Have you ever tested positive for HIV, Hepatitis B, or Hepatitis C?",
                     "هل سبق أن كانت نتيجة فحصك إيجابية لفيروس نقص المناعة (HIV) أو التهاب الكبد B أو C؟",
                     "Reactive TTI history (HIV / HBV / HCV)")).lastrowid
    db.execute("""INSERT INTO bb_questions
                  (isbt_product_id, parent_question_id, trigger_answer, question_text, question_text_ar,
                   answer_type, required, sort_order)
                  VALUES (?, ?, 'Yes', ?, ?, 'Text', 0, 21)""",
               (wb_id, q2, "Specify test or diagnosis details", "حدد تفاصيل الفحص أو التشخيص"))
    q3 = db.execute("""INSERT INTO bb_questions
                       (isbt_product_id, question_text, question_text_ar, answer_type, sort_order)
                       VALUES (?, ?, ?, 'Yes/No', 30)""",
                    (wb_id, "Have you been diagnosed with or exposed to Yellow Fever or Malaria recently?",
                     "هل شُخصت أو تعرضت مؤخرًا للحمى الصفراء أو الملاريا؟")).lastrowid
    db.execute("""INSERT INTO bb_questions
                  (isbt_product_id, parent_question_id, trigger_answer, question_text, question_text_ar,
                   answer_type, deferral_answer, deferral_type, deferral_days, deferral_reason, sort_order)
                  VALUES (?, ?, 'Yes', ?, ?, 'Yes/No', 'Yes', 'Temporary', 90, ?, 31)""",
               (wb_id, q3, "Diagnosed with Yellow Fever in the last 3 months?",
                "هل تم تشخيصك بالحمى الصفراء خلال الأشهر الثلاثة الماضية؟",
                "Yellow fever diagnosis (3-month temporary deferral)"))
    db.execute("""INSERT INTO bb_questions
                  (isbt_product_id, parent_question_id, trigger_answer, question_text, question_text_ar,
                   answer_type, deferral_answer, deferral_type, deferral_days, deferral_reason, sort_order)
                  VALUES (?, ?, 'Yes', ?, ?, 'Yes/No', 'Yes', 'Temporary', 365, ?, 32)""",
               (wb_id, q3, "Travel to a malaria-endemic area or malaria treatment in the last 12 months?",
                "هل سافرت إلى منطقة موبوءة بالملاريا أو تلقيت علاجًا للملاريا خلال 12 شهرًا؟",
                "Malaria exposure or treatment (12-month temporary deferral)"))
    q4 = db.execute("""INSERT INTO bb_questions
                       (isbt_product_id, question_text, question_text_ar, answer_type, sort_order)
                       VALUES (?, ?, ?, 'Yes/No', 40)""",
                    (wb_id, "Are you currently taking any medications or antibiotics?",
                     "هل تتناول حاليًا أي أدوية أو مضادات حيوية؟")).lastrowid
    db.execute("""INSERT INTO bb_questions
                  (isbt_product_id, parent_question_id, trigger_answer, question_text, question_text_ar,
                   answer_type, required, sort_order)
                  VALUES (?, ?, 'Yes', ?, ?, 'Text', 0, 41)""",
               (wb_id, q4, "Medication name and last dose date", "اسم الدواء وتاريخ آخر جرعة"))
    # Starter empty blood bag item and bag definition
    bag_item = db.execute("SELECT id FROM drug_items WHERE code = 'BB-BAG-TRIPLE'").fetchone()
    if bag_item is None:
        bag_item_id = db.execute("""INSERT INTO drug_items (code, brand_name, item_type, uom, pack, price, track_expiry, active)
                                    VALUES ('BB-BAG-TRIPLE', 'Triple Blood Bag 450 mL (CPDA-1/SAGM)', 'Blood bag', 'Piece', 'Each', 0, 1, 1)""").lastrowid
    else:
        bag_item_id = bag_item["id"]
    db.execute("""INSERT OR IGNORE INTO bb_bag_types (name, bag_system, item_id, isbt_product_id, volume_ml, anticoagulant)
                  VALUES ('Triple Bag 450 mL', 'Triple', ?, ?, 450, 'CPDA-1 / SAGM')""", (bag_item_id, wb_id))


# ---------------- ISBT 128 (phase 58b) ----------------

def iso7064_check(text):
    """ISO/IEC 7064 Mod 37-2 check character of an ISBT 128 string (the DIN without '=' and flags).
    Published example: G123498654321 -> 'H'."""
    total = 0
    for ch in text.upper():
        total = ((total + ISO7064_CHARS.index(ch)) * 2) % 37
    return ISO7064_CHARS[(38 - total) % 37]


def facility_code(db):
    r = db.execute("SELECT facility_code FROM bb_settings WHERE id = 1").fetchone()
    return (r["facility_code"] if r else None) or PLACEHOLDER_FIN


def next_din(db, today=None):
    """Next donation identification number: FIN (5) + 2-digit year + 6-digit sequence (per FIN and year)."""
    fin = facility_code(db)
    prefix = fin + (today or date.today()).strftime("%y")
    from ..sites import everywhere
    with everywhere(db):  # until each facility has its own number they share the placeholder
        last = db.execute("SELECT MAX(din) FROM bb_collections WHERE din LIKE ? AND length(din) = 13",
                          (prefix + "%",)).fetchone()[0]
    seq = int(last[7:]) + 1 if last else 1
    if seq > 999999:
        raise ValueError("ISBT 128 donation numbers for this year are used up.")
    return f"{prefix}{seq:06d}"


def din_display(din):
    """Eye-readable DIN in the 4-3-3-3 grouping (the check character is shown boxed beside it)."""
    return f"{din[:4]} {din[4:7]} {din[7:10]} {din[10:]}" if din and len(din) == 13 else (din or "")


def unit_expiry(collected_at, product):
    """Expiry of a unit: collection time + the product's shelf life (days and hours), 'YYYY-MM-DD HH:MM:SS'."""
    start = datetime.strptime(collected_at[:19], "%Y-%m-%d %H:%M:%S")
    end = start + timedelta(days=product["shelf_life_days"] or 0, hours=product["shelf_life_hours"] or 0)
    return end.strftime("%Y-%m-%d %H:%M:%S")


def create_unit(db, collection, product, volume, parent_id=None, status="Quarantine", user_id=None,
                discard_reason=None):
    """Insert a blood unit (whole blood at collection, or a component at separation)."""
    unit_no = collection["din"] + product["product_code"]
    return db.execute("""INSERT INTO bb_units (unit_no, din, collection_id, donation_id, parent_unit_id, isbt_product_id,
                                              product_code, product_name, volume_ml, collected_at, expires_at, status,
                                              discarded_at, discarded_by, discard_reason, created_by)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (unit_no, collection["din"], collection["id"], collection["donation_id"], parent_id, product["id"],
                       product["product_code"], product["name"], volume, collection["started_at"],
                       unit_expiry(collection["started_at"], product), status,
                       datetime.now().strftime("%Y-%m-%d %H:%M:%S") if status == "Discarded" else None,
                       user_id if status == "Discarded" else None, discard_reason, user_id)).lastrowid


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def donor_group_text(abo, rh):
    """'O' + 'Positive' -> 'O+' (the donor record's blood group format)."""
    return f"{abo}{'+' if rh == 'Positive' else '-'}" if abo and rh else ""


def seed_tti(db):
    """Starter infection screening tests (Saudi MOH donor panel) when the list is empty."""
    if db.execute("SELECT 1 FROM bb_tti_tests LIMIT 1").fetchone() is not None:
        return
    for code, name, name_ar, method, order in SEED_TTI:
        db.execute("INSERT INTO bb_tti_tests (code, name, name_ar, method, sort_order) VALUES (?, ?, ?, ?, ?)",
                   (code, name, name_ar, method, order))
    db.commit()


def result_source(db):
    """'Laboratory' (Service Management → Laboratory → Donor Tests enters and authorises) or 'Blood Bank'."""
    r = db.execute("SELECT result_source FROM bb_settings WHERE id = 1").fetchone()
    return r["result_source"] if r and r["result_source"] in RESULT_SOURCES else "Laboratory"


def separation_deadline(collected_at, product):
    """Latest time a component may be separated ('YYYY-MM-DD HH:MM:SS'), or None when the product has no limit."""
    hours = product["separation_hours"]
    if not hours:
        return None
    start = datetime.strptime(collected_at[:19], "%Y-%m-%d %H:%M:%S")
    return (start + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


# ---------------- patient compatibility (phase 58c) ----------------

def compatible(category, pat_abo, pat_rh, unit_abo, unit_rh):
    """Can a unit of `category` (product category) be given to this patient? (ok, warning or None).
    Red cells: ABO per RED_CELL_ABO, RhD-negative patients get RhD-negative red cells; whole blood: ABO-identical
    and the same Rh rule; plasma: PLASMA_ABO; platelets and cryoprecipitate: allowed, warning if not ABO-identical."""
    if not (pat_abo and unit_abo):
        return False, None
    if category == "Whole Blood":
        ok = unit_abo == pat_abo and not (pat_rh == "Negative" and unit_rh != "Negative")
        return ok, None
    if category == "Red Cells":
        ok = unit_abo in RED_CELL_ABO[pat_abo] and not (pat_rh == "Negative" and unit_rh != "Negative")
        return ok, None
    if category == "Plasma":
        return unit_abo in PLASMA_ABO[pat_abo], None
    if category in ("Platelets", "Cryoprecipitate"):
        return True, (None if unit_abo == pat_abo else f"{category} of group {unit_abo} for a group {pat_abo} patient")
    return False, None


def bb_setting(db, col):
    r = db.execute(f"SELECT {col} FROM bb_settings WHERE id = 1").fetchone()
    return r[0] if r else None


def patient_group(db, patient_id):
    """The patient's group from authorised Blood Bank samples: {abo, rh, samples, confirmed, conflict}.
    `confirmed` = at least two separately taken samples agree (two-sample rule); `conflict` = samples disagree."""
    from ..sites import everywhere
    with everywhere(db):  # a group found at another facility counts (E2-3 rule 13)
        rows = db.execute("""SELECT abo_group, rh_d, taken_at FROM bb_patient_samples
                             WHERE patient_id = ? AND status = 'Authorised' AND abo_group IS NOT NULL
                             ORDER BY taken_at""", (patient_id,)).fetchall()
    if not rows:
        return {"abo": None, "rh": None, "samples": 0, "confirmed": False, "conflict": False}
    groups = {(r["abo_group"], r["rh_d"]) for r in rows}
    abo, rh = rows[-1]["abo_group"], rows[-1]["rh_d"]
    taken = {r["taken_at"] for r in rows}
    return {"abo": abo, "rh": rh, "samples": len(rows), "confirmed": len(groups) == 1 and len(taken) >= 2,
            "conflict": len(groups) > 1}


def selection_group(db, patient_id):
    """Group used to choose units: the patient's own, or – under the two-sample rule before confirmation – the
    'universal' choice (red cells O with the patient's Rh, plasma AB). Returns (abo, rh, universal: bool)."""
    pg = patient_group(db, patient_id)
    if not pg["abo"] or pg["conflict"]:
        return None, None, False
    if bb_setting(db, "two_sample_rule") and not pg["confirmed"]:
        return pg["abo"], pg["rh"], True
    return pg["abo"], pg["rh"], False


def unit_allowed(db, patient_id, category, unit_abo, unit_rh):
    """(ok, warning) for a unit and patient, applying the two-sample rule (unconfirmed: O red cells, AB plasma)."""
    abo, rh, universal = selection_group(db, patient_id)
    if not abo:
        return False, None
    if universal:
        if category in ("Red Cells", "Whole Blood"):
            return (category == "Red Cells" and unit_abo == "O" and not (rh == "Negative" and unit_rh != "Negative")), None
        if category == "Plasma":
            return unit_abo == "AB", None
    return compatible(category, abo, rh, unit_abo, unit_rh)


def release_expired_reservations(db):
    """Units reserved on a sample that is no longer valid go back to stock (cross-match cancelled)."""
    hours = bb_setting(db, "sample_valid_hours") or 72
    rows = db.execute("""SELECT x.id, x.unit_id FROM bb_crossmatches x JOIN bb_patient_samples s ON s.id = x.sample_id
                         WHERE x.status IN ('Pending', 'Entered', 'Authorised')
                           AND datetime(s.taken_at, ?) < datetime('now', 'localtime')
                           AND (SELECT status FROM bb_units WHERE id = x.unit_id) = 'Reserved'""",
                      (f"+{int(hours)} hours",)).fetchall()
    for r in rows:
        db.execute("UPDATE bb_crossmatches SET status = 'Cancelled', note = 'Sample expired' WHERE id = ?", (r["id"],))
        db.execute("UPDATE bb_units SET status = 'Available' WHERE id = ? AND status = 'Reserved'", (r["unit_id"],))
    return len(rows)
