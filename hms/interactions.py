"""Drug interactions and duplicate therapy, checked when the doctor prescribes.

Master → Drug Interactions holds pairs: each side is a generic (e.g. Warfarin) or a drug class (e.g.
NSAID, matched as part of the generic's class in the Generic Master, like the allergy check), with a
severity, the effect and the advice. A combination generic ("Amoxicillin + Clavulanic Acid") matches
each of its components. A starter list of common interactions is filled in on first start; rules naming
generics that are not in the Generic Master yet start working when those generics are added.

When a medicine is prescribed it is compared with the patient's active medications:
- interactions: Minor is shown for information; Moderate, Major and Contraindicated need a reason;
- duplicate therapy: the same generic (also inside a combination) or the same drug class needs a reason.
Reasons are kept in `prescribing_overrides` and shown on the Medications tab and to the pharmacist."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("interactions", __name__, url_prefix="/master/drugs/interactions")
SIDE_TYPES = ["Generic", "Drug class"]
SEVERITIES = ["Minor", "Moderate", "Major", "Contraindicated"]
NEEDS_REASON = ("Moderate", "Major", "Contraindicated")
RANK = {s: i for i, s in enumerate(SEVERITIES)}

# (side A, side B, severity, effect, advice); a side is "Generic name" or "class:Drug class"
SEED = [
    ("Warfarin", "class:NSAID", "Major", "Higher risk of bleeding (GI bleeding).",
     "Avoid; use paracetamol for pain. If needed, add gastroprotection and monitor INR and bleeding."),
    ("Warfarin", "Aspirin", "Major", "Additive bleeding risk.", "Combine only on specialist advice; monitor closely."),
    ("Warfarin", "Fluconazole", "Major", "Fluconazole raises warfarin levels: INR rises, bleeding risk.",
     "Avoid or reduce the warfarin dose; check INR within 3–5 days."),
    ("Warfarin", "class:macrolide", "Moderate", "Macrolides can raise the INR.", "Check INR during and after the course."),
    ("Warfarin", "Ciprofloxacin", "Moderate", "Ciprofloxacin can raise the INR.", "Check INR during the course."),
    ("Warfarin", "Amoxicillin", "Moderate", "Penicillins may raise the INR.", "Check INR if the course is long."),
    ("Warfarin", "Paracetamol", "Minor", "Regular high doses of paracetamol can raise the INR.",
     "Occasional use is fine; check INR if taken regularly."),
    ("Ibuprofen", "Aspirin", "Moderate", "Ibuprofen can block the antiplatelet effect of low-dose aspirin.",
     "Give aspirin at least 30 minutes before ibuprofen, or use another analgesic."),
    ("class:NSAID", "class:ACE inhibitor", "Moderate", "Less antihypertensive effect; risk of kidney injury.",
     "Avoid long courses; check kidney function and blood pressure."),
    ("class:NSAID", "class:Calcium channel blocker", "Minor", "NSAIDs can reduce the blood-pressure lowering effect.",
     "Monitor blood pressure with regular use."),
    ("class:NSAID", "Methotrexate", "Major", "NSAIDs reduce methotrexate clearance: toxicity.",
     "Avoid with high-dose methotrexate; monitor blood counts and kidney function."),
    ("Clopidogrel", "Omeprazole", "Moderate", "Omeprazole reduces the activation of clopidogrel.",
     "Prefer pantoprazole if a PPI is needed."),
    ("Clopidogrel", "Pantoprazole", "Minor", "Small effect on clopidogrel activation.", "Pantoprazole is the preferred PPI."),
    ("Simvastatin", "Clarithromycin", "Contraindicated", "Raised simvastatin levels: myopathy, rhabdomyolysis.",
     "Do not combine: stop simvastatin during the course or use azithromycin."),
    ("Atorvastatin", "Clarithromycin", "Major", "Raised atorvastatin levels: myopathy.",
     "Pause atorvastatin or limit the dose to 20 mg during the course."),
    ("Simvastatin", "Amlodipine", "Moderate", "Raised simvastatin levels: myopathy.", "Do not exceed simvastatin 20 mg daily."),
    ("Sildenafil", "class:nitrate", "Contraindicated", "Severe, possibly fatal, fall in blood pressure.",
     "Do not combine (no nitrate within 24 hours of sildenafil)."),
    ("class:ACE inhibitor", "Spironolactone", "Major", "Hyperkalaemia.", "Check potassium and creatinine; avoid in renal impairment."),
    ("class:ACE inhibitor", "Potassium chloride", "Major", "Hyperkalaemia.", "Avoid unless potassium is low; monitor potassium."),
    ("Methotrexate", "Trimethoprim", "Major", "Bone marrow suppression.", "Avoid the combination."),
    ("Methotrexate", "Amoxicillin", "Moderate", "Penicillins reduce methotrexate clearance.", "Monitor for methotrexate toxicity."),
    ("Tramadol", "class:SSRI", "Major", "Serotonin syndrome and seizures.", "Avoid, or use the lowest dose and monitor."),
    ("Digoxin", "Amiodarone", "Major", "Amiodarone raises digoxin levels: toxicity.", "Halve the digoxin dose; check levels."),
    ("Theophylline", "Ciprofloxacin", "Major", "Raised theophylline levels: seizures, arrhythmia.",
     "Avoid, or reduce the theophylline dose and check levels."),
    ("Allopurinol", "Azathioprine", "Major", "Allopurinol blocks azathioprine breakdown: marrow suppression.",
     "Reduce azathioprine to a quarter of the dose, or avoid."),
    ("Azithromycin", "Ondansetron", "Moderate", "Both prolong the QT interval.",
     "Avoid in patients with QT risk (low K / Mg, heart disease); consider an ECG."),
    ("Salbutamol", "class:non-selective beta blocker", "Moderate", "The beta blocker opposes salbutamol (bronchospasm).",
     "Avoid non-selective beta blockers in asthma."),
    ("Metformin", "class:loop diuretic", "Minor", "Diuretics can raise blood glucose.", "Monitor blood glucose."),
]


def seed_interactions(db):
    if db.execute("SELECT 1 FROM drug_interactions LIMIT 1").fetchone() is not None:
        return
    for a, b, sev, effect, advice in SEED:
        (at, av), (bt, bv) = (_side(a), _side(b))
        db.execute("""INSERT INTO drug_interactions (a_type, a_value, b_type, b_value, severity, effect, advice)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""", (at, av, bt, bv, sev, effect, advice))


def _side(s):
    return ("Drug class", s[6:]) if s.startswith("class:") else ("Generic", s)


# ---------------- matching ----------------

def components(name):
    """Generic names inside a (combination) generic: "Amoxicillin + Clavulanic Acid" → {amoxicillin, clavulanic acid}."""
    return {p.strip().lower() for p in re.split(r"\s*\+\s*", name or "") if p.strip()}


def side_matches(kind, value, gen):
    """Does a rule side match generic `gen` (dict with name, drug_class)?"""
    v = (value or "").strip().lower()
    if not v or gen is None:
        return False
    if kind == "Generic":
        return v in components(gen["name"])
    return v in (gen["drug_class"] or "").lower()


def generic_row(db, gid):
    return db.execute("SELECT id, name, drug_class FROM drug_generics WHERE id = ?", (gid,)).fetchone() if gid else None


def generics_in_text(db, text):
    """Generics whose name appears in a free-text medicine (e.g. "Warfarin 5 mg (home medicine)")."""
    t = (text or "").lower()
    if not t:
        return []
    return [r for r in db.execute("SELECT id, name, drug_class FROM drug_generics WHERE active = 1")
            if re.search(r"\b" + re.escape(r["name"].lower()) + r"\b", t)]


def med_generics(db, m):
    """The generics of a medication row: its master generic, or the generics named in its text."""
    gen = generic_row(db, m["generic_id"])
    return [gen] if gen else generics_in_text(db, m["drug"])


def active_meds(db, pid, exclude_id=None):
    """At every facility of the group. `shown`: the medicine, with the facility when it isn't this one."""
    from . import sites
    with sites.everywhere(db):
        rows = db.execute("""SELECT m.id, m.drug, m.generic_id, m.start_date, m.facility_id, f.name AS facility FROM medications m
                             LEFT JOIN facilities f ON f.id = m.facility_id
                             WHERE m.patient_id = ? AND m.status = 'Active' AND m.deleted = 0 AND m.id != ?
                             ORDER BY m.start_date, m.id""", (pid, exclude_id or 0)).fetchall()
    here = sites.here()
    return [{**dict(r), "shown": f"{r['drug']} ({r['facility']})" if here and r["facility_id"] != here else r["drug"]} for r in rows]


def check(db, pid, generic_id=None, text=None, exclude_id=None):
    """Alerts for prescribing a medicine to patient pid, worst first:
    [{"kind": "Interaction" | "Duplicate", "severity", "with", "text", "advice", "reason": needs a reason}]."""
    new = [generic_row(db, generic_id)] if generic_id else generics_in_text(db, text)
    new = [x for x in new if x is not None]
    if not new:
        return []
    rules = db.execute("SELECT * FROM drug_interactions WHERE active = 1").fetchall()
    out, seen = [], set()
    for m in active_meds(db, pid, exclude_id):
        for old in med_generics(db, m):
            for gen in new:
                # duplicate therapy: same generic / component, or the same drug class
                same = components(gen["name"]) & components(old["name"])
                if same:
                    key = ("dup", m["id"])
                    if key not in seen:
                        seen.add(key)
                        out.append({"kind": "Duplicate", "severity": "Duplicate", "with": m["shown"], "reason": True,
                                    "text": f"Same medicine: {', '.join(sorted(s.title() for s in same))} is already in "
                                            f"{m['shown']} (since {m['start_date']}).",
                                    "advice": "Stop one of them, or give the reason to prescribe both."})
                elif gen["drug_class"] and old["drug_class"] and gen["drug_class"].lower() == old["drug_class"].lower():
                    key = ("cls", m["id"])
                    if key not in seen:
                        seen.add(key)
                        out.append({"kind": "Duplicate", "severity": "Duplicate", "with": m["shown"], "reason": True,
                                    "text": f"Same drug class ({gen['drug_class']}) as {m['shown']} (since {m['start_date']}).",
                                    "advice": "Two medicines of one class rarely add benefit: check it is intended."})
                for r in rules:
                    hit = ((side_matches(r["a_type"], r["a_value"], gen) and side_matches(r["b_type"], r["b_value"], old)) or
                           (side_matches(r["b_type"], r["b_value"], gen) and side_matches(r["a_type"], r["a_value"], old)))
                    key = ("int", r["id"], m["id"])
                    if hit and key not in seen:
                        seen.add(key)
                        out.append({"kind": "Interaction", "severity": r["severity"], "with": m["shown"],
                                    "reason": r["severity"] in NEEDS_REASON,
                                    "text": f"{r['severity']} interaction with {m['shown']}: {r['effect']}",
                                    "advice": r["advice"] or ""})
    order = {"Contraindicated": 0, "Major": 1, "Duplicate": 2, "Moderate": 3, "Minor": 4}
    return sorted(out, key=lambda a: order.get(a["severity"], 9))


def record_overrides(db, pid, alerts, drug, reason, medication_id):
    for a in alerts:
        if a["reason"]:
            db.execute("""INSERT INTO prescribing_overrides (patient_id, medication_id, kind, severity, drug, with_drug,
                                                             detail, reason, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (pid, medication_id, a["kind"], a["severity"], drug, a["with"], a["text"][:500], reason, g.user["id"]))


def overrides(db, pid=None, med_ids=None):
    sql = """SELECT o.*, u.full_name AS by_name FROM prescribing_overrides o LEFT JOIN users u ON u.id = o.created_by"""
    if med_ids is not None:
        rows = db.execute(f"{sql} WHERE o.medication_id IN ({','.join('?' * len(med_ids)) or 'NULL'}) ORDER BY o.id",
                          list(med_ids)).fetchall()
        out = {}
        for r in rows:
            out.setdefault(r["medication_id"], []).append(r)
        return out
    return db.execute(f"{sql} WHERE o.patient_id = ? ORDER BY o.created_at DESC", (pid,)).fetchall()


# ---------------- master ----------------

def class_suggestions(db):
    """Drug classes in the Generic Master and in the rules, for the side picker."""
    vals = {r[0] for r in db.execute("SELECT DISTINCT drug_class FROM drug_generics WHERE drug_class IS NOT NULL")}
    vals |= {r[0] for r in db.execute("SELECT a_value FROM drug_interactions WHERE a_type = 'Drug class' "
                                      "UNION SELECT b_value FROM drug_interactions WHERE b_type = 'Drug class'")}
    return sorted(vals, key=str.lower)


def known_generic(db, kind, value):
    if kind != "Generic":
        return True
    return db.execute("SELECT 1 FROM drug_generics WHERE name = ? COLLATE NOCASE", (value,)).fetchone() is not None


@bp.route("/", methods=("GET", "POST"))
@bp.route("/<int:iid>", methods=("GET", "POST"))
@requires("drug_interactions", "view")
def index(iid=None):
    from .modules import require
    db = get_db()
    current = db.execute("SELECT * FROM drug_interactions WHERE id = ?", (iid,)).fetchone() if iid else None
    if iid and current is None:
        abort(404)
    if request.method == "POST":
        require("drug_interactions", "edit" if iid else "create")
        f = request.form
        d = {"a_type": f.get("a_type"), "a_value": " ".join(f.get("a_value", "").split())[:120],
             "b_type": f.get("b_type"), "b_value": " ".join(f.get("b_value", "").split())[:120],
             "severity": f.get("severity"), "effect": f.get("effect", "").strip()[:300],
             "advice": f.get("advice", "").strip()[:300] or None, "active": 1 if f.get("active") else 0}
        errors = []
        if d["a_type"] not in SIDE_TYPES or d["b_type"] not in SIDE_TYPES or not d["a_value"] or not d["b_value"]:
            errors.append("Choose both medicines (a generic or a drug class).")
        elif d["a_type"] == d["b_type"] and d["a_value"].lower() == d["b_value"].lower():
            errors.append("The two sides are the same: same generic or class is checked as duplicate therapy already.")
        if d["severity"] not in SEVERITIES:
            errors.append("Choose the severity.")
        if not d["effect"]:
            errors.append("Describe the effect of the interaction.")
        dup = db.execute("""SELECT id FROM drug_interactions WHERE id != ? AND
                            ((a_type = ? AND a_value = ? COLLATE NOCASE AND b_type = ? AND b_value = ? COLLATE NOCASE) OR
                             (a_type = ? AND a_value = ? COLLATE NOCASE AND b_type = ? AND b_value = ? COLLATE NOCASE))""",
                         (iid or 0, d["a_type"], d["a_value"], d["b_type"], d["b_value"],
                          d["b_type"], d["b_value"], d["a_type"], d["a_value"])).fetchone()
        if dup and not errors:
            errors.append("This pair is already in the list.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d}
        else:
            if iid:
                db.execute(f"UPDATE drug_interactions SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), iid])
                audit("update", "drug_interaction", iid)
            else:
                iid = db.execute(f"INSERT INTO drug_interactions ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "drug_interaction", iid)
            db.commit()
            missing = [v for k, v in ((d["a_type"], d["a_value"]), (d["b_type"], d["b_value"])) if not known_generic(db, k, v)]
            flash(f"Interaction {d['a_value']} + {d['b_value']} saved." +
                  (f" {', '.join(missing)} is not in the Generic Master yet: the rule applies once it is added." if missing else ""),
                  "success")
            return redirect(url_for("interactions.index"))
    q = request.args.get("q", "").strip()
    sev = request.args.get("severity", "")
    where, params = ["1 = 1"], []
    if q:
        where.append("(a_value LIKE ? OR b_value LIKE ? OR effect LIKE ?)")
        params += [f"%{q}%"] * 3
    if sev in SEVERITIES:
        where.append("severity = ?")
        params.append(sev)
    rows = db.execute(f"""SELECT * FROM drug_interactions WHERE {' AND '.join(where)}
                          ORDER BY active DESC, CASE severity WHEN 'Contraindicated' THEN 0 WHEN 'Major' THEN 1
                          WHEN 'Moderate' THEN 2 ELSE 3 END, a_value, b_value""", params).fetchall()
    generics = [r[0] for r in db.execute("SELECT name FROM drug_generics WHERE active = 1 ORDER BY name")]
    known = {n.lower() for n in generics}
    return render_template("master/drug_interactions.html", rows=rows, current=current or {"active": 1, "a_type": "Generic",
                                                                                     "b_type": "Generic"},
                           iid=iid, q=q, sev=sev, severities=SEVERITIES, side_types=SIDE_TYPES, generics=generics,
                           classes=class_suggestions(db), known=known)
