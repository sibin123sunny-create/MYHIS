"""Service Management: the shared engine of the Laboratory, Radiology and Cardiology worklists.

A service the doctor orders in the EMR reaches its section's worklist once the front office has
billed it (the order is on an invoice that is not cancelled). The section comes from the service
category (Master → Service Master → Categories → Worklist).

- Laboratory (lab.py): sample collection (one sample per sample type) → dispatch → acceptance (or
  rejection: the tests go back to collection) → result entry from the test's parameters
  (Master → Diagnostics Setup → Lab tests) → authorisation → print at the front office.
- Radiology / Cardiology (imaging.py): acknowledgement (accession number) → patient arrival →
  start in a room / machine (Diagnostics Setup → Rooms & resources) → completion → report, typed in
  or taken from the PACS (viewer link with the accession number, report file and key images) →
  authorisation → print of report and images.

Results are authorised level by level: the number of levels per section, their names and whether
each level must be signed by a different user are set in Diagnostics Setup → Workflow & PACS; the
privileges are the "Auth L1/L2/L3" actions of the section's Result Authorisation menu. An authoriser
can return a result for correction (it goes back to the result entry and starts again at level 1).
Authorised results show in the EMR (Clinical reports tab) for the patient's doctors.
Once a service is in progress, its invoice and encounter can't be cancelled."""
import os
import secrets
from datetime import date
from urllib.parse import quote

from .db import finite_float
from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, send_from_directory,
                   url_for)

from .db import audit, get_db
from .modules import can

SECTIONS = {
    "Laboratory": {"bp": "lab", "work_menu": "lab_results", "auth_menu": "lab_authorise", "prefix": "Lab"},
    "Radiology": {"bp": "radiology", "work_menu": "rad_worklist", "auth_menu": "rad_authorise", "prefix": "Radiology"},
    "Cardiology": {"bp": "cardiology", "work_menu": "card_worklist", "auth_menu": "card_authorise", "prefix": "Cardiology"},
}
IMAGING = ("Radiology", "Cardiology")
IMAGE_EXT = {"jpg", "jpeg", "png", "webp"}
FILE_EXT = IMAGE_EXT | {"pdf"}
LAB_STEPS = ["Collected", "Dispatched", "Accepted", "Resulted", "Authorised"]
IMAGING_STEPS = ["Acknowledged", "Arrived", "In progress", "Completed", "Resulted", "Authorised"]
VALUE_TYPES = ["Numeric", "Text", "Option"]

# ---------------- seed data (first start) ----------------

DEFAULT_SETTINGS = [
    ("Laboratory", 2, "Technologist verification", "Pathologist authorisation", None),
    ("Radiology", 1, "Radiologist authorisation", None, None),
    ("Cardiology", 1, "Cardiologist authorisation", None, None),
]
SEED_RESOURCES = [
    ("Radiology", "X-Ray Room 1", "X-Ray"), ("Radiology", "X-Ray Room 2", "X-Ray"),
    ("Radiology", "Ultrasound Room", "Ultrasound"), ("Radiology", "CT Room", "CT"), ("Radiology", "MRI Room", "MRI"),
    ("Radiology", "Mammography Room", "Mammography"),
    ("Cardiology", "ECG Room", "ECG"), ("Cardiology", "Echo Lab", "Echocardiography"),
    ("Cardiology", "TMT Room", "Stress Test"), ("Cardiology", "Holter Desk", "Holter"),
]
EDTA, SST, FLUORIDE = "Blood – EDTA (purple)", "Blood – Plain / SST (red / yellow)", "Blood – Fluoride (grey)"
POSNEG = "Negative|Positive"
# service code: sample type, [(name, unit, type, low, high, ref_text / options)]
SEED_LAB = {
    "L001": (EDTA, [("Haemoglobin", "g/dL", "Numeric", 13, 17, None), ("Total WBC count", "×10³/µL", "Numeric", 4, 11, None),
                    ("Neutrophils", "%", "Numeric", 40, 75, None), ("Lymphocytes", "%", "Numeric", 20, 45, None),
                    ("Monocytes", "%", "Numeric", 2, 10, None), ("Eosinophils", "%", "Numeric", 1, 6, None),
                    ("RBC count", "×10⁶/µL", "Numeric", 4.5, 5.5, None), ("PCV / Haematocrit", "%", "Numeric", 40, 50, None),
                    ("MCV", "fL", "Numeric", 83, 101, None), ("Platelet count", "×10³/µL", "Numeric", 150, 410, None)]),
    "L002": (EDTA, [("ESR", "mm/hr", "Numeric", 0, 20, None)]),
    "L003": (FLUORIDE, [("Fasting blood sugar", "mg/dL", "Numeric", 70, 100, None)]),
    "L004": (EDTA, [("HbA1c", "%", "Numeric", 4, 5.6, None), ("Estimated average glucose", "mg/dL", "Numeric", None, None, None)]),
    "L005": (SST, [("Total cholesterol", "mg/dL", "Numeric", 0, 200, "< 200"), ("Triglycerides", "mg/dL", "Numeric", 0, 150, "< 150"),
                   ("HDL cholesterol", "mg/dL", "Numeric", 40, 60, None), ("LDL cholesterol", "mg/dL", "Numeric", 0, 100, "< 100"),
                   ("VLDL cholesterol", "mg/dL", "Numeric", 5, 40, None)]),
    "L006": (SST, [("Total bilirubin", "mg/dL", "Numeric", 0.2, 1.2, None), ("Direct bilirubin", "mg/dL", "Numeric", 0, 0.3, None),
                   ("SGOT (AST)", "U/L", "Numeric", 0, 40, None), ("SGPT (ALT)", "U/L", "Numeric", 0, 41, None),
                   ("Alkaline phosphatase", "U/L", "Numeric", 40, 129, None), ("Total protein", "g/dL", "Numeric", 6.4, 8.3, None),
                   ("Albumin", "g/dL", "Numeric", 3.5, 5.2, None)]),
    "L007": (SST, [("Urea", "mg/dL", "Numeric", 15, 45, None), ("Creatinine", "mg/dL", "Numeric", 0.7, 1.3, None),
                   ("Uric acid", "mg/dL", "Numeric", 3.5, 7.2, None), ("Sodium", "mmol/L", "Numeric", 135, 145, None),
                   ("Potassium", "mmol/L", "Numeric", 3.5, 5.1, None), ("Chloride", "mmol/L", "Numeric", 98, 107, None)]),
    "L008": (SST, [("25-OH Vitamin D", "ng/mL", "Numeric", 30, 100, None)]),
    "L009": (SST, [("T3", "ng/mL", "Numeric", 0.8, 2.0, None), ("T4", "µg/dL", "Numeric", 5.1, 14.1, None),
                   ("TSH", "µIU/mL", "Numeric", 0.27, 4.2, None)]),
    "L010": (SST, [("C-Reactive Protein", "mg/L", "Numeric", 0, 5, "< 5")]),
    "L011": (SST, [("Dengue NS1 antigen", None, "Option", None, None, POSNEG)]),
    "L012": ("Urine", [("Colour", None, "Text", None, None, None), ("Appearance", None, "Option", None, None, "Clear|Slightly turbid|Turbid"),
                       ("pH", None, "Numeric", 4.6, 8, None), ("Specific gravity", None, "Numeric", 1.005, 1.030, None),
                       ("Protein", None, "Option", None, None, "Nil|Trace|+|++|+++"),
                       ("Sugar", None, "Option", None, None, "Nil|Trace|+|++|+++"),
                       ("Pus cells", "/hpf", "Text", None, None, None), ("RBCs", "/hpf", "Text", None, None, None),
                       ("Epithelial cells", "/hpf", "Text", None, None, None)]),
    "L013": ("Urine – sterile container", [("Culture", None, "Option", None, None, "No growth|Growth"),
                                           ("Organism isolated", None, "Text", None, None, None),
                                           ("Colony count", "CFU/mL", "Text", None, None, None)]),
    "L014": ("Blood culture bottle", [("Culture", None, "Option", None, None, "No growth after 5 days|Growth"),
                                      ("Organism isolated", None, "Text", None, None, None)]),
    "L015": ("Tissue (formalin)", []),  # histopathology: reported as text (gross, microscopy, impression)
}


# typical critical (panic) limits: (service code, parameter): (low, high) or the critical choices
SEED_CRITICAL = {
    ("L001", "Haemoglobin"): (7, 20), ("L001", "Total WBC count"): (2, 30), ("L001", "Platelet count"): (20, 1000),
    ("L003", "Fasting blood sugar"): (50, 400), ("L007", "Sodium"): (120, 160), ("L007", "Potassium"): (2.8, 6.2),
    ("L007", "Creatinine"): (None, 7), ("L014", "Culture"): "Growth",
}


def seed_critical_limits(db):
    for (code, name), lim in SEED_CRITICAL.items():
        where = """WHERE name = ? AND service_id = (SELECT id FROM services WHERE code = ?)
                   AND crit_low IS NULL AND crit_high IS NULL AND crit_options IS NULL"""
        if isinstance(lim, str):
            db.execute(f"UPDATE lab_parameters SET crit_options = ? {where}", (lim, name, code))
        else:
            db.execute(f"UPDATE lab_parameters SET crit_low = ?, crit_high = ? {where}", (*lim, name, code))


def seed_diagnostics(db):
    """Worklist sections of the default categories, workflow settings, rooms and lab test parameters,
    on first start."""
    if db.execute("SELECT 1 FROM diag_settings LIMIT 1").fetchone() is not None:
        return
    for name in SECTIONS:
        db.execute("UPDATE service_categories SET section = ? WHERE name = ? AND section IS NULL", (name, name))
    db.executemany("""INSERT OR IGNORE INTO diag_settings (section, auth_levels, level1_name, level2_name, level3_name)
                      VALUES (?, ?, ?, ?, ?)""", DEFAULT_SETTINGS)
    db.executemany("INSERT OR IGNORE INTO diag_resources (section, name, modality, sort_order) VALUES (?, ?, ?, ?)",
                   [(s, n, m, i * 10) for i, (s, n, m) in enumerate(SEED_RESOURCES, 1)])
    for code, (sample, params) in SEED_LAB.items():
        sv = db.execute("SELECT id FROM services WHERE code = ?", (code,)).fetchone()
        if sv is None or db.execute("SELECT 1 FROM lab_parameters WHERE service_id = ?", (sv[0],)).fetchone():
            continue
        db.execute("UPDATE services SET sample_type = ? WHERE id = ? AND sample_type IS NULL", (sample, sv[0]))
        for i, (name, unit, vt, low, high, extra) in enumerate(params, 1):
            db.execute("""INSERT INTO lab_parameters (service_id, name, unit, value_type, options, ref_low, ref_high,
                          ref_text, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (sv[0], name, unit, vt, extra if vt == "Option" else None, low, high,
                        None if vt == "Option" else extra, i * 10))


# ---------------- settings ----------------

def settings(db, section):
    s = db.execute("SELECT * FROM diag_settings WHERE section = ?", (section,)).fetchone()
    return s or {"section": section, "auth_levels": 1, "level1_name": None, "level2_name": None,
                 "level3_name": None, "distinct_users": 1, "pacs_url": None, "crit_escalate_min": 30,
                 "label_size": "50x25"}


def level_name(st, n):
    from .i18n import tr
    return tr(st[f"level{n}_name"]) if st[f"level{n}_name"] else tr("Level %(n)s", n=n)


def pacs_link(st, order, mrn):
    if not st["pacs_url"] or not order["accession_no"]:
        return None
    return st["pacs_url"].replace("{accession}", quote(order["accession_no"])).replace("{mrn}", quote(mrn or ""))


def next_no(db, table, col, prefix):
    prefix = f"{prefix}{date.today().year}"
    row = db.execute(f"SELECT {col} FROM {table} WHERE {col} LIKE ? ORDER BY {col} DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    return f"{prefix}{(int(row[0][len(prefix):]) + 1 if row else 1):06d}"


# ---------------- billed orders ----------------

ORDER_SQL = """SELECT o.*, c.section, v.sample_type, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth,
                      p.phone, e.encounter_no, e.encounter_type, e.encounter_at, e.token_no, d.full_name AS doctor_name,
                      b.bill_no, b.status AS bill_status, r.id AS result_id, r.status AS result_status, r.level_done,
                      r.levels_required, r.returned_reason, r.authorised_at, s.sample_no, s.status AS sample_status,
                      res.name AS resource_name, u.full_name AS ordered_by_name,
                      (SELECT COUNT(*) FROM diag_result_values x WHERE x.result_id = r.id
                       AND x.flag IN ('HH', 'LL', 'C')) AS criticals
               FROM service_orders o JOIN services v ON v.id = o.service_id
               JOIN service_categories c ON c.id = v.category_id
               JOIN patients p ON p.id = o.patient_id JOIN encounters e ON e.id = o.encounter_id
               JOIN doctors d ON d.id = e.doctor_id JOIN bills b ON b.id = o.bill_id
               LEFT JOIN diag_results r ON r.order_id = o.id LEFT JOIN lab_samples s ON s.id = o.sample_id
               LEFT JOIN diag_resources res ON res.id = o.resource_id LEFT JOIN users u ON u.id = o.ordered_by
               WHERE o.status = 'Ordered' AND b.status != 'Cancelled' AND p.deleted = 0"""


def search_clause(q, params):
    if not q:
        return ""
    params += [f"%{q}%"] * 5
    return (" AND (p.mrn LIKE ? OR p.full_name LIKE ? OR e.encounter_no LIKE ? OR o.order_no LIKE ?"
            " OR o.service_name LIKE ?)")


def billed_orders(db, section, where="", params=(), order="o.ordered_at, o.id", limit=300):
    return db.execute(f"{ORDER_SQL} AND c.section = ? {where} ORDER BY {order} LIMIT {int(limit)}",
                      [section, *params]).fetchall()


def get_order(db, oid, section):
    o = db.execute(f"{ORDER_SQL} AND o.id = ? AND c.section = ?", (oid, section)).fetchone()
    if o is None:
        abort(404)
    return o


def started_services(db, where, value):
    """Billed services already in progress in a worklist (their bill / encounter can't be cancelled)."""
    return db.execute(f"""SELECT o.service_name, o.work_status, c.section FROM service_orders o
                          JOIN services v ON v.id = o.service_id JOIN service_categories c ON c.id = v.category_id
                          WHERE {where} AND o.status = 'Ordered' AND o.work_status IS NOT NULL""", (value,)).fetchall()


def started_message(rows):
    r = rows[0]
    more = f" (and {len(rows) - 1} more)" if len(rows) > 1 else ""
    return (f"{r['service_name']}{more} is already in progress in {r['section'] or 'the department'} "
            f"({r['work_status']}): it can't be cancelled.")


# ---------------- results ----------------

def get_result(db, rid, section=None):
    r = db.execute("""SELECT r.*, u.full_name AS entered_by_name FROM diag_results r
                      LEFT JOIN users u ON u.id = r.entered_by WHERE r.id = ?""", (rid,)).fetchone()
    if r is None or (section and r["section"] != section):
        abort(404)
    return r


def result_parts(db, r):
    """Values, files and authorisation trail of a result."""
    values = db.execute("SELECT * FROM diag_result_values WHERE result_id = ? ORDER BY sort_order, id",
                        (r["id"],)).fetchall()
    files = db.execute("SELECT * FROM diag_result_files WHERE result_id = ? ORDER BY kind DESC, id", (r["id"],)).fetchall()
    trail = db.execute("""SELECT a.*, u.full_name AS user_name FROM diag_result_auth a JOIN users u ON u.id = a.user_id
                          WHERE a.result_id = ? ORDER BY a.id""", (r["id"],)).fetchall()
    return values, files, trail


def signatures(trail, r):
    """The authorisations that count (after the last return), by level."""
    out = {}
    for a in trail:
        if a["action"] == "Returned":
            out = {}
        else:
            out[a["level"]] = a
    return out if r["status"] != "Draft" else {}


def draft_result(db, o):
    """The order's result, created as a draft if there is none. Returns the row."""
    if o["result_id"] is None:
        rid = db.execute("INSERT INTO diag_results (order_id, section, entered_by) VALUES (?, ?, ?)",
                         (o["id"], o["section"], g.user["id"])).lastrowid
        audit("create", "diag_result", rid)
    return db.execute("SELECT * FROM diag_results WHERE order_id = ?", (o["id"],)).fetchone()


def ref_range(p):
    if p["ref_text"]:
        return p["ref_text"]
    if p["ref_low"] is not None and p["ref_high"] is not None:
        return f"{p['ref_low']:g} – {p['ref_high']:g}"
    if p["ref_low"] is not None:
        return f"≥ {p['ref_low']:g}"
    if p["ref_high"] is not None:
        return f"≤ {p['ref_high']:g}"
    return None


FLAG_LABEL = {"H": "High", "L": "Low", "HH": "Critical high", "LL": "Critical low", "C": "Critical"}
CRITICAL_FLAGS = ("HH", "LL", "C")


def crit_range(p):
    """Critical limits of a parameter as text, e.g. "< 2.8 or > 6.2"."""
    if p["value_type"] == "Option":
        return " / ".join((p["crit_options"] or "").split("|")) or None
    parts = []
    if p["crit_low"] is not None:
        parts.append(f"< {p['crit_low']:g}")
    if p["crit_high"] is not None:
        parts.append(f"> {p['crit_high']:g}")
    return " or ".join(parts) or None


def flag_for(p, value):
    """H / L outside the reference range; HH / LL beyond the critical limits; C for a critical choice."""
    if value in (None, ""):
        return None
    if p["value_type"] == "Option":
        return "C" if value in (p["crit_options"] or "").split("|") else None
    if p["value_type"] != "Numeric":
        return None
    v = float(value)
    if p["crit_low"] is not None and v < p["crit_low"]:
        return "LL"
    if p["crit_high"] is not None and v > p["crit_high"]:
        return "HH"
    if p["ref_low"] is not None and v < p["ref_low"]:
        return "L"
    if p["ref_high"] is not None and v > p["ref_high"]:
        return "H"
    return None


def read_values(params, form):
    """[(parameter, value)] from the entry form, and the errors."""
    out, errors = [], []
    for p in params:
        raw = " ".join(form.get(f"v_{p['id']}", "").split())[:200]
        if raw and p["value_type"] == "Numeric":
            try:
                finite_float(raw)
            except ValueError:
                errors.append(f"{p['name']}: enter a number.")
                continue
        if raw and p["value_type"] == "Option" and raw not in (p["options"] or "").split("|"):
            errors.append(f"{p['name']}: choose from the list.")
            continue
        out.append((p, raw))
    return out, errors


def save_values(db, rid, pairs):
    db.execute("DELETE FROM diag_result_values WHERE result_id = ?", (rid,))
    for p, value in pairs:
        db.execute("""INSERT INTO diag_result_values (result_id, parameter_id, name, unit, value, ref_range, flag, sort_order)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                   (rid, p["id"], p["name"], p["unit"], value or None, ref_range(p), flag_for(p, value), p["sort_order"]))


def save_files(db, rid, uploads):
    """Attach uploaded images / PDF reports. Returns an error or None."""
    files = [f for f in uploads if f and f.filename]
    from .uploads import check
    for f in files:
        if check(f, FILE_EXT)[1]:
            return f"{f.filename}: only images (JPG, PNG, WEBP) and PDF reports can be attached."
    for f in files:
        ext = f.filename.rsplit(".", 1)[-1].lower()
        name = f"diag-{rid}-{secrets.token_hex(6)}.{ext}"
        f.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
        fid = db.execute("""INSERT INTO diag_result_files (result_id, file, original_name, kind, uploaded_by)
                            VALUES (?, ?, ?, ?, ?)""",
                         (rid, name, os.path.basename(f.filename)[:120], "image" if ext in IMAGE_EXT else "report",
                          g.user["id"])).lastrowid
        audit("upload", "diag_result_file", fid)
    return None


def remove_files(db, rid, ids):
    for fid in ids:
        if db.execute("DELETE FROM diag_result_files WHERE id = ? AND result_id = ?", (fid, rid)).rowcount:
            audit("delete", "diag_result_file", fid)


def submit(db, r, o):
    """Draft → waiting for level 1."""
    st = settings(db, r["section"])
    db.execute("""UPDATE diag_results SET status = 'Pending', levels_required = ?, level_done = 0,
                  submitted_at = datetime('now', 'localtime'), returned_reason = NULL WHERE id = ?""",
               (st["auth_levels"], r["id"]))
    db.execute("UPDATE service_orders SET work_status = 'Resulted' WHERE id = ?", (o["id"],))
    audit("submit", "diag_result", r["id"])


def next_level(r):
    return r["level_done"] + 1 if r["status"] == "Pending" else None


def can_sign(r, trail=None):
    """(True, None) if the user may authorise the next level, else (False, why)."""
    n = next_level(r)
    if n is None:
        return False, "This result is not waiting for authorisation."
    if not can(SECTIONS[r["section"]]["auth_menu"], f"level{n}"):
        return False, f"You don't hold the level {n} authorisation privilege."
    db = get_db()
    st = settings(db, r["section"])
    if st["distinct_users"]:
        signed = signatures(trail if trail is not None else result_parts(db, r)[2], r)
        if any(a["user_id"] == g.user["id"] for a in signed.values()):
            return False, "You signed an earlier level of this result: another user must sign this level."
    return True, None


def authorise(db, r, o, remark):
    n = next_level(r)
    db.execute("INSERT INTO diag_result_auth (result_id, level, action, remark, user_id) VALUES (?, ?, 'Authorised', ?, ?)",
               (r["id"], n, remark or None, g.user["id"]))
    if n >= r["levels_required"]:
        db.execute("""UPDATE diag_results SET level_done = ?, status = 'Authorised',
                      authorised_at = datetime('now', 'localtime') WHERE id = ?""", (n, r["id"]))
        db.execute("UPDATE service_orders SET work_status = 'Authorised' WHERE id = ?", (o["id"],))
        from .critical import raise_alert
        raise_alert(db, r["id"])
    else:
        db.execute("UPDATE diag_results SET level_done = ? WHERE id = ?", (n, r["id"]))
    audit(f"authorise_l{n}", "diag_result", r["id"])
    return n >= r["levels_required"]


def return_result(db, r, o, reason):
    db.execute("INSERT INTO diag_result_auth (result_id, level, action, remark, user_id) VALUES (?, ?, 'Returned', ?, ?)",
               (r["id"], next_level(r), reason, g.user["id"]))
    db.execute("UPDATE diag_results SET status = 'Draft', level_done = 0, returned_reason = ? WHERE id = ?",
               (reason, r["id"]))
    db.execute("UPDATE service_orders SET work_status = ? WHERE id = ?",
               ("Accepted" if r["section"] == "Laboratory" else "Completed", o["id"]))
    audit("return", "diag_result", r["id"])


# ---------------- shared pages: authorisation, result view, files ----------------

def authorise_list(section):
    """Results waiting for authorisation (and the recently authorised ones)."""
    db = get_db()
    st = settings(db, section)
    show = request.args.get("show", "pending")
    q = request.args.get("q", "").strip()
    params = []
    where = search_clause(q, params)
    if show == "done":
        day = request.args.get("date", date.today().isoformat())
        where += " AND r.status = 'Authorised' AND date(r.authorised_at) = ?"
        params.append(day)
        rows = billed_orders(db, section, where, params, "r.authorised_at DESC")
    else:
        day = None
        rows = billed_orders(db, section, where + " AND r.status = 'Pending'", params,
                             "CASE o.priority WHEN 'STAT' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END, r.submitted_at")
    menu = SECTIONS[section]["auth_menu"]
    mine = [n for n in (1, 2, 3) if can(menu, f"level{n}")]
    return render_template("diag/authorise_list.html", section=section, ep=SECTIONS[section]["bp"], rows=rows,
                           st=st, show=show, q=q, day=day, mine=mine, level_name=level_name)


def _qc_blocked(db, r, values):
    """LQC gate: a lab result can't be signed while a parameter's QC failed or wasn't run (QC supervisors may override
    with a reason). Returns True when blocked (message flashed)."""
    from .lab_qc import qc_problem
    from .modules import can as _can
    why = qc_problem(db, [v["parameter_id"] for v in values])
    if not why:
        return False
    reason = (request.form.get("qc_override") or "").strip()[:300]
    if reason and _can("lab_qc", "approve"):
        audit("qc_override", "diag_result", r["id"], reason)
        return False
    flash(why + (" A QC supervisor can override with a reason." if not _can("lab_qc", "approve") else " Enter the override reason to sign anyway."), "error")
    return True


def authorise_result(section, rid):
    db = get_db()
    r = get_result(db, rid, section)
    o = get_order(db, r["order_id"], section)
    values, files, trail = result_parts(db, r)
    if request.method == "POST":
        ok, why = can_sign(r, trail)
        action = request.form.get("action")
        if not ok:
            flash(why, "error")
        elif action != "return" and section == "Laboratory" and _qc_blocked(db, r, values):
            pass  # flashed by _qc_blocked
        elif action == "return":
            reason = request.form.get("reason", "").strip()[:300]
            if not reason:
                flash("Enter what must be corrected.", "error")
            else:
                return_result(db, r, o, reason)
                db.commit()
                flash(f"{o['service_name']} for {o['patient_name']} returned for correction.", "success")
                return redirect(url_for(f"{SECTIONS[section]['bp']}.authorise"))
        else:
            from .rad_safety import after_authorise, authorise_problem
            problem = authorise_problem(db, r)
            if problem:
                flash(problem, "error")
                return redirect(request.url)
            final = authorise(db, r, o, request.form.get("remark", "").strip()[:300])
            if final and section == "Radiology":
                after_authorise(db, r)
            db.commit()
            flash(f"{o['service_name']} for {o['patient_name']} " +
                  ("authorised: it is now visible in the EMR." if final
                   else f"signed at level {r['level_done'] + 1}; waiting for level {r['level_done'] + 2}."), "success")
            return redirect(url_for(f"{SECTIONS[section]['bp']}.authorise"))
        return redirect(request.url)
    st = settings(db, section)
    ok, why = can_sign(r, trail)
    return render_template("diag/result_view.html", r=r, o=o, values=values, files=files, trail=trail, st=st,
                           sig=signatures(trail, r), level_name=level_name, mode="authorise", can_sign=ok, why=why,
                           ep=SECTIONS[section]["bp"], pacs=pacs_link(st, o, o["mrn"]))


def may_see(r):
    """Staff of the section see every result; EMR users see authorised results of their patients."""
    sec = SECTIONS[r["section"]]
    if can(sec["work_menu"]) or can(sec["auth_menu"]) or (r["section"] == "Laboratory" and can("lab_reports")):
        return True
    if r["status"] == "Authorised" and can("emr_patients"):
        from .emr import chart_patient
        o = get_db().execute("SELECT patient_id FROM service_orders WHERE id = ?", (r["order_id"],)).fetchone()
        chart_patient(o["patient_id"])  # aborts if the doctor may not open this patient
        return True
    return False


def send_file(fid):
    db = get_db()
    f = db.execute("SELECT * FROM diag_result_files WHERE id = ?", (fid,)).fetchone()
    if f is None:
        abort(404)
    if not may_see(get_result(db, f["result_id"])):
        abort(403)
    from .uploads import send
    return send(f["file"], FILE_EXT, download_name=f["original_name"] or f["file"])


def emr_results(db, pid):
    """Authorised results of the patient, newest first, for the EMR."""
    return db.execute("""SELECT r.id, r.section, r.authorised_at, o.service_name, o.service_code, o.order_no,
                                o.category_name, e.encounter_no,
                                (SELECT COUNT(*) FROM diag_result_values x WHERE x.result_id = r.id AND x.flag IS NOT NULL) AS flags,
                                (SELECT COUNT(*) FROM diag_result_values x WHERE x.result_id = r.id
                                 AND x.flag IN ('HH', 'LL', 'C')) AS criticals,
                                (SELECT COUNT(*) FROM diag_result_files x WHERE x.result_id = r.id AND x.kind = 'image') AS images
                         FROM diag_results r JOIN service_orders o ON o.id = r.order_id
                         JOIN encounters e ON e.id = o.encounter_id
                         WHERE o.patient_id = ? AND r.status = 'Authorised'
                         ORDER BY r.authorised_at DESC""", (pid,)).fetchall()


def emr_result_page(rid):
    db = get_db()
    r = get_result(db, rid)
    if r["status"] != "Authorised":
        abort(404)
    o = db.execute(f"{ORDER_SQL} AND o.id = ?", (r["order_id"],)).fetchone()
    if o is None:
        abort(404)
    from .emr import chart_patient
    chart_patient(o["patient_id"])
    values, files, trail = result_parts(db, r)
    st = settings(db, r["section"])
    return render_template("diag/result_view.html", r=r, o=o, values=values, files=files, trail=trail, st=st,
                           sig=signatures(trail, r), level_name=level_name, mode="emr", ep=None,
                           pacs=pacs_link(st, o, o["mrn"]))


bp = Blueprint("diag", __name__, url_prefix="/diagnostics")


@bp.route("/file/<int:fid>")
def file(fid):
    """An image or report file of a result (staff of the section; doctors once authorised)."""
    if g.get("user") is None:
        return redirect(url_for("auth.login", next=request.path))
    return send_file(fid)
