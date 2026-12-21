"""Histopathology and cytology (HP).

A case is accessioned from a billed lab order whose service sub-category is *Histopathology* or *Cytology*. The case
holds the specimens (parts A, B …), their blocks (A1, A2 …) and slides (H&E, special stains, immunohistochemistry,
recuts; Pap / Giemsa for cytology), frozen sections, and goes Received → Grossed → Processing → Slides ready → Reported.
The pathologist's sign-out (`histopathology:authorise`) writes the report into the order's `diag_results` as an
authorised one-level result, so the EMR, report printing and critical-result paths work unchanged; after sign-out only
addenda or amended reports (reason kept) change it. Blocks and slides keep an archive location and loans are recorded.
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .security import csv_writer as safe_csv_writer
from .uploads import check as upload_check
from .modules import can, requires

bp = Blueprint("pathology", __name__, url_prefix="/service/pathology")

SUBCATEGORIES = ("Histopathology", "Cytology")
KINDS = ["Surgical", "Cytology"]
STATUSES = ["Received", "Grossed", "Processing", "Slides ready", "Reported"]
STEPS = {"processing": ("Grossed", "Processing", "processing_at"), "slides": ("Processing", "Slides ready", "slides_ready_at")}
FIXATIVES = ["10% neutral buffered formalin", "Fresh (no fixative)", "Alcohol (95%)", "CytoLyt / liquid-based", "Other"]
SLIDE_KINDS = ["Routine", "Special stain", "Immunohistochemistry", "Recut", "Cytology"]
STAINS = ["H&E", "PAS", "Ziehl–Neelsen", "Gram", "Reticulin", "Masson trichrome", "Congo red", "Giemsa", "Pap",
          "ER", "PR", "HER2", "Ki-67", "CK7", "CK20", "TTF-1", "p16", "Other"]
SYNOPTIC_FIELDS = ["Tumour site", "Histologic type", "Histologic grade", "Tumour size", "Margins",
                   "Lymphovascular invasion", "Lymph nodes (positive / examined)", "pT", "pN", "Other findings"]
ADEQUACY = ["Satisfactory for evaluation", "Unsatisfactory for evaluation"]
CERVICAL = ["NILM – negative for intraepithelial lesion or malignancy", "ASC-US", "LSIL", "ASC-H", "HSIL",
            "Squamous cell carcinoma", "AGC – atypical glandular cells", "Adenocarcinoma"]
THYROID = ["I – Nondiagnostic", "II – Benign", "III – Atypia of undetermined significance",
           "IV – Follicular neoplasm", "V – Suspicious for malignancy", "VI – Malignant"]
CATEGORIES = CERVICAL + THYROID + ["Negative for malignant cells", "Atypical cells", "Suspicious for malignancy",
                                   "Positive for malignant cells"]
ADDENDUM_KINDS = ["Addendum", "Amended report"]
# HP2 – CAP-style organ templates: (code, name, [(element, Required / Conditional / Optional, "answer|answer" or "")])
REQ = ["Required", "Conditional", "Optional"]
CANNOT = "Cannot be determined"
LVI = "Not identified|Present|" + CANNOT
TEMPLATES = [
    ("GEN", "General / other", [(f, "Optional", "") for f in SYNOPTIC_FIELDS]),
    ("BRE", "Breast – invasive carcinoma", [("Procedure", "Required", ""), ("Laterality", "Required", "Left|Right"),
        ("Histologic type", "Required", ""), ("Histologic grade (Nottingham)", "Required", "1|2|3|" + CANNOT),
        ("Tumour size (mm)", "Required", ""), ("Margins", "Required", ""), ("Lymphovascular invasion", "Required", LVI),
        ("Lymph nodes (positive / examined)", "Conditional", ""), ("ER", "Required", "Positive|Negative|Pending"),
        ("PR", "Required", "Positive|Negative|Pending"), ("HER2", "Required", "0|1+|2+ (equivocal)|3+|Pending"),
        ("Ki-67 (%)", "Optional", ""), ("pT", "Required", ""), ("pN", "Conditional", "")]),
    ("COL", "Colon and rectum – resection", [("Procedure", "Required", ""), ("Tumour site", "Required", ""),
        ("Histologic type", "Required", ""), ("Histologic grade", "Required", "Low grade|High grade|" + CANNOT),
        ("Tumour size (mm)", "Required", ""), ("Margins", "Required", ""), ("Lymphovascular invasion", "Required", LVI),
        ("Perineural invasion", "Required", LVI), ("Lymph nodes (positive / examined)", "Conditional", ""),
        ("Mismatch repair (MMR)", "Optional", "Proficient|Deficient|Pending"), ("pT", "Required", ""), ("pN", "Conditional", "")]),
    ("PRO", "Prostate – needle biopsy / prostatectomy", [("Procedure", "Required", ""), ("Histologic type", "Required", ""),
        ("Gleason score", "Required", ""), ("Grade group", "Required", "1|2|3|4|5"), ("Pattern 4 (%)", "Optional", ""),
        ("Extraprostatic extension", "Conditional", LVI), ("Seminal vesicle invasion", "Conditional", LVI),
        ("Margins", "Conditional", ""), ("pT", "Conditional", "")]),
    ("LUN", "Lung – resection", [("Procedure", "Required", ""), ("Laterality", "Required", "Left|Right"),
        ("Histologic type", "Required", ""), ("Tumour size (mm)", "Required", ""), ("Visceral pleural invasion", "Required", LVI),
        ("Margins", "Required", ""), ("Lymphovascular invasion", "Required", LVI), ("Lymph nodes (positive / examined)", "Conditional", ""),
        ("PD-L1", "Optional", ""), ("EGFR / ALK", "Optional", ""), ("pT", "Required", ""), ("pN", "Conditional", "")]),
    ("THY", "Thyroid – resection", [("Procedure", "Required", ""), ("Histologic type", "Required", ""),
        ("Tumour size (mm)", "Required", ""), ("Extrathyroidal extension", "Required", LVI), ("Margins", "Required", ""),
        ("Vascular invasion", "Required", LVI), ("Lymph nodes (positive / examined)", "Conditional", ""), ("pT", "Required", ""),
        ("pN", "Conditional", "")]),
    ("END", "Endometrium – hysterectomy", [("Procedure", "Required", ""), ("Histologic type", "Required", ""),
        ("FIGO grade", "Required", "1|2|3|" + CANNOT), ("Myometrial invasion", "Required", ""),
        ("Cervical stromal involvement", "Required", LVI), ("Lymphovascular space invasion", "Required", LVI),
        ("Margins", "Required", ""), ("Lymph nodes (positive / examined)", "Conditional", ""), ("FIGO stage", "Required", "")])]
CASE_TYPES = ["Biopsy", "Resection", "Cytology"]
SEED_TAT = [("Biopsy", 2), ("Resection", 3), ("Cytology", 2)]   # working days (CAP: ≥ 90 % of routine cases within 2 days)
CONCORDANCE = ["Concordant", "Discordant", "Deferred"]
REVIEW_DECISIONS = ["Agree", "Disagree"]
IMAGE_KINDS = ["Gross", "Microscopy"]
IMAGE_EXT = {"jpg", "jpeg", "png", "webp"}
BOARD_STATUSES = ["To discuss", "Discussed"]
import re as _re
TOPO_RE = _re.compile(r"^C\d{2}\.\d$")           # ICD-O-3 topography, e.g. C50.4
MORPH_RE = _re.compile(r"^\d{4}/[0-3]$")          # ICD-O-3 morphology with behaviour, e.g. 8500/3
SEED = [("HP02", "Biopsy – large / resection specimen", "Histopathology", 3500),
        ("CY01", "Cervical cytology (Pap smear)", "Cytology", 300),
        ("CY02", "Fine needle aspiration cytology", "Cytology", 800),
        ("CY03", "Body fluid cytology", "Cytology", 500)]


def seed_pathology(db):
    """Add the Cytology sub-category under Laboratory and the starter pathology services when their codes are free
    (existing databases too); HP2 organ templates and turnaround targets while empty."""
    if not db.execute("SELECT 1 FROM path_templates LIMIT 1").fetchone():
        for code, name, fields in TEMPLATES:
            tid = db.execute("INSERT INTO path_templates (code, name) VALUES (?, ?)", (code, name)).lastrowid
            db.executemany("INSERT INTO path_template_fields (template_id, label, requirement, answers, sort_order) VALUES (?, ?, ?, ?, ?)",
                           [(tid, lab, req, ans or None, i) for i, (lab, req, ans) in enumerate(fields)])
    if not db.execute("SELECT 1 FROM path_tat_targets LIMIT 1").fetchone():
        db.executemany("INSERT INTO path_tat_targets (case_type, days) VALUES (?, ?)", SEED_TAT)
    cat = db.execute("SELECT id FROM service_categories WHERE name = 'Laboratory'").fetchone()
    if cat is None:
        return
    subs = {}
    for name in SUBCATEGORIES:
        r = db.execute("SELECT id FROM service_subcategories WHERE category_id = ? AND name = ?", (cat["id"], name)).fetchone()
        subs[name] = r["id"] if r else db.execute(
            "INSERT INTO service_subcategories (category_id, name, sort_order) VALUES (?, ?, 70)", (cat["id"], name)).lastrowid
    for code, name, sub, price in SEED:
        db.execute("""INSERT OR IGNORE INTO services (code, name, category_id, subcategory_id, price)
                      VALUES (?, ?, ?, ?, ?)""", (code, name, cat["id"], subs[sub], price))


ORDERS_SQL = """SELECT o.*, v.code AS svc_code, sc.name AS subcategory, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth,
                       e.encounter_no, d.full_name AS doctor_name
                FROM service_orders o JOIN services v ON v.id = o.service_id
                JOIN service_subcategories sc ON sc.id = v.subcategory_id JOIN patients p ON p.id = o.patient_id
                JOIN encounters e ON e.id = o.encounter_id JOIN doctors d ON d.id = e.doctor_id
                JOIN bills b ON b.id = o.bill_id
                WHERE o.status = 'Ordered' AND b.status != 'Cancelled' AND p.deleted = 0
                  AND sc.name IN ('Histopathology', 'Cytology')"""

CASE_SQL = """SELECT c.*, o.service_name, o.order_no, o.encounter_id, p.full_name AS patient_name, p.mrn, p.gender,
                     p.date_of_birth, e.encounter_no, d.full_name AS doctor_name, ru.full_name AS received_by_name,
                     gu.full_name AS grossed_by_name, su.full_name AS signed_out_by_name
              FROM path_cases c JOIN service_orders o ON o.id = c.order_id JOIN patients p ON p.id = c.patient_id
              JOIN encounters e ON e.id = o.encounter_id JOIN doctors d ON d.id = e.doctor_id
              LEFT JOIN users ru ON ru.id = c.received_by LEFT JOIN users gu ON gu.id = c.grossed_by
              LEFT JOIN users su ON su.id = c.signed_out_by WHERE p.deleted = 0"""


def _case(db, cid):
    c = db.execute(f"{CASE_SQL} AND c.id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


def turnaround_hours(c, now=None):
    try:
        start = datetime.strptime(c["received_at"][:16], "%Y-%m-%d %H:%M")
        end = datetime.strptime(c["signed_out_at"][:16], "%Y-%m-%d %H:%M") if c["signed_out_at"] else (now or datetime.now())
    except (TypeError, ValueError):
        return None
    return round((end - start).total_seconds() / 3600, 1)


def fixation_hours(s, now=None):
    try:
        return round(((now or datetime.now()) - datetime.strptime(s["fixation_start"][:16], "%Y-%m-%d %H:%M")).total_seconds() / 3600, 1)
    except (TypeError, ValueError):
        return None


def working_days(start, end):
    """Working days between two timestamps (Saudi weekend: Friday and Saturday not counted)."""
    from datetime import timedelta
    try:
        d0 = datetime.strptime(start[:10], "%Y-%m-%d").date()
        d1 = datetime.strptime(end[:10], "%Y-%m-%d").date() if isinstance(end, str) else end
    except (TypeError, ValueError):
        return None
    n, d = 0, d0
    while d < d1:
        d += timedelta(days=1)
        if d.weekday() not in (4, 5):
            n += 1
    return n


def tat_target(db, case_type):
    r = db.execute("SELECT days FROM path_tat_targets WHERE case_type = ?", (case_type or "Biopsy",)).fetchone()
    return r["days"] if r else 2


def tat_of(db, c):
    """(working days so far / at sign-out, target, overdue?)"""
    end = c["signed_out_at"] or datetime.now().date()
    wd = working_days(c["received_at"], end)
    t = tat_target(db, c["case_type"])
    return wd, t, (wd is not None and wd > t)


def template_fields(db, template_id):
    return db.execute("SELECT * FROM path_template_fields WHERE template_id = ? ORDER BY sort_order, id", (template_id,)).fetchall()


def synoptic_problems(db, c):
    """Required elements of the case's template not answered ('Cannot be determined' is an answer)."""
    if not c["template_id"]:
        return []
    have = dict(line.split(": ", 1) for line in (c["synoptic"] or "").splitlines() if ": " in line)
    return [f"Synoptic report: enter {f['label']} (or Cannot be determined)."
            for f in template_fields(db, c["template_id"]) if f["requirement"] == "Required" and not have.get(f["label"])]


def parts_of(db, cid):
    rows = []
    for s in db.execute("SELECT * FROM path_specimens WHERE case_id = ? ORDER BY part", (cid,)).fetchall():
        blocks = db.execute("SELECT * FROM path_blocks WHERE specimen_id = ? ORDER BY id", (s["id"],)).fetchall()
        rows.append({"s": s, "blocks": blocks, "fixation_h": fixation_hours(s)})
    return rows


def report_text(db, c):
    """The report as written into the EMR result (gross, microscopy, synoptic / cytology, diagnosis)."""
    parts = [f"{x['s']['part']}. {x['s']['site']}" + (f" – {x['s']['description']}" if x['s']['description'] else "")
             for x in parts_of(db, c["id"])]
    lines = [f"Case {c['case_no']} ({c['kind']})"]
    if parts:
        lines.append("Specimens: " + "; ".join(parts))
    if c["clinical_history"]:
        lines.append("Clinical history: " + c["clinical_history"])
    if c["gross_description"]:
        lines.append("Gross: " + c["gross_description"])
    if c["microscopic"]:
        lines.append("Microscopy: " + c["microscopic"])
    if c["adequacy"]:
        lines.append("Specimen adequacy: " + c["adequacy"])
    if c["category"]:
        lines.append("Category: " + c["category"])
    if c["synoptic"]:
        lines.append("Synoptic report:\n" + c["synoptic"])
    if c["icdo_topography"] or c["icdo_morphology"]:
        lines.append(f"ICD-O-3: {c['icdo_topography'] or '—'} / {c['icdo_morphology'] or '—'}")
    rv = db.execute("""SELECT r.*, u.full_name FROM path_reviews r LEFT JOIN users u ON u.id = r.reviewed_by
                       WHERE r.case_id = ? ORDER BY r.id DESC LIMIT 1""", (c["id"],)).fetchone()
    if rv:
        lines.append(f"Second review: {rv['decision']} ({rv['full_name'] or ''})")
    if c["frozen_concordance"]:
        lines.append(f"Frozen section / final diagnosis: {c['frozen_concordance']}")
    for f in db.execute("SELECT * FROM path_frozen WHERE case_id = ? AND reported_at IS NOT NULL ORDER BY id", (c["id"],)):
        lines.append(f"Frozen section ({f['reported_at'][:16]}): {f['diagnosis']}")
    return "\n\n".join(lines)


@bp.route("/")
@requires("histopathology", "view")
def index():
    db = get_db()
    tab = request.args.get("tab") or "To accession"
    q = (request.args.get("q") or "").strip()
    if tab == "To accession":
        rows = db.execute(f"""{ORDERS_SQL} AND NOT EXISTS (SELECT 1 FROM path_cases c WHERE c.order_id = o.id)
                              ORDER BY o.ordered_at LIMIT 300""").fetchall()
        cases = []
    else:
        where, params = ("c.status = ?", [tab]) if tab in STATUSES else ("c.status != 'Reported'", [])
        if q:
            where += " AND (c.case_no LIKE ? OR p.mrn LIKE ? OR p.full_name LIKE ?)"
            params += [f"%{q}%"] * 3
        cases = [{"c": c, "tat": turnaround_hours(c)} for c in
                 db.execute(f"{CASE_SQL} AND {where} ORDER BY c.id DESC LIMIT 300", params).fetchall()]
        rows = []
    loans = db.execute("""SELECT l.*, c.case_no FROM path_loans l JOIN path_cases c ON c.id = l.case_id
                          WHERE l.returned_at IS NULL ORDER BY l.lent_at""").fetchall()
    return render_template("pathology/index.html", tab=tab, rows=rows, cases=cases, q=q, statuses=STATUSES, loans=loans)


@bp.route("/accession/<int:oid>", methods=("GET", "POST"))
@requires("histopathology", "create")
def accession(oid):
    """Receive the specimen(s) of a pathology order: the case number, clinical history, the OT case it came from."""
    db = get_db()
    o = db.execute(f"{ORDERS_SQL} AND o.id = ?", (oid,)).fetchone()
    if o is None:
        abort(404)
    if db.execute("SELECT 1 FROM path_cases WHERE order_id = ?", (oid,)).fetchone():
        flash("This order already has a pathology case.", "error")
        return redirect(url_for("pathology.index"))
    ot_cases = db.execute("""SELECT c.id, c.specimens, r.request_no, r.scheduled_start FROM ot_cases c
                             JOIN ot_requests r ON r.id = c.request_id WHERE r.patient_id = ?
                             ORDER BY c.id DESC LIMIT 10""", (o["patient_id"],)).fetchall()
    if request.method == "POST":
        f = request.form
        site = (f.get("site") or "").strip()[:150]
        if not site:
            flash("Enter the site of the first specimen.", "error")
            return redirect(request.url)
        fixative = f.get("fixative") if f.get("fixative") in FIXATIVES else None
        kind = "Cytology" if o["subcategory"] == "Cytology" else "Surgical"
        from .diagnostics import next_no
        no = next_no(db, "path_cases", "case_no", "C" if kind == "Cytology" else "S")
        ot = f.get("ot_case_id", type=int)
        if ot and not any(x["id"] == ot for x in ot_cases):
            ot = None
        ctype = "Cytology" if kind == "Cytology" else ("Resection" if f.get("case_type") == "Resection" or o["svc_code"] == "HP02" else "Biopsy")
        gen = db.execute("SELECT id FROM path_templates WHERE code = 'GEN'").fetchone()
        cid = db.execute("""INSERT INTO path_cases (case_no, kind, order_id, patient_id, ot_case_id, clinical_history,
                                received_by, case_type, template_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (no, kind, oid, o["patient_id"], ot, (f.get("clinical_history") or "").strip()[:1000] or None,
                          g.user["id"], ctype, gen["id"] if gen and kind == "Surgical" else None)).lastrowid
        db.execute("""INSERT INTO path_specimens (case_id, part, site, description, container, fixative, fixation_start)
                      VALUES (?, 'A', ?, ?, ?, ?, ?)""",
                   (cid, site, (f.get("description") or "").strip()[:300] or None,
                    (f.get("container") or "").strip()[:60] or None, fixative,
                    (f.get("fixation_start") or "").replace("T", " ")[:16] or None))
        db.execute("UPDATE service_orders SET work_status = 'Accepted' WHERE id = ? AND work_status IS NULL", (oid,))
        audit("create", "path_case", cid)
        db.commit()
        flash(f"Case {no} received.", "success")
        return redirect(url_for("pathology.view", cid=cid))
    return render_template("pathology/accession.html", o=o, ot_cases=ot_cases, fixatives=FIXATIVES,
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


@bp.route("/<int:cid>")
@requires("histopathology", "view")
def view(cid):
    db = get_db()
    c = _case(db, cid)
    slides = db.execute("""SELECT s.*, b.block_no FROM path_slides s LEFT JOIN path_blocks b ON b.id = s.block_id
                           WHERE s.case_id = ? ORDER BY s.id""", (cid,)).fetchall()
    frozen = db.execute("""SELECT f.*, s.part, u.full_name AS by_name FROM path_frozen f
                           LEFT JOIN path_specimens s ON s.id = f.specimen_id LEFT JOIN users u ON u.id = f.reported_by
                           WHERE f.case_id = ? ORDER BY f.id""", (cid,)).fetchall()
    addenda = db.execute("""SELECT a.*, u.full_name AS by_name FROM path_addenda a LEFT JOIN users u ON u.id = a.created_by
                            WHERE a.case_id = ? ORDER BY a.id""", (cid,)).fetchall()
    loans = db.execute("SELECT * FROM path_loans WHERE case_id = ? ORDER BY id DESC", (cid,)).fetchall()
    synoptic = dict(line.split(": ", 1) for line in (c["synoptic"] or "").splitlines() if ": " in line)
    reviews = db.execute("""SELECT r.*, u.full_name AS by_name FROM path_reviews r LEFT JOIN users u ON u.id = r.reviewed_by
                            WHERE r.case_id = ? ORDER BY r.id DESC""", (cid,)).fetchall()
    calls = db.execute("""SELECT k.*, u.full_name AS by_name FROM path_calls k LEFT JOIN users u ON u.id = k.called_by
                          WHERE k.case_id = ? ORDER BY k.id DESC""", (cid,)).fetchall()
    images = db.execute("SELECT * FROM path_images WHERE case_id = ? ORDER BY id", (cid,)).fetchall()
    templates = db.execute("SELECT * FROM path_templates WHERE active = 1 ORDER BY code = 'GEN' DESC, name").fetchall()
    tfields = template_fields(db, c["template_id"]) if c["template_id"] else []
    ot = db.execute("""SELECT c.specimens, r.request_no FROM ot_cases c JOIN ot_requests r ON r.id = c.request_id
                       WHERE c.id = ?""", (c["ot_case_id"],)).fetchone() if c["ot_case_id"] else None
    return render_template("pathology/view.html", c=c, parts=parts_of(db, cid), slides=slides, frozen=frozen,
                           addenda=addenda, loans=loans, synoptic=synoptic, ot=ot, tat=turnaround_hours(c),
                           reviews=reviews, calls=calls, images=images, templates=templates, tfields=tfields,
                           tat_wd=tat_of(db, c), concordance=CONCORDANCE, review_decisions=REVIEW_DECISIONS, image_kinds=IMAGE_KINDS,
                           cannot=CANNOT,
                           fixatives=FIXATIVES, slide_kinds=SLIDE_KINDS, stains=STAINS, fields=SYNOPTIC_FIELDS,
                           adequacy=ADEQUACY, categories=CATEGORIES, addendum_kinds=ADDENDUM_KINDS,
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


def _locked(c):
    return c["status"] == "Reported"


@bp.route("/<int:cid>/specimen", methods=("POST",))
@requires("histopathology", "create")
def add_specimen(cid):
    db = get_db()
    c = _case(db, cid)
    f = request.form
    site = (f.get("site") or "").strip()[:150]
    if _locked(c):
        flash("The case is signed out: add an addendum instead.", "error")
    elif not site:
        flash("Enter the specimen site.", "error")
    else:
        n = db.execute("SELECT COUNT(*) FROM path_specimens WHERE case_id = ?", (cid,)).fetchone()[0]
        part = chr(ord("A") + n) if n < 26 else f"Z{n - 25}"
        db.execute("""INSERT INTO path_specimens (case_id, part, site, description, container, fixative, fixation_start)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   (cid, part, site, (f.get("description") or "").strip()[:300] or None,
                    (f.get("container") or "").strip()[:60] or None,
                    f.get("fixative") if f.get("fixative") in FIXATIVES else None,
                    (f.get("fixation_start") or "").replace("T", " ")[:16] or None))
        audit("create", "path_specimen", cid, part)
        db.commit()
        flash(f"Part {part} added.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#specimens")


@bp.route("/<int:cid>/gross", methods=("POST",))
@requires("histopathology", "create")
def gross(cid):
    """Gross description and the blocks cut (per part: how many cassettes)."""
    db = get_db()
    c = _case(db, cid)
    text = (request.form.get("gross_description") or "").strip()[:4000]
    if _locked(c):
        flash("The case is signed out: add an addendum instead.", "error")
        return redirect(url_for("pathology.view", cid=cid))
    if not text:
        flash("Enter the gross description.", "error")
        return redirect(url_for("pathology.view", cid=cid))
    made = 0
    for x in parts_of(db, cid):
        n = request.form.get(f"blocks_{x['s']['id']}", type=int) or 0
        if not 0 <= n <= 50:
            continue
        start = len(x["blocks"])
        for i in range(start + 1, start + n + 1):
            db.execute("""INSERT INTO path_blocks (specimen_id, block_no, created_by) VALUES (?, ?, ?)""",
                       (x["s"]["id"], f"{x['s']['part']}{i}", g.user["id"]))
            made += 1
    if c["kind"] == "Surgical" and not made and not db.execute(
            "SELECT 1 FROM path_blocks b JOIN path_specimens s ON s.id = b.specimen_id WHERE s.case_id = ?", (cid,)).fetchone():
        flash("Enter the number of blocks cut from each part.", "error")
        return redirect(url_for("pathology.view", cid=cid))
    db.execute("""UPDATE path_cases SET gross_description = ?, grossed_by = ?, grossed_at = datetime('now', 'localtime'),
                  status = CASE WHEN status = 'Received' THEN 'Grossed' ELSE status END WHERE id = ?""",
               (text, g.user["id"], cid))
    # routine H&E slide for each new block (surgical) or the smears (cytology)
    if c["kind"] == "Surgical":
        for b in db.execute("""SELECT b.* FROM path_blocks b JOIN path_specimens s ON s.id = b.specimen_id
                               WHERE s.case_id = ? AND NOT EXISTS (SELECT 1 FROM path_slides x WHERE x.block_id = b.id)""",
                            (cid,)).fetchall():
            db.execute("""INSERT INTO path_slides (case_id, block_id, slide_no, kind, stain, requested_by)
                          VALUES (?, ?, ?, 'Routine', 'H&E', ?)""", (cid, b["id"], f"{b['block_no']}-1", g.user["id"]))
    audit("gross", "path_case", cid)
    db.commit()
    flash("Gross description saved." + (f" Blocks cut: {made}." if made else ""), "success")
    return redirect(url_for("pathology.view", cid=cid))


@bp.route("/<int:cid>/step/<step>", methods=("POST",))
@requires("histopathology", "create")
def bench_step(cid, step):
    """Processing started (Grossed → Processing), slides ready (Processing → Slides ready)."""
    db = get_db()
    c = _case(db, cid)
    if step not in STEPS:
        abort(404)
    before, after, col = STEPS[step]
    if c["kind"] == "Cytology" and step == "processing" and c["status"] in ("Received", "Grossed"):
        before = c["status"]  # cytology: no grossing needed before processing
    if c["status"] != before:
        flash(f"The case must be {before} first.", "error")
    else:
        db.execute(f"UPDATE path_cases SET status = ?, {col} = datetime('now', 'localtime') WHERE id = ?", (after, cid))
        if step == "slides":
            db.execute("""UPDATE path_slides SET status = 'Ready', ready_by = ?, ready_at = datetime('now', 'localtime')
                          WHERE case_id = ? AND status = 'Requested'""", (g.user["id"], cid))
        audit(step, "path_case", cid)
        db.commit()
        flash(f"Case {c['case_no']}: {after}.", "success")
    return redirect(url_for("pathology.view", cid=cid))


@bp.route("/<int:cid>/slide", methods=("POST",))
@requires("histopathology", "create")
def add_slide(cid):
    """Request a slide: special stain, immunohistochemistry, recut (on a block) or a cytology smear."""
    db = get_db()
    c = _case(db, cid)
    f = request.form
    kind, stain = f.get("kind"), f.get("stain")
    block = db.execute("""SELECT b.* FROM path_blocks b JOIN path_specimens s ON s.id = b.specimen_id
                          WHERE b.id = ? AND s.case_id = ?""", (f.get("block_id", type=int), cid)).fetchone()
    errors = []
    if kind not in SLIDE_KINDS:
        errors.append("Choose the kind of slide.")
    if stain not in STAINS:
        errors.append("Choose the stain.")
    if kind != "Cytology" and block is None:
        errors.append("Choose the block.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("pathology.view", cid=cid) + "#slides")
    if block:
        n = db.execute("SELECT COUNT(*) FROM path_slides WHERE block_id = ?", (block["id"],)).fetchone()[0]
        no = f"{block['block_no']}-{n + 1}"
    else:
        n = db.execute("SELECT COUNT(*) FROM path_slides WHERE case_id = ? AND block_id IS NULL", (cid,)).fetchone()[0]
        no = f"S{n + 1}"
    sid = db.execute("""INSERT INTO path_slides (case_id, block_id, slide_no, kind, stain, requested_by)
                        VALUES (?, ?, ?, ?, ?, ?)""", (cid, block["id"] if block else None, no, kind, stain, g.user["id"])).lastrowid
    audit("create", "path_slide", sid)
    db.commit()
    flash(f"Slide {no} ({stain}) requested.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#slides")


@bp.route("/<int:cid>/slide/<int:sid>/ready", methods=("POST",))
@requires("histopathology", "create")
def slide_ready(cid, sid):
    db = get_db()
    _case(db, cid)
    s = db.execute("SELECT * FROM path_slides WHERE id = ? AND case_id = ?", (sid, cid)).fetchone()
    if s is None:
        abort(404)
    if s["status"] == "Requested":
        db.execute("UPDATE path_slides SET status = 'Ready', ready_by = ?, ready_at = datetime('now', 'localtime') WHERE id = ?",
                   (g.user["id"], sid))
        audit("ready", "path_slide", sid)
        db.commit()
    return redirect(url_for("pathology.view", cid=cid) + "#slides")


@bp.route("/<int:cid>/archive", methods=("POST",))
@requires("histopathology", "create")
def archive(cid):
    """File the blocks and slides: an archive location for each (cabinet / drawer)."""
    db = get_db()
    _case(db, cid)
    n = 0
    for key, val in request.form.items():
        loc = (val or "").strip()[:60] or None
        if key.startswith("block_loc_") and key[10:].isdigit():
            n += db.execute("""UPDATE path_blocks SET location = ? WHERE id = ? AND specimen_id IN
                               (SELECT id FROM path_specimens WHERE case_id = ?)""", (loc, int(key[10:]), cid)).rowcount
        elif key.startswith("slide_loc_") and key[10:].isdigit():
            n += db.execute("UPDATE path_slides SET location = ? WHERE id = ? AND case_id = ?", (loc, int(key[10:]), cid)).rowcount
    audit("archive", "path_case", cid)
    db.commit()
    flash("Archive locations saved.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#archive")


@bp.route("/<int:cid>/frozen", methods=("POST",))
@requires("histopathology", "create")
def frozen(cid):
    """Frozen section: received (time) and the intra-operative diagnosis telephoned to the surgeon."""
    db = get_db()
    c = _case(db, cid)
    f = request.form
    fid = f.get("frozen_id", type=int)
    if fid:
        row = db.execute("SELECT * FROM path_frozen WHERE id = ? AND case_id = ?", (fid, cid)).fetchone()
        diag, called = (f.get("diagnosis") or "").strip()[:1000], (f.get("called_to") or "").strip()[:100]
        if row is None:
            abort(404)
        if row["reported_at"]:
            flash("This frozen section is already reported.", "error")
        elif not diag or not called:
            flash("Enter the frozen section diagnosis and who it was given to.", "error")
        else:
            db.execute("""UPDATE path_frozen SET diagnosis = ?, called_to = ?, reported_by = ?,
                          reported_at = datetime('now', 'localtime') WHERE id = ?""", (diag, called, g.user["id"], fid))
            audit("report", "path_frozen", fid)
            db.commit()
            flash("Frozen section reported.", "success")
        return redirect(url_for("pathology.view", cid=cid) + "#frozen")
    if _locked(c):
        flash("The case is signed out.", "error")
        return redirect(url_for("pathology.view", cid=cid))
    spec = f.get("specimen_id", type=int)
    if spec and not db.execute("SELECT 1 FROM path_specimens WHERE id = ? AND case_id = ?", (spec, cid)).fetchone():
        spec = None
    db.execute("INSERT INTO path_frozen (case_id, specimen_id, received_at) VALUES (?, ?, datetime('now', 'localtime'))",
               (cid, spec))
    audit("create", "path_frozen", cid)
    db.commit()
    flash("Frozen section received.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#frozen")


def frozen_minutes(f):
    try:
        return int((datetime.strptime(f["reported_at"][:16], "%Y-%m-%d %H:%M")
                    - datetime.strptime(f["received_at"][:16], "%Y-%m-%d %H:%M")).total_seconds() // 60)
    except (TypeError, ValueError):
        return None


@bp.route("/<int:cid>/report", methods=("POST",))
@requires("histopathology", "create")
def report(cid):
    """Save the report draft (microscopy, diagnosis, synoptic fields, cytology adequacy / category); with
    `sign_out` the pathologist signs it out into the EMR result."""
    db = get_db()
    c = _case(db, cid)
    f = request.form
    if _locked(c):
        flash("The case is signed out: add an addendum or amended report instead.", "error")
        return redirect(url_for("pathology.view", cid=cid))
    tpl = db.execute("SELECT * FROM path_templates WHERE id = ? AND active = 1", (f.get("template_id", type=int),)).fetchone()
    tid = tpl["id"] if tpl else c["template_id"]
    fields = template_fields(db, tid) if tid else []
    labels = [x["label"] for x in fields] if fields else SYNOPTIC_FIELDS
    synoptic = "\n".join(f"{k}: {(f.get('syn_' + str(i)) or '').strip()[:200]}" for i, k in enumerate(labels)
                         if (f.get('syn_' + str(i)) or "").strip()) or None
    adequacy = f.get("adequacy") if f.get("adequacy") in ADEQUACY else None
    category = f.get("category") if f.get("category") in CATEGORIES else None
    topo = (f.get("icdo_topography") or "").strip().upper()[:6] or None
    morph = (f.get("icdo_morphology") or "").strip()[:6] or None
    db.execute("""UPDATE path_cases SET microscopic = ?, diagnosis = ?, synoptic = ?, adequacy = ?, category = ?, template_id = ?,
                  malignant = ?, unexpected = ?, icdo_topography = ?, icdo_morphology = ?, frozen_concordance = ? WHERE id = ?""",
               ((f.get("microscopic") or "").strip()[:8000] or None, (f.get("diagnosis") or "").strip()[:2000] or None, synoptic,
                adequacy, category, tid, 1 if f.get("malignant") else 0, 1 if f.get("unexpected") else 0, topo, morph,
                f.get("frozen_concordance") if f.get("frozen_concordance") in CONCORDANCE else None, cid))
    audit("update", "path_case", cid)
    if f.get("action") != "sign_out":
        db.commit()
        flash("Report draft saved.", "success")
        return redirect(url_for("pathology.view", cid=cid) + "#report")
    if not can("histopathology", "authorise"):
        db.commit()
        flash("Only a pathologist (sign-out privilege) can sign out the report. The draft is saved.", "error")
        return redirect(url_for("pathology.view", cid=cid) + "#report")
    c = _case(db, cid)
    errors = []
    if c["status"] != "Slides ready":
        errors.append("The slides must be ready before sign-out.")
    if not c["diagnosis"]:
        errors.append("Enter the final diagnosis.")
    if c["kind"] == "Cytology" and not (c["adequacy"] and c["category"]):
        errors.append("Enter the specimen adequacy and the cytology category.")
    if db.execute("SELECT 1 FROM path_slides WHERE case_id = ? AND status != 'Ready'", (cid,)).fetchone():
        errors.append("Some requested slides are not ready yet.")
    if db.execute("SELECT 1 FROM path_frozen WHERE case_id = ? AND reported_at IS NULL", (cid,)).fetchone():
        errors.append("A frozen section is not reported yet.")
    elif db.execute("SELECT 1 FROM path_frozen WHERE case_id = ?", (cid,)).fetchone() and not c["frozen_concordance"]:
        errors.append("Record whether the frozen section agrees with the final diagnosis.")
    errors += synoptic_problems(db, c)
    if c["malignant"]:
        if not (c["icdo_topography"] and TOPO_RE.match(c["icdo_topography"])):
            errors.append("A malignant case needs the ICD-O-3 topography (e.g. C50.4).")
        if not (c["icdo_morphology"] and MORPH_RE.match(c["icdo_morphology"]) and c["icdo_morphology"][-1] in "23"):
            errors.append("A malignant case needs the ICD-O-3 morphology with behaviour /2 or /3 (e.g. 8500/3).")
        rv = db.execute("SELECT * FROM path_reviews WHERE case_id = ? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
        if rv is None or rv["decision"] != "Agree":
            errors.append("A malignant diagnosis needs a second pathologist's review (Agree) before sign-out.")
        elif rv["reviewed_by"] == g.user["id"]:
            errors.append("The second review must be by another pathologist than the one signing out.")
    if c["unexpected"] and not db.execute("SELECT 1 FROM path_calls WHERE case_id = ? AND read_back = 1", (cid,)).fetchone():
        errors.append("An unexpected finding must be called to the clinician (with read-back) before sign-out.")
    if errors:
        db.commit()
        for m in errors:
            flash(m, "error")
        return redirect(url_for("pathology.view", cid=cid) + "#report")
    rid = _write_result(db, c)
    db.execute("""UPDATE path_cases SET status = 'Reported', signed_out_by = ?, signed_out_at = datetime('now', 'localtime'),
                  result_id = ? WHERE id = ?""", (g.user["id"], rid, cid))
    if c["malignant"]:  # Saudi Cancer Registry case log (mandatory notification) and tumour board list
        db.execute("""INSERT OR IGNORE INTO path_cancer_cases (case_id, patient_id, topography, morphology, diagnosis_date)
                      VALUES (?, ?, ?, ?, date('now', 'localtime'))""", (cid, c["patient_id"], c["icdo_topography"], c["icdo_morphology"]))
    audit("sign_out", "path_case", cid)
    db.commit()
    flash(f"Case {c['case_no']} signed out: the report is on the patient's chart.", "success")
    return redirect(url_for("pathology.view", cid=cid))


def _write_result(db, c):
    """The signed-out report as the order's authorised one-level lab result."""
    r = db.execute("SELECT * FROM diag_results WHERE order_id = ?", (c["order_id"],)).fetchone()
    text = report_text(db, c)
    if r is None:
        rid = db.execute("""INSERT INTO diag_results (order_id, section, findings, impression, status, levels_required,
                                level_done, entered_by, submitted_at, authorised_at)
                            VALUES (?, 'Laboratory', ?, ?, 'Authorised', 1, 1, ?, datetime('now', 'localtime'),
                                    datetime('now', 'localtime'))""", (c["order_id"], text, c["diagnosis"], g.user["id"])).lastrowid
    else:
        rid = r["id"]
        db.execute("""UPDATE diag_results SET findings = ?, impression = ?, status = 'Authorised', levels_required = 1,
                      level_done = 1, submitted_at = datetime('now', 'localtime'), authorised_at = datetime('now', 'localtime')
                      WHERE id = ?""", (text, c["diagnosis"], rid))
    db.execute("INSERT INTO diag_result_auth (result_id, level, action, remark, user_id) VALUES (?, 1, 'Authorised', ?, ?)",
               (rid, f"Pathology sign-out {c['case_no']}", g.user["id"]))
    db.execute("UPDATE service_orders SET work_status = 'Authorised' WHERE id = ?", (c["order_id"],))
    audit("authorise_l1", "diag_result", rid)
    return rid


@bp.route("/<int:cid>/addendum", methods=("POST",))
@requires("histopathology", "authorise")
def addendum(cid):
    """After sign-out: an addendum (appended) or an amended report (new diagnosis; the previous one kept), reason
    required for an amendment; the EMR result is updated."""
    db = get_db()
    c = _case(db, cid)
    f = request.form
    kind, text = f.get("kind"), (f.get("text") or "").strip()[:4000]
    reason = (f.get("reason") or "").strip()[:300]
    errors = []
    if not _locked(c):
        errors.append("An addendum is added after sign-out.")
    if kind not in ADDENDUM_KINDS:
        errors.append("Choose addendum or amended report.")
    if not text:
        errors.append("Enter the text.")
    if kind == "Amended report" and not reason:
        errors.append("Enter the reason for amending the report.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("pathology.view", cid=cid) + "#addenda")
    db.execute("INSERT INTO path_addenda (case_id, kind, text, reason, created_by) VALUES (?, ?, ?, ?, ?)",
               (cid, kind, text, reason or (f"Previous diagnosis: {c['diagnosis']}" if kind == "Amended report" else None),
                g.user["id"]))
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    r = db.execute("SELECT * FROM diag_results WHERE id = ?", (c["result_id"],)).fetchone()
    if kind == "Amended report":
        db.execute("UPDATE path_cases SET diagnosis = ? WHERE id = ?", (text, cid))
        new_text = (r["findings"] or "") + f"\n\nAMENDED REPORT ({stamp}, {g.user['full_name']}): {text}\nReason: {reason}"
        db.execute("UPDATE diag_results SET findings = ?, impression = ? WHERE id = ?", (new_text, text, r["id"]))
    else:
        new_text = (r["findings"] or "") + f"\n\nADDENDUM ({stamp}, {g.user['full_name']}): {text}"
        db.execute("UPDATE diag_results SET findings = ? WHERE id = ?", (new_text, r["id"]))
    audit("addendum", "path_case", cid, kind)
    db.commit()
    flash(f"{kind} added to case {c['case_no']}.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#addenda")


@bp.route("/<int:cid>/loan", methods=("POST",))
@requires("histopathology", "create")
def loan(cid):
    """Lend blocks / slides (second opinion, patient request, tumour board) and record their return."""
    db = get_db()
    _case(db, cid)
    f = request.form
    lid = f.get("loan_id", type=int)
    if lid:
        db.execute("""UPDATE path_loans SET returned_at = datetime('now', 'localtime'), returned_by = ?
                      WHERE id = ? AND case_id = ? AND returned_at IS NULL""", (g.user["id"], lid, cid))
        audit("return", "path_loan", lid)
        db.commit()
        flash("Return recorded.", "success")
        return redirect(url_for("pathology.view", cid=cid) + "#archive")
    item, to = (f.get("item") or "").strip()[:150], (f.get("lent_to") or "").strip()[:150]
    if not item or not to:
        flash("Enter what is lent and to whom.", "error")
    else:
        lid = db.execute("INSERT INTO path_loans (case_id, item, lent_to, reason, lent_by) VALUES (?, ?, ?, ?, ?)",
                         (cid, item, to, (f.get("reason") or "").strip()[:300] or None, g.user["id"])).lastrowid
        audit("create", "path_loan", lid)
        db.commit()
        flash("Loan recorded.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#archive")


@bp.route("/<int:cid>/print")
@requires("histopathology", "print")
def print_report(cid):
    db = get_db()
    c = _case(db, cid)
    if not _locked(c):
        flash("The report is printed after sign-out.", "error")
        return redirect(url_for("pathology.view", cid=cid))
    addenda = db.execute("""SELECT a.*, u.full_name AS by_name FROM path_addenda a LEFT JOIN users u ON u.id = a.created_by
                            WHERE a.case_id = ? ORDER BY a.id""", (cid,)).fetchall()
    audit("print", "path_case", cid)
    db.commit()
    return render_template("pathology/print.html", images=db.execute("SELECT * FROM path_images WHERE case_id = ? ORDER BY id", (cid,)).fetchall(), c=c, parts=parts_of(db, cid), addenda=addenda,
                           synoptic=[line.split(": ", 1) for line in (c["synoptic"] or "").splitlines() if ": " in line],
                           frozen=db.execute("SELECT * FROM path_frozen WHERE case_id = ? AND reported_at IS NOT NULL",
                                             (cid,)).fetchall())


# ---------------- HP2: second review, critical calls, images, cancer log / tumour board, turnaround ----------------

@bp.route("/<int:cid>/review", methods=("POST",))
@requires("histopathology", "authorise")
def review(cid):
    """Second pathologist's review (intradepartmental consultation): Agree / Disagree with a note."""
    db = get_db()
    c = _case(db, cid)
    decision, note = request.form.get("decision"), (request.form.get("note") or "").strip()[:500]
    if _locked(c):
        flash("The case is signed out.", "error")
    elif decision not in REVIEW_DECISIONS:
        flash("Choose agree or disagree.", "error")
    elif decision == "Disagree" and not note:
        flash("Enter the reason for disagreeing.", "error")
    else:
        db.execute("INSERT INTO path_reviews (case_id, decision, note, reviewed_by) VALUES (?, ?, ?, ?)", (cid, decision, note or None, g.user["id"]))
        audit("review", "path_case", cid, decision)
        db.commit()
        flash(f"Second review recorded: {decision}.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#review")


@bp.route("/<int:cid>/call", methods=("POST",))
@requires("histopathology", "create")
def call(cid):
    """Critical / unexpected finding called to the clinician (read-back required)."""
    db = get_db()
    _case(db, cid)
    f = request.form
    to, what = (f.get("called_to") or "").strip()[:100], (f.get("result") or "").strip()[:300]
    if not to or not what:
        flash("Enter who was called and what was reported.", "error")
    elif not f.get("read_back"):
        flash("The result must be read back by the receiver: tick read back.", "error")
    else:
        db.execute("INSERT INTO path_calls (case_id, called_to, result, read_back, called_by) VALUES (?, ?, ?, 1, ?)", (cid, to, what, g.user["id"]))
        audit("critical_call", "path_case", cid, to)
        db.commit()
        flash("Call logged.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#calls")


@bp.route("/<int:cid>/image", methods=("POST",))
@requires("histopathology", "create")
def add_image(cid):
    import os, secrets
    from flask import current_app
    db = get_db()
    _case(db, cid)
    kind = request.form.get("kind")
    up = request.files.get("file")
    ext = up.filename.rsplit(".", 1)[-1].lower() if up and up.filename and "." in up.filename else ""
    if kind not in IMAGE_KINDS:
        flash("Choose gross or microscopy.", "error")
    elif ext not in IMAGE_EXT or upload_check(up, IMAGE_EXT)[1]:
        flash("Choose a JPG, PNG or WEBP image.", "error")
    else:
        name = f"path-{cid}-{secrets.token_hex(8)}.{ext}"
        up.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
        iid = db.execute("INSERT INTO path_images (case_id, kind, file, caption, uploaded_by) VALUES (?, ?, ?, ?, ?)",
                         (cid, kind, name, (request.form.get("caption") or "").strip()[:200] or None, g.user["id"])).lastrowid
        audit("upload", "path_image", iid)
        db.commit()
        flash("Image added.", "success")
    return redirect(url_for("pathology.view", cid=cid) + "#images")


@bp.route("/image/<int:iid>")
@requires("histopathology", "view")
def image(iid):
    import os
    from flask import current_app, send_from_directory
    im = get_db().execute("SELECT * FROM path_images WHERE id = ?", (iid,)).fetchone()
    if im is None:
        abort(404)
    from .uploads import send
    return send(im["file"], IMAGE_EXT)


@bp.route("/cancer", methods=("GET", "POST"))
@requires("histopathology", "view")
def cancer():
    """Cancer case log (Saudi Cancer Registry notification, mandatory since the MOH decree of 1992) and tumour board."""
    import csv, io as _io
    from flask import Response
    db = get_db()
    if request.method == "POST":
        if not can("histopathology", "create"):
            abort(403)
        f = request.form
        kid = f.get("id", type=int)
        if f.get("what") == "notify":
            ref = (f.get("registry_ref") or "").strip()[:60]
            db.execute("""UPDATE path_cancer_cases SET notified_at = datetime('now', 'localtime'), notified_by = ?, registry_ref = ?
                          WHERE id = ? AND notified_at IS NULL""", (g.user["id"], ref or None, kid))
            audit("registry_notify", "path_cancer_case", kid)
            flash("Notification recorded.", "success")
        elif f.get("what") == "board":
            decision = (f.get("decision") or "").strip()[:1000]
            if not decision:
                flash("Enter the tumour board decision.", "error")
                return redirect(url_for("pathology.cancer"))
            db.execute("""UPDATE path_cancer_cases SET board_status = 'Discussed', board_date = ?, board_decision = ?, board_by = ?
                          WHERE id = ?""", ((f.get("board_date") or "")[:10] or date.today().isoformat(), decision, g.user["id"], kid))
            audit("tumour_board", "path_cancer_case", kid)
            flash("Tumour board decision recorded.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(url_for("pathology.cancer"))
    rows = db.execute("""SELECT k.*, c.case_no, c.diagnosis, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth
                         FROM path_cancer_cases k JOIN path_cases c ON c.id = k.case_id JOIN patients p ON p.id = k.patient_id
                         WHERE p.deleted = 0 ORDER BY k.id DESC LIMIT 500""").fetchall()
    if request.args.get("format") == "csv":
        buf = _io.StringIO()
        w = safe_csv_writer(buf)
        w.writerow(["Case", "MRN", "Patient", "Sex", "Date of birth", "Diagnosis date", "Topography", "Morphology", "Diagnosis",
                    "Notified", "Registry ref"])
        for r in rows:
            w.writerow([r["case_no"], r["mrn"], r["patient_name"], r["gender"] or "", r["date_of_birth"] or "", r["diagnosis_date"],
                        r["topography"], r["morphology"], r["diagnosis"], r["notified_at"] or "", r["registry_ref"] or ""])
        audit("export", "path_cancer_log", None)
        db.commit()
        return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=cancer-cases.csv"})
    return render_template("pathology/cancer.html", rows=rows, today_iso=date.today().isoformat())


@bp.route("/turnaround")
@requires("histopathology", "view")
def turnaround():
    """Turnaround in working days against the targets: overdue open cases and the % signed out within target per month."""
    db = get_db()
    open_rows = [{"c": c, "tat": tat_of(db, c)} for c in db.execute(f"{CASE_SQL} AND c.status != 'Reported' ORDER BY c.id").fetchall()]
    months = {}
    for c in db.execute(f"{CASE_SQL} AND c.status = 'Reported' AND c.signed_out_at >= date('now', 'localtime', '-365 days')").fetchall():
        wd, t, late = tat_of(db, c)
        m = months.setdefault(c["signed_out_at"][:7], {"n": 0, "ok": 0})
        m["n"] += 1
        m["ok"] += 0 if late else 1
    for m in months.values():
        m["pct"] = round(100 * m["ok"] / m["n"]) if m["n"] else None
    return render_template("pathology/turnaround.html", overdue=[x for x in open_rows if x["tat"][2]],
                           months=sorted(months.items(), reverse=True),
                           targets=db.execute("SELECT * FROM path_tat_targets ORDER BY case_type").fetchall())
