"""Patient allergies and the allergy check on prescribing and dispensing.

Allergies are recorded per patient (EMR chart → Allergies) to a generic from the Generic Master, a
drug class (the Generic Master's class, e.g. Penicillins), a food or anything else, with severity and
reaction. Active allergies show as a red banner on the EMR chart and the pharmacy screens.

A medicine matches when its generic is the allergy's generic (or a combination containing it), or
its generic's class contains the allergy's drug class (so "Penicillin" covers every penicillin class); a medicine typed as free text matches a drug allergy whose name it contains.
Prescribing or dispensing a matching medicine needs a reason; each one is kept in allergy_overrides.
"""
from flask import Blueprint, abort, flash, g, redirect, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("allergies", __name__, url_prefix="/emr/allergies")

TYPES = ["Drug", "Drug class", "Food", "Other"]
SEVERITIES = ["Mild", "Moderate", "Severe", "Life-threatening"]
CLOSE_STATUS = ["Resolved", "Entered in error"]


def patient_allergies(db, pid, active=True):
    return db.execute("SELECT a.*, u.full_name AS by_name FROM patient_allergies a LEFT JOIN users u ON u.id = a.created_by "
                      "WHERE a.patient_id = ?" + (" AND a.status = 'Active'" if active else "") +
                      " ORDER BY a.status = 'Active' DESC, CASE a.severity WHEN 'Life-threatening' THEN 0 "
                      "WHEN 'Severe' THEN 1 WHEN 'Moderate' THEN 2 ELSE 3 END, a.allergen",
                      (pid,)).fetchall()


def describe(a):
    kind = {"Drug class": " (drug class)", "Food": " (food)"}.get(a["allergen_type"], "")
    return f"{a['allergen']}{kind} – {a['severity']}" + (f", {a['reaction']}" if a["reaction"] else "")


def class_options(db):
    return [r[0] for r in db.execute("SELECT DISTINCT drug_class FROM drug_generics WHERE drug_class IS NOT NULL "
                                     "AND trim(drug_class) != '' ORDER BY drug_class COLLATE NOCASE")]


def generic_of_item(db, item_id):
    r = db.execute("SELECT d.generic_id FROM drug_items i JOIN drug_doses d ON d.id = i.dose_id WHERE i.id = ?",
                   (item_id,)).fetchone()
    return r[0] if r else None


def matches(db, pid, generic_id=None, text=None, allergies=None):
    """The patient's active drug allergies that the medicine (a generic, or free text) falls under."""
    allergies = patient_allergies(db, pid) if allergies is None else allergies
    drug = [a for a in allergies if a["allergen_type"] in ("Drug", "Drug class")]
    if not drug:
        return []
    if generic_id:
        gen = db.execute("SELECT name, drug_class FROM drug_generics WHERE id = ?", (generic_id,)).fetchone()
        if gen is None:
            return []
        cls = (gen["drug_class"] or "").lower()
        parts = {x.strip().lower() for x in gen["name"].split("+")}   # a combination: each of its generics
        return [a for a in drug
                if (a["allergen_type"] == "Drug" and (a["generic_id"] == generic_id or a["allergen"].lower() in parts))
                or (a["allergen_type"] == "Drug class" and cls and (a["drug_class"] or "").strip().lower() in cls)]
    t = (text or "").lower()
    return [a for a in drug if t and a["allergen"].lower() in t]


def record_overrides(db, pid, found, context, drug, reason, medication_id=None, bill_id=None):
    for a in found:
        db.execute("""INSERT INTO allergy_overrides (patient_id, allergy_id, context, medication_id, bill_id, drug, allergy,
                                                     reason, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (pid, a["id"], context, medication_id, bill_id, drug, describe(a), reason[:300], g.user["id"]))


def overrides(db, pid):
    return db.execute("""SELECT o.*, u.full_name AS by_name FROM allergy_overrides o LEFT JOIN users u ON u.id = o.created_by
                         WHERE o.patient_id = ? ORDER BY o.id DESC""", (pid,)).fetchall()


def back(pid):
    return redirect(url_for("emr.chart", pid=pid, eid=request.form.get("eid", type=int) or None, tab="allergies"))


@bp.route("/patient/<int:pid>", methods=("POST",))
@requires("emr_patients", "consult")
def add(pid):
    from .emr import chart_patient
    chart_patient(pid)
    db = get_db()
    f = request.form
    kind = f.get("allergen_type")
    name = " ".join(f.get("allergen", "").split())[:120]
    severity = f.get("severity")
    reaction = f.get("reaction", "").strip()[:200] or None
    notes = f.get("notes", "").strip()[:300] or None
    generic_id = drug_class = None
    error = None
    if kind not in TYPES:
        error = "Choose what the patient is allergic to: drug, drug class, food or other."
    elif not name:
        error = "Enter the allergen."
    elif severity not in SEVERITIES:
        error = "Choose the severity."
    elif kind == "Drug":
        gen = db.execute("SELECT id, name FROM drug_generics WHERE name = ? COLLATE NOCASE", (name,)).fetchone()
        if gen is None:
            error = f"{name} is not in the Generic Master: choose the generic from the list, or record it as Other."
        else:
            generic_id, name = gen["id"], gen["name"]
    elif kind == "Drug class":
        cls = next((c for c in class_options(db) if c.lower() == name.lower()), None)
        drug_class = name = cls or name
    if not error and db.execute(
            "SELECT 1 FROM patient_allergies WHERE patient_id = ? AND status = 'Active' AND allergen_type = ? "
            "AND allergen = ? COLLATE NOCASE", (pid, kind, name)).fetchone():
        error = f"{name} is already on the allergy list."
    if error:
        flash(error, "error")
        return back(pid)
    aid = db.execute("""INSERT INTO patient_allergies (patient_id, allergen_type, allergen, generic_id, drug_class, severity,
                                                       reaction, notes, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (pid, kind, name, generic_id, drug_class, severity, reaction, notes, g.user["id"])).lastrowid
    audit("create", "allergy", aid)
    db.commit()
    flash(f"Allergy to {name} recorded.", "success")
    return back(pid)


@bp.route("/<int:aid>/close", methods=("POST",))
@requires("emr_patients", "consult")
def close(aid):
    from .emr import chart_patient
    db = get_db()
    a = db.execute("SELECT * FROM patient_allergies WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    chart_patient(a["patient_id"])
    status = request.form.get("status")
    reason = request.form.get("reason", "").strip()[:200]
    if a["status"] != "Active":
        flash("This allergy is no longer active.", "error")
    elif status not in CLOSE_STATUS:
        flash("Choose resolved or entered in error.", "error")
    elif not reason:
        flash("Give the reason.", "error")
    else:
        db.execute("""UPDATE patient_allergies SET status = ?, status_reason = ?, status_by = ?,
                      status_at = datetime('now', 'localtime') WHERE id = ?""", (status, reason, g.user["id"], aid))
        audit("close", "allergy", aid)
        db.commit()
        flash(f"Allergy to {a['allergen']} marked {status.lower()}.", "success")
    return back(a["patient_id"])


@bp.route("/patient/<int:pid>/check")
@requires("emr_patients", "view")
def check(pid):
    """Allergies a medicine being prescribed matches (for the warning before saving)."""
    from .emr import chart_patient
    chart_patient(pid)
    db = get_db()
    gid = request.args.get("generic_id", type=int)
    found = matches(db, pid, gid, None if gid else request.args.get("drug", ""))
    return {"matches": [describe(a) for a in found]}
