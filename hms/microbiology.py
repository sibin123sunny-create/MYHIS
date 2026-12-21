"""Microbiology and the cumulative antibiogram (MB).

A case is accessioned from a billed lab order whose service sub-category is *Microbiology*. The case holds the Gram
stain, the culture status, the isolates (organism, colony count, significance, resistance markers) and their
antimicrobial susceptibility tests (S / I / R entered by the microbiologist – breakpoint tables are licensed, so the
interpretation is not computed; *report* marks what the clinician sees – cascade reporting). A preliminary and a final
report are written into the order's `diag_results` (Authorised, one level) so they appear on the EMR. Isolates with an
alert marker (MRSA, VRE, ESBL, carbapenemase …) are listed for infection control. The cumulative antibiogram follows
CLSI M39: first isolate per patient per organism in the period, % susceptible, fewer than 30 isolates flagged.
"""
import csv
import io
from datetime import date, datetime

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .security import csv_writer as safe_csv_writer
from .modules import can, requires

bp = Blueprint("micro", __name__, url_prefix="/service/microbiology")

SPECIMENS = ["Urine (mid-stream)", "Urine (catheter)", "Blood", "Wound swab", "Pus", "Sputum", "Tracheal aspirate",
             "Stool", "CSF", "Throat swab", "Nasal swab (screening)", "Rectal swab (screening)", "Body fluid", "Tissue",
             "Other"]
STATUSES = ["Received", "Incubating", "Preliminary", "Final"]
SIGNIFICANCE = ["Significant", "Possible contaminant", "Mixed growth", "Normal flora"]
MARKERS = ["MRSA", "VRE", "ESBL", "Carbapenemase (CRE / CPE)", "MDR Acinetobacter", "MDR Pseudomonas",
           "C. difficile toxin"]
RESULTS = ["S", "I", "R"]
METHODS = ["Disk diffusion", "MIC"]
GRAMS = ["Gram-positive", "Gram-negative", "Fungus", "Other"]
MIN_ISOLATES = 30
REPORT_KINDS = ["Interim", "Preliminary", "Final", "Amended"]
BOTTLE_TYPES = ["Aerobic", "Anaerobic", "Paediatric"]
BOTTLE_STATUSES = ["Incubating", "Positive", "No growth"]
READINGS = ["No growth", "Growth seen", "Positive flag", "Subcultured"]
# incubation before a no-growth final (hours): blood 5 days (Cumitech 1C), urine 48 h, CSF / stool 72 h, others 48 h
SEED_INCUBATION = [("Blood", 120), ("Urine (mid-stream)", 48), ("Urine (catheter)", 48), ("CSF", 72), ("Stool", 72)]
DEFAULT_INCUBATION = 48
GROUPS = ["Enterobacterales", "Pseudomonas", "Acinetobacter", "Staphylococci", "Enterococci", "Streptococci", "Yeasts"]
SEED_GROUPS = {"Escherichia coli": "Enterobacterales", "Klebsiella pneumoniae": "Enterobacterales", "Proteus mirabilis": "Enterobacterales",
               "Enterobacter cloacae": "Enterobacterales", "Serratia marcescens": "Enterobacterales", "Salmonella species": "Enterobacterales",
               "Pseudomonas aeruginosa": "Pseudomonas", "Acinetobacter baumannii": "Acinetobacter",
               "Staphylococcus aureus": "Staphylococci", "Coagulase-negative staphylococci": "Staphylococci",
               "Enterococcus faecalis": "Enterococci", "Enterococcus faecium": "Enterococci",
               "Streptococcus pneumoniae": "Streptococci", "Streptococcus pyogenes": "Streptococci",
               "Candida albicans": "Yeasts", "Candida auris": "Yeasts"}
# panels per group (tier 1 = routinely reported first line … CLSI M100 style; the hospital edits them)
SEED_PANELS = {
    "Enterobacterales": [("Ampicillin", 1), ("Amoxicillin-clavulanate", 1), ("Cefazolin", 1), ("Ceftriaxone", 1), ("Gentamicin", 1),
                         ("Trimethoprim-sulfamethoxazole", 1), ("Ciprofloxacin", 1), ("Nitrofurantoin", 1), ("Piperacillin-tazobactam", 2),
                         ("Ceftazidime", 2), ("Cefepime", 2), ("Ertapenem", 2), ("Meropenem", 2), ("Imipenem", 2), ("Amikacin", 2),
                         ("Levofloxacin", 2), ("Colistin", 3)],
    "Pseudomonas": [("Piperacillin-tazobactam", 1), ("Ceftazidime", 1), ("Cefepime", 1), ("Gentamicin", 1), ("Ciprofloxacin", 1),
                    ("Levofloxacin", 1), ("Meropenem", 2), ("Imipenem", 2), ("Amikacin", 2), ("Colistin", 3)],
    "Acinetobacter": [("Piperacillin-tazobactam", 1), ("Ceftazidime", 1), ("Cefepime", 1), ("Gentamicin", 1), ("Ciprofloxacin", 1),
                      ("Trimethoprim-sulfamethoxazole", 1), ("Meropenem", 2), ("Imipenem", 2), ("Amikacin", 2), ("Tetracycline", 2), ("Colistin", 3)],
    "Staphylococci": [("Oxacillin / cefoxitin screen", 1), ("Erythromycin", 1), ("Clindamycin", 1), ("Trimethoprim-sulfamethoxazole", 1),
                      ("Tetracycline", 1), ("Gentamicin", 2), ("Levofloxacin", 2), ("Nitrofurantoin", 2), ("Vancomycin", 2), ("Linezolid", 3)],
    "Enterococci": [("Ampicillin", 1), ("Nitrofurantoin", 1), ("Vancomycin", 1), ("Gentamicin", 2), ("Linezolid", 3)],
    "Streptococci": [("Erythromycin", 1), ("Clindamycin", 1), ("Ceftriaxone", 1), ("Levofloxacin", 2), ("Tetracycline", 2), ("Vancomycin", 2)],
    "Yeasts": [("Fluconazole", 1)]}
# intrinsic resistance (CLSI M100 Appendix B / EUCAST expected phenotypes – common examples, editable)
SEED_INTRINSIC = {"Klebsiella pneumoniae": ["Ampicillin"],
                  "Enterobacter cloacae": ["Ampicillin", "Amoxicillin-clavulanate", "Cefazolin"],
                  "Serratia marcescens": ["Ampicillin", "Amoxicillin-clavulanate", "Cefazolin", "Colistin", "Nitrofurantoin"],
                  "Proteus mirabilis": ["Colistin", "Nitrofurantoin", "Tetracycline"],
                  "Pseudomonas aeruginosa": ["Ampicillin", "Amoxicillin-clavulanate", "Cefazolin", "Ceftriaxone", "Ertapenem",
                                             "Trimethoprim-sulfamethoxazole", "Tetracycline"],
                  "Acinetobacter baumannii": ["Ampicillin", "Amoxicillin-clavulanate", "Cefazolin", "Ertapenem"],
                  "Enterococcus faecalis": ["Cefazolin", "Ceftriaxone", "Clindamycin", "Trimethoprim-sulfamethoxazole"],
                  "Enterococcus faecium": ["Cefazolin", "Ceftriaxone", "Clindamycin", "Trimethoprim-sulfamethoxazole"],
                  "Candida auris": ["Fluconazole"]}
# cascade: (group, antibiotic shown only if trigger is R)
SEED_CASCADE = [("Enterobacterales", "Ertapenem", "Ceftriaxone"), ("Enterobacterales", "Meropenem", "Ceftriaxone"),
                ("Enterobacterales", "Imipenem", "Ceftriaxone"), ("Enterobacterales", "Cefepime", "Ceftriaxone"),
                ("Enterobacterales", "Amikacin", "Gentamicin"), ("Enterobacterales", "Colistin", "Meropenem"),
                ("Pseudomonas", "Meropenem", "Piperacillin-tazobactam"), ("Pseudomonas", "Imipenem", "Piperacillin-tazobactam"),
                ("Pseudomonas", "Colistin", "Meropenem"), ("Acinetobacter", "Colistin", "Meropenem"),
                ("Staphylococci", "Vancomycin", "Oxacillin / cefoxitin screen"), ("Staphylococci", "Linezolid", "Oxacillin / cefoxitin screen"),
                ("Enterococci", "Linezolid", "Vancomycin")]
SEED_ORGANISMS = [("Escherichia coli", "Gram-negative"), ("Klebsiella pneumoniae", "Gram-negative"),
                  ("Pseudomonas aeruginosa", "Gram-negative"), ("Acinetobacter baumannii", "Gram-negative"),
                  ("Proteus mirabilis", "Gram-negative"), ("Enterobacter cloacae", "Gram-negative"),
                  ("Serratia marcescens", "Gram-negative"), ("Salmonella species", "Gram-negative"),
                  ("Staphylococcus aureus", "Gram-positive"), ("Coagulase-negative staphylococci", "Gram-positive"),
                  ("Enterococcus faecalis", "Gram-positive"), ("Enterococcus faecium", "Gram-positive"),
                  ("Streptococcus pneumoniae", "Gram-positive"), ("Streptococcus pyogenes", "Gram-positive"),
                  ("Candida albicans", "Fungus"), ("Candida auris", "Fungus")]
SEED_ANTIBIOTICS = [("Ampicillin", "Penicillins"), ("Amoxicillin-clavulanate", "Penicillins"),
                    ("Piperacillin-tazobactam", "Penicillins"), ("Oxacillin / cefoxitin screen", "Penicillins"),
                    ("Cefazolin", "Cephalosporins"), ("Ceftriaxone", "Cephalosporins"), ("Ceftazidime", "Cephalosporins"),
                    ("Cefepime", "Cephalosporins"), ("Meropenem", "Carbapenems"), ("Imipenem", "Carbapenems"),
                    ("Ertapenem", "Carbapenems"), ("Gentamicin", "Aminoglycosides"), ("Amikacin", "Aminoglycosides"),
                    ("Ciprofloxacin", "Fluoroquinolones"), ("Levofloxacin", "Fluoroquinolones"),
                    ("Trimethoprim-sulfamethoxazole", "Folate inhibitors"), ("Nitrofurantoin", "Nitrofurans"),
                    ("Vancomycin", "Glycopeptides"), ("Linezolid", "Oxazolidinones"), ("Clindamycin", "Lincosamides"),
                    ("Erythromycin", "Macrolides"), ("Tetracycline", "Tetracyclines"), ("Colistin", "Polymyxins"),
                    ("Fluconazole", "Antifungals")]
SEED_SERVICES = [("MB01", "Wound swab culture & sensitivity", 500), ("MB02", "Sputum culture & sensitivity", 500),
                 ("MB03", "Stool culture", 450)]


def seed_microbiology(db):
    """Organisms, antibiotics and the starter culture services (when their codes are free) – existing databases too."""
    if not db.execute("SELECT 1 FROM micro_organisms LIMIT 1").fetchone():
        db.executemany("INSERT INTO micro_organisms (name, gram) VALUES (?, ?)", SEED_ORGANISMS)
    if not db.execute("SELECT 1 FROM micro_incubation LIMIT 1").fetchone():
        db.executemany("INSERT INTO micro_incubation (specimen, hours) VALUES (?, ?)", SEED_INCUBATION)
    if not db.execute("SELECT 1 FROM micro_antibiotics LIMIT 1").fetchone():
        db.executemany("INSERT INTO micro_antibiotics (name, drug_class, sort_order) VALUES (?, ?, ?)",
                       [(n, c, i * 10) for i, (n, c) in enumerate(SEED_ANTIBIOTICS, 1)])
    seed_rules(db)
    sub = db.execute("""SELECT s.id, s.category_id FROM service_subcategories s JOIN service_categories c ON c.id = s.category_id
                        WHERE c.name = 'Laboratory' AND s.name = 'Microbiology'""").fetchone()
    if sub:
        for code, name, price in SEED_SERVICES:
            db.execute("""INSERT OR IGNORE INTO services (code, name, category_id, subcategory_id, price)
                          VALUES (?, ?, ?, ?, ?)""", (code, name, sub["category_id"], sub["id"], price))


def seed_rules(db):
    """Organism groups, panels, intrinsic resistance, cascade rules and antibiotic → generic links (each only while empty /
    unset, so the hospital's edits are kept)."""
    orgs = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM micro_organisms")}
    abx = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM micro_antibiotics")}
    for name, grp in SEED_GROUPS.items():
        if name in orgs:
            db.execute("UPDATE micro_organisms SET group_name = ? WHERE id = ? AND group_name IS NULL", (grp, orgs[name]))
    if not db.execute("SELECT 1 FROM micro_panels LIMIT 1").fetchone():
        for grp, rows in SEED_PANELS.items():
            db.executemany("INSERT OR IGNORE INTO micro_panels (group_name, antibiotic_id, tier) VALUES (?, ?, ?)",
                           [(grp, abx[a], t) for a, t in rows if a in abx])
    if not db.execute("SELECT 1 FROM micro_intrinsic LIMIT 1").fetchone():
        for org, names in SEED_INTRINSIC.items():
            if org in orgs:
                db.executemany("INSERT OR IGNORE INTO micro_intrinsic (organism_id, antibiotic_id) VALUES (?, ?)",
                               [(orgs[org], abx[a]) for a in names if a in abx])
    if not db.execute("SELECT 1 FROM micro_cascade LIMIT 1").fetchone():
        db.executemany("INSERT OR IGNORE INTO micro_cascade (group_name, antibiotic_id, trigger_id) VALUES (?, ?, ?)",
                       [(g_, abx[a], abx[t]) for g_, a, t in SEED_CASCADE if a in abx and t in abx])
    for a in db.execute("SELECT id, name FROM micro_antibiotics WHERE generic_id IS NULL").fetchall():
        first = a["name"].split(" ")[0].split("-")[0].split("/")[0].strip()
        gen = db.execute("SELECT id FROM drug_generics WHERE name = ? COLLATE NOCASE OR name LIKE ? COLLATE NOCASE ORDER BY length(name) LIMIT 1",
                         (a["name"], first + "%")).fetchone()
        if gen:
            db.execute("UPDATE micro_antibiotics SET generic_id = ? WHERE id = ?", (gen["id"], a["id"]))


def panel_for(db, organism_id):
    """The antibiotics to test for this organism: its group's panel (tier order), else every active antibiotic; with the
    intrinsic-resistance flag."""
    org = db.execute("SELECT * FROM micro_organisms WHERE id = ?", (organism_id,)).fetchone()
    intrinsic = {r["antibiotic_id"] for r in db.execute("SELECT antibiotic_id FROM micro_intrinsic WHERE organism_id = ?", (organism_id,))}
    rows = db.execute("""SELECT b.*, p.tier FROM micro_panels p JOIN micro_antibiotics b ON b.id = p.antibiotic_id
                         WHERE p.group_name = ? AND b.active = 1 ORDER BY p.tier, b.sort_order, b.name""",
                      (org["group_name"],)).fetchall() if org and org["group_name"] else []
    if not rows:
        rows = db.execute("SELECT b.*, NULL AS tier FROM micro_antibiotics b WHERE b.active = 1 ORDER BY b.sort_order, b.name").fetchall()
    have = {r["id"] for r in rows}
    extra = db.execute(f"""SELECT b.*, NULL AS tier FROM micro_antibiotics b WHERE b.id IN ({','.join('?' * len(intrinsic)) or 'NULL'})""",
                       list(intrinsic)).fetchall()
    rows = list(rows) + [b for b in extra if b["id"] not in have]
    return [{"b": b, "intrinsic": b["id"] in intrinsic} for b in rows]


def apply_cascade(db, iid):
    """Cascade (selective) reporting: an antibiotic with a cascade rule for the organism's group is reported only when
    its trigger tested R, unless the microbiologist forced it."""
    grp = db.execute("""SELECT o.group_name FROM micro_isolates i JOIN micro_organisms o ON o.id = i.organism_id WHERE i.id = ?""",
                     (iid,)).fetchone()["group_name"]
    if not grp:
        return 0
    results = {r["antibiotic_id"]: r["result"] for r in db.execute("SELECT antibiotic_id, result FROM micro_ast WHERE isolate_id = ?", (iid,))}
    n = 0
    for rule in db.execute("SELECT * FROM micro_cascade WHERE group_name = ?", (grp,)).fetchall():
        if rule["antibiotic_id"] in results and results.get(rule["trigger_id"]) != "R":
            n += db.execute("UPDATE micro_ast SET reported = 0 WHERE isolate_id = ? AND antibiotic_id = ? AND forced = 0",
                            (iid, rule["antibiotic_id"])).rowcount
    return n


def cascade_rules(db, grp):
    return {r["antibiotic_id"]: r["trigger"] for r in db.execute(
        """SELECT c.antibiotic_id, t.name AS trigger FROM micro_cascade c JOIN micro_antibiotics t ON t.id = c.trigger_id
           WHERE c.group_name = ?""", (grp,))} if grp else {}


def bug_drug_mismatches(db, patient_id=None, days=30):
    """Active medications whose generic tested R on a significant isolate reported (preliminary / final) for the same
    patient in the last `days` days."""
    where, params = "", [f"-{days} days"]
    if patient_id:
        where, params = " AND m.patient_id = ?", params + [patient_id]
    return db.execute(f"""SELECT DISTINCT m.id AS medication_id, m.drug, m.patient_id, p.full_name AS patient_name, p.mrn,
                                 o.name AS organism, ab.name AS antibiotic, c.case_no, c.id AS case_id
                          FROM medications m JOIN micro_antibiotics ab ON ab.generic_id = m.generic_id
                          JOIN micro_ast a ON a.antibiotic_id = ab.id AND a.result = 'R'
                          JOIN micro_isolates i ON i.id = a.isolate_id AND i.significance = 'Significant'
                          JOIN micro_organisms o ON o.id = i.organism_id
                          JOIN micro_cases c ON c.id = i.case_id AND c.patient_id = m.patient_id
                          JOIN patients p ON p.id = m.patient_id
                          WHERE m.status = 'Active' AND c.status IN ('Preliminary', 'Final')
                            AND c.received_at >= datetime('now', 'localtime', ?) AND p.deleted = 0{where}
                          ORDER BY p.full_name""", params).fetchall()


ORDERS_SQL = """SELECT o.*, p.full_name AS patient_name, p.mrn, e.encounter_no, e.encounter_type, d.full_name AS doctor_name
                FROM service_orders o JOIN services v ON v.id = o.service_id
                JOIN service_subcategories sc ON sc.id = v.subcategory_id JOIN patients p ON p.id = o.patient_id
                JOIN encounters e ON e.id = o.encounter_id JOIN doctors d ON d.id = e.doctor_id JOIN bills b ON b.id = o.bill_id
                WHERE o.status = 'Ordered' AND b.status != 'Cancelled' AND p.deleted = 0 AND sc.name = 'Microbiology'"""

CASE_SQL = """SELECT c.*, o.service_name, o.order_no, o.encounter_id, e.encounter_no, e.encounter_type,
                     p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, d.full_name AS doctor_name,
                     fu.full_name AS final_by_name
              FROM micro_cases c JOIN service_orders o ON o.id = c.order_id JOIN encounters e ON e.id = o.encounter_id
              JOIN patients p ON p.id = c.patient_id JOIN doctors d ON d.id = e.doctor_id
              LEFT JOIN users fu ON fu.id = c.final_by WHERE p.deleted = 0"""


def _case(db, cid):
    c = db.execute(f"{CASE_SQL} AND c.id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


def isolates_of(db, cid):
    out = []
    for i in db.execute("""SELECT i.*, o.name AS organism, o.gram FROM micro_isolates i
                           JOIN micro_organisms o ON o.id = i.organism_id WHERE i.case_id = ? ORDER BY i.id""", (cid,)).fetchall():
        ast = db.execute("""SELECT a.*, b.name AS antibiotic, b.drug_class FROM micro_ast a
                            JOIN micro_antibiotics b ON b.id = a.antibiotic_id WHERE a.isolate_id = ?
                            ORDER BY b.sort_order, b.name""", (i["id"],)).fetchall()
        out.append({"i": i, "ast": ast, "markers": [m for m in (i["markers"] or "").split("|") if m]})
    return out


def incubation_hours(db, specimen):
    r = db.execute("SELECT hours FROM micro_incubation WHERE specimen = ?", (specimen,)).fetchone()
    return r["hours"] if r else DEFAULT_INCUBATION


def hours_incubated(c, now=None):
    try:
        start = datetime.strptime((c["plated_at"] or c["received_at"])[:16], "%Y-%m-%d %H:%M")
        return int(((now or datetime.now()) - start).total_seconds() // 3600)
    except (TypeError, ValueError):
        return 0


def ttp_hours(b):
    """Time to positivity of a blood culture bottle (hours from loading to the positive flag)."""
    try:
        return round((datetime.strptime(b["flagged_at"][:16], "%Y-%m-%d %H:%M")
                      - datetime.strptime(b["loaded_at"][:16], "%Y-%m-%d %H:%M")).total_seconds() / 3600, 1)
    except (TypeError, ValueError):
        return None


def bottles_of(db, cid):
    return [{"b": b, "ttp": ttp_hours(b)} for b in db.execute("SELECT * FROM micro_bottles WHERE case_id = ? ORDER BY id", (cid,)).fetchall()]


def report_text(db, c, kind):
    """The report for the EMR: Gram stain, bottles (time to positivity), isolates with the antibiotics to report, or the
    no-growth statement (interim: incubation continuing; final: hours / days incubated)."""
    header = {"Interim": "INTERIM REPORT", "Preliminary": "PRELIMINARY REPORT", "Final": "FINAL REPORT",
              "Amended": "AMENDED FINAL REPORT"}[kind]
    rows = [f"{header} – {c['case_no']} – {c['specimen']}" + (f" ({c['source']})" if c["source"] else "")]
    if kind == "Amended" and c["amend_reason"]:
        rows.append("Reason for amendment: " + c["amend_reason"])
    if c["gram_stain"]:
        rows.append("Gram stain: " + c["gram_stain"])
    for x in bottles_of(db, c["id"]):
        b = x["b"]
        line = f"Bottle {b['bottle_type'].lower()}" + (f" ({b['site']})" if b["site"] else "") + f": {b['status'].lower()}"
        if x["ttp"] is not None:
            line += f" – positive after {x['ttp']} h"
        rows.append(line)
    isolates = isolates_of(db, c["id"])
    hours = max(c["no_growth_hours"] or 0, hours_incubated(c))
    if not isolates:
        if kind == "Interim":
            rows.append(f"No growth at {hours} hours – incubation continuing.")
        elif kind in ("Final", "Amended"):
            rows.append(f"No growth after {hours // 24} days ({hours} hours) of incubation." if hours >= 24
                        else f"No growth after {hours} hours of incubation.")
    for n, x in enumerate(isolates, 1):
        i = x["i"]
        line = f"Isolate {n}: {i['organism']}"
        if i["colony_count"]:
            line += f", {i['colony_count']}"
        line += f" – {i['significance']}"
        if x["markers"]:
            line += " – ALERT: " + ", ".join(x["markers"])
        rows.append(line)
        shown = [a for a in x["ast"] if a["reported"]]
        if shown:
            rows.append("  " + "; ".join(f"{a['antibiotic']} {a['result']}" + (f" ({a['value']})" if a["value"] else "")
                                         for a in shown))
    if c["comment"]:
        rows.append("Comment: " + c["comment"])
    return "\n".join(rows)


def _write_result(db, c, kind):
    """Save the report as the next version and put it on the order's EMR result (latest first, earlier versions listed)."""
    text = report_text(db, c, kind)
    v = (db.execute("SELECT MAX(version) FROM micro_reports WHERE case_id = ?", (c["id"],)).fetchone()[0] or 0) + 1
    db.execute("INSERT INTO micro_reports (case_id, version, kind, text, created_by) VALUES (?, ?, ?, ?, ?)",
               (c["id"], v, kind, text, g.user["id"]))
    earlier = db.execute("SELECT version, kind, created_at FROM micro_reports WHERE case_id = ? AND version < ? ORDER BY version DESC",
                         (c["id"], v)).fetchall()
    findings = text + ("\n\nEarlier reports: " + "; ".join(f"v{e['version']} {e['kind']} {e['created_at'][:16]}" for e in earlier)
                       if earlier else "")
    isolates = isolates_of(db, c["id"])
    impression = "; ".join(x["i"]["organism"] for x in isolates) if isolates else (
        "No growth so far" if kind == "Interim" else "No growth")
    r = db.execute("SELECT * FROM diag_results WHERE order_id = ?", (c["order_id"],)).fetchone()
    if r is None:
        rid = db.execute("""INSERT INTO diag_results (order_id, section, findings, impression, status, levels_required,
                                level_done, entered_by, submitted_at, authorised_at)
                            VALUES (?, 'Laboratory', ?, ?, 'Authorised', 1, 1, ?, datetime('now', 'localtime'),
                                    datetime('now', 'localtime'))""", (c["order_id"], findings, impression, g.user["id"])).lastrowid
    else:
        rid = r["id"]
        db.execute("""UPDATE diag_results SET findings = ?, impression = ?, status = 'Authorised', levels_required = 1,
                      level_done = 1, authorised_at = datetime('now', 'localtime') WHERE id = ?""", (findings, impression, rid))
    db.execute("INSERT INTO diag_result_auth (result_id, level, action, remark, user_id) VALUES (?, 1, 'Authorised', ?, ?)",
               (rid, f"Microbiology v{v} {kind.lower()} {c['case_no']}", g.user["id"]))
    db.execute("UPDATE service_orders SET work_status = 'Authorised' WHERE id = ?", (c["order_id"],))
    audit("authorise_l1", "diag_result", rid)
    return rid


@bp.route("/")
@requires("microbiology", "view")
def index():
    db = get_db()
    tab = request.args.get("tab") or "To receive"
    if tab == "To receive":
        rows = db.execute(f"""{ORDERS_SQL} AND NOT EXISTS (SELECT 1 FROM micro_cases c WHERE c.order_id = o.id)
                              ORDER BY o.ordered_at LIMIT 300""").fetchall()
        cases = []
    elif tab == "Incubation due":
        cases = [c for c in db.execute(f"{CASE_SQL} AND c.status != 'Final' ORDER BY c.id LIMIT 500").fetchall()
                 if hours_incubated(c) >= incubation_hours(db, c["specimen"])]
        rows = []
    else:
        where, params = ("c.status = ?", [tab]) if tab in STATUSES else ("c.status != 'Final'", [])
        cases = db.execute(f"{CASE_SQL} AND {where} ORDER BY c.id DESC LIMIT 300", params).fetchall()
        rows = []
    return render_template("micro/index.html", tab=tab, rows=rows, cases=cases, statuses=STATUSES,
                           hours_incubated=hours_incubated, incubation=lambda sp: incubation_hours(db, sp))


@bp.route("/receive/<int:oid>", methods=("GET", "POST"))
@requires("microbiology", "create")
def receive(oid):
    db = get_db()
    o = db.execute(f"{ORDERS_SQL} AND o.id = ?", (oid,)).fetchone()
    if o is None:
        abort(404)
    if db.execute("SELECT 1 FROM micro_cases WHERE order_id = ?", (oid,)).fetchone():
        flash("This order already has a microbiology case.", "error")
        return redirect(url_for("micro.index"))
    if request.method == "POST":
        specimen = request.form.get("specimen")
        if specimen not in SPECIMENS:
            flash("Choose the specimen.", "error")
            return redirect(request.url)
        from .diagnostics import next_no
        no = next_no(db, "micro_cases", "case_no", "MB")
        cid = db.execute("""INSERT INTO micro_cases (case_no, order_id, patient_id, specimen, source, received_by)
                            VALUES (?, ?, ?, ?, ?, ?)""",
                         (no, oid, o["patient_id"], specimen, (request.form.get("source") or "").strip()[:150] or None,
                          g.user["id"])).lastrowid
        db.execute("UPDATE service_orders SET work_status = 'Accepted' WHERE id = ? AND work_status IS NULL", (oid,))
        audit("create", "micro_case", cid)
        db.commit()
        flash(f"Case {no} received.", "success")
        return redirect(url_for("micro.view", cid=cid))
    return render_template("micro/receive.html", o=o, specimens=SPECIMENS)


@bp.route("/<int:cid>")
@requires("microbiology", "view")
def view(cid):
    db = get_db()
    c = _case(db, cid)
    reports = db.execute("""SELECT r.*, u.full_name AS by_name FROM micro_reports r LEFT JOIN users u ON u.id = r.created_by
                            WHERE r.case_id = ? ORDER BY r.version DESC""", (cid,)).fetchall()
    readings = db.execute("""SELECT r.*, b.bottle_type, u.full_name AS by_name FROM micro_readings r
                             LEFT JOIN micro_bottles b ON b.id = r.bottle_id LEFT JOIN users u ON u.id = r.read_by
                             WHERE r.case_id = ? ORDER BY r.id DESC""", (cid,)).fetchall()
    calls = db.execute("""SELECT k.*, u.full_name AS by_name FROM micro_calls k LEFT JOIN users u ON u.id = k.called_by
                          WHERE k.case_id = ? ORDER BY k.id DESC""", (cid,)).fetchall()
    isolates = isolates_of(db, cid)
    for x in isolates:
        x["panel"] = panel_for(db, x["i"]["organism_id"])
        x["cascade"] = cascade_rules(db, db.execute("SELECT group_name FROM micro_organisms WHERE id = ?",
                                                    (x["i"]["organism_id"],)).fetchone()["group_name"])
    return render_template("micro/view.html", c=c, isolates=isolates, reports=reports, readings=readings,
                           mismatches=bug_drug_mismatches(db, c["patient_id"]),
                           calls=calls, bottles=bottles_of(db, cid), bottle_types=BOTTLE_TYPES, readings_list=READINGS,
                           incubated=hours_incubated(c), incubation=incubation_hours(db, c["specimen"]),
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
                           organisms=db.execute("SELECT * FROM micro_organisms WHERE active = 1 ORDER BY name").fetchall(),
                           antibiotics=db.execute("SELECT * FROM micro_antibiotics WHERE active = 1 ORDER BY sort_order, name").fetchall(),
                           significance=SIGNIFICANCE, markers=MARKERS, results=RESULTS, methods=METHODS)


def _open(c):
    return c["status"] != "Final"


@bp.route("/<int:cid>/work", methods=("POST",))
@requires("microbiology", "create")
def work(cid):
    """Gram stain, culture set up (Received → Incubating), no-growth hours, comment."""
    db = get_db()
    c = _case(db, cid)
    if not _open(c):
        flash("The final report is out: the case can't be changed.", "error")
        return redirect(url_for("micro.view", cid=cid))
    f = request.form
    hours = f.get("no_growth_hours", type=int)
    if hours is not None and not 1 <= hours <= 720:
        flash("No growth after (hours): enter a number from 1 to 720.", "error")
        return redirect(url_for("micro.view", cid=cid))
    db.execute("""UPDATE micro_cases SET gram_stain = ?, no_growth_hours = ?, comment = ?,
                  status = CASE WHEN status = 'Received' THEN 'Incubating' ELSE status END,
                  plated_at = COALESCE(plated_at, datetime('now', 'localtime')) WHERE id = ?""",
               ((f.get("gram_stain") or "").strip()[:500] or None, hours,
                (f.get("comment") or "").strip()[:1000] or None, cid))
    audit("update", "micro_case", cid)
    db.commit()
    flash("Case updated.", "success")
    return redirect(url_for("micro.view", cid=cid))


@bp.route("/<int:cid>/isolate", methods=("POST",))
@requires("microbiology", "create")
def add_isolate(cid):
    db = get_db()
    c = _case(db, cid)
    f = request.form
    org = db.execute("SELECT * FROM micro_organisms WHERE id = ? AND active = 1", (f.get("organism_id", type=int),)).fetchone()
    sig = f.get("significance")
    markers = [m for m in f.getlist("markers") if m in MARKERS]
    if not _open(c):
        flash("The final report is out: the case can't be changed.", "error")
    elif org is None:
        flash("Choose the organism.", "error")
    elif sig not in SIGNIFICANCE:
        flash("Choose the significance.", "error")
    else:
        iid = db.execute("""INSERT INTO micro_isolates (case_id, organism_id, colony_count, significance, markers, created_by)
                            VALUES (?, ?, ?, ?, ?, ?)""",
                         (cid, org["id"], (f.get("colony_count") or "").strip()[:60] or None, sig,
                          "|".join(markers) or None, g.user["id"])).lastrowid
        db.execute("UPDATE micro_cases SET status = CASE WHEN status = 'Received' THEN 'Incubating' ELSE status END WHERE id = ?",
                   (cid,))
        audit("create", "micro_isolate", iid)
        db.commit()
        flash(f"Isolate {org['name']} added.", "success")
    return redirect(url_for("micro.view", cid=cid) + "#isolates")


@bp.route("/<int:cid>/isolate/<int:iid>/ast", methods=("POST",))
@requires("microbiology", "create")
def ast(cid, iid):
    """Susceptibility results of an isolate: one row per antibiotic (result S / I / R, method, value, report)."""
    db = get_db()
    c = _case(db, cid)
    i = db.execute("SELECT * FROM micro_isolates WHERE id = ? AND case_id = ?", (iid, cid)).fetchone()
    if i is None:
        abort(404)
    if not _open(c):
        flash("The final report is out: the case can't be changed.", "error")
        return redirect(url_for("micro.view", cid=cid))
    f = request.form
    n = 0
    for b in db.execute("SELECT * FROM micro_antibiotics").fetchall():
        res = f.get(f"r_{b['id']}")
        if res not in RESULTS:
            if res == "":
                db.execute("DELETE FROM micro_ast WHERE isolate_id = ? AND antibiotic_id = ?", (iid, b["id"]))
            continue
        method = f.get(f"m_{b['id']}") if f.get(f"m_{b['id']}") in METHODS else None
        value = (f.get(f"v_{b['id']}") or "").strip()[:20] or None
        forced = 1 if f.get(f"force_{b['id']}") else 0
        reported = 1 if (f.get(f"rep_{b['id']}") or forced) else 0
        db.execute("""INSERT INTO micro_ast (isolate_id, antibiotic_id, method, value, result, reported, forced, entered_by)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                      ON CONFLICT (isolate_id, antibiotic_id) DO UPDATE SET method = excluded.method, value = excluded.value,
                          result = excluded.result, reported = excluded.reported, forced = excluded.forced,
                          entered_by = excluded.entered_by""",
                   (iid, b["id"], method, value, res, reported, forced, g.user["id"]))
        n += 1
    hidden = apply_cascade(db, iid)
    audit("update", "micro_isolate", iid, f"{n} susceptibility results")
    db.commit()
    flash(f"Susceptibility results saved: {n}.", "success")
    if hidden:
        flash(f"Cascade reporting: {hidden} broader-spectrum antibiotics not reported (their first-line trigger is not R).", "info")
    return redirect(url_for("micro.view", cid=cid) + "#isolates")


def _call_logged(db, cid):
    return db.execute("SELECT 1 FROM micro_calls WHERE case_id = ? AND read_back = 1", (cid,)).fetchone() is not None


@bp.route("/<int:cid>/report/<kind>", methods=("POST",))
@requires("microbiology", "authorise")
def report(cid, kind):
    """A report version into the EMR result: interim (no growth so far – incubation continuing), preliminary (Gram
    stain / growth; a positive blood or CSF culture needs a read-back call logged first), final (isolates with
    susceptibility, or no growth after the specimen's incubation), amended final (after *Amend*, with its reason)."""
    db = get_db()
    c = _case(db, cid)
    if kind not in ("interim", "preliminary", "final"):
        abort(404)
    if not _open(c):
        flash("The final report is already out.", "error")
        return redirect(url_for("micro.view", cid=cid))
    isolates = isolates_of(db, cid)
    growth = bool(c["gram_stain"] or isolates or db.execute(
        "SELECT 1 FROM micro_bottles WHERE case_id = ? AND status = 'Positive'", (cid,)).fetchone())
    errors = []
    if kind == "interim":
        if isolates:
            errors.append("There is growth: send a preliminary report instead.")
    elif kind == "preliminary":
        if not growth:
            errors.append("Enter the Gram stain, a positive bottle or an isolate before a preliminary report.")
        if c["specimen"] in ("Blood", "CSF") and growth and not _call_logged(db, cid):
            errors.append("A positive blood or CSF culture is a critical result: log the call to the clinician (with read-back) first.")
    else:
        need = incubation_hours(db, c["specimen"])
        if not isolates and max(c["no_growth_hours"] or 0, hours_incubated(c)) < need:
            errors.append(f"No growth so far, but the incubation is not complete ({hours_incubated(c)} of {need} hours): send an interim report.")
        for x in isolates:
            if x["i"]["significance"] == "Significant" and x["i"]["gram"] != "Fungus" and not x["ast"]:
                errors.append(f"{x['i']['organism']}: enter the susceptibility results.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("micro.view", cid=cid))
    label = {"interim": "Interim", "preliminary": "Preliminary", "final": "Amended" if c["amend_reason"] else "Final"}[kind]
    rid = _write_result(db, c, label)
    if kind == "final":
        db.execute("""UPDATE micro_cases SET status = 'Final', final_at = datetime('now', 'localtime'), final_by = ?,
                      result_id = ?, amend_reason = NULL WHERE id = ?""", (g.user["id"], rid, cid))
    else:
        db.execute("""UPDATE micro_cases SET status = ?, preliminary_at = datetime('now', 'localtime'), result_id = ? WHERE id = ?""",
                   ("Preliminary" if kind == "preliminary" else "Incubating", rid, cid))
    audit(f"report_{label.lower()}", "micro_case", cid)
    db.commit()
    flash(f"{label} report sent to the patient's chart.", "success")
    return redirect(url_for("micro.view", cid=cid))


@bp.route("/<int:cid>/amend", methods=("POST",))
@requires("microbiology", "authorise")
def amend(cid):
    """Reopen a final report for amendment (reason kept); the next final is issued as the amended report."""
    db = get_db()
    c = _case(db, cid)
    reason = (request.form.get("reason") or "").strip()[:300]
    if c["status"] != "Final":
        flash("Only a final report can be amended.", "error")
    elif not reason:
        flash("Enter the reason for amending the final report.", "error")
    else:
        db.execute("UPDATE micro_cases SET status = 'Preliminary', amend_reason = ? WHERE id = ?", (reason, cid))
        audit("amend", "micro_case", cid, reason)
        db.commit()
        flash("Final report reopened for amendment: correct the results, then send the final report again.", "success")
    return redirect(url_for("micro.view", cid=cid))


@bp.route("/<int:cid>/reading", methods=("POST",))
@requires("microbiology", "create")
def reading(cid):
    """Daily plate / bottle reading (no growth, growth seen, positive flag, subcultured)."""
    db = get_db()
    c = _case(db, cid)
    f = request.form
    finding = f.get("finding")
    bottle = db.execute("SELECT * FROM micro_bottles WHERE id = ? AND case_id = ?", (f.get("bottle_id", type=int), cid)).fetchone()
    if not _open(c):
        flash("The final report is out: the case can't be changed.", "error")
    elif finding not in READINGS:
        flash("Choose the reading.", "error")
    else:
        db.execute("INSERT INTO micro_readings (case_id, bottle_id, finding, note, read_by) VALUES (?, ?, ?, ?, ?)",
                   (cid, bottle["id"] if bottle else None, finding, (f.get("note") or "").strip()[:300] or None, g.user["id"]))
        if bottle and finding == "Positive flag" and bottle["status"] == "Incubating":
            db.execute("UPDATE micro_bottles SET status = 'Positive', flagged_at = datetime('now', 'localtime') WHERE id = ?", (bottle["id"],))
        db.execute("UPDATE micro_cases SET status = CASE WHEN status = 'Received' THEN 'Incubating' ELSE status END, "
                   "plated_at = COALESCE(plated_at, datetime('now', 'localtime')) WHERE id = ?", (cid,))
        audit("reading", "micro_case", cid, finding)
        db.commit()
        flash("Reading recorded.", "success")
    return redirect(url_for("micro.view", cid=cid) + "#readings")


@bp.route("/<int:cid>/bottle", methods=("POST",))
@requires("microbiology", "create")
def bottle(cid):
    """Add a blood culture bottle (type, site, loaded time) or close one as no growth."""
    db = get_db()
    c = _case(db, cid)
    f = request.form
    if not _open(c):
        flash("The final report is out: the case can't be changed.", "error")
        return redirect(url_for("micro.view", cid=cid))
    bid = f.get("bottle_id", type=int)
    if bid:
        n = db.execute("UPDATE micro_bottles SET status = 'No growth' WHERE id = ? AND case_id = ? AND status = 'Incubating'", (bid, cid)).rowcount
        if n:
            audit("no_growth", "micro_bottle", bid)
            db.commit()
        return redirect(url_for("micro.view", cid=cid) + "#bottles")
    btype = f.get("bottle_type")
    loaded = (f.get("loaded_at") or "").replace("T", " ")[:16] or datetime.now().strftime("%Y-%m-%d %H:%M")
    if btype not in BOTTLE_TYPES:
        flash("Choose the bottle type.", "error")
    else:
        db.execute("INSERT INTO micro_bottles (case_id, bottle_type, site, loaded_at, created_by) VALUES (?, ?, ?, ?, ?)",
                   (cid, btype, (f.get("site") or "").strip()[:60] or None, loaded, g.user["id"]))
        db.execute("UPDATE micro_cases SET status = CASE WHEN status = 'Received' THEN 'Incubating' ELSE status END, "
                   "plated_at = COALESCE(plated_at, ?) WHERE id = ?", (loaded, cid))
        audit("create", "micro_bottle", cid, btype)
        db.commit()
        flash("Bottle added.", "success")
    return redirect(url_for("micro.view", cid=cid) + "#bottles")


@bp.route("/<int:cid>/call", methods=("POST",))
@requires("microbiology", "create")
def call(cid):
    """Critical result call: who was called, read back confirmed (CBAHI / JCI critical-result communication)."""
    db = get_db()
    _case(db, cid)
    f = request.form
    to = (f.get("called_to") or "").strip()[:100]
    what = (f.get("result") or "").strip()[:300]
    if not to or not what:
        flash("Enter who was called and what was reported.", "error")
    elif not f.get("read_back"):
        flash("The result must be read back by the receiver: tick read back.", "error")
    else:
        db.execute("INSERT INTO micro_calls (case_id, called_to, result, read_back, called_by) VALUES (?, ?, ?, 1, ?)",
                   (cid, to, what, g.user["id"]))
        db.execute("UPDATE micro_cases SET called_to = ? WHERE id = ?", (to, cid))
        audit("critical_call", "micro_case", cid, to)
        db.commit()
        flash("Call logged.", "success")
    return redirect(url_for("micro.view", cid=cid) + "#calls")


@bp.route("/setup", methods=("GET", "POST"))
@requires("microbiology", "view")
def setup():
    """Organism and antibiotic lists (add, activate / deactivate)."""
    db = get_db()
    if request.method == "POST":
        if not can("microbiology", "authorise"):
            abort(403)
        f = request.form
        kind = f.get("kind")
        name = " ".join((f.get("name") or "").split())[:100]
        if kind == "toggle":
            table = "micro_organisms" if f.get("table") == "organism" else "micro_antibiotics"
            db.execute(f"UPDATE {table} SET active = 1 - active WHERE id = ?", (f.get("id", type=int),))
        elif kind in ("organism", "antibiotic") and not name:
            flash("Enter the name.", "error")
            return redirect(url_for("micro.setup"))
        elif kind == "organism":
            gram = f.get("gram") if f.get("gram") in GRAMS else "Other"
            db.execute("INSERT OR IGNORE INTO micro_organisms (name, gram) VALUES (?, ?)", (name, gram))
        elif kind == "group":
            grp = f.get("group_name") if f.get("group_name") in GROUPS else None
            db.execute("UPDATE micro_organisms SET group_name = ? WHERE id = ?", (grp, f.get("id", type=int)))
        elif kind == "generic":
            gen = db.execute("SELECT id FROM drug_generics WHERE id = ?", (f.get("generic_id", type=int),)).fetchone()
            db.execute("UPDATE micro_antibiotics SET generic_id = ? WHERE id = ?", (gen["id"] if gen else None, f.get("id", type=int)))
        elif kind in ("panel_add", "cascade_add"):
            grp, aid = f.get("group_name"), f.get("antibiotic_id", type=int)
            trig = f.get("trigger_id", type=int)
            if grp not in GROUPS or not db.execute("SELECT 1 FROM micro_antibiotics WHERE id = ?", (aid,)).fetchone() or (
                    kind == "cascade_add" and (not trig or trig == aid)):
                flash("Choose the group and the antibiotic(s).", "error")
                return redirect(url_for("micro.setup"))
            if kind == "panel_add":
                db.execute("INSERT OR IGNORE INTO micro_panels (group_name, antibiotic_id, tier) VALUES (?, ?, ?)",
                           (grp, aid, min(max(f.get("tier", type=int) or 1, 1), 4)))
            else:
                db.execute("""INSERT INTO micro_cascade (group_name, antibiotic_id, trigger_id) VALUES (?, ?, ?)
                              ON CONFLICT (group_name, antibiotic_id) DO UPDATE SET trigger_id = excluded.trigger_id""", (grp, aid, trig))
        elif kind == "panel_remove":
            db.execute("DELETE FROM micro_panels WHERE id = ?", (f.get("id", type=int),))
        elif kind == "cascade_remove":
            db.execute("DELETE FROM micro_cascade WHERE id = ?", (f.get("id", type=int),))
        elif kind == "incubation":
            hours = f.get("hours", type=int)
            if f.get("specimen") not in SPECIMENS or not hours or not 12 <= hours <= 720:
                flash("Choose the specimen and enter 12–720 hours.", "error")
                return redirect(url_for("micro.setup"))
            db.execute("""INSERT INTO micro_incubation (specimen, hours) VALUES (?, ?)
                          ON CONFLICT (specimen) DO UPDATE SET hours = excluded.hours""", (f.get("specimen"), hours))
        elif kind == "antibiotic":
            db.execute("INSERT OR IGNORE INTO micro_antibiotics (name, drug_class, sort_order) VALUES (?, ?, 999)",
                       (name, (f.get("drug_class") or "").strip()[:60] or None))
        else:
            abort(400)
        audit("update", "micro_setup", None, kind)
        db.commit()
        flash("Saved.", "success")
        return redirect(url_for("micro.setup"))
    panels = db.execute("""SELECT p.*, b.name AS antibiotic FROM micro_panels p JOIN micro_antibiotics b ON b.id = p.antibiotic_id
                           ORDER BY p.group_name, p.tier, b.name""").fetchall()
    cascade = db.execute("""SELECT c.*, b.name AS antibiotic, t.name AS trigger FROM micro_cascade c JOIN micro_antibiotics b ON b.id = c.antibiotic_id
                            JOIN micro_antibiotics t ON t.id = c.trigger_id ORDER BY c.group_name, b.name""").fetchall()
    return render_template("micro/setup.html", grams=GRAMS, specimens=SPECIMENS, default_incubation=DEFAULT_INCUBATION,
                           groups=GROUPS, panels=panels, cascade=cascade,
                           generics=db.execute("SELECT id, name FROM drug_generics ORDER BY name").fetchall(),
                           incubation={r["specimen"]: r["hours"] for r in db.execute("SELECT * FROM micro_incubation")},
                           organisms=db.execute("SELECT * FROM micro_organisms ORDER BY active DESC, name").fetchall(),
                           antibiotics=db.execute("SELECT * FROM micro_antibiotics ORDER BY active DESC, sort_order, name").fetchall())


def antibiogram_data(db, d_from, d_to, setting=None, specimen=None):
    """CLSI M39: the first final isolate per patient per organism in the period (significant isolates), then
    % susceptible (S / tested) per organism × antibiotic. Returns (organisms, antibiotics, cells, counts)."""
    where, params = ["c.status = 'Final'", "i.significance = 'Significant'", "date(c.final_at) BETWEEN ? AND ?"], [d_from, d_to]
    if setting in ("IP", "OP", "ER"):
        where.append("e.encounter_type = ?")
        params.append(setting)
    if specimen:
        where.append("c.specimen = ?")
        params.append(specimen)
    first = {}
    for r in db.execute(f"""SELECT i.id, i.organism_id, c.patient_id, c.final_at, o.name AS organism FROM micro_isolates i
                            JOIN micro_cases c ON c.id = i.case_id JOIN service_orders so ON so.id = c.order_id
                            JOIN encounters e ON e.id = so.encounter_id JOIN micro_organisms o ON o.id = i.organism_id
                            WHERE {' AND '.join(where)} ORDER BY c.final_at, i.id""", params):
        first.setdefault((r["patient_id"], r["organism_id"]), r)
    ids = [r["id"] for r in first.values()]
    counts, cells, abx = {}, {}, {}
    for r in first.values():
        counts[r["organism"]] = counts.get(r["organism"], 0) + 1
    if ids:
        for a in db.execute(f"""SELECT a.result, b.name AS antibiotic, b.sort_order, o.name AS organism FROM micro_ast a
                                JOIN micro_isolates i ON i.id = a.isolate_id JOIN micro_organisms o ON o.id = i.organism_id
                                JOIN micro_antibiotics b ON b.id = a.antibiotic_id
                                WHERE a.isolate_id IN ({','.join('?' * len(ids))})""", ids):
            abx[a["antibiotic"]] = a["sort_order"]
            cell = cells.setdefault((a["organism"], a["antibiotic"]), {"tested": 0, "s": 0})
            cell["tested"] += 1
            cell["s"] += 1 if a["result"] == "S" else 0
    for cell in cells.values():
        cell["pct"] = round(100 * cell["s"] / cell["tested"]) if cell["tested"] else None
    return sorted(counts, key=lambda o: (-counts[o], o)), sorted(abx, key=lambda b: (abx[b], b)), cells, counts


@bp.route("/antibiogram")
@requires(("microbiology", "infection_control"), "view")
def antibiogram():
    db = get_db()
    today = date.today()
    d_from = (request.args.get("from") or date(today.year, 1, 1).isoformat())[:10]
    d_to = (request.args.get("to") or today.isoformat())[:10]
    setting = request.args.get("setting") if request.args.get("setting") in ("IP", "OP", "ER") else None
    specimen = request.args.get("specimen") if request.args.get("specimen") in SPECIMENS else None
    organisms, antibiotics, cells, counts = antibiogram_data(db, d_from, d_to, setting, specimen)
    if request.args.get("format") == "csv":
        buf = io.StringIO()
        w = safe_csv_writer(buf)
        w.writerow(["Organism", "Isolates"] + antibiotics)
        for o in organisms:
            w.writerow([o, counts[o]] + [(f"{cells[(o, b)]['pct']}% ({cells[(o, b)]['tested']})" if (o, b) in cells else "")
                                         for b in antibiotics])
        audit("export", "antibiogram", None)
        db.commit()
        return Response(buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=antibiogram-{d_from}-{d_to}.csv"})
    return render_template("micro/antibiogram.html", organisms=organisms, antibiotics=antibiotics, cells=cells,
                           counts=counts, d_from=d_from, d_to=d_to, setting=setting, specimen=specimen,
                           specimens=SPECIMENS, min_isolates=MIN_ISOLATES)


@bp.route("/alerts")
@requires(("microbiology", "infection_control"), "view")
def alerts():
    """Isolates with an alert marker (reported preliminary or final) for infection control follow-up."""
    db = get_db()
    rows = db.execute("""SELECT i.*, o.name AS organism, c.case_no, c.specimen, c.status AS case_status, c.final_at,
                                c.preliminary_at, p.full_name AS patient_name, p.mrn, p.id AS patient_id, e.encounter_type
                         FROM micro_isolates i JOIN micro_cases c ON c.id = i.case_id JOIN micro_organisms o ON o.id = i.organism_id
                         JOIN patients p ON p.id = c.patient_id JOIN service_orders so ON so.id = c.order_id
                         JOIN encounters e ON e.id = so.encounter_id
                         WHERE i.markers IS NOT NULL AND i.markers != '' AND c.status IN ('Preliminary', 'Final') AND p.deleted = 0
                         ORDER BY COALESCE(c.final_at, c.preliminary_at) DESC LIMIT 300""").fetchall()
    return render_template("micro/alerts.html", rows=rows)


@bp.route("/<int:cid>/print")
@requires("microbiology", "print")
def print_report(cid):
    db = get_db()
    c = _case(db, cid)
    if c["status"] not in ("Preliminary", "Final"):
        flash("The report is printed once it is reported.", "error")
        return redirect(url_for("micro.view", cid=cid))
    audit("print", "micro_case", cid)
    db.commit()
    return render_template("micro/print.html", c=c, isolates=isolates_of(db, cid))
