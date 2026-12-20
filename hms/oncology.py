"""Oncology (ONC): episodes and staging, regimen library, chemotherapy cycle orders with dose calculation, pharmacist
independent double check, two-nurse administration, oral chemotherapy, toxicity and response.

Saudi / international practice (see IMPLEMENTATION_PLAN.md, ONC): CBAHI National Standards for Oncology Centers and
hospital standards MM.28 (hazardous drugs) / MM.31.7 (independent double check of high-alert medicines), ASCO–ONS
Antineoplastic Therapy Administration Safety Standards (regimen-based orders, BSA, labs before each cycle, cumulative
dose tracking, independent verification at order and at the bedside by two licensed staff), ISMP (vinca alkaloids never
intrathecal), CTCAE v5 grading, RECIST 1.1 response.

Each cycle's drugs are written as medication orders on the patient's open visit / admission (`emr.insert_medication`), so
the existing pharmacy dispenses and bills them; the oncology pharmacist's independent check marks them verified.
"""
import math
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("onc", __name__, url_prefix="/oncology")

INTENTS = ["Curative", "Adjuvant", "Neoadjuvant", "Palliative"]
EPISODE_STATUSES = ["Active", "Surveillance", "Completed", "Deceased"]
STAGE_BASIS = ["Clinical (cTNM)", "Pathological (pTNM)"]
STAGE_GROUPS = ["0", "I", "IA", "IB", "II", "IIA", "IIB", "III", "IIIA", "IIIB", "IIIC", "IV", "IVA", "IVB", "Not applicable"]
ECOG = ["0", "1", "2", "3", "4"]
ROLES = ["Chemotherapy", "Premedication", "Supportive"]
BASES = ["mg/m²", "mg/kg", "AUC", "mg", "units/m²", "units"]
ROUTES = ["IV", "PO", "SC", "IM", "IT"]
EMETO = ["High", "Moderate", "Low", "Minimal"]
VINCA = ("vincristine", "vinblastine", "vinorelbine", "vindesine")
CYCLE_STATUSES = ["Ordered", "Verified", "Given", "Delayed", "Cancelled"]
CTCAE_TERMS = ["Neutrophil count decreased", "Febrile neutropenia", "Anaemia", "Platelet count decreased", "Nausea",
               "Vomiting", "Diarrhoea", "Oral mucositis", "Peripheral sensory neuropathy", "Fatigue",
               "Palmar-plantar erythrodysaesthesia (hand-foot)", "Infusion related reaction", "Alopecia", "Other"]
GRADES = ["1", "2", "3", "4", "5"]
RESPONSES = ["Complete response (CR)", "Partial response (PR)", "Stable disease (SD)", "Progressive disease (PD)",
             "Not evaluable"]
EDUCATION = ["How and when to take the medicine", "Missed or vomited dose", "Side effects and when to call the hospital",
             "Safe handling at home (gloves, keep away from children and pregnant women)",
             "Storage and safe disposal of unused tablets"]
LAB_HOURS = 72          # labs before a cycle (ASCO–ONS: organ-function labs before each cycle)
VERIFY_TOLERANCE = 0.05  # pharmacist's independent recalculation within 5 %
CARBO_CRCL_CAP = 125     # Calvert: GFR capped at 125 mL/min (FDA)

# (code, name, cancer type, cycle days, cycles, emetogenic, [(role, generic, dose, basis, route, days, frequency,
#   infusion min, diluent, max dose, cumulative limit, cumulative basis 'per m2' / 'total', vesicant)])
SEED_REGIMENS = [
    ("AC", "AC – doxorubicin + cyclophosphamide", "Breast", 21, 4, "High", [
        ("Premedication", "Ondansetron", 8, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Premedication", "Dexamethasone", 12, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Chemotherapy", "Doxorubicin", 60, "mg/m²", "IV", "1", "Once", 15, "Sodium chloride 0.9% 100 mL", None, 450, "per m2", 1),
        ("Chemotherapy", "Cyclophosphamide", 600, "mg/m²", "IV", "1", "Once", 60, "Sodium chloride 0.9% 250 mL", None, None, None, 0)]),
    ("PACW", "Paclitaxel weekly", "Breast", 7, 12, "Low", [
        ("Premedication", "Dexamethasone", 10, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Premedication", "Diphenhydramine", 25, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Chemotherapy", "Paclitaxel", 80, "mg/m²", "IV", "1", "Once", 60, "Sodium chloride 0.9% 250 mL (non-PVC, 0.22 µm filter)", None, None, None, 0)]),
    ("FOLFOX6M", "mFOLFOX6", "Colorectal", 14, 12, "Moderate", [
        ("Premedication", "Ondansetron", 8, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Chemotherapy", "Oxaliplatin", 85, "mg/m²", "IV", "1", "Once", 120, "Dextrose 5% 500 mL", None, None, None, 0),
        ("Chemotherapy", "Leucovorin", 400, "mg/m²", "IV", "1", "Once", 120, "Dextrose 5% 250 mL", None, None, None, 0),
        ("Chemotherapy", "Fluorouracil", 400, "mg/m²", "IV", "1", "Bolus", 5, None, None, None, None, 0),
        ("Chemotherapy", "Fluorouracil", 2400, "mg/m²", "IV", "1", "Infusion over 46 h", 2760, "Pump (elastomeric)", None, None, None, 0)]),
    ("CAPOX", "CAPOX – oxaliplatin + capecitabine", "Colorectal", 21, 8, "Moderate", [
        ("Premedication", "Ondansetron", 8, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Chemotherapy", "Oxaliplatin", 130, "mg/m²", "IV", "1", "Once", 120, "Dextrose 5% 500 mL", None, None, None, 0),
        ("Chemotherapy", "Capecitabine", 1000, "mg/m²", "PO", "1-14", "BD", None, None, None, None, None, 0)]),
    ("CARBOPAC", "Carboplatin + paclitaxel", "Lung / ovary", 21, 6, "High", [
        ("Premedication", "Dexamethasone", 20, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Premedication", "Ondansetron", 8, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Chemotherapy", "Paclitaxel", 175, "mg/m²", "IV", "1", "Once", 180, "Sodium chloride 0.9% 500 mL (non-PVC, 0.22 µm filter)", None, None, None, 0),
        ("Chemotherapy", "Carboplatin", 5, "AUC", "IV", "1", "Once", 60, "Dextrose 5% 250 mL", None, None, None, 0)]),
    ("RCHOP", "R-CHOP", "Lymphoma", 21, 6, "High", [
        ("Premedication", "Paracetamol", 1000, "mg", "PO", "1", "Once", None, None, None, None, None, 0),
        ("Premedication", "Diphenhydramine", 25, "mg", "IV", "1", "Once", 15, "Sodium chloride 0.9% 50 mL", None, None, None, 0),
        ("Chemotherapy", "Rituximab", 375, "mg/m²", "IV", "1", "Once", 240, "Sodium chloride 0.9% 500 mL", None, None, None, 0),
        ("Chemotherapy", "Cyclophosphamide", 750, "mg/m²", "IV", "1", "Once", 60, "Sodium chloride 0.9% 250 mL", None, None, None, 0),
        ("Chemotherapy", "Doxorubicin", 50, "mg/m²", "IV", "1", "Once", 15, "Sodium chloride 0.9% 100 mL", None, 450, "per m2", 1),
        ("Chemotherapy", "Vincristine", 1.4, "mg/m²", "IV", "1", "Once", 10, "Sodium chloride 0.9% 50 mL minibag – FOR IV USE ONLY", 2, None, None, 1),
        ("Chemotherapy", "Prednisolone", 100, "mg", "PO", "1-5", "Daily", None, None, None, None, None, 0)]),
    ("CAPE", "Capecitabine (oral)", "Breast / colorectal", 21, 8, "Low", [
        ("Chemotherapy", "Capecitabine", 1250, "mg/m²", "PO", "1-14", "BD", None, None, None, None, None, 0)]),
    ("IMAT", "Imatinib (oral)", "CML / GIST", 28, 12, "Minimal", [
        ("Chemotherapy", "Imatinib", 400, "mg", "PO", "1-28", "Daily", None, None, None, None, None, 0)])]
SEED_CRITERIA = {"default": (1.5, 100, None, 30)}   # ANC ×10⁹/L, platelets ×10⁹/L, CrCl mL/min, bilirubin µmol/L
SEED_HAZARDOUS = ["Doxorubicin", "Epirubicin", "Cyclophosphamide", "Paclitaxel", "Docetaxel", "Oxaliplatin", "Cisplatin",
                  "Carboplatin", "Fluorouracil", "Capecitabine", "Vincristine", "Vinblastine", "Vinorelbine", "Imatinib",
                  "Methotrexate", "Gemcitabine", "Etoposide", "Ifosfamide", "Bleomycin", "Cytarabine", "Tamoxifen",
                  "Letrozole", "Anastrozole", "Azathioprine", "Mycophenolate"]


def seed_oncology(db):
    """Starter regimen library (while empty) and the NIOSH hazardous flag on matching generics (once per generic)."""
    if not db.execute("SELECT 1 FROM onc_regimens LIMIT 1").fetchone():
        anc, plt, crcl, bili = SEED_CRITERIA["default"]
        for code, name, ctype, days, cycles, emeto, drugs in SEED_REGIMENS:
            rid = db.execute("""INSERT INTO onc_regimens (code, name, cancer_type, cycle_days, cycles, emetogenic, min_anc,
                                    min_platelets, min_crcl, max_bilirubin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (code, name, ctype, days, cycles, emeto, anc, plt, crcl, bili)).lastrowid
            for i, d in enumerate(drugs):
                role, gen, dose, basis, route, dd, freq, inf, dil, mx, cum, cumb, ves = d
                gid = db.execute("SELECT id FROM drug_generics WHERE name = ? COLLATE NOCASE", (gen,)).fetchone()
                db.execute("""INSERT INTO onc_regimen_drugs (regimen_id, role, generic_name, generic_id, dose, basis, route, days,
                                  frequency, infusion_min, diluent, max_dose, cumulative_limit, cumulative_basis, vesicant, sort_order)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (rid, role, gen, gid["id"] if gid else None, dose, basis, route, dd, freq, inf, dil, mx, cum, cumb, ves, i))
    for name in SEED_HAZARDOUS:
        db.execute("UPDATE drug_generics SET hazardous = 1 WHERE name = ? COLLATE NOCASE AND hazardous IS NULL", (name,))


# ---------------- calculations ----------------

def bsa_mosteller(height_cm, weight_kg):
    return round(math.sqrt(height_cm * weight_kg / 3600), 2)


def crcl_cockcroft(age, weight_kg, scr_umol, female):
    """Cockcroft–Gault (mL/min) with serum creatinine in µmol/L (SI units used by Saudi labs)."""
    if not (age and weight_kg and scr_umol):
        return None
    v = (140 - age) * weight_kg * 1.23 / scr_umol
    return round(v * (0.85 if female else 1), 1)


def parse_days(text):
    """'1', '1,8,15', '1-14' → [1, 8, 15] / [1 … 14]."""
    out = set()
    for part in (text or "1").replace(" ", "").split(","):
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        elif part:
            out.add(int(part))
    return sorted(out)


def round_dose(mg, route):
    """Oral doses to the nearest 50 mg (tablet strengths) when ≥ 100 mg; parenteral: 1 mg ≥ 10 mg, else 0.1 mg."""
    if route == "PO" and mg >= 100:
        return float(int(mg / 50 + 0.5) * 50)
    return float(round(mg)) if mg >= 10 else round(mg, 1)


def calc_dose(d, bsa, weight, crcl, pct):
    """(dose, unit, capped?) for a regimen drug line at this cycle's BSA / weight / CrCl and dose percentage."""
    basis, dose = d["basis"], d["dose"]
    if basis in ("mg/m²", "units/m²"):
        v, unit = dose * bsa, "mg" if basis == "mg/m²" else "units"
    elif basis == "mg/kg":
        v, unit = dose * weight, "mg"
    elif basis == "AUC":
        if crcl is None:
            raise RuleError(f"{d['generic_name']}: carboplatin by AUC needs the serum creatinine (Calvert formula).")
        v, unit = dose * (min(crcl, CARBO_CRCL_CAP) + 25), "mg"
    else:
        v, unit = dose, ("units" if basis == "units" else "mg")
    if d["role"] == "Chemotherapy":
        v = v * pct / 100
    v = round_dose(v, d["route"])
    capped = bool(d["max_dose"] and v > d["max_dose"])
    return (float(d["max_dose"]) if capped else v), unit, capped


def cumulative(db, patient_id, generic_name, exclude_cycle=None):
    """(total amount, total per m²) already ordered for the patient (cycles not cancelled / delayed)."""
    rows = db.execute("""SELECT cd.final_dose, c.bsa FROM onc_cycle_drugs cd JOIN onc_cycles c ON c.id = cd.cycle_id
                         JOIN onc_plans p ON p.id = c.plan_id JOIN onc_episodes e ON e.id = p.episode_id
                         WHERE e.patient_id = ? AND cd.generic_name = ? COLLATE NOCASE AND c.status NOT IN ('Cancelled', 'Delayed')
                           AND c.id != ?""", (patient_id, generic_name, exclude_cycle or 0)).fetchall()
    total = sum(r["final_dose"] or 0 for r in rows)
    per_m2 = sum((r["final_dose"] or 0) / r["bsa"] for r in rows if r["bsa"])
    return round(total, 1), round(per_m2, 1)


def lab_problems(reg, labs):
    """Regimen criteria not met by this cycle's labs."""
    out_ = []
    if reg["min_anc"] is not None and (labs.get("anc") is None or labs["anc"] < reg["min_anc"]):
        out_.append(f"ANC below {reg['min_anc']} ×10⁹/L")
    if reg["min_platelets"] is not None and (labs.get("platelets") is None or labs["platelets"] < reg["min_platelets"]):
        out_.append(f"platelets below {reg['min_platelets']} ×10⁹/L")
    if reg["min_crcl"] is not None and (labs.get("crcl") is None or labs["crcl"] < reg["min_crcl"]):
        out_.append(f"creatinine clearance below {reg['min_crcl']} mL/min")
    if reg["max_bilirubin"] is not None and labs.get("bilirubin") is not None and labs["bilirubin"] > reg["max_bilirubin"]:
        out_.append(f"bilirubin above {reg['max_bilirubin']} µmol/L")
    return out_


def regimen_drug_problem(role, generic, route):
    if route == "IT" and any(v in (generic or "").lower() for v in VINCA):
        return "Vinca alkaloids are fatal intrathecally: they can never be ordered by the IT route."
    return None


# ---------------- data helpers ----------------

EPISODE_SQL = """SELECT e.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth FROM onc_episodes e
                 JOIN patients p ON p.id = e.patient_id WHERE p.deleted = 0"""


def _episode(db, eid):
    e = db.execute(f"{EPISODE_SQL} AND e.id = ?", (eid,)).fetchone()
    if e is None:
        abort(404)
    return e


def _cycle(db, cid):
    c = db.execute("""SELECT c.*, p.episode_id, p.regimen_id, p.regimen_name, e.patient_id FROM onc_cycles c
                      JOIN onc_plans p ON p.id = c.plan_id JOIN onc_episodes e ON e.id = p.episode_id WHERE c.id = ?""",
                   (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


def age_years(dob, on=None):
    try:
        b = date.fromisoformat(dob[:10])
    except (TypeError, ValueError):
        return None
    on = on or date.today()
    return on.year - b.year - ((on.month, on.day) < (b.month, b.day))


def open_encounters(db, pid):
    """Visits a cycle can be ordered on: open OP / ER visits, or the current admission's visit."""
    return db.execute("""SELECT e.*, d.full_name AS doctor_name FROM encounters e LEFT JOIN doctors d ON d.id = e.doctor_id
                         WHERE e.patient_id = ? AND e.status = 'Open' ORDER BY e.id DESC""", (pid,)).fetchall()


def cycle_drugs(db, cid):
    rows = db.execute("SELECT * FROM onc_cycle_drugs WHERE cycle_id = ? ORDER BY sort_order, id", (cid,)).fetchall()
    out_ = []
    for d in rows:
        admins = db.execute("""SELECT a.*, u.full_name AS by_name, s.full_name AS second_name FROM onc_admins a
                               LEFT JOIN users u ON u.id = a.given_by LEFT JOIN users s ON s.id = a.second_by
                               WHERE a.cycle_drug_id = ? ORDER BY a.day_no""", (d["id"],)).fetchall()
        days = parse_days(d["days"])
        done = {a["day_no"] for a in admins}
        out_.append({"d": d, "admins": admins, "days": days,
                     "pending": [x for x in days if x not in done] if d["route"] != "PO" else []})
    return out_


def plan_of(db, episode_id):
    return db.execute("""SELECT p.*, r.code AS regimen_code FROM onc_plans p JOIN onc_regimens r ON r.id = p.regimen_id
                         WHERE p.episode_id = ? ORDER BY p.id DESC""", (episode_id,)).fetchall()


# ---------------- episodes ----------------

@bp.route("/")
@requires("oncology", "view")
def index():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    status = request.args.get("status") or "Active"
    params, where = [], ""
    if status in EPISODE_STATUSES:
        where, params = " AND e.status = ?", [status]
    if q:
        where += " AND (p.mrn = ? OR p.full_name LIKE ?)"
        params += [q, f"%{q}%"]
    rows = db.execute(f"{EPISODE_SQL}{where} ORDER BY e.id DESC LIMIT 300", params).fetchall()
    due = db.execute("""SELECT c.*, p.regimen_name, e.id AS episode_id, pt.full_name AS patient_name, pt.mrn FROM onc_cycles c
                        JOIN onc_plans p ON p.id = c.plan_id JOIN onc_episodes e ON e.id = p.episode_id
                        JOIN patients pt ON pt.id = e.patient_id
                        WHERE c.status IN ('Ordered', 'Verified') AND pt.deleted = 0 ORDER BY c.ordered_at""").fetchall()
    return render_template("oncology/index.html", rows=rows, q=q, status=status, statuses=EPISODE_STATUSES, due=due)


@bp.route("/new", methods=("GET", "POST"))
@requires("oncology", "create")
def create():
    db = get_db()
    if request.method == "POST":
        f = request.form
        p = db.execute("SELECT * FROM patients WHERE mrn = ? AND deleted = 0", ((f.get("mrn") or "").strip(),)).fetchone()
        site = (f.get("primary_site") or "").strip()[:150]
        if p is None:
            flash("No patient with this MRN.", "error")
        elif not site:
            flash("Enter the primary site.", "error")
        elif f.get("intent") not in INTENTS:
            flash("Choose the treatment intent.", "error")
        else:
            cc = db.execute("""SELECT k.*, c.diagnosis FROM path_cancer_cases k JOIN path_cases c ON c.id = k.case_id
                               WHERE k.id = ? AND k.patient_id = ?""", (f.get("cancer_case_id", type=int), p["id"])).fetchone()
            eid = db.execute("""INSERT INTO onc_episodes (patient_id, cancer_case_id, primary_site, histology, icdo_topography,
                                    icdo_morphology, intent, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (p["id"], cc["id"] if cc else None, site,
                              (f.get("histology") or (cc["diagnosis"] if cc else "") or "").strip()[:300] or None,
                              cc["topography"] if cc else (f.get("icdo_topography") or "").strip().upper()[:6] or None,
                              cc["morphology"] if cc else (f.get("icdo_morphology") or "").strip()[:6] or None,
                              f.get("intent"), g.user["id"])).lastrowid
            audit("create", "onc_episode", eid)
            db.commit()
            flash("Oncology episode opened.", "success")
            return redirect(url_for("onc.view", eid=eid))
        return redirect(url_for("onc.create", mrn=f.get("mrn")))
    mrn = (request.args.get("mrn") or "").strip()
    p = db.execute("SELECT * FROM patients WHERE mrn = ? AND deleted = 0", (mrn,)).fetchone() if mrn else None
    cancers = db.execute("""SELECT k.*, c.case_no, c.diagnosis FROM path_cancer_cases k JOIN path_cases c ON c.id = k.case_id
                            WHERE k.patient_id = ? ORDER BY k.id DESC""", (p["id"],)).fetchall() if p else []
    return render_template("oncology/new.html", mrn=mrn, p=p, cancers=cancers, intents=INTENTS)


@bp.route("/<int:eid>")
@requires("oncology", "view")
def view(eid):
    db = get_db()
    e = _episode(db, eid)
    plans = plan_of(db, eid)
    cycles = db.execute("""SELECT c.*, u.full_name AS ordered_by_name, v.full_name AS verified_by_name FROM onc_cycles c
                           JOIN onc_plans p ON p.id = c.plan_id LEFT JOIN users u ON u.id = c.ordered_by
                           LEFT JOIN users v ON v.id = c.verified_by WHERE p.episode_id = ? ORDER BY c.id DESC""", (eid,)).fetchall()
    tox = db.execute("""SELECT t.*, u.full_name AS by_name FROM onc_toxicities t LEFT JOIN users u ON u.id = t.recorded_by
                        WHERE t.episode_id = ? ORDER BY t.id DESC""", (eid,)).fetchall()
    resp = db.execute("SELECT * FROM onc_responses WHERE episode_id = ? ORDER BY assessed_on DESC", (eid,)).fetchall()
    adherence = db.execute("""SELECT a.*, u.full_name AS by_name FROM onc_adherence a LEFT JOIN users u ON u.id = a.checked_by
                              WHERE a.episode_id = ? ORDER BY a.id DESC""", (eid,)).fetchall()
    educated = db.execute("SELECT * FROM onc_education WHERE episode_id = ? ORDER BY id DESC LIMIT 1", (eid,)).fetchone()
    cums = {}
    for r in db.execute("""SELECT DISTINCT rd.generic_name, rd.cumulative_limit, rd.cumulative_basis FROM onc_plans p
                           JOIN onc_regimen_drugs rd ON rd.regimen_id = p.regimen_id
                           WHERE p.episode_id = ? AND rd.cumulative_limit IS NOT NULL""", (eid,)):
        total, per_m2 = cumulative(db, e["patient_id"], r["generic_name"])
        cums[r["generic_name"]] = {"value": per_m2 if r["cumulative_basis"] == "per m2" else total, "limit": r["cumulative_limit"],
                                   "unit": "mg/m²" if r["cumulative_basis"] == "per m2" else ""}
    return render_template("oncology/view.html", e=e, plans=plans, cycles=cycles, tox=tox, resp=resp, adherence=adherence,
                           educated=educated, cums=cums, intents=INTENTS, statuses=EPISODE_STATUSES, basis=STAGE_BASIS,
                           groups=STAGE_GROUPS, ecog=ECOG, terms=CTCAE_TERMS, grades=GRADES, responses=RESPONSES,
                           education=EDUCATION, today_iso=date.today().isoformat(),
                           regimens=db.execute("SELECT * FROM onc_regimens WHERE active = 1 ORDER BY name").fetchall())


@bp.route("/<int:eid>/staging", methods=("POST",))
@requires("oncology", "edit")
def staging(eid):
    db = get_db()
    _episode(db, eid)
    f = request.form
    status = f.get("status") if f.get("status") in EPISODE_STATUSES else "Active"
    db.execute("""UPDATE onc_episodes SET stage_basis = ?, t_stage = ?, n_stage = ?, m_stage = ?, stage_group = ?, ecog = ?,
                  intent = ?, mdt_decision = ?, status = ?, closed_at = CASE WHEN ? = 'Active' THEN NULL ELSE COALESCE(closed_at, datetime('now', 'localtime')) END
                  WHERE id = ?""",
               (f.get("stage_basis") if f.get("stage_basis") in STAGE_BASIS else None, (f.get("t_stage") or "").strip()[:10] or None,
                (f.get("n_stage") or "").strip()[:10] or None, (f.get("m_stage") or "").strip()[:10] or None,
                f.get("stage_group") if f.get("stage_group") in STAGE_GROUPS else None, f.get("ecog") if f.get("ecog") in ECOG else None,
                f.get("intent") if f.get("intent") in INTENTS else None, (f.get("mdt_decision") or "").strip()[:1000] or None,
                status, status, eid))
    audit("update", "onc_episode", eid)
    db.commit()
    flash("Staging saved.", "success")
    return redirect(url_for("onc.view", eid=eid))


@bp.route("/<int:eid>/plan", methods=("POST",))
@requires("oncology", "create")
def plan(eid):
    """Start a regimen for the episode (one active plan at a time)."""
    db = get_db()
    e = _episode(db, eid)
    reg = db.execute("SELECT * FROM onc_regimens WHERE id = ? AND active = 1", (request.form.get("regimen_id", type=int),)).fetchone()
    if e["status"] != "Active":
        flash("The episode is not active.", "error")
    elif reg is None:
        flash("Choose the regimen.", "error")
    elif db.execute("SELECT 1 FROM onc_plans WHERE episode_id = ? AND status = 'Active'", (eid,)).fetchone():
        flash("Stop the current regimen before starting another.", "error")
    else:
        cycles = request.form.get("cycles", type=int) or reg["cycles"]
        pid = db.execute("""INSERT INTO onc_plans (episode_id, regimen_id, regimen_name, cycles_planned, created_by)
                            VALUES (?, ?, ?, ?, ?)""", (eid, reg["id"], reg["name"], max(1, min(cycles, 60)), g.user["id"])).lastrowid
        audit("create", "onc_plan", pid, reg["code"])
        db.commit()
        flash(f"Regimen {reg['name']} started.", "success")
    return redirect(url_for("onc.view", eid=eid))


@bp.route("/plan/<int:pid>/stop", methods=("POST",))
@requires("oncology", "edit")
def stop_plan(pid):
    db = get_db()
    p = db.execute("SELECT * FROM onc_plans WHERE id = ?", (pid,)).fetchone()
    if p is None:
        abort(404)
    reason = (request.form.get("reason") or "").strip()[:300]
    if not reason:
        flash("Enter the reason for stopping the regimen.", "error")
    else:
        db.execute("UPDATE onc_plans SET status = 'Stopped', stop_reason = ?, stopped_at = datetime('now', 'localtime') WHERE id = ?",
                   (reason, pid))
        audit("stop", "onc_plan", pid, reason)
        db.commit()
        flash("Regimen stopped.", "success")
    return redirect(url_for("onc.view", eid=p["episode_id"]))


# ---------------- cycle order ----------------

def _num(f, k):
    try:
        v = f.get(k)
        return float(v) if v not in (None, "") else None
    except ValueError:
        raise RuleError("Enter numbers in the measurements and labs.")


@bp.route("/plan/<int:pid>/cycle", methods=("GET", "POST"))
@requires("oncology", "create")
def order_cycle(pid):
    """Order the next cycle: measurements → BSA / CrCl → doses (modification, cap, cumulative limit), labs gate, consent;
    the drugs become medication orders on the chosen open visit."""
    db = get_db()
    p = db.execute("SELECT * FROM onc_plans WHERE id = ?", (pid,)).fetchone()
    if p is None:
        abort(404)
    e = _episode(db, p["episode_id"])
    reg = db.execute("SELECT * FROM onc_regimens WHERE id = ?", (p["regimen_id"],)).fetchone()
    drugs = db.execute("SELECT * FROM onc_regimen_drugs WHERE regimen_id = ? ORDER BY sort_order, id", (reg["id"],)).fetchall()
    done = db.execute("SELECT COUNT(*) FROM onc_cycles WHERE plan_id = ? AND status NOT IN ('Cancelled', 'Delayed')", (pid,)).fetchone()[0]
    encs = open_encounters(db, e["patient_id"])
    back = url_for("onc.order_cycle", pid=pid)
    if request.method == "POST":
        f = request.form
        if p["status"] != "Active":
            raise RuleError("The regimen is not active.", back=url_for("onc.view", eid=e["id"]))
        if done >= p["cycles_planned"]:
            raise RuleError("All planned cycles are ordered.", back=url_for("onc.view", eid=e["id"]))
        if db.execute("SELECT 1 FROM onc_cycles WHERE plan_id = ? AND status IN ('Ordered', 'Verified')", (pid,)).fetchone():
            raise RuleError("The previous cycle is not given yet.", back=back)
        enc = next((x for x in encs if x["id"] == f.get("encounter_id", type=int)), None)
        if enc is None:
            raise RuleError("Choose the patient's open visit or admission for the cycle.", back=back)
        h, w = _num(f, "height_cm"), _num(f, "weight_kg")
        if not (h and 40 <= h <= 230 and w and 2 <= w <= 300):
            raise RuleError("Enter today's height (cm) and weight (kg).", back=back)
        labs = {k: _num(f, k) for k in ("anc", "platelets", "bilirubin", "scr")}
        lab_date = (f.get("lab_date") or "")[:16].replace("T", " ")
        try:
            lab_dt = datetime.strptime(lab_date, "%Y-%m-%d %H:%M")
        except ValueError:
            raise RuleError("Enter the date and time of the pre-treatment labs.", back=back)
        if lab_dt > datetime.now() + timedelta(minutes=5):
            raise RuleError("The lab date cannot be in the future.", back=back)
        pct = _num(f, "dose_pct") or 100
        mod_reason = (f.get("mod_reason") or "").strip()[:300]
        if not 25 <= pct <= 100:
            raise RuleError("The dose percentage must be from 25 to 100.", back=back)
        if pct != 100 and not mod_reason:
            raise RuleError("Enter the reason for the dose modification.", back=back)
        if not f.get("consent"):
            raise RuleError("Confirm that the chemotherapy consent is signed.", back=back)
        age = age_years(e["date_of_birth"])
        crcl = crcl_cockcroft(age, w, labs["scr"], (e["gender"] or "").lower().startswith("f"))
        labs["crcl"] = crcl
        bsa = bsa_mosteller(h, w)
        override = (f.get("override_reason") or "").strip()[:300]
        problems = []
        if lab_dt < datetime.now() - timedelta(hours=LAB_HOURS):
            problems.append(f"labs older than {LAB_HOURS} hours")
        problems += lab_problems(reg, labs)
        if problems and not override:
            raise RuleError(f"Not ready to treat: {'; '.join(problems)}. Delay the cycle, or enter the reason to treat anyway.",
                            back=back)
        # earlier cycles of this regimen are superseded: their medication orders stop (no false duplicate-therapy alerts)
        db.execute("""UPDATE medications SET status = 'Stopped', stop_reason = 'Superseded by the next chemotherapy cycle',
                      stopped_at = datetime('now', 'localtime'), stopped_by = ? WHERE status = 'Active' AND id IN (
                      SELECT cd.medication_id FROM onc_cycle_drugs cd JOIN onc_cycles c ON c.id = cd.cycle_id WHERE c.plan_id = ?)""",
                   (g.user["id"], pid))
        from .allergies import describe, matches
        from . import interactions as ix
        allergy_reason = (f.get("allergy_reason") or "").strip()[:300]
        interaction_reason = (f.get("interaction_reason") or "").strip()[:300]
        lines = []
        for d in drugs:
            gid = d["generic_id"] or (db.execute("SELECT id FROM drug_generics WHERE name = ? COLLATE NOCASE",
                                                 (d["generic_name"],)).fetchone() or {"id": None})["id"]
            found = matches(db, e["patient_id"], gid, None if gid else d["generic_name"])
            if found and not allergy_reason:
                raise RuleError(f"Allergy alert – {d['generic_name']} matches: {'; '.join(describe(a) for a in found)}. "
                                "Give the allergy reason to order it anyway.", back=back)
            alerts = [a for a in ix.check(db, e["patient_id"], gid, None if gid else d["generic_name"]) if a["reason"]]
            if alerts and not interaction_reason:
                raise RuleError(f"{d['generic_name']}: {' '.join(a['text'] for a in alerts)} Give the interaction reason to order it anyway.",
                                back=back)
            if d["route"] == "PO" and not db.execute("SELECT 1 FROM onc_education WHERE episode_id = ?", (e["id"],)).fetchone():
                raise RuleError("Oral chemotherapy: record the patient education checklist first.", back=url_for("onc.view", eid=e["id"]) + "#oral")
            dose, unit, capped = calc_dose(d, bsa, w, crcl, pct)
            if d["cumulative_limit"]:
                total, per_m2 = cumulative(db, e["patient_id"], d["generic_name"])
                after = (per_m2 + dose / bsa) if d["cumulative_basis"] == "per m2" else (total + dose)
                if after > d["cumulative_limit"] and not f.get("cum_override"):
                    raise RuleError(f"{d['generic_name']}: lifetime cumulative dose would be {round(after)} – above the limit of "
                                    f"{d['cumulative_limit']}. Tick the cumulative override (with the reason) to continue.", back=back)
            lines.append((d, dose, unit, capped, gid, found, alerts))
        if f.get("cum_override") and not override:
            raise RuleError("Enter the reason for treating past the cumulative limit.", back=back)
        no = done + 1
        cid = db.execute("""INSERT INTO onc_cycles (plan_id, cycle_no, encounter_id, height_cm, weight_kg, bsa, scr, crcl, age,
                                anc, platelets, bilirubin, lab_date, dose_pct, mod_reason, override_reason, consent_ok, ordered_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)""",
                         (pid, no, enc["id"], h, w, bsa, labs["scr"], crcl, age, labs["anc"], labs["platelets"], labs["bilirubin"],
                          lab_date, pct, mod_reason or None, override or None, g.user["id"])).lastrowid
        from .emr import insert_medication
        from .allergies import record_overrides
        for i, (d, dose, unit, capped, gid, found, alerts) in enumerate(lines):
            days = parse_days(d["days"])
            note = (f"Oncology {p['regimen_name']} cycle {no}, day(s) {d['days']}"
                    + (f"; {d['diluent']}" if d["diluent"] else "") + (f"; over {d['infusion_min']} min" if d["infusion_min"] else "")
                    + ("; HAZARDOUS – handle with care" if d["role"] == "Chemotherapy" else "")
                    + ("; VESICANT" if d["vesicant"] else "") + ("; capped at the maximum dose" if capped else ""))
            mid = insert_medication(db, e["patient_id"], enc, {
                "drug": d["generic_name"], "dose": f"{dose:g} {unit}", "route": d["route"], "frequency": d["frequency"] or "Once",
                "duration": f"{len(days)} day{'s' if len(days) != 1 else ''}", "instructions": note, "generic_id": gid})
            if found:
                record_overrides(db, e["patient_id"], found, "Prescribe", d["generic_name"], allergy_reason, medication_id=mid)
            if alerts:
                ix.record_overrides(db, e["patient_id"], alerts, d["generic_name"], interaction_reason, mid)
            db.execute("""INSERT INTO onc_cycle_drugs (cycle_id, regimen_drug_id, role, generic_name, generic_id, route, days, frequency,
                              calc_dose, final_dose, unit, capped, vesicant, medication_id, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (cid, d["id"], d["role"], d["generic_name"], gid, d["route"], d["days"], d["frequency"],
                        dose, dose, unit, 1 if capped else 0, d["vesicant"], mid, i))
        audit("order_cycle", "onc_cycle", cid, f"{p['regimen_name']} C{no}")
        db.commit()
        flash(f"Cycle {no} ordered: waiting for the pharmacist's independent check.", "success")
        return redirect(url_for("onc.cycle", cid=cid))
    last = db.execute("""SELECT c.* FROM onc_cycles c JOIN onc_plans p ON p.id = c.plan_id JOIN onc_episodes e ON e.id = p.episode_id
                         WHERE e.patient_id = ? ORDER BY c.id DESC LIMIT 1""", (e["patient_id"],)).fetchone()
    return render_template("oncology/order.html", p=p, e=e, reg=reg, drugs=drugs, encs=encs, next_no=done + 1, last=last,
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


@bp.route("/plan/<int:pid>/delay", methods=("POST",))
@requires("oncology", "create")
def delay(pid):
    db = get_db()
    p = db.execute("SELECT * FROM onc_plans WHERE id = ?", (pid,)).fetchone()
    if p is None:
        abort(404)
    reason = (request.form.get("reason") or "").strip()[:300]
    if not reason:
        flash("Enter the reason for the delay.", "error")
    else:
        done = db.execute("SELECT COUNT(*) FROM onc_cycles WHERE plan_id = ? AND status NOT IN ('Cancelled', 'Delayed')", (pid,)).fetchone()[0]
        cid = db.execute("""INSERT INTO onc_cycles (plan_id, cycle_no, status, override_reason, ordered_by) VALUES (?, ?, 'Delayed', ?, ?)""",
                         (pid, done + 1, reason, g.user["id"])).lastrowid
        audit("delay", "onc_cycle", cid, reason)
        db.commit()
        flash("Cycle delay recorded.", "success")
    return redirect(url_for("onc.view", eid=p["episode_id"]))


@bp.route("/cycle/<int:cid>")
@requires("oncology", "view")
def cycle(cid):
    db = get_db()
    c = _cycle(db, cid)
    e = _episode(db, c["episode_id"])
    users = db.execute("SELECT id, full_name FROM users WHERE active = 1 AND id != ? ORDER BY full_name", (g.user["id"],)).fetchall()
    return render_template("oncology/cycle.html", c=c, e=e, drugs=cycle_drugs(db, cid), users=users)


@bp.route("/cycle/<int:cid>/verify", methods=("POST",))
@requires("oncology", "verify")
def verify(cid):
    """Pharmacist's independent double check: BSA and each chemotherapy dose recalculated without seeing the order's
    figures must be within 5 %; the pharmacist is not the prescriber. The medication orders become Verified."""
    db = get_db()
    c = _cycle(db, cid)
    back = url_for("onc.cycle", cid=cid)
    if c["status"] != "Ordered":
        raise RuleError("Only an ordered cycle can be verified.", back=back)
    if c["ordered_by"] == g.user["id"]:
        raise RuleError("The prescriber can't verify their own order: a second, independent check is required.", back=back)
    f = request.form
    try:
        pb = float(f.get("bsa") or 0)
    except ValueError:
        pb = 0
    if not pb or abs(pb - c["bsa"]) / c["bsa"] > VERIFY_TOLERANCE:
        raise RuleError("Your BSA differs from the order by more than 5 %: recheck the height and weight with the prescriber.", back=back)
    bad = []
    for d in db.execute("SELECT * FROM onc_cycle_drugs WHERE cycle_id = ? AND role = 'Chemotherapy'", (cid,)).fetchall():
        try:
            v = float(f.get(f"dose_{d['id']}") or 0)
        except ValueError:
            v = 0
        if not v or abs(v - d["final_dose"]) / d["final_dose"] > VERIFY_TOLERANCE:
            bad.append(d["generic_name"])
    if bad:
        raise RuleError(f"Your dose differs from the order by more than 5 %: {', '.join(bad)}. Resolve it with the prescriber.",
                        back=back)
    db.execute("""UPDATE onc_cycles SET status = 'Verified', verified_by = ?, verified_at = datetime('now', 'localtime'), pharmacist_bsa = ?
                  WHERE id = ?""", (g.user["id"], pb, cid))
    db.execute("""UPDATE medications SET verify_status = 'Verified', verified_by = ?, verified_at = datetime('now', 'localtime'),
                  verify_note = 'Oncology independent double check' WHERE id IN (SELECT medication_id FROM onc_cycle_drugs WHERE cycle_id = ?)""",
               (g.user["id"], cid))
    if not [x for x in cycle_drugs(db, cid) if x["pending"]]:  # only oral lines: the patient takes them at home
        db.execute("UPDATE onc_cycles SET status = 'Given', given_at = datetime('now', 'localtime') WHERE id = ?", (cid,))
    audit("verify", "onc_cycle", cid)
    db.commit()
    flash("Cycle verified: the pharmacy can prepare and dispense it.", "success")
    return redirect(back)


@bp.route("/cycle/<int:cid>/cancel", methods=("POST",))
@requires("oncology", "edit")
def cancel(cid):
    db = get_db()
    c = _cycle(db, cid)
    reason = (request.form.get("reason") or "").strip()[:300]
    if c["status"] not in ("Ordered", "Verified") or db.execute(
            "SELECT 1 FROM onc_admins a JOIN onc_cycle_drugs d ON d.id = a.cycle_drug_id WHERE d.cycle_id = ?", (cid,)).fetchone():
        flash("Only a cycle not yet given can be cancelled.", "error")
    elif not reason:
        flash("Enter the reason for cancelling.", "error")
    else:
        db.execute("UPDATE onc_cycles SET status = 'Cancelled', override_reason = ? WHERE id = ?", (reason, cid))
        db.execute("""UPDATE medications SET status = 'Stopped', stop_reason = ?, stopped_at = datetime('now', 'localtime'), stopped_by = ?
                      WHERE id IN (SELECT medication_id FROM onc_cycle_drugs WHERE cycle_id = ?) AND status = 'Active'""",
                   ("Chemotherapy cycle cancelled: " + reason, g.user["id"], cid))
        audit("cancel", "onc_cycle", cid, reason)
        db.commit()
        flash("Cycle cancelled; its medication orders are stopped.", "success")
    return redirect(url_for("onc.cycle", cid=cid))


@bp.route("/cycle/<int:cid>/give/<int:did>", methods=("POST",))
@requires("oncology", "administer")
def give(cid, did):
    """Bedside verification by two licensed staff (ASCO–ONS fourth verification) and administration of one drug line on
    one cycle day; intrathecal needs its own confirmation; a vesicant needs the line patency check."""
    db = get_db()
    c = _cycle(db, cid)
    d = db.execute("SELECT * FROM onc_cycle_drugs WHERE id = ? AND cycle_id = ?", (did, cid)).fetchone()
    if d is None:
        abort(404)
    back = url_for("onc.cycle", cid=cid)
    f = request.form
    if d["route"] == "PO":
        raise RuleError("Oral chemotherapy is taken by the patient: record adherence on the episode.", back=back)
    if c["status"] != "Verified":
        raise RuleError("The cycle must be verified by the pharmacist before administration.", back=back)
    day = f.get("day", type=int)
    if day not in parse_days(d["days"]):
        raise RuleError("Choose the cycle day.", back=back)
    second = db.execute("SELECT * FROM users WHERE id = ? AND active = 1", (f.get("second_by", type=int),)).fetchone()
    if second is None or second["id"] == g.user["id"]:
        raise RuleError("A second licensed person (not yourself) must verify at the bedside.", back=back)
    checks = ["id_ok", "drug_ok", "dose_ok", "route_ok", "rate_ok", "expiry_ok"]
    if not all(f.get(k) for k in checks):
        raise RuleError("Tick every bedside check: two patient identifiers, drug, dose, route, rate, expiry and appearance.", back=back)
    if d["vesicant"] and not f.get("patency_ok"):
        raise RuleError("Vesicant: confirm the line patency / blood return before giving.", back=back)
    if d["route"] == "IT":
        if any(v in d["generic_name"].lower() for v in VINCA):
            raise RuleError("Vinca alkaloids are fatal intrathecally.", back=back)
        if not f.get("it_ok"):
            raise RuleError("Intrathecal: confirm that only the intrathecal medicine is in the procedure area.", back=back)
    if db.execute("SELECT 1 FROM onc_admins WHERE cycle_drug_id = ? AND day_no = ?", (did, day)).fetchone():
        raise RuleError("This day is already recorded.", back=back)
    db.execute("""INSERT INTO onc_admins (cycle_drug_id, day_no, given_by, second_by, reaction, note) VALUES (?, ?, ?, ?, ?, ?)""",
               (did, day, g.user["id"], second["id"], (f.get("reaction") or "").strip()[:300] or None,
                (f.get("note") or "").strip()[:300] or None))
    if not [x for x in cycle_drugs(db, cid) if x["d"]["id"] == did and x["pending"]]:  # every day of this line given
        db.execute("""UPDATE medications SET status = 'Stopped', stop_reason = 'Given (oncology cycle)', stopped_at = datetime('now', 'localtime'),
                      stopped_by = ? WHERE id = ? AND status = 'Active'""", (g.user["id"], d["medication_id"]))
    left = [x for x in cycle_drugs(db, cid) if x["pending"]]
    if not left:
        db.execute("UPDATE onc_cycles SET status = 'Given', given_at = datetime('now', 'localtime') WHERE id = ?", (cid,))
    audit("administer", "onc_cycle_drug", did, f"day {day}")
    db.commit()
    flash(f"{d['generic_name']} day {day} recorded.", "success")
    if not left:
        flash("Cycle complete.", "success")
    return redirect(back)


# ---------------- oral chemotherapy, toxicity, response ----------------

@bp.route("/<int:eid>/education", methods=("POST",))
@requires("oncology", "create")
def education(eid):
    db = get_db()
    _episode(db, eid)
    ticked = [x for x in EDUCATION if request.form.get(f"ed_{EDUCATION.index(x)}")]
    if len(ticked) != len(EDUCATION):
        flash("Cover every point of the oral chemotherapy education.", "error")
    else:
        db.execute("INSERT INTO onc_education (episode_id, given_to, educated_by) VALUES (?, ?, ?)",
                   (eid, (request.form.get("given_to") or "Patient").strip()[:100], g.user["id"]))
        audit("education", "onc_episode", eid)
        db.commit()
        flash("Education recorded.", "success")
    return redirect(url_for("onc.view", eid=eid) + "#oral")


@bp.route("/<int:eid>/adherence", methods=("POST",))
@requires("oncology", "create")
def adherence(eid):
    db = get_db()
    _episode(db, eid)
    missed = request.form.get("missed", type=int)
    reason = (request.form.get("reason") or "").strip()[:300]
    if missed is None or missed < 0:
        flash("Enter the number of missed doses (0 if none).", "error")
    elif missed and not reason:
        flash("Enter why doses were missed.", "error")
    else:
        db.execute("INSERT INTO onc_adherence (episode_id, missed, reason, checked_by) VALUES (?, ?, ?, ?)",
                   (eid, missed, reason or None, g.user["id"]))
        audit("adherence", "onc_episode", eid, str(missed))
        db.commit()
        flash("Adherence recorded.", "success")
    return redirect(url_for("onc.view", eid=eid) + "#oral")


@bp.route("/<int:eid>/toxicity", methods=("POST",))
@requires("oncology", "create")
def toxicity(eid):
    db = get_db()
    _episode(db, eid)
    f = request.form
    term, grade = f.get("term"), f.get("grade")
    if term not in CTCAE_TERMS or grade not in GRADES:
        flash("Choose the adverse event and its CTCAE grade.", "error")
        return redirect(url_for("onc.view", eid=eid) + "#toxicity")
    if term == "Other" and not (f.get("note") or "").strip():
        flash("Describe the other adverse event.", "error")
        return redirect(url_for("onc.view", eid=eid) + "#toxicity")
    db.execute("INSERT INTO onc_toxicities (episode_id, term, grade, note, recorded_by) VALUES (?, ?, ?, ?, ?)",
               (eid, term, int(grade), (f.get("note") or "").strip()[:300] or None, g.user["id"]))
    audit("toxicity", "onc_episode", eid, f"{term} G{grade}")
    db.commit()
    if int(grade) >= 3:
        flash("Grade 3 or higher: consider delaying the next cycle or reducing the dose.", "info")
    else:
        flash("Adverse event recorded.", "success")
    return redirect(url_for("onc.view", eid=eid) + "#toxicity")


@bp.route("/<int:eid>/response", methods=("POST",))
@requires("oncology", "edit")
def response(eid):
    db = get_db()
    _episode(db, eid)
    f = request.form
    if f.get("response") not in RESPONSES:
        flash("Choose the response (RECIST 1.1).", "error")
    else:
        db.execute("INSERT INTO onc_responses (episode_id, assessed_on, method, response, note, recorded_by) VALUES (?, ?, ?, ?, ?, ?)",
                   (eid, (f.get("assessed_on") or date.today().isoformat())[:10], (f.get("method") or "").strip()[:100] or None,
                    f.get("response"), (f.get("note") or "").strip()[:300] or None, g.user["id"]))
        audit("response", "onc_episode", eid, f.get("response"))
        db.commit()
        flash("Response recorded.", "success")
    return redirect(url_for("onc.view", eid=eid) + "#response")


@bp.route("/<int:eid>/print")
@requires("oncology", "print")
def print_summary(eid):
    db = get_db()
    e = _episode(db, eid)
    cycles = db.execute("""SELECT c.* FROM onc_cycles c JOIN onc_plans p ON p.id = c.plan_id WHERE p.episode_id = ? ORDER BY c.id""",
                        (eid,)).fetchall()
    audit("print", "onc_episode", eid)
    db.commit()
    return render_template("oncology/print.html", e=e, plans=plan_of(db, eid), cycles=cycles,
                           drugs={c["id"]: cycle_drugs(db, c["id"]) for c in cycles},
                           tox=db.execute("SELECT * FROM onc_toxicities WHERE episode_id = ? ORDER BY id", (eid,)).fetchall(),
                           resp=db.execute("SELECT * FROM onc_responses WHERE episode_id = ? ORDER BY assessed_on", (eid,)).fetchall())


# ---------------- regimen library ----------------

@bp.route("/regimens", methods=("GET", "POST"))
@requires("oncology", "view")
def regimens():
    db = get_db()
    if request.method == "POST":
        if not can("oncology", "edit"):
            abort(403)
        f = request.form
        what = f.get("what")
        if what == "regimen":
            code, name = (f.get("code") or "").strip().upper()[:20], (f.get("name") or "").strip()[:150]
            days, cycles = f.get("cycle_days", type=int), f.get("cycles", type=int)
            if not code or not name or not days or not cycles or days < 1 or cycles < 1:
                flash("Enter the code, name, cycle length and number of cycles.", "error")
            elif db.execute("SELECT 1 FROM onc_regimens WHERE code = ?", (code,)).fetchone():
                flash("A regimen with this code exists.", "error")
            else:
                rid = db.execute("""INSERT INTO onc_regimens (code, name, cancer_type, cycle_days, cycles, emetogenic, min_anc, min_platelets,
                                        min_crcl, max_bilirubin) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                 (code, name, (f.get("cancer_type") or "").strip()[:100] or None, days, cycles,
                                  f.get("emetogenic") if f.get("emetogenic") in EMETO else None,
                                  _num(f, "min_anc"), _num(f, "min_platelets"), _num(f, "min_crcl"), _num(f, "max_bilirubin"))).lastrowid
                audit("create", "onc_regimen", rid)
                flash(f"Regimen {code} added: add its drugs.", "success")
        elif what == "drug":
            reg = db.execute("SELECT * FROM onc_regimens WHERE id = ?", (f.get("regimen_id", type=int),)).fetchone()
            gen = (f.get("generic_name") or "").strip()[:100]
            dose = _num(f, "dose")
            role, basis, route = f.get("role"), f.get("basis"), f.get("route")
            prob = regimen_drug_problem(role, gen, route)
            if reg is None or not gen or not dose or role not in ROLES or basis not in BASES or route not in ROUTES:
                flash("Enter the drug, dose, basis, route and role.", "error")
            elif prob:
                flash(prob, "error")
            else:
                try:
                    parse_days(f.get("days") or "1")
                except ValueError:
                    flash("Days: e.g. 1 or 1,8,15 or 1-14.", "error")
                    return redirect(url_for("onc.regimens"))
                gid = db.execute("SELECT id FROM drug_generics WHERE name = ? COLLATE NOCASE", (gen,)).fetchone()
                n = db.execute("SELECT COUNT(*) FROM onc_regimen_drugs WHERE regimen_id = ?", (reg["id"],)).fetchone()[0]
                db.execute("""INSERT INTO onc_regimen_drugs (regimen_id, role, generic_name, generic_id, dose, basis, route, days, frequency,
                                  infusion_min, diluent, max_dose, cumulative_limit, cumulative_basis, vesicant, sort_order)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (reg["id"], role, gen, gid["id"] if gid else None, dose, basis, route, (f.get("days") or "1").strip()[:20],
                            (f.get("frequency") or "Once").strip()[:40], f.get("infusion_min", type=int),
                            (f.get("diluent") or "").strip()[:150] or None, _num(f, "max_dose"), _num(f, "cumulative_limit"),
                            f.get("cumulative_basis") if f.get("cumulative_basis") in ("per m2", "total") else None,
                            1 if f.get("vesicant") else 0, n))
                audit("update", "onc_regimen", reg["id"], gen)
                flash(f"{gen} added to {reg['code']}.", "success")
        elif what == "active":
            db.execute("UPDATE onc_regimens SET active = 1 - active WHERE id = ?", (f.get("regimen_id", type=int),))
        else:
            abort(400)
        db.commit()
        return redirect(url_for("onc.regimens"))
    regs = db.execute("SELECT * FROM onc_regimens ORDER BY active DESC, name").fetchall()
    drugs = {}
    for d in db.execute("SELECT * FROM onc_regimen_drugs ORDER BY regimen_id, sort_order, id"):
        drugs.setdefault(d["regimen_id"], []).append(d)
    return render_template("oncology/regimens.html", regs=regs, drugs=drugs, roles=ROLES, bases=BASES, routes=ROUTES, emeto=EMETO)
