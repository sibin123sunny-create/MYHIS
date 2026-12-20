"""Patient's own medicines (CP2): the doctor records on admission what the patient brought (= admission medication
reconciliation: Continue / Hold / Stop); the pharmacist verifies it (`clinpharm.pom_verify`). A continued medicine the
pharmacist verified becomes an IP medication with supply "Patient's own": it is on the MAR but never dispensed or
charged. At discharge the medicines are returned to the patient or destroyed with a witness (`clinpharm.pom_dispose`).
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires

bp = Blueprint("pom", __name__, url_prefix="/emr/own-medicines")

SUPPLY = "Patient's own"
DECISIONS = ["Continue", "Hold", "Stop"]
CONDITIONS = ["Good", "Damaged", "Unlabelled", "Expired"]
PHARM_STATUSES = ["Verified", "Rejected"]
DISPOSITIONS = ["Returned to patient", "Destroyed"]

ITEM_SQL = """SELECT i.*, ru.full_name AS recorded_by_name, vu.full_name AS verified_by_name, du.full_name AS disposed_by_name,
                     wu.full_name AS witness_name, p.full_name AS patient_name, p.mrn, a.status AS admission_status,
                     a.encounter_id
              FROM pom_items i JOIN admissions a ON a.id = i.admission_id JOIN patients p ON p.id = i.patient_id
              LEFT JOIN users ru ON ru.id = i.recorded_by LEFT JOIN users vu ON vu.id = i.verified_by
              LEFT JOIN users du ON du.id = i.disposed_by LEFT JOIN users wu ON wu.id = i.witness_id"""


def items_of(db, aid):
    return db.execute(f"{ITEM_SQL} WHERE i.admission_id = ? ORDER BY i.id", (aid,)).fetchall()


def held(i):
    """Whether the medicine is still kept by the hospital (received, not yet returned / destroyed)."""
    return not i["disposition"]


@bp.route("/admission/<int:aid>", methods=("GET", "POST"))
@requires("emr_patients", "view")
def admission(aid):
    """The admission's own medicines: the doctor records each one with a decision (Continue / Hold / Stop)."""
    from .ipd import CURRENT, get_admission
    db = get_db()
    a = get_admission(aid)
    if request.method == "POST":
        if not can("emr_patients", "consult"):
            abort(403)
        f = request.form
        errors = []
        if a["status"] not in CURRENT:
            errors.append("The patient is not admitted.")
        drug = (f.get("drug") or "").strip()[:150]
        decision = f.get("decision")
        if not drug:
            errors.append("Enter the medicine's name.")
        if decision not in DECISIONS:
            errors.append("Choose the decision: continue, hold or stop.")
        elif decision == "Continue" and not ((f.get("dose") or "").strip() and (f.get("frequency") or "").strip()):
            errors.append("Enter the dose and frequency of a medicine to continue.")
        condition = f.get("condition") or None
        if condition and condition not in CONDITIONS:
            errors.append("Choose a value from the list.")
        qty = (f.get("qty") or "").strip()
        try:
            qty_val = float(qty) if qty else None
            if qty_val is not None and not 0 <= qty_val <= 10000:
                raise ValueError
        except ValueError:
            qty_val = None
            errors.append("Quantity: enter a number from 0 to 10000.")
        expiry = (f.get("expiry_date") or "").strip() or None
        if expiry:
            try:
                date.fromisoformat(expiry)
            except ValueError:
                errors.append("Enter a valid expiry date.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("pom.admission", aid=aid))
        gid = f.get("generic_id", type=int)
        if gid and not db.execute("SELECT 1 FROM drug_generics WHERE id = ?", (gid,)).fetchone():
            gid = None
        text = lambda k, n=100: (f.get(k) or "").strip()[:n] or None
        iid = db.execute("""INSERT INTO pom_items (admission_id, patient_id, drug, generic_id, strength, form, dose, route,
                                frequency, qty, expiry_date, condition, decision, decision_note, recorded_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (aid, a["patient_id"], drug, gid, text("strength", 60), text("form", 60), text("dose", 60),
                          text("route", 40), text("frequency", 60), qty_val, expiry, condition, decision,
                          text("decision_note", 300), g.user["id"])).lastrowid
        audit("create", "pom_item", iid)
        db.commit()
        flash("Own medicine recorded: waiting for the pharmacist.", "success")
        return redirect(url_for("pom.admission", aid=aid))
    return render_template("pom/admission.html", a=a, items=items_of(db, aid), decisions=DECISIONS,
                           conditions=CONDITIONS, can_write=can("emr_patients", "consult") and a["status"] in CURRENT)


@bp.route("/item/<int:iid>/decision", methods=("POST",))
@requires("emr_patients", "consult")
def decide(iid):
    """Change the decision while the pharmacist hasn't verified it yet."""
    db = get_db()
    i = db.execute("SELECT * FROM pom_items WHERE id = ?", (iid,)).fetchone()
    if i is None:
        abort(404)
    decision = request.form.get("decision")
    if i["pharm_status"]:
        flash("The pharmacist has already checked this medicine: stop the order on the chart instead.", "error")
    elif decision not in DECISIONS:
        flash("Choose the decision: continue, hold or stop.", "error")
    elif decision == "Continue" and not (i["dose"] and i["frequency"]):
        flash("Enter the dose and frequency of a medicine to continue.", "error")
    else:
        db.execute("UPDATE pom_items SET decision = ? WHERE id = ?", (decision, iid))
        audit("update", "pom_item", iid, decision)
        db.commit()
        flash("Decision changed.", "success")
    return redirect(url_for("pom.admission", aid=i["admission_id"]))


def verify_item(db, i, status, note, storage):
    """The pharmacist's check (called by `clinpharm.pom_verify`): Verified / Rejected; a verified medicine to continue
    becomes an IP medication supplied by the patient (on the MAR, not dispensed or charged)."""
    mid = None
    if status == "Verified" and i["decision"] == "Continue":
        a = db.execute("SELECT encounter_id FROM admissions WHERE id = ?", (i["admission_id"],)).fetchone()
        cols = {"patient_id": i["patient_id"], "encounter_id": a["encounter_id"],
                "drug": " ".join(x for x in (i["drug"], i["strength"], i["form"]) if x),
                "dose": i["dose"], "route": i["route"], "frequency": i["frequency"],
                "instructions": "Patient's own supply", "generic_id": i["generic_id"],
                "start_date": date.today().isoformat(), "created_by": i["recorded_by"], "supply": SUPPLY,
                "verify_status": "Verified", "verified_by": g.user["id"]}
        mid = db.execute(f"INSERT INTO medications ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
        db.execute("UPDATE medications SET verified_at = datetime('now', 'localtime') WHERE id = ?", (mid,))
        audit("create", "medication", mid, "patient's own")
    db.execute("""UPDATE pom_items SET pharm_status = ?, pharm_note = ?, storage = ?, verified_by = ?,
                  verified_at = datetime('now', 'localtime'), medication_id = ? WHERE id = ?""",
               (status, note, storage, g.user["id"], mid, i["id"]))
    audit("verify", "pom_item", i["id"], status)
    return mid
