"""Pre-anaesthesia check-up (PAC) and OT consents.

The anaesthetist (menu `ot_pac`, blueprint `otpac` /ot/pac) sees the surgery requests waiting for a check-up and
records one per request (`ot_pac`, kept as history: a later check-up replaces the decision): history, airway
(Mallampati, mouth opening, neck movement, dentition), ASA grade (+ E for emergency), vitals, investigations reviewed,
the decision – Fit / Fit with high risk → the request is *PAC done* with the planned anaesthesia and ASA (re-estimated);
Deferred (optimise first) → stays Requested; Unfit → Postponed – and the anaesthesia plan, fasting (NPO) and
premedication orders.

Consents (`ot_consents`, text copied from `ot_consent_templates` at preparation): *Surgery* (always), *Anaesthesia*
(unless the planned anaesthesia doesn't need one, e.g. local) and *Blood transfusion* (when blood is arranged).
Prepared → printed → recorded as signed (who signed and their relation, witness, doctor, date) / withdrawn. The
surgeon handles the surgery and blood consents from the request (EMR), the anaesthetist the anaesthesia consent.
`readiness()` lists what is still missing before the operation can be scheduled.
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import can, require, requires

bp = Blueprint("otpac", __name__, url_prefix="/ot/pac")

DECISIONS = ["Fit", "Fit with high risk", "Deferred", "Unfit"]
MALLAMPATI = ["I", "II", "III", "IV"]
ASA = [1, 2, 3, 4, 5, 6]
COMORBIDITIES = ["Hypertension", "Diabetes", "Ischaemic heart disease", "Asthma / COPD", "Kidney disease",
                 "Liver disease", "Thyroid disease", "Epilepsy", "Obstructive sleep apnoea", "Bleeding disorder",
                 "Previous anaesthesia problem", "Smoker", "Alcohol"]
KINDS = {"surgery": "Consent for surgery", "anaesthesia": "Consent for anaesthesia",
         "blood": "Consent for blood transfusion"}
SEED_TEMPLATES = {
    "surgery": "I, {signer}, consent to the operation {procedures} for {patient} ({mrn}) under {surgeon} (request "
               "{request_no}). The nature of the operation, its expected benefits, the risks (including bleeding, "
               "infection, injury to nearby structures, the need for further surgery and, rarely, death), the "
               "alternatives and what happens if it is not done have been explained to me in a language I understand. "
               "I agree that additional procedures found necessary during the operation may be done to save life or "
               "prevent serious harm, and that removed tissue may be sent for examination.",
    "anaesthesia": "I, {signer}, consent to {anaesthesia} for {patient} ({mrn}) for the operation {procedures} (request "
                   "{request_no}). The anaesthesia plan, fasting instructions and the risks (including sore throat, "
                   "nausea, damage to teeth, awareness, allergic reaction, nerve injury and, rarely, serious "
                   "complications) have been explained to me. I agree that the anaesthetist may change the plan if "
                   "needed for the patient's safety.",
    "blood": "I, {signer}, consent to the transfusion of blood or blood products for {patient} ({mrn}) during and after "
             "the operation {procedures} (request {request_no}) if the doctors find it necessary. The benefits, the "
             "risks (including reactions and, rarely, infection) and the alternatives have been explained to me.",
}


def seed(db):
    if db.execute("SELECT 1 FROM ot_consent_templates").fetchone() is None:
        db.executemany("INSERT INTO ot_consent_templates (kind, title, body) VALUES (?, ?, ?)",
                       [(k, KINDS[k], b) for k, b in SEED_TEMPLATES.items()])
        db.execute("UPDATE ot_anaesthesia_types SET consent_needed = 0 WHERE name = 'Local anaesthesia'")


def latest_pac(db, rid):
    return db.execute("""SELECT x.*, d.full_name AS anaesthetist_name, an.name AS plan_name FROM ot_pac x
                         JOIN doctors d ON d.id = x.anaesthetist_id LEFT JOIN ot_anaesthesia_types an ON an.id = x.anaesthesia_type_id
                         WHERE x.request_id = ? ORDER BY x.id DESC LIMIT 1""", (rid,)).fetchone()


def consents(db, rid):
    return db.execute("""SELECT c.*, d.full_name AS doctor_name FROM ot_consents c LEFT JOIN doctors d ON d.id = c.doctor_id
                         WHERE c.request_id = ? ORDER BY c.id""", (rid,)).fetchall()


def needed_kinds(db, r):
    kinds = ["surgery"]
    an = db.execute("SELECT consent_needed FROM ot_anaesthesia_types WHERE id = ?", (r["anaesthesia_type_id"],)).fetchone() \
        if r["anaesthesia_type_id"] else None
    if an is None or an["consent_needed"]:
        kinds.append("anaesthesia")
    if r["blood_units"]:
        kinds.append("blood")
    return kinds


def signed(db, rid, kind):
    return db.execute("SELECT * FROM ot_consents WHERE request_id = ? AND kind = ? AND status = 'Signed' ORDER BY id DESC LIMIT 1",
                      (rid, kind)).fetchone()


def readiness(db, r):
    """What is missing before the operation can be scheduled (empty when ready)."""
    out = []
    pac = latest_pac(db, r["id"])
    if pac is None:
        out.append("Pre-anaesthesia check-up")
    elif pac["decision"] not in ("Fit", "Fit with high risk"):
        out.append(f"Pre-anaesthesia check-up: {pac['decision'].lower()}")
    for k in needed_kinds(db, r):
        if not signed(db, r["id"], k):
            out.append(f"Signed {KINDS[k].lower()}")
    return out


def prepare(db, r, kind, back):
    """Copy the consent text with the patient's details; refuses a second open one of the same kind."""
    from .ot import procedures
    if kind not in KINDS:
        abort(404)
    if r["status"] not in ("Requested", "PAC done", "Scheduled", "Postponed"):
        raise RuleError(f"{r['request_no']} is {r['status'].lower()}: no more consents.", back=back)
    if db.execute("SELECT 1 FROM ot_consents WHERE request_id = ? AND kind = ? AND status IN ('Pending', 'Signed')",
                  (r["id"], kind)).fetchone():
        raise RuleError(f"{KINDS[kind]} is already prepared or signed: withdraw it first to prepare a new one.", back=back)
    from .consent_versions import local_text
    t = local_text(db, "OT", kind, r) or db.execute("SELECT * FROM ot_consent_templates WHERE kind = ?", (kind,)).fetchone()
    procs = ", ".join(p["name"] + (f" ({p['side'].lower()})" if p["side"] != "N/A" else "") for p in procedures(db, r["id"]))
    an = db.execute("SELECT name FROM ot_anaesthesia_types WHERE id = ?", (r["anaesthesia_type_id"],)).fetchone() \
        if r["anaesthesia_type_id"] else None
    values = {"patient": r["patient_name"], "mrn": r["mrn"], "procedures": procs, "surgeon": r["surgeon_name"],
              "anaesthesia": (an["name"].lower() if an else "the anaesthesia advised"), "request_no": r["request_no"],
              "date": date.today().strftime("%d %b %Y"), "signer": "____________________"}
    body, body_ar = t["body"], t["body_ar"] or None
    for k, v in values.items():
        body = body.replace("{" + k + "}", v)
        body_ar = body_ar.replace("{" + k + "}", v) if body_ar else body_ar
    cid = db.execute("""INSERT INTO ot_consents (request_id, kind, title, version, body, body_ar, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (r["id"], kind, t["title"], t["version"], body, body_ar, g.user["id"])).lastrowid
    audit("prepare", "ot_consent", cid)
    return cid


def record_signed(db, c, f, back):
    if c["status"] != "Pending":
        raise RuleError("Only a prepared consent is recorded as signed.", back=back)
    signer, relation = f.get("signer_name", "").strip()[:100], f.get("signer_relation", "").strip()[:40]
    witness = f.get("witness", "").strip()[:100]
    doc = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (f.get("doctor_id", type=int),)).fetchone()
    if not signer or not relation:
        raise RuleError("Enter who signed and their relation to the patient (Self if the patient).", back=back)
    if not witness:
        raise RuleError("Enter the witness.", back=back)
    if doc is None:
        raise RuleError("Choose the doctor who explained it.", back=back)
    try:
        on = date.fromisoformat(f.get("signed_on") or date.today().isoformat())
    except ValueError:
        raise RuleError("Enter a valid signing date.", back=back)
    if on > date.today():
        raise RuleError("The signing date can't be in the future.", back=back)
    db.execute("""UPDATE ot_consents SET status = 'Signed', signer_name = ?, signer_relation = ?, witness = ?, doctor_id = ?,
                  signed_on = ?, recorded_by = ?, recorded_at = datetime('now', 'localtime') WHERE id = ?""",
               (signer, relation, witness, doc["id"], on.isoformat(), g.user["id"], c["id"]))
    audit("sign", "ot_consent", c["id"])


def withdraw(db, c, f, back):
    if c["status"] not in ("Pending", "Signed"):
        raise RuleError("This consent is already withdrawn.", back=back)
    reason = f.get("reason", "").strip()[:200]
    if not reason:
        raise RuleError("Give the reason (e.g. patient changed their mind, wrong details).", back=back)
    db.execute("""UPDATE ot_consents SET status = 'Withdrawn', withdraw_reason = ?, withdrawn_by = ?,
                  withdrawn_at = datetime('now', 'localtime') WHERE id = ?""", (reason, g.user["id"], c["id"]))
    audit("withdraw", "ot_consent", c["id"])


def get_consent(db, cid):
    c = db.execute("SELECT * FROM ot_consents WHERE id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


# ---------------------------------------------------------------- anaesthetist

@bp.route("/")
@requires("ot_pac", "view")
def index():
    from .ot import REQ_SQL
    db = get_db()
    rows = db.execute(f"""{REQ_SQL} WHERE r.status IN ('Requested', 'PAC done', 'Scheduled', 'Postponed')
                          ORDER BY CASE r.urgency WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END, r.planned_date""").fetchall()
    pacs = {r["id"]: latest_pac(db, r["id"]) for r in rows}
    todo = [r for r in rows if pacs[r["id"]] is None or pacs[r["id"]]["decision"] == "Deferred"]
    done = [r for r in rows if r not in todo]
    return render_template("ot/pac_list.html", todo=todo, done=done, pacs=pacs)


@bp.route("/request/<int:rid>", methods=("GET", "POST"))
@requires("ot_pac", "view")
def pac(rid):
    from .allergies import patient_allergies
    from .ot import get_request, procedures, save_estimate
    db = get_db()
    r = get_request(rid)
    back = url_for("otpac.pac", rid=rid)
    if request.method == "POST":
        require("ot_pac", "create")
        if r["status"] not in ("Requested", "PAC done", "Postponed"):
            raise RuleError(f"{r['request_no']} is {r['status'].lower()}: the check-up can no longer change.", back=back)
        f = request.form
        doc = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (f.get("anaesthetist_id", type=int),)).fetchone()
        if doc is None:
            raise RuleError("Choose the anaesthetist.", back=back)
        decision = f.get("decision")
        if decision not in DECISIONS:
            raise RuleError("Choose the decision.", back=back)
        asa = f.get("asa", type=int)
        if asa not in ASA:
            raise RuleError("Choose the ASA grade.", back=back)
        mall = f.get("mallampati")
        if mall not in MALLAMPATI:
            raise RuleError("Record the Mallampati class.", back=back)
        plan = f.get("anaesthesia_type_id", type=int)
        if decision in ("Fit", "Fit with high risk"):
            if not db.execute("SELECT 1 FROM ot_anaesthesia_types WHERE id = ? AND active = 1", (plan,)).fetchone():
                raise RuleError("Choose the planned anaesthesia.", back=back)
            if not (f.get("npo") or "").strip():
                raise RuleError("Enter the fasting (NPO) instructions.", back=back)
        reason = f.get("decision_reason", "").strip()[:300]
        if decision != "Fit" and not reason:
            raise RuleError(f"{decision}: give the reason (risks, what to optimise, why unfit).", back=back)
        cols = {"request_id": rid, "anaesthetist_id": doc["id"], "decision": decision, "decision_reason": reason or None,
                "asa": asa, "asa_emergency": 1 if f.get("asa_emergency") else 0,
                "comorbidities": ", ".join(c for c in COMORBIDITIES if f.get(f"cm_{COMORBIDITIES.index(c)}")) or None,
                "history": f.get("history", "").strip()[:1000] or None,
                "current_meds": f.get("current_meds", "").strip()[:500] or None,
                "mallampati": mall, "mouth_opening": f.get("mouth_opening") or None, "neck_movement": f.get("neck_movement") or None,
                "dentition": f.get("dentition", "").strip()[:200] or None,
                "vitals": f.get("vitals", "").strip()[:200] or None,
                "investigations": f.get("investigations", "").strip()[:1000] or None,
                "anaesthesia_type_id": plan or None, "npo": f.get("npo", "").strip()[:300] or None,
                "premedication": f.get("premedication", "").strip()[:500] or None,
                "notes": f.get("notes", "").strip()[:500] or None, "created_by": g.user["id"]}
        pid = db.execute(f"INSERT INTO ot_pac ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
        if decision in ("Fit", "Fit with high risk"):
            db.execute("UPDATE ot_requests SET status = 'PAC done', anaesthesia_type_id = ?, asa = ? WHERE id = ?",
                       (plan, asa, rid))
            est = save_estimate(db, rid)
            msg = f"Check-up saved: {decision.lower()}, ASA {asa}{'E' if cols['asa_emergency'] else ''}. Estimate now {est['total']:.2f}."
        elif decision == "Unfit":
            db.execute("UPDATE ot_requests SET status = 'Postponed', asa = ? WHERE id = ?", (asa, rid))
            msg = "Check-up saved: unfit – the operation is postponed."
        else:
            db.execute("UPDATE ot_requests SET status = 'Requested', asa = ? WHERE id = ?", (asa, rid))
            msg = "Check-up saved: deferred – review again once optimised."
        audit("pac", "ot_request", rid)
        audit("create", "ot_pac", pid)
        db.commit()
        flash(msg, "success")
        return redirect(back)
    from .ot_tariff import anaesthesia_types
    return render_template("ot/pac.html", r=r, procs=procedures(db, rid), pac=latest_pac(db, rid),
                           history=db.execute("""SELECT x.*, d.full_name AS anaesthetist_name FROM ot_pac x
                                                 JOIN doctors d ON d.id = x.anaesthetist_id WHERE request_id = ?
                                                 ORDER BY x.id DESC""", (rid,)).fetchall(),
                           allergies=patient_allergies(db, r["patient_id"]), decisions=DECISIONS, mallampati=MALLAMPATI,
                           asa_grades=ASA, comorbidities=COMORBIDITIES, anaesthesia=anaesthesia_types(db),
                           doctors=db.execute("SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall(),
                           consents=consents(db, rid), kinds=KINDS, needed=needed_kinds(db, r), missing=readiness(db, r))


def _consent_route(cid, action, menu_check):
    db = get_db()
    c = get_consent(db, cid)
    menu_check(c)
    back = request.form.get("back") or url_for("otdoc.view", rid=c["request_id"])
    from .auth import safe_path
    back = safe_path(back, url_for("otdoc.view", rid=c["request_id"]))
    action(db, c, request.form, back)
    db.commit()
    flash("Consent recorded as signed." if action is record_signed else "Consent withdrawn.", "success")
    return redirect(back)


def _anaesthesia_only(c):
    if c["kind"] != "anaesthesia":
        abort(403)
    require("ot_pac", "create")


@bp.route("/request/<int:rid>/consent", methods=("POST",))
@requires("ot_pac", "create")
def prepare_consent(rid):
    from .ot import get_request
    db = get_db()
    r = get_request(rid)
    back = url_for("otpac.pac", rid=rid)
    prepare(db, r, "anaesthesia", back)
    db.commit()
    flash("Anaesthesia consent prepared: print it, have it signed, then record it.", "success")
    return redirect(back + "#consents")


@bp.route("/consent/<int:cid>/sign", methods=("POST",))
@requires("ot_pac", "create")
def sign_consent(cid):
    return _consent_route(cid, record_signed, _anaesthesia_only)


@bp.route("/consent/<int:cid>/withdraw", methods=("POST",))
@requires("ot_pac", "create")
def withdraw_consent(cid):
    return _consent_route(cid, withdraw, _anaesthesia_only)
