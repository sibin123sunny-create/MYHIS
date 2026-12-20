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
    if not db.execute("SELECT 1 FROM micro_antibiotics LIMIT 1").fetchone():
        db.executemany("INSERT INTO micro_antibiotics (name, drug_class, sort_order) VALUES (?, ?, ?)",
                       [(n, c, i * 10) for i, (n, c) in enumerate(SEED_ANTIBIOTICS, 1)])
    sub = db.execute("""SELECT s.id, s.category_id FROM service_subcategories s JOIN service_categories c ON c.id = s.category_id
                        WHERE c.name = 'Laboratory' AND s.name = 'Microbiology'""").fetchone()
    if sub:
        for code, name, price in SEED_SERVICES:
            db.execute("""INSERT OR IGNORE INTO services (code, name, category_id, subcategory_id, price)
                          VALUES (?, ?, ?, ?, ?)""", (code, name, sub["category_id"], sub["id"], price))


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


def report_text(db, c, final):
    """The report for the EMR: Gram stain, culture, isolates with the antibiotics marked to report."""
    rows = [f"{'FINAL' if final else 'PRELIMINARY'} REPORT – {c['case_no']} – {c['specimen']}"
            + (f" ({c['source']})" if c["source"] else "")]
    if c["gram_stain"]:
        rows.append("Gram stain: " + c["gram_stain"])
    isolates = isolates_of(db, c["id"])
    if not isolates and c["no_growth_hours"]:
        rows.append(f"Culture: no growth after {c['no_growth_hours']} hours.")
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


def _write_result(db, c, final):
    text = report_text(db, c, final)
    impression = ("No growth" if not isolates_of(db, c["id"]) else
                  "; ".join(x["i"]["organism"] for x in isolates_of(db, c["id"])))
    r = db.execute("SELECT * FROM diag_results WHERE order_id = ?", (c["order_id"],)).fetchone()
    if r is None:
        rid = db.execute("""INSERT INTO diag_results (order_id, section, findings, impression, status, levels_required,
                                level_done, entered_by, submitted_at, authorised_at)
                            VALUES (?, 'Laboratory', ?, ?, 'Authorised', 1, 1, ?, datetime('now', 'localtime'),
                                    datetime('now', 'localtime'))""", (c["order_id"], text, impression, g.user["id"])).lastrowid
    else:
        rid = r["id"]
        db.execute("""UPDATE diag_results SET findings = ?, impression = ?, status = 'Authorised', levels_required = 1,
                      level_done = 1, authorised_at = datetime('now', 'localtime') WHERE id = ?""", (text, impression, rid))
    db.execute("INSERT INTO diag_result_auth (result_id, level, action, remark, user_id) VALUES (?, 1, 'Authorised', ?, ?)",
               (rid, f"Microbiology {'final' if final else 'preliminary'} {c['case_no']}", g.user["id"]))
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
    else:
        where, params = ("c.status = ?", [tab]) if tab in STATUSES else ("c.status != 'Final'", [])
        cases = db.execute(f"{CASE_SQL} AND {where} ORDER BY c.id DESC LIMIT 300", params).fetchall()
        rows = []
    return render_template("micro/index.html", tab=tab, rows=rows, cases=cases, statuses=STATUSES)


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
    return render_template("micro/view.html", c=c, isolates=isolates_of(db, cid),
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
    for b in db.execute("SELECT * FROM micro_antibiotics WHERE active = 1").fetchall():
        res = f.get(f"r_{b['id']}")
        if res not in RESULTS:
            if res == "":
                db.execute("DELETE FROM micro_ast WHERE isolate_id = ? AND antibiotic_id = ?", (iid, b["id"]))
            continue
        method = f.get(f"m_{b['id']}") if f.get(f"m_{b['id']}") in METHODS else None
        value = (f.get(f"v_{b['id']}") or "").strip()[:20] or None
        reported = 1 if f.get(f"rep_{b['id']}") else 0
        db.execute("""INSERT INTO micro_ast (isolate_id, antibiotic_id, method, value, result, reported, entered_by)
                      VALUES (?, ?, ?, ?, ?, ?, ?)
                      ON CONFLICT (isolate_id, antibiotic_id) DO UPDATE SET method = excluded.method, value = excluded.value,
                          result = excluded.result, reported = excluded.reported, entered_by = excluded.entered_by""",
                   (iid, b["id"], method, value, res, reported, g.user["id"]))
        n += 1
    audit("update", "micro_isolate", iid, f"{n} susceptibility results")
    db.commit()
    flash(f"Susceptibility results saved: {n}.", "success")
    return redirect(url_for("micro.view", cid=cid) + "#isolates")


@bp.route("/<int:cid>/report/<kind>", methods=("POST",))
@requires("microbiology", "authorise")
def report(cid, kind):
    """Preliminary (Gram stain / positive culture; a positive blood culture needs the clinician informed) or final
    report into the EMR result."""
    db = get_db()
    c = _case(db, cid)
    if kind not in ("preliminary", "final"):
        abort(404)
    if not _open(c):
        flash("The final report is already out.", "error")
        return redirect(url_for("micro.view", cid=cid))
    called = (request.form.get("called_to") or "").strip()[:100]
    isolates = isolates_of(db, cid)
    errors = []
    if kind == "preliminary":
        if not (c["gram_stain"] or isolates):
            errors.append("Enter the Gram stain or an isolate before a preliminary report.")
        if c["specimen"] in ("Blood", "CSF") and (c["gram_stain"] or isolates) and not called:
            errors.append("A positive blood or CSF culture is a critical result: enter the clinician informed.")
    else:
        if not isolates and not c["no_growth_hours"]:
            errors.append("Enter the isolates, or the hours of no growth, before the final report.")
        for x in isolates:
            if x["i"]["significance"] == "Significant" and x["i"]["gram"] != "Fungus" and not x["ast"]:
                errors.append(f"{x['i']['organism']}: enter the susceptibility results.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("micro.view", cid=cid))
    rid = _write_result(db, c, kind == "final")
    if kind == "final":
        db.execute("""UPDATE micro_cases SET status = 'Final', final_at = datetime('now', 'localtime'), final_by = ?,
                      result_id = ? WHERE id = ?""", (g.user["id"], rid, cid))
    else:
        db.execute("""UPDATE micro_cases SET status = 'Preliminary', preliminary_at = datetime('now', 'localtime'),
                      called_to = COALESCE(?, called_to), result_id = ? WHERE id = ?""", (called or None, rid, cid))
    audit(f"report_{kind}", "micro_case", cid)
    db.commit()
    flash("Final report sent to the patient's chart." if kind == "final" else "Preliminary report sent to the patient's chart.",
          "success")
    return redirect(url_for("micro.view", cid=cid))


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
        elif not name:
            flash("Enter the name.", "error")
            return redirect(url_for("micro.setup"))
        elif kind == "organism":
            gram = f.get("gram") if f.get("gram") in GRAMS else "Other"
            db.execute("INSERT OR IGNORE INTO micro_organisms (name, gram) VALUES (?, ?)", (name, gram))
        elif kind == "antibiotic":
            db.execute("INSERT OR IGNORE INTO micro_antibiotics (name, drug_class, sort_order) VALUES (?, ?, 999)",
                       (name, (f.get("drug_class") or "").strip()[:60] or None))
        else:
            abort(400)
        audit("update", "micro_setup", None, kind)
        db.commit()
        flash("Saved.", "success")
        return redirect(url_for("micro.setup"))
    return render_template("micro/setup.html", grams=GRAMS,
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
        w = csv.writer(buf)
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
