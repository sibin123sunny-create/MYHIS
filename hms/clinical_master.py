"""Master → Chief Complaints and Master → ICD-10 Codes, and the EMR entry's use of them.

*Chief Complaints* is the list the doctor picks from at the top of the EMR entry (with an optional
duration such as "3 Days"). *ICD-10 Codes* holds the diagnosis codes the doctor searches by code or
words; a common outpatient subset is seeded and the full code list can be imported from a CSV or
text file (code, description per line). Codes are never deleted: an inactive code is no longer
offered, but encounters keep the code and description they were saved with."""
import csv
import io
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import site_masters
from .auth import login_required
from .db import audit, get_db
from .modules import require

bp = Blueprint("clinicalmaster", __name__, url_prefix="/master")

ICD_RE = re.compile(r"[A-Z][0-9][0-9A-Z](\.[0-9A-Z]{1,4})?")
DURATION_UNITS = ["Hours", "Days", "Weeks", "Months", "Years"]
DX_TYPES = ["Primary", "Secondary"]
CERTAINTY = ["Provisional", "Final"]
PAGE = 50

COMPLAINTS = [
    "Fever", "Cough", "Cold / Runny nose", "Sore throat", "Headache", "Body ache", "Abdominal pain",
    "Nausea", "Vomiting", "Diarrhoea", "Constipation", "Chest pain", "Breathlessness", "Palpitations",
    "Dizziness", "Fatigue / Weakness", "Back pain", "Neck pain", "Joint pain", "Skin rash", "Itching",
    "Burning micturition", "Ear pain", "Eye redness", "Toothache", "Loss of appetite", "Weight loss",
    "Swelling of legs", "Sleep disturbance", "Anxiety", "Menstrual irregularity", "Injury / Fall",
    "Wound / Dressing", "Follow-up visit", "Routine check-up", "Prescription refill",
]

# A starter set of common outpatient codes (WHO ICD-10). Import the full list for coding claims.
ICD10_SEED = [
    ("A09", "Gastroenteritis and colitis of infectious and unspecified origin"),
    ("B01.9", "Varicella without complication"), ("B34.9", "Viral infection, unspecified"),
    ("B35.4", "Tinea corporis"), ("B37.0", "Candidal stomatitis"), ("B86", "Scabies"),
    ("D50.9", "Iron deficiency anaemia, unspecified"), ("D64.9", "Anaemia, unspecified"),
    ("E03.9", "Hypothyroidism, unspecified"), ("E05.9", "Thyrotoxicosis, unspecified"),
    ("E10.9", "Type 1 diabetes mellitus without complications"),
    ("E11.9", "Type 2 diabetes mellitus without complications"),
    ("E55.9", "Vitamin D deficiency, unspecified"), ("E66.9", "Obesity, unspecified"),
    ("E78.0", "Pure hypercholesterolaemia"), ("E78.5", "Hyperlipidaemia, unspecified"),
    ("E86", "Volume depletion (dehydration)"),
    ("F32.9", "Depressive episode, unspecified"), ("F41.1", "Generalized anxiety disorder"),
    ("F41.9", "Anxiety disorder, unspecified"), ("G40.9", "Epilepsy, unspecified"),
    ("G43.9", "Migraine, unspecified"), ("G44.2", "Tension-type headache"),
    ("G47.0", "Disorders of initiating and maintaining sleep (insomnia)"), ("G56.0", "Carpal tunnel syndrome"),
    ("H10.9", "Conjunctivitis, unspecified"), ("H52.1", "Myopia"), ("H60.9", "Otitis externa, unspecified"),
    ("H61.2", "Impacted cerumen"), ("H66.9", "Otitis media, unspecified"),
    ("I10", "Essential (primary) hypertension"), ("I20.9", "Angina pectoris, unspecified"),
    ("I21.9", "Acute myocardial infarction, unspecified"), ("I25.1", "Atherosclerotic heart disease"),
    ("I48.9", "Atrial fibrillation and atrial flutter, unspecified"), ("I50.9", "Heart failure, unspecified"),
    ("I63.9", "Cerebral infarction, unspecified"),
    ("I83.9", "Varicose veins of lower extremities without ulcer or inflammation"),
    ("J00", "Acute nasopharyngitis (common cold)"), ("J01.9", "Acute sinusitis, unspecified"),
    ("J02.9", "Acute pharyngitis, unspecified"), ("J03.9", "Acute tonsillitis, unspecified"),
    ("J06.9", "Acute upper respiratory infection, unspecified"),
    ("J11.1", "Influenza with other respiratory manifestations, virus not identified"),
    ("J18.9", "Pneumonia, unspecified"), ("J20.9", "Acute bronchitis, unspecified"),
    ("J21.9", "Acute bronchiolitis, unspecified"), ("J30.4", "Allergic rhinitis, unspecified"),
    ("J44.9", "Chronic obstructive pulmonary disease, unspecified"), ("J45.9", "Asthma, unspecified"),
    ("K02.9", "Dental caries, unspecified"), ("K21.9", "Gastro-oesophageal reflux disease without oesophagitis"),
    ("K29.7", "Gastritis, unspecified"), ("K30", "Functional dyspepsia"), ("K37", "Unspecified appendicitis"),
    ("K40.9", "Inguinal hernia, without obstruction or gangrene"),
    ("K52.9", "Noninfective gastroenteritis and colitis, unspecified"),
    ("K58.9", "Irritable bowel syndrome without diarrhoea"), ("K59.0", "Constipation"),
    ("K64.9", "Haemorrhoids, unspecified"), ("K76.0", "Fatty (change of) liver, not elsewhere classified"),
    ("K80.2", "Calculus of gallbladder without cholecystitis"),
    ("L01.0", "Impetigo"), ("L02.9", "Cutaneous abscess, furuncle and carbuncle, unspecified"),
    ("L03.9", "Cellulitis, unspecified"), ("L20.9", "Atopic dermatitis, unspecified"),
    ("L30.9", "Dermatitis, unspecified"), ("L50.9", "Urticaria, unspecified"), ("L70.0", "Acne vulgaris"),
    ("M10.9", "Gout, unspecified"), ("M17.9", "Gonarthrosis (osteoarthritis of knee), unspecified"),
    ("M25.5", "Pain in joint"), ("M54.2", "Cervicalgia"), ("M54.5", "Low back pain"),
    ("M75.0", "Adhesive capsulitis of shoulder"), ("M79.1", "Myalgia"), ("M81.9", "Osteoporosis, unspecified"),
    ("N18.9", "Chronic kidney disease, unspecified"), ("N20.0", "Calculus of kidney"), ("N30.0", "Acute cystitis"),
    ("N39.0", "Urinary tract infection, site not specified"), ("N40", "Hyperplasia of prostate"),
    ("N76.0", "Acute vaginitis"), ("N92.0", "Excessive and frequent menstruation with regular cycle"),
    ("N94.6", "Dysmenorrhoea, unspecified"), ("N97.9", "Female infertility, unspecified"),
    ("O21.0", "Mild hyperemesis gravidarum"),
    ("R05", "Cough"), ("R06.0", "Dyspnoea"), ("R07.4", "Chest pain, unspecified"),
    ("R10.4", "Other and unspecified abdominal pain"), ("R11", "Nausea and vomiting"),
    ("R42", "Dizziness and giddiness"), ("R50.9", "Fever, unspecified"), ("R51", "Headache"),
    ("R53", "Malaise and fatigue"), ("R63.4", "Abnormal weight loss"),
    ("S06.0", "Concussion"), ("S61.9", "Open wound of wrist and hand, part unspecified"),
    ("S93.4", "Sprain and strain of ankle"), ("T14.9", "Injury, unspecified"), ("T78.4", "Allergy, unspecified"),
    ("U07.1", "COVID-19, virus identified"),
    ("Z00.0", "General medical examination"), ("Z00.1", "Routine child health examination"),
    ("Z01.4", "Gynaecological examination (general) (routine)"),
    ("Z09.9", "Follow-up examination after unspecified treatment for other conditions"),
    ("Z30.0", "General counselling and advice on contraception"),
    ("Z34.9", "Supervision of normal pregnancy, unspecified"), ("Z71.3", "Dietary counselling and surveillance"),
    ("Z76.0", "Issue of repeat prescription"),
]


def seed_clinical_masters(db):
    if db.execute("SELECT 1 FROM chief_complaints LIMIT 1").fetchone() is None:
        db.executemany("INSERT OR IGNORE INTO chief_complaints (name, sort_order) VALUES (?, ?)",
                       [(n, i * 10) for i, n in enumerate(COMPLAINTS, 1)])
    if db.execute("SELECT 1 FROM icd10_codes LIMIT 1").fetchone() is None:
        db.executemany("INSERT OR IGNORE INTO icd10_codes (code, description) VALUES (?, ?)", ICD10_SEED)


def norm_code(raw):
    """'j069' / 'J06.9' / ' j06.9 ' → 'J06.9'; None if it isn't an ICD-10 code."""
    c = (raw or "").strip().upper().replace(" ", "")
    if len(c) > 3 and "." not in c:
        c = c[:3] + "." + c[3:]
    return c if ICD_RE.fullmatch(c) else None


# ---------------- Chief Complaints ----------------

@bp.route("/complaints", methods=("GET", "POST"))
@bp.route("/complaints/<int:cid>", methods=("GET", "POST"))
@login_required
def complaints(cid=None):
    db = get_db()
    current = None
    if cid is not None:
        current = db.execute("SELECT * FROM chief_complaints WHERE id = ?", (cid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        if not (site_masters.may_change(db, "chief_complaints", cid, "chief_complaints") if cid else site_masters.may_add(db, "chief_complaints")):
            abort(403)
        ids, errors = site_masters.read_sites(db, "chief_complaints", cid, "chief_complaints", "edit" if cid else "create")
        f = request.form
        name = " ".join(f.get("name", "").split())[:100]
        code = f.get("code", "").strip().upper()[:12] or None
        sort_order = f.get("sort_order", type=int) or 0
        active = 1 if f.get("active") else 0
        if not name:
            errors.append("Name is required.")
        if db.execute("SELECT 1 FROM chief_complaints WHERE name = ? AND id != ?", (name, cid or -1)).fetchone():
            errors.append("This complaint is already in the list.")
        if errors:
            for e in errors:
                flash(e, "error")
            current = {**(dict(current) if current else {}), "name": name, "code": code,
                       "sort_order": sort_order, "active": active}
        else:
            if cid:
                db.execute("UPDATE chief_complaints SET name = ?, code = ?, sort_order = ?, active = ? WHERE id = ?",
                           (name, code, sort_order, active, cid))
                audit("update", "chief_complaint", cid)
            else:
                cid = db.execute("INSERT INTO chief_complaints (name, code, sort_order, active) VALUES (?, ?, ?, ?)",
                                 (name, code, sort_order, active)).lastrowid
                audit("create", "chief_complaint", cid)
            site_masters.save_sites(db, "chief_complaints", cid, ids, "chief_complaint")
            db.commit()
            flash("Chief complaint saved.", "success")
            return redirect(url_for("clinicalmaster.complaints"))
    cond, at = site_masters.at_filter(db, "chief_complaints", "c")
    rows = db.execute(f"""SELECT c.*, (SELECT COUNT(*) FROM encounter_complaints x WHERE x.complaint_id = c.id) AS used
                         FROM chief_complaints c {'WHERE ' + cond if cond else ''} ORDER BY c.active DESC, c.sort_order, c.name""").fetchall()
    if current is None:
        nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 AS n FROM chief_complaints").fetchone()["n"]
        current = {"active": 1, "sort_order": nxt}
    return render_template("master/complaints.html", rows=rows, current=current, cid=cid, at=at)


# ---------------- ICD-10 ----------------

@bp.route("/icd10", methods=("GET", "POST"))
@bp.route("/icd10/<int:iid>", methods=("GET", "POST"))
@login_required
def icd10(iid=None):
    db = get_db()
    current = None
    if iid is not None:
        current = db.execute("SELECT * FROM icd10_codes WHERE id = ?", (iid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("icd10", "edit" if iid else "create")
        f = request.form
        code = norm_code(f.get("code"))
        description = " ".join(f.get("description", "").split())[:250]
        active = 1 if f.get("active") else 0
        snomed = norm_code(f.get("snomed_code")) or None
        from .codesets import DX_SYSTEMS
        system = f.get("code_system") if f.get("code_system") in DX_SYSTEMS else "ICD-10"
        errors = []
        if not code:
            errors.append("Code: an ICD-10 code such as J06.9 or I10.")
        if not description:
            errors.append("Description is required.")
        if code and db.execute("SELECT 1 FROM icd10_codes WHERE code = ? AND code_system = ? AND id != ?",
                               (code, system, iid or -1)).fetchone():
            errors.append(f"{code} is already in the {system} list.")
        if errors:
            for e in errors:
                flash(e, "error")
            current = {**(dict(current) if current else {}), "code": f.get("code", "").strip(),
                       "description": description, "active": active, "code_system": system}
        else:
            if iid:
                db.execute("UPDATE icd10_codes SET code = ?, description = ?, active = ?, code_system = ?, "
                           "snomed_code = ? WHERE id = ?", (code, description, active, system, snomed, iid))
                audit("update", "icd10_code", iid)
            else:
                iid = db.execute("""INSERT INTO icd10_codes (code, description, active, code_system, snomed_code)
                                    VALUES (?, ?, ?, ?, ?)""", (code, description, active, system, snomed)).lastrowid
                audit("create", "icd10_code", iid)
            db.commit()
            flash(f"{code} saved.", "success")
            return redirect(url_for("clinicalmaster.icd10", q=request.args.get("q") or None))
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    page = max(request.args.get("page", 1, type=int), 1)
    where, params = ["1 = 1"], []
    if q:
        where.append("(code LIKE ? OR description LIKE ?)")
        params += [q.upper() + "%", f"%{q}%"]
    if status in ("1", "0"):
        where.append("active = ?")
        params.append(int(status))
    from .codesets import DX_SYSTEMS, diagnosis_system
    system = request.args.get("system", "")
    if system in DX_SYSTEMS:
        where.append("code_system = ?")
        params.append(system)
    total = db.execute(f"SELECT COUNT(*) FROM icd10_codes WHERE {' AND '.join(where)}", params).fetchone()[0]
    rows = db.execute(f"""SELECT i.*, (SELECT COUNT(*) FROM encounter_diagnoses d WHERE d.icd_id = i.id) AS used
                          FROM icd10_codes i WHERE {' AND '.join(where)} ORDER BY code LIMIT ? OFFSET ?""",
                      params + [PAGE, (page - 1) * PAGE]).fetchall()
    in_use = diagnosis_system(db)
    return render_template("master/icd10.html", rows=rows, current=current or {"active": 1, "code_system": in_use}, iid=iid,
                           q=q, status=status, page=page, pages=max((total + PAGE - 1) // PAGE, 1), total=total,
                           system=system, systems=DX_SYSTEMS, in_use=in_use)


@bp.route("/icd10/import", methods=("POST",))
@login_required
def icd10_import():
    """Add codes from an uploaded CSV / text file: code, description per line (a header line is skipped).
    Existing codes get the new description when *update* is ticked."""
    require("icd10", "create")
    upload = request.files.get("file")
    if not upload or not upload.filename:
        flash("Choose a CSV or text file.", "error")
        return redirect(url_for("clinicalmaster.icd10"))
    raw = upload.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    sample = text[:4096]
    delim = "\t" if sample.count("\t") > sample.count(",") else ","
    update = bool(request.form.get("update"))
    from .codesets import DX_SYSTEMS
    system = request.form.get("code_system") if request.form.get("code_system") in DX_SYSTEMS else "ICD-10"
    db = get_db()
    added = updated = skipped = 0
    for row in csv.reader(io.StringIO(text), delimiter=delim):
        if len(row) < 2:
            skipped += bool(row)
            continue
        code, desc = norm_code(row[0]), " ".join(row[1].split())[:250]
        if not code or not desc:
            skipped += 1  # header or a line that isn't a code
            continue
        have = db.execute("SELECT id, description FROM icd10_codes WHERE code = ? AND code_system = ?",
                          (code, system)).fetchone()
        if have is None:
            db.execute("INSERT INTO icd10_codes (code, description, code_system) VALUES (?, ?, ?)", (code, desc, system))
            added += 1
        elif update and have["description"] != desc:
            db.execute("UPDATE icd10_codes SET description = ? WHERE id = ?", (desc, have["id"]))
            updated += 1
    audit("import", "icd10_code", None, system)
    db.commit()
    flash(f"{system} import: {added} added, {updated} updated, {skipped} lines skipped.", "success")
    return redirect(url_for("clinicalmaster.icd10"))


# ---------------- EMR entry ----------------

def complaint_options(db, e=None):
    """The complaints offered at the visit's location, and those already on the visit."""
    here = site_masters.applies("chief_complaints", "c", site_masters.place(db, e))
    return [{"id": r["id"], "name": r["name"]} for r in
            db.execute(f"""SELECT c.id, c.name FROM chief_complaints c WHERE (c.active = 1 AND {here})
                           OR c.id IN (SELECT complaint_id FROM encounter_complaints WHERE encounter_id = ?) ORDER BY c.sort_order, c.name""",
                       (e["id"] if e is not None else 0,))]


def search_icd(db, q, limit=20):
    """Codes matching the start of the code or words of the description (all words must match)."""
    q = q.strip()
    if not q:
        return []
    code_q = q.upper().replace(" ", "")
    words = q.split()
    where = " AND ".join("description LIKE ?" for _ in words)
    from .codesets import diagnosis_system
    return db.execute(f"""SELECT id, code, description FROM icd10_codes WHERE active = 1 AND code_system = ?
                          AND (code LIKE ? OR replace(code, '.', '') LIKE ? OR ({where}))
                          ORDER BY CASE WHEN code LIKE ? THEN 0 ELSE 1 END, code LIMIT ?""",
                      [diagnosis_system(db), code_q + "%", code_q.replace(".", "") + "%"] + [f"%{w}%" for w in words] +
                      [code_q + "%", limit]).fetchall()


def frequent_icd(db, user_id, limit=10):
    """The codes this user used most often: offered before anything is typed."""
    from .codesets import diagnosis_system
    return db.execute("""SELECT i.id, i.code, i.description FROM encounter_diagnoses d
                         JOIN icd10_codes i ON i.id = d.icd_id AND i.active = 1 AND i.code_system = ?
                         WHERE d.created_by = ? GROUP BY i.id ORDER BY COUNT(*) DESC, MAX(d.id) DESC LIMIT ?""",
                      (diagnosis_system(db), user_id, limit)).fetchall()


def encounter_complaints(db, eid):
    return db.execute("SELECT * FROM encounter_complaints WHERE encounter_id = ? ORDER BY sort_order, id",
                      (eid,)).fetchall()


def encounter_diagnoses(db, eids):
    """{encounter id: [diagnoses, primary first]}."""
    ids = [i for i in eids if i]
    out = {i: [] for i in ids}
    if ids:
        for d in db.execute(f"""SELECT * FROM encounter_diagnoses WHERE encounter_id IN ({','.join('?' * len(ids))})
                                ORDER BY dx_type != 'Primary', sort_order, id""", ids):
            out[d["encounter_id"]].append(d)
    return out


def complaint_summary(rows, text):
    parts = [r["name"] + (f" ({r['duration']} {r['duration_unit']})" if r.get("duration") else "") for r in rows]
    summary = ", ".join(parts)
    if text:
        summary = f"{summary}; {text}" if summary else text
    return summary[:500] or None


def read_complaints(db, f, e):
    """Complaints picked in the EMR entry: [{complaint_id, name, duration, duration_unit}]."""
    known = {r["id"]: r["name"] for r in complaint_options(db, e)}
    rows, seen = [], set()
    for cid, dur, unit in zip(f.getlist("cc_id"), f.getlist("cc_dur"), f.getlist("cc_unit")):
        cid = int(cid) if cid.isdigit() else None
        if cid not in known or cid in seen:
            continue
        seen.add(cid)
        dur = int(dur) if dur.strip().isdigit() and 0 < int(dur) < 1000 else None
        rows.append({"complaint_id": cid, "name": known[cid], "duration": dur,
                     "duration_unit": (unit if unit in DURATION_UNITS else "Days") if dur else None})
    return rows


def read_diagnoses(db, f):
    """Diagnoses picked in the EMR entry; exactly one is Primary (the first one marked, else the first)."""
    rows, seen = [], set()
    for iid, typ, cert, remark in zip(f.getlist("dx_id"), f.getlist("dx_type"), f.getlist("dx_cert"),
                                      f.getlist("dx_remark")):
        if not iid.isdigit() or int(iid) in seen:
            continue
        icd = db.execute("SELECT id, code, description, code_system, snomed_code FROM icd10_codes WHERE id = ?", (int(iid),)).fetchone()
        if icd is None:
            continue
        seen.add(icd["id"])
        rows.append({"icd_id": icd["id"], "code": icd["code"], "description": icd["description"],
                     "code_system": icd["code_system"], "snomed_code": icd["snomed_code"],
                     "dx_type": typ if typ in DX_TYPES else "Secondary",
                     "certainty": cert if cert in CERTAINTY else "Provisional",
                     "remark": remark.strip()[:200] or None})
    primary = next((r for r in rows if r["dx_type"] == "Primary"), rows[0] if rows else None)
    for r in rows:
        r["dx_type"] = "Primary" if r is primary else "Secondary"
    return rows


def save_entry(db, e, f):
    """Replace the encounter's complaints and diagnoses with those in the form; returns the summary.
    Until the doctor picks or writes a complaint, the one noted at check-in is kept."""
    complaints_ = read_complaints(db, f, e)
    text = f.get("complaint_text", "").strip()[:500] or None
    had_entry = e["complaint_text"] or db.execute("SELECT 1 FROM encounter_complaints WHERE encounter_id = ?",
                                                  (e["id"],)).fetchone()
    db.execute("DELETE FROM encounter_complaints WHERE encounter_id = ?", (e["id"],))
    for i, r in enumerate(complaints_):
        db.execute("""INSERT INTO encounter_complaints (encounter_id, complaint_id, name, duration, duration_unit,
                      sort_order) VALUES (?, ?, ?, ?, ?, ?)""",
                   (e["id"], r["complaint_id"], r["name"], r["duration"], r["duration_unit"], i))
    summary = complaint_summary(complaints_, text)
    if summary or had_entry:  # nothing picked yet: keep the complaint noted at check-in
        db.execute("UPDATE encounters SET complaint_text = ?, chief_complaint = ? WHERE id = ?",
                   (text, summary, e["id"]))
    old = {d["icd_id"]: d for d in db.execute("SELECT * FROM encounter_diagnoses WHERE encounter_id = ?", (e["id"],))}
    db.execute("DELETE FROM encounter_diagnoses WHERE encounter_id = ?", (e["id"],))
    for i, r in enumerate(read_diagnoses(db, f)):
        prev = old.get(r["icd_id"])  # keep who first entered it, and when
        db.execute("""INSERT INTO encounter_diagnoses (encounter_id, patient_id, icd_id, code, description, dx_type,
                      certainty, remark, sort_order, created_by, created_at, code_system, snomed_code)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, datetime('now', 'localtime')), ?, ?)""",
                   (e["id"], e["patient_id"], r["icd_id"], r["code"], r["description"], r["dx_type"], r["certainty"],
                    r["remark"], i, prev["created_by"] if prev else g.user["id"], prev["created_at"] if prev else None,
                    r["code_system"], r.get("snomed_code")))
    return summary
