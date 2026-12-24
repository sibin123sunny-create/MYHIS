"""Clinical pharmacy (CP1): pharmacist verification of medicine orders and pharmacist interventions.

Every medicine ordered on a visit (EMR, order set, admission orders, verbal orders) waits for a pharmacist's review:
`medications.verify_status` NULL (waiting) → Verified / Clarification needed / Rejected. When the hospital switches on
`compliance_settings.require_rx_verification`, the OP / IP panels dispense only verified lines and the MAR records a dose
of an unverified medicine only with a reason (an emergency / STAT first dose, reviewed afterwards). A rejected line is
never dispensed. Weight and the latest creatinine are shown as information – there is no dose-rule engine.
"""
from datetime import datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires

bp = Blueprint("clinpharm", __name__, url_prefix="/pharmacy/verification")

DECISIONS = ["Verified", "Clarification needed", "Rejected"]
INTERVENTIONS = ["Dose adjustment", "Renal / hepatic dose", "Drug interaction", "Allergy", "Duplicate therapy",
                 "Route or frequency", "Therapeutic substitution", "Antimicrobial stewardship", "Missing information",
                 "Other"]
RESPONSES = ["Pending", "Accepted", "Declined"]
QUEUE_TABS = ["Waiting", "Clarification needed", "Rejected", "Verified today"]
OVERDUE_MIN = {"STAT": 15, "IP": 60, "OP": 30}

MED_SQL = """SELECT m.*, e.encounter_no, e.encounter_type, e.doctor_id, d.full_name AS doctor_name, p.full_name AS patient_name,
                    p.mrn, p.gender, p.date_of_birth, gen.high_alert, gen.lasa, gen.drug_class,
                    vu.full_name AS verified_by_name, cu.full_name AS ordered_by_name
             FROM medications m JOIN encounters e ON e.id = m.encounter_id JOIN patients p ON p.id = m.patient_id
             JOIN doctors d ON d.id = e.doctor_id LEFT JOIN drug_generics gen ON gen.id = m.generic_id
             LEFT JOIN users vu ON vu.id = m.verified_by LEFT JOIN users cu ON cu.id = m.created_by
             WHERE m.dispense_status IS NOT NULL AND COALESCE(m.deleted, 0) = 0 AND p.deleted = 0"""


def required(db):
    """Whether the hospital requires pharmacist verification before dispensing (Compliance settings)."""
    r = db.execute("SELECT require_rx_verification FROM compliance_settings WHERE id = 1").fetchone()
    return bool(r and r["require_rx_verification"])


def dispense_problem(db, m):
    """Why a medication line can't be dispensed (None when it can): a rejected line never; an unverified one not when
    verification is required."""
    if m["verify_status"] == "Rejected":
        return f"{m['drug']} was rejected by the pharmacist: {m['verify_note'] or 'see the verification'}."
    onc = db.execute("""SELECT c.status FROM onc_cycle_drugs d JOIN onc_cycles c ON c.id = d.cycle_id WHERE d.medication_id = ?""",
                     (m["id"],)).fetchone()
    if onc and onc["status"] not in ("Verified", "Given"):
        return f"{m['drug']} is chemotherapy: it needs the oncology pharmacist's independent double check first (Oncology → cycle)."
    if required(db) and m["verify_status"] != "Verified":
        return f"{m['drug']} is waiting for pharmacist verification."
    if "approval_status" in m.keys() and m["approval_status"] == "Required":
        return f"{m['drug']} needs the insurer's approval first (Insurance approvals desk)."
    from .protocols import amr_problem
    return amr_problem(db, m)


def is_stat(m):
    return "stat" in (m["frequency"] or "").lower()


def waiting_minutes(m, now=None):
    try:
        return int(((now or datetime.now()) - datetime.strptime(m["created_at"][:16], "%Y-%m-%d %H:%M")).total_seconds() // 60)
    except (TypeError, ValueError):
        return None


def overdue(m, now=None):
    mins = waiting_minutes(m, now)
    limit = OVERDUE_MIN["STAT"] if is_stat(m) else OVERDUE_MIN["IP" if m["encounter_type"] == "IP" else "OP"]
    return mins is not None and mins > limit


def latest_weight(db, pid):
    r = db.execute("""SELECT vv.value_num AS v, vs.recorded_at FROM vital_values vv JOIN vital_params vp ON vp.id = vv.param_id
                      JOIN vitals vs ON vs.id = vv.vitals_id WHERE vs.patient_id = ? AND vp.code = 'weight_kg'
                        AND vv.value_num IS NOT NULL ORDER BY vs.recorded_at DESC LIMIT 1""", (pid,)).fetchone()
    if r is None:
        r = db.execute("""SELECT weight_kg AS v, recorded_at FROM vitals WHERE patient_id = ? AND weight_kg IS NOT NULL
                          ORDER BY recorded_at DESC LIMIT 1""", (pid,)).fetchone()
    return r


def latest_creatinine(db, pid):
    return db.execute("""SELECT v.value, v.unit, v.flag, r.authorised_at FROM diag_result_values v
                         JOIN diag_results r ON r.id = v.result_id JOIN service_orders o ON o.id = r.order_id
                         JOIN encounters e ON e.id = o.encounter_id
                         WHERE e.patient_id = ? AND r.status = 'Authorised' AND lower(v.name) LIKE '%creatinine%'
                           AND v.value IS NOT NULL AND v.value != ''
                         ORDER BY r.authorised_at DESC, v.id DESC LIMIT 1""", (pid,)).fetchone()


def _med(db, mid):
    m = db.execute(f"{MED_SQL} AND m.id = ?", (mid,)).fetchone()
    if m is None:
        abort(404)
    return m


@bp.route("/", methods=("GET", "POST"))
@requires("pharmacy_verify", "view")
def index():
    db = get_db()
    if request.method == "POST":  # the hospital's setting
        if not can("pharmacy_verify", "edit"):
            abort(403)
        on = 1 if request.form.get("require_rx_verification") else 0
        db.execute("UPDATE compliance_settings SET require_rx_verification = ? WHERE id = 1", (on,))
        audit("update", "compliance_settings", 1, f"require_rx_verification={on}")
        db.commit()
        flash("Verification setting saved.", "success")
        return redirect(url_for("clinpharm.index"))
    tab = request.args.get("tab") if request.args.get("tab") in QUEUE_TABS else "Waiting"
    where = {"Waiting": "m.verify_status IS NULL AND m.status = 'Active' AND m.dispense_status = 'Pending' AND NOT EXISTS (SELECT 1 FROM onc_cycle_drugs ocd WHERE ocd.medication_id = m.id)",
             "Clarification needed": "m.verify_status = 'Clarification needed' AND m.status = 'Active'",
             "Rejected": "m.verify_status = 'Rejected' AND m.status = 'Active'",
             "Verified today": "m.verify_status = 'Verified' AND m.verified_at >= date('now', 'localtime')"}[tab]
    rows = db.execute(f"""{MED_SQL} AND {where}
                          ORDER BY e.encounter_type != 'IP', m.created_at LIMIT 300""").fetchall()
    counts = {t: db.execute(f"SELECT COUNT(*) FROM ({MED_SQL} AND {w}) AS x".replace("SELECT m.*", "SELECT m.id", 1)).fetchone()[0]
              for t, w in (("Waiting", "m.verify_status IS NULL AND m.status = 'Active' AND m.dispense_status = 'Pending' AND NOT EXISTS (SELECT 1 FROM onc_cycle_drugs ocd WHERE ocd.medication_id = m.id)"),
                           ("Clarification needed", "m.verify_status = 'Clarification needed' AND m.status = 'Active'"))}
    return render_template("clinpharm/index.html", rows=[{"m": m, "stat": is_stat(m), "wait": waiting_minutes(m),
                                                          "overdue": overdue(m)} for m in rows],
                           tab=tab, tabs=QUEUE_TABS, counts=counts, required=required(db))


@bp.route("/<int:mid>", methods=("GET", "POST"))
@requires("pharmacy_verify", "view")
def verify(mid):
    """Review one medicine order with the patient's context; verify, ask for clarification or reject (note required
    unless verified), optionally recording an intervention."""
    from . import interactions
    from .allergies import describe, matches, patient_allergies
    from .pharmacy import prescribe_overrides
    db = get_db()
    m = _med(db, mid)
    onc = db.execute("SELECT cycle_id FROM onc_cycle_drugs WHERE medication_id = ?", (mid,)).fetchone()
    if onc:  # chemotherapy: verified with the oncology independent double check (BSA and doses re-entered)
        return redirect(url_for("onc.cycle", cid=onc["cycle_id"]))
    if request.method == "POST":
        if not can("pharmacy_verify", "verify"):
            abort(403)
        f = request.form
        decision = f.get("decision")
        note = (f.get("note") or "").strip()[:500]
        kind = f.get("intervention") or None
        rec = (f.get("recommendation") or "").strip()[:500]
        errors = []
        if m["status"] != "Active":
            errors.append("This medicine has been stopped.")
        if m["dispense_status"] == "Dispensed" and decision == "Rejected":
            errors.append("This medicine is already dispensed: ask the prescriber to stop it.")
        if decision not in DECISIONS:
            errors.append("Choose the decision.")
        elif decision != "Verified" and not note:
            errors.append("Enter a note for the prescriber.")
        if kind and kind not in INTERVENTIONS:
            errors.append("Choose a value from the list.")
        elif kind and not rec:
            errors.append("Enter the recommendation of the intervention.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            return redirect(url_for("clinpharm.verify", mid=mid))
        db.execute("""UPDATE medications SET verify_status = ?, verify_note = ?, verified_by = ?,
                      verified_at = datetime('now', 'localtime') WHERE id = ?""", (decision, note or None, g.user["id"], mid))
        audit("verify", "medication", mid, decision)
        if kind:
            iid = db.execute("""INSERT INTO pharm_interventions (medication_id, patient_id, kind, recommendation, created_by)
                                VALUES (?, ?, ?, ?, ?)""", (mid, m["patient_id"], kind, rec, g.user["id"])).lastrowid
            audit("create", "pharm_intervention", iid)
        db.commit()
        flash(f"{m['drug']} – pharmacist decision: {decision}.", "success")
        nxt = db.execute(f"""{MED_SQL} AND m.verify_status IS NULL AND m.status = 'Active' AND m.dispense_status = 'Pending' AND NOT EXISTS (SELECT 1 FROM onc_cycle_drugs ocd WHERE ocd.medication_id = m.id)
                             ORDER BY e.encounter_type != 'IP', m.created_at LIMIT 1""").fetchone()
        return redirect(url_for("clinpharm.verify", mid=nxt["id"]) if nxt and f.get("then") == "next"
                        else url_for("clinpharm.index"))
    allergies = patient_allergies(db, m["patient_id"])
    found = [describe(a) for a in matches(db, m["patient_id"], m["generic_id"], None if m["generic_id"] else m["drug"],
                                          allergies=allergies)]
    active = db.execute(f"""{MED_SQL} AND m.patient_id = ? AND m.status = 'Active' AND m.id != ?
                            ORDER BY m.created_at DESC LIMIT 30""", (m["patient_id"], mid)).fetchall()
    ivs = db.execute("""SELECT i.*, u.full_name AS by_name FROM pharm_interventions i LEFT JOIN users u ON u.id = i.created_by
                        WHERE i.medication_id = ? ORDER BY i.id""", (mid,)).fetchall()
    return render_template("clinpharm/verify.html", m=m, allergies=allergies, found=found, active=active,
                           allergy_override=prescribe_overrides(db, [mid]).get(mid),
                           rx_overrides=interactions.overrides(db, med_ids=[mid]).get(mid, []),
                           weight=latest_weight(db, m["patient_id"]), creatinine=latest_creatinine(db, m["patient_id"]),
                           interventions=ivs, decisions=DECISIONS, kinds=INTERVENTIONS, responses=RESPONSES,
                           stat=is_stat(m), wait=waiting_minutes(m))


@bp.route("/intervention/<int:iid>/response", methods=("POST",))
@requires("pharmacy_verify", "verify")
def response(iid):
    """Record the prescriber's response to an intervention (accepted / declined)."""
    db = get_db()
    r = db.execute("SELECT * FROM pharm_interventions WHERE id = ?", (iid,)).fetchone()
    if r is None:
        abort(404)
    resp = request.form.get("response")
    if resp not in ("Accepted", "Declined"):
        flash("Choose the prescriber's response.", "error")
    else:
        db.execute("""UPDATE pharm_interventions SET response = ?, response_note = ?, responded_by = ?,
                      responded_at = datetime('now', 'localtime') WHERE id = ?""",
                   (resp, (request.form.get("response_note") or "").strip()[:300] or None, g.user["id"], iid))
        audit("update", "pharm_intervention", iid, resp)
        db.commit()
        flash("Response recorded.", "success")
    return redirect(request.form.get("back") if (request.form.get("back") or "").startswith("/pharmacy/")
                    else url_for("clinpharm.interventions"))


@bp.route("/interventions")
@requires("pharmacy_verify", "view")
def interventions():
    """Interventions in a period with acceptance by type (pharmacy quality indicator)."""
    db = get_db()
    d_from = (request.args.get("from") or datetime.now().strftime("%Y-%m-01"))[:10]
    d_to = (request.args.get("to") or datetime.now().strftime("%Y-%m-%d"))[:10]
    rows = db.execute("""SELECT i.*, m.drug, p.full_name AS patient_name, p.mrn, u.full_name AS by_name
                         FROM pharm_interventions i JOIN medications m ON m.id = i.medication_id
                         JOIN patients p ON p.id = i.patient_id LEFT JOIN users u ON u.id = i.created_by
                         WHERE i.created_at >= ? AND i.created_at < date(?, '+1 day') ORDER BY i.id DESC""",
                      (d_from, d_to)).fetchall()
    by_kind = {}
    for r in rows:
        k = by_kind.setdefault(r["kind"], {"total": 0, "Accepted": 0, "Declined": 0, "Pending": 0})
        k["total"] += 1
        k[r["response"]] += 1
    decided = sum(1 for r in rows if r["response"] != "Pending")
    accepted = sum(1 for r in rows if r["response"] == "Accepted")
    return render_template("clinpharm/interventions.html", rows=rows, by_kind=by_kind, d_from=d_from, d_to=d_to,
                           rate=round(100 * accepted / decided) if decided else None)


@bp.app_context_processor
def _helpers():
    def rx_verification_required():
        if "_rx_required" not in g:
            g._rx_required = required(get_db())
        return g._rx_required
    return {"rx_verification_required": rx_verification_required, "VERIFY_BADGE": VERIFY_BADGE}


VERIFY_BADGE = {None: "note-pending", "Verified": "note-verified", "Clarification needed": "note-pending",
                "Rejected": "allergy"}


# ---------------------------------------------------------------- CP2: patient's own medicines (pharmacist side)

POM_TABS = ["Waiting", "Held", "Returned or destroyed"]


@bp.route("/own-medicines")
@requires("pharmacy_verify", "view")
def pom():
    """Patient's own medicines: waiting for the pharmacist's check, held by the hospital, or returned / destroyed."""
    from .pom import CONDITIONS, DISPOSITIONS, ITEM_SQL, PHARM_STATUSES
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in POM_TABS else "Waiting"
    where = {"Waiting": "i.pharm_status IS NULL AND i.disposition IS NULL",
             "Held": "i.pharm_status IS NOT NULL AND i.disposition IS NULL",
             "Returned or destroyed": "i.disposition IS NOT NULL"}[tab]
    rows = db.execute(f"{ITEM_SQL} WHERE {where} AND p.deleted = 0 ORDER BY i.id DESC LIMIT 300").fetchall()
    witnesses = db.execute("""SELECT id, full_name FROM users WHERE active = 1 AND id != ? AND username IS NOT NULL
                              ORDER BY full_name""", (g.user["id"],)).fetchall()
    return render_template("clinpharm/pom.html", rows=rows, tab=tab, tabs=POM_TABS, statuses=PHARM_STATUSES,
                           dispositions=DISPOSITIONS, conditions=CONDITIONS, witnesses=witnesses)


@bp.route("/own-medicines/<int:iid>/verify", methods=("POST",))
@requires("pharmacy_verify", "verify")
def pom_verify(iid):
    """Check a patient's own medicine: identity matches the label, in date, fit to use, counted, stored (bag / locker).
    Verified (a continued one goes on the MAR as the patient's supply) or rejected (note: the pharmacy supplies it)."""
    from .pom import verify_item
    db = get_db()
    i = db.execute("SELECT * FROM pom_items WHERE id = ?", (iid,)).fetchone()
    if i is None:
        abort(404)
    f = request.form
    status = f.get("status")
    note = (f.get("note") or "").strip()[:300] or None
    storage = (f.get("storage") or "").strip()[:100] or None
    errors = []
    if i["pharm_status"]:
        errors.append("This medicine has already been checked.")
    if status not in ("Verified", "Rejected"):
        errors.append("Choose the decision.")
    elif status == "Verified" and not f.get("checks"):
        errors.append("Confirm the checks: identity matches the label, in date, fit to use, counted.")
    elif status == "Verified" and not storage:
        errors.append("Enter where it is stored (bag or locker number).")
    elif status == "Rejected" and not note:
        errors.append("Enter why it is rejected.")
    if status == "Verified" and i["expiry_date"] and i["expiry_date"] < datetime.now().strftime("%Y-%m-%d"):
        errors.append("The medicine is expired: reject it.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("clinpharm.pom"))
    mid = verify_item(db, i, status, note, storage)
    db.commit()
    if mid:
        flash(f"{i['drug']} verified: on the MAR as the patient's own supply.", "success")
    else:
        flash(f"Own medicine {i['drug']} – pharmacist check: {status}.", "success")
    return redirect(url_for("clinpharm.pom"))


@bp.route("/own-medicines/<int:iid>/dispose", methods=("POST",))
@requires("pharmacy_verify", "verify")
def pom_dispose(iid):
    """At discharge (or when no longer needed): returned to the patient (who received it) or destroyed with a witness
    who is another user; a continued medicine's order is stopped."""
    db = get_db()
    i = db.execute("SELECT * FROM pom_items WHERE id = ?", (iid,)).fetchone()
    if i is None:
        abort(404)
    f = request.form
    disposition = f.get("disposition")
    note = (f.get("note") or "").strip()[:300]
    witness = f.get("witness_id", type=int)
    errors = []
    if i["disposition"]:
        errors.append("This medicine has already been returned or destroyed.")
    if disposition not in ("Returned to patient", "Destroyed"):
        errors.append("Choose what happened to the medicine.")
    elif disposition == "Returned to patient" and not note:
        errors.append("Enter who received it.")
    elif disposition == "Destroyed" and (not witness or witness == g.user["id"] or not db.execute(
            "SELECT 1 FROM users WHERE id = ? AND active = 1", (witness,)).fetchone()):
        errors.append("Choose the witness (another user).")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("clinpharm.pom", tab="Held"))
    db.execute("""UPDATE pom_items SET disposition = ?, disposed_note = ?, witness_id = ?, disposed_by = ?,
                  disposed_at = datetime('now', 'localtime') WHERE id = ?""",
               (disposition, note or None, witness if disposition == "Destroyed" else None, g.user["id"], iid))
    if i["medication_id"]:
        db.execute("""UPDATE medications SET status = 'Stopped', stop_reason = ?, stopped_at = datetime('now', 'localtime'),
                      stopped_by = ? WHERE id = ? AND status = 'Active'""",
                   (f"Patient's own supply {disposition.lower()}", g.user["id"], i["medication_id"]))
    audit("dispose", "pom_item", iid, disposition)
    db.commit()
    flash(f"Own medicine {i['drug']}: {disposition}.", "success")
    return redirect(url_for("clinpharm.pom", tab="Held"))
