"""Insurance & Claims: pre-authorisation (from OT and IVF estimates, admissions, encounters) and claim submission /
reconciliation.

Blueprints:
- `preauth` (/insurance/preauth, menu `ins_preauth`)
- `claims` (/insurance/claims, menu `ins_claims`)

Pre-authorisations copy an estimate snapshot (OT `estimate_json`, IVF `ivf_billing.package_estimate`, IP running
account, or encounter orders) and track insurer submission and approval (approval number, approved amount, validity).
Claims group unpaid / partly paid Insurance bills of a patient and policy (IP bills once the final bill is prepared;
no bill on two active claims) and reconcile insurer remittances directly into `payments` via `billing.recalc`, keeping
bill totals and statuses exact.
"""
import json
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .diagnostics import next_no
from .errors import RuleError
from .modules import require, requires

preauth = Blueprint("preauth", __name__, url_prefix="/insurance/preauth")
claims = Blueprint("claims", __name__, url_prefix="/insurance/claims")

PREAUTH_STATUSES = ["Draft", "Submitted", "Info requested", "Approved", "Partly approved", "Rejected", "Cancelled"]
PREAUTH_OPEN = ("Draft", "Submitted", "Info requested")
PREAUTH_USABLE = ("Approved", "Partly approved")
PREAUTH_SOURCES = ("OT", "IVF", "Admission", "Encounter", "Manual")

CLAIM_STATUSES = ["Draft", "Submitted", "Partly settled", "Settled", "Denied", "Cancelled"]
CLAIM_ACTIVE = ("Draft", "Submitted", "Partly settled")


# ---------------- shared helpers ----------------

def patient_policies(db, pid):
    """Non-deleted insurance policies of a patient, valid ones first."""
    return db.execute(
        """SELECT *, CASE WHEN ins_valid_to IS NOT NULL AND ins_valid_to < date('now', 'localtime') THEN 1 ELSE 0 END AS expired
           FROM patient_insurance WHERE patient_id = ? AND deleted = 0 ORDER BY expired, sort, id""",
        (pid,)).fetchall()


def _policy_of(db, pid, ins_id, back):
    p = db.execute("SELECT * FROM patient_insurance WHERE id = ? AND patient_id = ? AND deleted = 0",
                   (ins_id, pid)).fetchone() if ins_id else None
    if p is None:
        raise RuleError("Choose an insurance policy of this patient.", back=back)
    return p


def active_claim_for_bill(db, bid):
    """The active (Draft / Submitted / Partly settled) claim covering this bill, or None."""
    return db.execute(
        """SELECT c.id, c.claim_no, c.status FROM insurance_claim_bills cb
           JOIN insurance_claims c ON c.id = cb.claim_id
           WHERE cb.bill_id = ? AND c.status IN ('Draft', 'Submitted', 'Partly settled')
           ORDER BY c.id DESC LIMIT 1""", (bid,)).fetchone()


def claims_for_bill(db, bid):
    """All non-cancelled claims that include this bill (shown on bill view / IP account)."""
    return db.execute(
        """SELECT c.id, c.claim_no, c.status, c.ins_company, cb.claimed_amount, cb.paid_amount, cb.disallowed_amount
           FROM insurance_claim_bills cb JOIN insurance_claims c ON c.id = cb.claim_id
           WHERE cb.bill_id = ? AND c.status != 'Cancelled' ORDER BY c.id DESC""", (bid,)).fetchall()


def preauths_for(db, ot_request_id=None, ivf_cycle_id=None, admission_id=None):
    """Non-cancelled pre-authorisations linked to an OT request, IVF cycle or admission."""
    if ot_request_id:
        col, val = "ot_request_id", ot_request_id
    elif ivf_cycle_id:
        col, val = "ivf_cycle_id", ivf_cycle_id
    elif admission_id:
        col, val = "admission_id", admission_id
    else:
        return []
    return db.execute(
        f"""SELECT id, preauth_no, status, ins_company, requested_amount, approved_amount, approval_no, valid_to
            FROM insurance_preauths WHERE {col} = ? AND status != 'Cancelled' ORDER BY id DESC""",
        (val,)).fetchall()


def _usable_preauths(db, pid, ins_id=None):
    where = ["patient_id = ?", "status IN ('Approved', 'Partly approved')"]
    params = [pid]
    if ins_id:
        where.append("insurance_id = ?")
        params.append(ins_id)
    return db.execute(f"SELECT * FROM insurance_preauths WHERE {' AND '.join(where)} ORDER BY id DESC",
                      params).fetchall()


# ---------------- source estimate builders (OT, IVF, Admission, Encounter) ----------------

def _ot_estimate_data(db, ot_id):
    from .ot import estimate, get_request, procedures
    r = get_request(ot_id)
    procs = procedures(db, ot_id)
    est = json.loads(r["estimate_json"]) if r["estimate_json"] else estimate(db, r, procs)
    lines = [{"description": x["description"], "amount": round(float(x["amount"]), 2),
              **({"sbs_code": x["sbs_code"]} if x.get("sbs_code") else {})} for x in est.get("lines", [])]
    total = round(float(r["estimate_total"] if r["estimate_total"] is not None else est.get("total", 0)), 2)
    return r, procs, lines, total


def _ivf_estimate_data(db, ivf_id):
    from .ivf_billing import package_estimate
    from .ivf_cycles import get_cycle
    c = get_cycle(ivf_id)
    est = package_estimate(db, c)
    lines = [{"description": x["description"], "amount": round(float(x["amount"]), 2)}
             for x in (est["lines"] if est else [])]
    total = round(float(est["total"] if est else 0), 2)
    return c, est, lines, total


def _source_context(db, ot_id=None, ivf_id=None, aid=None, eid=None, pid=None):
    """Build initial pre-auth form values from an OT request, IVF cycle, admission, encounter, or patient."""
    links = {"ot_request_id": None, "ivf_cycle_id": None, "admission_id": None, "encounter_id": None}
    source_type, default_ins, diagnosis, summary, items, total = "Manual", None, "", "", [], 0.0
    if ot_id:
        r, procs, items, total = _ot_estimate_data(db, ot_id)
        pid = r["patient_id"]
        source_type = "OT"
        links["ot_request_id"] = r["id"]
        links["encounter_id"] = r["encounter_id"]
        e = db.execute("SELECT insurance_id, payer_type FROM encounters WHERE id = ?",
                       (r["encounter_id"],)).fetchone() if r["encounter_id"] else None
        if e and e["payer_type"] == "Insurance":
            default_ins = e["insurance_id"]
        diagnosis = r["diagnosis"]
        proc_names = ", ".join(p["name"] for p in procs)
        summary = f"Surgery {r['request_no']}: {proc_names} · planned {r['planned_date']}"
        if r["theatre_name"]:
            summary += f" · {r['theatre_name']}"
    elif ivf_id:
        c, est, items, total = _ivf_estimate_data(db, ivf_id)
        pid = c["female_id"]
        source_type = "IVF"
        links["ivf_cycle_id"] = c["id"]
        if (c["payer_type"] or "") == "Insurance":
            default_ins = c["insurance_id"]
        diagnosis = f"Infertility treatment – {c['cycle_type']} ({c['cycle_no']})"
        summary = f"Couple {c['couple_no']} · Cycle {c['cycle_no']} ({c['cycle_type']})"
        if est and est.get("package"):
            summary += f" · Package {est['package']['name']}"
    elif aid:
        from .ipd import get_admission, open_account
        a = get_admission(aid)
        pid = a["patient_id"]
        source_type = "Admission"
        links["admission_id"] = a["id"]
        links["encounter_id"] = a["encounter_id"]
        if a["payer_type"] == "Insurance":
            default_ins = a["insurance_id"]
        acct = open_account(db, a)
        items = [{"description": "Services & procedures billed", "amount": round(acct["service_total"], 2)},
                 {"description": "Estimated bed charges", "amount": round(acct["bed_total"], 2)}]
        total = round(acct["total"], 2)
        dx = db.execute("""SELECT code, description FROM encounter_diagnoses WHERE encounter_id = ?
                           ORDER BY dx_type = 'Primary' DESC, sort_order, id""", (a["encounter_id"],)).fetchall()
        diagnosis = "; ".join(f"{d['code']} {d['description']}" for d in dx) or a["reason"] or "Inpatient admission"
        summary = f"Admission {a['encounter_no']} · {a['ward']} {a['bed_no']} · {a['doctor_name']}"
    elif eid:
        from .encounters import get_encounter
        e = get_encounter(eid)
        pid = e["patient_id"]
        source_type = "Encounter"
        links["encounter_id"] = e["id"]
        if e["payer_type"] == "Insurance":
            default_ins = e["insurance_id"]
        dx = db.execute("""SELECT code, description FROM encounter_diagnoses WHERE encounter_id = ?
                           ORDER BY dx_type = 'Primary' DESC, sort_order, id""", (e["id"],)).fetchall()
        diagnosis = "; ".join(f"{d['code']} {d['description']}" for d in dx) or e["complaint_text"] or "Outpatient care"
        orders = db.execute("SELECT service_name, amount FROM service_orders WHERE encounter_id = ? AND status != 'Cancelled'",
                            (e["id"],)).fetchall()
        items = [{"description": o["service_name"], "amount": round(float(o["amount"]), 2)} for o in orders]
        total = round(sum(x["amount"] for x in items), 2)
        summary = f"Visit {e['encounter_no']} · {e['doctor_name']}"
    patient = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None
    if pid and patient is None:
        abort(404)
    return {
        "patient": patient, "source_type": source_type, "links": links, "default_ins": default_ins,
        "diagnosis": diagnosis[:300], "summary": summary[:500], "items": items, "total": total,
    }


# ---------------- Pre-authorisation routes ----------------

PREAUTH_SQL = """SELECT pa.*, p.full_name AS patient_name, p.mrn, p.date_of_birth, p.gender, p.phone,
                        ot.request_no AS ot_request_no, cy.cycle_no AS ivf_cycle_no,
                        e.encounter_no, u.full_name AS created_by_name,
                        su.full_name AS submitted_by_name, du.full_name AS decision_by_name
                 FROM insurance_preauths pa
                 JOIN patients p ON p.id = pa.patient_id
                 LEFT JOIN ot_requests ot ON ot.id = pa.ot_request_id
                 LEFT JOIN ivf_cycles cy ON cy.id = pa.ivf_cycle_id
                 LEFT JOIN encounters e ON e.id = pa.encounter_id
                 LEFT JOIN users u ON u.id = pa.created_by
                 LEFT JOIN users su ON su.id = pa.submitted_by
                 LEFT JOIN users du ON du.id = pa.decision_by"""


def get_preauth(paid):
    r = get_db().execute(f"{PREAUTH_SQL} WHERE pa.id = ? AND p.deleted = 0", (paid,)).fetchone()
    if r is None:
        abort(404)
    return r


@preauth.route("/")
@requires("ins_preauth", "view")
def index():
    db = get_db()
    status = request.args.get("status") or "open"
    company = request.args.get("company", "").strip()
    q = request.args.get("q", "").strip()
    where, params = ["p.deleted = 0"], []
    if status == "open":
        where.append(f"pa.status IN ({','.join('?' * len(PREAUTH_OPEN))})")
        params += list(PREAUTH_OPEN)
    elif status == "approved":
        where.append(f"pa.status IN ({','.join('?' * len(PREAUTH_USABLE))})")
        params += list(PREAUTH_USABLE)
    elif status in PREAUTH_STATUSES:
        where.append("pa.status = ?")
        params.append(status)
    if company:
        where.append("pa.ins_company = ?")
        params.append(company)
    if q:
        where.append("(pa.preauth_no LIKE ? OR p.mrn LIKE ? OR p.full_name LIKE ? OR pa.ins_policy_number LIKE ? OR pa.approval_no LIKE ?)")
        params += [f"%{q}%"] * 5
    rows = db.execute(f"{PREAUTH_SQL} WHERE {' AND '.join(where)} ORDER BY pa.id DESC LIMIT 200", params).fetchall()
    counts = dict(db.execute("""SELECT status, COUNT(*) FROM insurance_preauths pa JOIN patients p ON p.id = pa.patient_id
                                WHERE p.deleted = 0 GROUP BY status""").fetchall())
    companies = [r[0] for r in db.execute("SELECT DISTINCT ins_company FROM insurance_preauths ORDER BY ins_company")]
    approved_total = db.execute("""SELECT COALESCE(SUM(approved_amount), 0) FROM insurance_preauths pa
                                   JOIN patients p ON p.id = pa.patient_id
                                   WHERE p.deleted = 0 AND pa.status IN ('Approved', 'Partly approved')""").fetchone()[0]
    return render_template("insurance/preauth_list.html", rows=rows, status=status, statuses=PREAUTH_STATUSES,
                           company=company, companies=companies, q=q, counts=counts, approved_total=approved_total)


@preauth.route("/new", methods=("GET", "POST"))
@requires("ins_preauth", "create")
def new():
    db = get_db()
    ot_id = request.values.get("ot_id", type=int)
    ivf_id = request.values.get("ivf_id", type=int)
    aid = request.values.get("aid", type=int)
    eid = request.values.get("eid", type=int)
    pid = request.values.get("pid", type=int)
    q = request.args.get("q", "").strip()
    ctx = _source_context(db, ot_id=ot_id, ivf_id=ivf_id, aid=aid, eid=eid, pid=pid)
    patient = ctx["patient"]
    if patient is None:
        where, params = "", []
        if q:
            where = "AND (p.mrn LIKE ? OR p.full_name LIKE ? OR p.phone LIKE ?)"
            params = [f"%{q}%"] * 3
        patients = db.execute(
            f"""SELECT p.id, p.full_name, p.mrn, p.phone, p.gender, p.date_of_birth,
                       GROUP_CONCAT(DISTINCT i.ins_company) AS companies, COUNT(i.id) AS policy_count
                FROM patients p JOIN patient_insurance i ON i.patient_id = p.id AND i.deleted = 0
                WHERE p.deleted = 0 {where}
                GROUP BY p.id ORDER BY p.id DESC LIMIT 60""", params).fetchall()
        return render_template("insurance/preauth_form.html", patient=None, patients=patients, q=q)

    pols = patient_policies(db, patient["id"])
    back = url_for("preauth.new", pid=patient["id"], ot_id=ot_id, ivf_id=ivf_id, aid=aid, eid=eid)
    if request.method == "POST":
        f = request.form
        pol = _policy_of(db, patient["id"], f.get("insurance_id", type=int), back)
        diag = f.get("diagnosis", "").strip()[:300]
        if not diag:
            raise RuleError("Enter the diagnosis / indication for pre-authorisation.", back=back)
        amt = finite_float((f.get("requested_amount") or "").strip())
        if amt is None or amt < 0:
            raise RuleError("Requested amount must be 0 or more.", back=back)
        amt = round(amt, 2)
        summary = f.get("clinical_summary", "").strip()[:500] or None
        submit_now = f.get("action") == "submit"
        payer_ref = f.get("payer_ref", "").strip()[:80] or None
        paid = db.execute(
            """INSERT INTO insurance_preauths
               (preauth_no, patient_id, insurance_id, ins_company, ins_policy_number, ins_plan, ins_membership_no,
                source_type, ot_request_id, ivf_cycle_id, admission_id, encounter_id, diagnosis, clinical_summary,
                items_json, requested_amount, status, payer_ref, submitted_at, submitted_by, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (next_no(db, "insurance_preauths", "preauth_no", "PA"), patient["id"], pol["id"],
             pol["ins_company"] or "Insurance", pol["ins_policy_number"] or "—", pol["ins_plan"],
             pol["ins_membership_no"], ctx["source_type"], ctx["links"]["ot_request_id"],
             ctx["links"]["ivf_cycle_id"], ctx["links"]["admission_id"], ctx["links"]["encounter_id"],
             diag, summary, json.dumps(ctx["items"]), amt, "Submitted" if submit_now else "Draft",
             payer_ref if submit_now else None,
             db.execute("SELECT datetime('now', 'localtime')").fetchone()[0] if submit_now else None,
             g.user["id"] if submit_now else None, g.user["id"])).lastrowid
        audit("submit" if submit_now else "create", "preauth", paid)
        db.commit()
        flash(f"Pre-authorisation {'submitted' if submit_now else 'saved as draft'}.", "success")
        return redirect(url_for("preauth.view", paid=paid))

    return render_template("insurance/preauth_form.html", patient=patient, policies=pols, ctx=ctx,
                           ot_id=ot_id, ivf_id=ivf_id, aid=aid, eid=eid, pa=None)


@preauth.route("/<int:paid>")
@requires("ins_preauth", "view")
def view(paid):
    db = get_db()
    r = get_preauth(paid)
    items = json.loads(r["items_json"] or "[]")
    linked_claims = db.execute("""SELECT id, claim_no, status, total_claimed, total_paid FROM insurance_claims
                                  WHERE preauth_id = ? AND status != 'Cancelled' ORDER BY id DESC""", (paid,)).fetchall()
    nphies_msgs = db.execute("""SELECT id, message_no, msg_type, status, outcome_text, created_at FROM nphies_messages
                                WHERE preauth_id = ? ORDER BY id DESC""", (paid,)).fetchall()
    pitems = db.execute("SELECT * FROM insurance_preauth_items WHERE preauth_id = ? ORDER BY id", (paid,)).fetchall()
    return render_template("insurance/preauth_view.html", r=r, items=items, linked_claims=linked_claims, pitems=pitems,
                           nphies_msgs=nphies_msgs, open_=r["status"] in PREAUTH_OPEN, usable=r["status"] in PREAUTH_USABLE)


@preauth.route("/<int:paid>/edit", methods=("GET", "POST"))
@requires("ins_preauth", "edit")
def edit(paid):
    db = get_db()
    r = get_preauth(paid)
    back = url_for("preauth.view", paid=paid)
    if r["status"] not in ("Draft", "Info requested"):
        raise RuleError(f"{r['preauth_no']} is {r['status'].lower()}: only Draft or Info requested can be edited.",
                        back=back)
    pols = patient_policies(db, r["patient_id"])
    if request.method == "POST":
        f = request.form
        pol = _policy_of(db, r["patient_id"], f.get("insurance_id", type=int), url_for("preauth.edit", paid=paid))
        diag = f.get("diagnosis", "").strip()[:300]
        if not diag:
            raise RuleError("Enter the diagnosis / indication.", back=url_for("preauth.edit", paid=paid))
        amt = finite_float((f.get("requested_amount") or "").strip())
        if amt is None or amt < 0:
            raise RuleError("Requested amount must be 0 or more.", back=url_for("preauth.edit", paid=paid))
        db.execute(
            """UPDATE insurance_preauths
               SET insurance_id = ?, ins_company = ?, ins_policy_number = ?, ins_plan = ?, ins_membership_no = ?,
                   diagnosis = ?, clinical_summary = ?, requested_amount = ?,
                   updated_at = datetime('now', 'localtime'), updated_by = ?
               WHERE id = ?""",
            (pol["id"], pol["ins_company"] or "Insurance", pol["ins_policy_number"] or "—", pol["ins_plan"],
             pol["ins_membership_no"], diag, f.get("clinical_summary", "").strip()[:500] or None,
             round(amt, 2), g.user["id"], paid))
        audit("update", "preauth", paid)
        db.commit()
        flash("Pre-authorisation updated.", "success")
        return redirect(back)
    ctx = {"default_ins": r["insurance_id"], "diagnosis": r["diagnosis"], "summary": r["clinical_summary"] or "",
           "items": json.loads(r["items_json"] or "[]"), "total": r["requested_amount"], "source_type": r["source_type"]}
    patient = db.execute("SELECT * FROM patients WHERE id = ?", (r["patient_id"],)).fetchone()
    return render_template("insurance/preauth_form.html", patient=patient, policies=pols, ctx=ctx, pa=r)


@preauth.route("/<int:paid>/refresh", methods=("POST",))
@requires("ins_preauth", "edit")
def refresh_estimate(paid):
    db = get_db()
    r = get_preauth(paid)
    back = url_for("preauth.view", paid=paid)
    if r["status"] not in ("Draft", "Info requested"):
        raise RuleError("Only a Draft or Info requested pre-authorisation can refresh its estimate.", back=back)
    if r["source_type"] == "OT" and r["ot_request_id"]:
        _, _, items, total = _ot_estimate_data(db, r["ot_request_id"])
    elif r["source_type"] == "IVF" and r["ivf_cycle_id"]:
        _, _, items, total = _ivf_estimate_data(db, r["ivf_cycle_id"])
    else:
        raise RuleError("This pre-authorisation is not linked to an OT or IVF estimate.", back=back)
    db.execute("""UPDATE insurance_preauths SET items_json = ?, requested_amount = ?,
                  updated_at = datetime('now', 'localtime'), updated_by = ? WHERE id = ?""",
               (json.dumps(items), total, g.user["id"], paid))
    audit("refresh_estimate", "preauth", paid)
    db.commit()
    flash(f"Estimate refreshed: {total:.2f}.", "success")
    return redirect(back)


@preauth.route("/<int:paid>/submit", methods=("POST",))
@requires("ins_preauth", "edit")
def submit(paid):
    db = get_db()
    r = get_preauth(paid)
    back = url_for("preauth.view", paid=paid)
    if r["status"] not in ("Draft", "Info requested"):
        raise RuleError(f"{r['preauth_no']} is already {r['status'].lower()}.", back=back)
    payer_ref = request.form.get("payer_ref", "").strip()[:80] or r["payer_ref"]
    db.execute("""UPDATE insurance_preauths SET status = 'Submitted', payer_ref = ?,
                  submitted_at = datetime('now', 'localtime'), submitted_by = ? WHERE id = ?""",
               (payer_ref, g.user["id"], paid))
    audit("submit", "preauth", paid)
    db.commit()
    flash(f"{r['preauth_no']} submitted to {r['ins_company']}.", "success")
    return redirect(back)


@preauth.route("/<int:paid>/decide", methods=("POST",))
@requires("ins_preauth", "approve")
def decide(paid):
    db = get_db()
    r = get_preauth(paid)
    back = url_for("preauth.view", paid=paid)
    pitems = db.execute("SELECT * FROM insurance_preauth_items WHERE preauth_id = ?", (paid,)).fetchall()
    allocating = r["status"] == "Partly approved" and any(i["status"] == "Pending" for i in pitems)
    if r["status"] != "Submitted" and not allocating:
        raise RuleError("Record the insurer decision after submitting the pre-authorisation.", back=back)
    f = request.form
    decision = f.get("decision", "")
    if decision not in ("Approved", "Partly approved", "Info requested", "Rejected"):
        raise RuleError("Choose the insurer decision.", back=back)
    approval_no = f.get("approval_no", "").strip()[:80] or None
    note = f.get("decision_note", "").strip()[:400] or None
    vfrom = (f.get("valid_from") or "").strip() or None
    vto = (f.get("valid_to") or "").strip() or None
    for d in (vfrom, vto):
        if d:
            try:
                date.fromisoformat(d)
            except ValueError:
                raise RuleError("Enter valid approval dates.", back=back)
    if vfrom and vto and vto < vfrom:
        raise RuleError("Approval end date cannot be before its start date.", back=back)
    amt = None
    if decision in ("Approved", "Partly approved"):
        if not approval_no:
            raise RuleError("Enter the insurer approval number.", back=back)
        raw = (f.get("approved_amount") or "").strip()
        amt = finite_float(raw) if raw else (r["requested_amount"] if decision == "Approved" else None)
        if decision == "Partly approved" and pitems:
            amt = r["requested_amount"]  # PC: replaced below by the sum of the items' approved amounts
        if amt is None or amt <= 0:
            raise RuleError("Enter an approved amount greater than 0.", back=back)
        if amt > r["requested_amount"] + 0.005:
            raise RuleError(f"Approved amount cannot exceed requested amount ({r['requested_amount']:.2f}).", back=back)
        amt = round(amt, 2)
        if decision == "Partly approved" and not note:
            raise RuleError("Give the reason for partial approval.", back=back)
    elif decision == "Rejected":
        amt = 0.0
        if not note:
            raise RuleError("Give the rejection reason.", back=back)
    else:
        if not note:
            raise RuleError("Specify what information the insurer requested.", back=back)
    per_item = {}
    if decision == "Partly approved" and pitems:  # PC: each item's approved quantity and amount, from the payer
        for it in pitems:
            q = finite_float(f.get(f"item_qty_{it['id']}") or "")
            a = finite_float(f.get(f"item_amt_{it['id']}") or "")
            if q is None or a is None or q < 0 or a < 0 or q > it["requested_qty"]:
                raise RuleError(f"{it['description']}: enter the approved quantity (0–{it['requested_qty']:g}) and amount.", back=back)
            per_item[it["id"]] = (q, a if q else 0)
        amt = round(sum(a for _q, a in per_item.values()), 2)
    db.execute(
        """UPDATE insurance_preauths
           SET status = ?, approval_no = ?, approved_amount = ?, valid_from = ?, valid_to = ?,
               decision_note = ?, decision_at = datetime('now', 'localtime'), decision_by = ?
           WHERE id = ?""",
        (decision, approval_no, amt, vfrom, vto, note, g.user["id"], paid))
    if pitems and decision in ("Approved", "Partly approved", "Rejected"):
        from .contracts import apply_item_decisions
        apply_item_decisions(db, paid, decision, per_item, approval_no)
    audit("decide", "preauth", paid)
    db.commit()
    flash(f"{r['preauth_no']} marked {decision}.", "success")
    return redirect(back)


@preauth.route("/<int:paid>/cancel", methods=("POST",))
@requires("ins_preauth", "cancel")
def cancel(paid):
    db = get_db()
    r = get_preauth(paid)
    back = url_for("preauth.view", paid=paid)
    if r["status"] == "Cancelled":
        raise RuleError("This pre-authorisation is already cancelled.", back=back)
    active = db.execute("SELECT claim_no FROM insurance_claims WHERE preauth_id = ? AND status != 'Cancelled' LIMIT 1",
                        (paid,)).fetchone()
    if active:
        raise RuleError(f"Claim {active['claim_no']} references this pre-authorisation: cancel the claim first.", back=back)
    reason = request.form.get("reason", "").strip()[:200]
    if not reason:
        raise RuleError("Give the reason for cancelling.", back=back)
    db.execute("""UPDATE insurance_preauths SET status = 'Cancelled', cancel_reason = ?,
                  cancelled_at = datetime('now', 'localtime'), cancelled_by = ? WHERE id = ?""",
               (reason, g.user["id"], paid))
    audit("cancel", "preauth", paid)
    db.commit()
    flash(f"{r['preauth_no']} cancelled.", "success")
    return redirect(back)


# ---------------- Claims & Reconciliation ----------------

CLAIM_SQL = """SELECT c.*, p.full_name AS patient_name, p.mrn, p.date_of_birth, p.gender, p.phone,
                      pa.preauth_no, pa.approved_amount AS preauth_approved,
                      u.full_name AS created_by_name, su.full_name AS submitted_by_name,
                      se.full_name AS settled_by_name
               FROM insurance_claims c
               JOIN patients p ON p.id = c.patient_id
               LEFT JOIN insurance_preauths pa ON pa.id = c.preauth_id
               LEFT JOIN users u ON u.id = c.created_by
               LEFT JOIN users su ON su.id = c.submitted_by
               LEFT JOIN users se ON se.id = c.settled_by"""


def get_claim(cid):
    c = get_db().execute(f"{CLAIM_SQL} WHERE c.id = ? AND p.deleted = 0", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


def claimable_bills(db, pid, insurance_id=None):
    """Non-cancelled Insurance bills of the patient with unpaid balance, not on an active claim (and finalised if IP)."""
    rows = db.execute(
        """SELECT b.*, (b.net - b.paid - MAX(COALESCE(b.patient_share, 0) - (b.paid - (SELECT COALESCE(SUM(py.amount), 0) FROM payments py WHERE py.bill_id = b.id AND py.payer = 'Insurer')), 0)) AS ins_due, e.encounter_no, e.encounter_at, e.doctor_id, d.full_name AS doctor_name,
                  i.ins_company, i.ins_policy_number,
                  a.id AS admission_id, a.final_at AS ip_final_at
           FROM bills b
           LEFT JOIN encounters e ON e.id = b.encounter_id
           LEFT JOIN doctors d ON d.id = e.doctor_id
           LEFT JOIN patient_insurance i ON i.id = b.insurance_id
           LEFT JOIN admissions a ON a.bill_id = b.id
           WHERE b.patient_id = ? AND b.status != 'Cancelled' AND b.payer_type = 'Insurance'
             AND (b.net - b.paid - MAX(COALESCE(b.patient_share, 0) - (b.paid - (SELECT COALESCE(SUM(py.amount), 0) FROM payments py WHERE py.bill_id = b.id AND py.payer = 'Insurer')), 0)) > 0.005
             AND NOT EXISTS (
                 SELECT 1 FROM insurance_claim_bills cb JOIN insurance_claims cl ON cl.id = cb.claim_id
                 WHERE cb.bill_id = b.id AND cl.status IN ('Draft', 'Submitted', 'Partly settled')
             )
           ORDER BY b.bill_at DESC, b.id DESC""", (pid,)).fetchall()
    out = []
    for r in rows:
        if r["bill_type"] == "IP" and not r["ip_final_at"]:
            continue
        if insurance_id and r["insurance_id"] and r["insurance_id"] != insurance_id:
            continue
        out.append(r)
    return out


def _recalc_claim(db, cid):
    s = db.execute(
        """SELECT COALESCE(SUM(bill_net), 0), COALESCE(SUM(claimed_amount), 0),
                  COALESCE(SUM(approved_amount), 0), COALESCE(SUM(disallowed_amount), 0),
                  COALESCE(SUM(paid_amount), 0)
           FROM insurance_claim_bills WHERE claim_id = ?""", (cid,)).fetchone()
    db.execute("""UPDATE insurance_claims
                  SET total_bill_net = ?, total_claimed = ?, total_approved = ?,
                      total_disallowed = ?, total_paid = ?
                  WHERE id = ?""",
               (round(s[0], 2), round(s[1], 2), round(s[2], 2), round(s[3], 2), round(s[4], 2), cid))


@claims.route("/")
@requires("ins_claims", "view")
def index():
    db = get_db()
    status = request.args.get("status") or "open"
    company = request.args.get("company", "").strip()
    q = request.args.get("q", "").strip()
    frm = request.args.get("from", "")
    to = request.args.get("to", "")
    where, params = ["p.deleted = 0"], []
    if status == "open":
        where.append(f"c.status IN ({','.join('?' * len(CLAIM_ACTIVE))})")
        params += list(CLAIM_ACTIVE)
    elif status in CLAIM_STATUSES:
        where.append("c.status = ?")
        params.append(status)
    if company:
        where.append("c.ins_company = ?")
        params.append(company)
    if q:
        where.append("(c.claim_no LIKE ? OR p.mrn LIKE ? OR p.full_name LIKE ? OR c.ins_policy_number LIKE ? OR c.submission_ref LIKE ?)")
        params += [f"%{q}%"] * 5
    for col, val, op in (("date(c.created_at)", frm, ">="), ("date(c.created_at)", to, "<=")):
        if val:
            try:
                date.fromisoformat(val)
                where.append(f"{col} {op} ?")
                params.append(val)
            except ValueError:
                pass
    rows = db.execute(f"{CLAIM_SQL} WHERE {' AND '.join(where)} ORDER BY c.id DESC LIMIT 200", params).fetchall()
    live = [r for r in rows if r["status"] not in ("Cancelled", "Denied")]
    totals = {
        "claimed": round(sum(r["total_claimed"] for r in live), 2),
        "paid": round(sum(r["total_paid"] for r in live), 2),
        "disallowed": round(sum(r["total_disallowed"] for r in live), 2),
        "outstanding": round(sum(max(r["total_claimed"] - r["total_paid"] - r["total_disallowed"], 0) for r in live), 2),
    }
    counts = dict(db.execute("""SELECT status, COUNT(*) FROM insurance_claims c JOIN patients p ON p.id = c.patient_id
                                WHERE p.deleted = 0 GROUP BY status""").fetchall())
    companies = [r[0] for r in db.execute("SELECT DISTINCT ins_company FROM insurance_claims ORDER BY ins_company")]
    return render_template("insurance/claims_list.html", rows=rows, status=status, statuses=CLAIM_STATUSES,
                           company=company, companies=companies, q=q, frm=frm, to=to, totals=totals, counts=counts)


@claims.route("/new", methods=("GET", "POST"))
@requires("ins_claims", "create")
def new():
    db = get_db()
    pid = request.values.get("pid", type=int)
    preauth_id = request.values.get("preauth_id", type=int)
    bill_id = request.values.get("bill_id", type=int)
    resubmit_of = request.values.get("resubmit_of", type=int)
    q = request.args.get("q", "").strip()
    orig_claim = None
    if resubmit_of:
        orig_claim = db.execute("SELECT * FROM insurance_claims WHERE id = ? AND status = 'Denied'",
                                (resubmit_of,)).fetchone()
        if orig_claim and not pid:
            pid = orig_claim["patient_id"]
    if bill_id and not pid:
        b = db.execute("SELECT patient_id FROM bills WHERE id = ?", (bill_id,)).fetchone()
        if b:
            pid = b["patient_id"]
    if preauth_id and not pid:
        pa = db.execute("SELECT patient_id FROM insurance_preauths WHERE id = ?", (preauth_id,)).fetchone()
        if pa:
            pid = pa["patient_id"]
    patient = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None
    if pid and patient is None:
        abort(404)

    if patient is None:
        where, params = "", []
        if q:
            where = "AND (p.mrn LIKE ? OR p.full_name LIKE ? OR p.phone LIKE ?)"
            params = [f"%{q}%"] * 3
        patients = db.execute(
            f"""SELECT p.id, p.full_name, p.mrn, p.phone, COUNT(b.id) AS bill_count,
                       COALESCE(SUM((b.net - b.paid - MAX(COALESCE(b.patient_share, 0) - (b.paid - (SELECT COALESCE(SUM(py.amount), 0) FROM payments py WHERE py.bill_id = b.id AND py.payer = 'Insurer')), 0))), 0) AS due_total, MAX(b.bill_at) AS last_at
                FROM patients p JOIN bills b ON b.patient_id = p.id
                LEFT JOIN admissions a ON a.bill_id = b.id
                WHERE p.deleted = 0 AND b.status != 'Cancelled' AND b.payer_type = 'Insurance'
                  AND (b.net - b.paid - MAX(COALESCE(b.patient_share, 0) - (b.paid - (SELECT COALESCE(SUM(py.amount), 0) FROM payments py WHERE py.bill_id = b.id AND py.payer = 'Insurer')), 0)) > 0.005
                  AND (b.bill_type != 'IP' OR a.final_at IS NOT NULL)
                  AND NOT EXISTS (
                      SELECT 1 FROM insurance_claim_bills cb JOIN insurance_claims cl ON cl.id = cb.claim_id
                      WHERE cb.bill_id = b.id AND cl.status IN ('Draft', 'Submitted', 'Partly settled')
                  ) {where}
                GROUP BY p.id ORDER BY last_at DESC LIMIT 60""", params).fetchall()
        return render_template("insurance/claim_new.html", patient=None, patients=patients, q=q)

    pols = patient_policies(db, pid)
    preauths = _usable_preauths(db, pid)
    if orig_claim and orig_claim["patient_id"] != pid:
        orig_claim = None
    if orig_claim and not preauth_id:
        preauth_id = orig_claim["preauth_id"]
    chosen_pa = db.execute("SELECT * FROM insurance_preauths WHERE id = ? AND patient_id = ?",
                           (preauth_id, pid)).fetchone() if preauth_id else None
    default_ins = (orig_claim["insurance_id"] if orig_claim else
                   chosen_pa["insurance_id"] if chosen_pa else (pols[0]["id"] if pols else None))
    bills = claimable_bills(db, pid)
    preselect_bills = ({r[0] for r in db.execute("SELECT bill_id FROM insurance_claim_bills WHERE claim_id = ?",
                                                 (orig_claim["id"],))} if orig_claim
                       else ({bill_id} if bill_id else set()))
    # Collect ICD-10 diagnosis codes from the bills' encounters
    enc_ids = list({b["encounter_id"] for b in bills if b["encounter_id"]})
    dx_list = []
    if enc_ids:
        dx_list = db.execute(
            f"""SELECT code, description FROM encounter_diagnoses
                WHERE encounter_id IN ({','.join('?' * len(enc_ids))})
                GROUP BY code, description
                ORDER BY MAX(CASE WHEN dx_type = 'Primary' THEN 1 ELSE 0 END) DESC, MIN(id)""", enc_ids).fetchall()
    default_dx = (orig_claim["diagnosis_codes"] if orig_claim and orig_claim["diagnosis_codes"]
                  else "; ".join(f"{d['code']} {d['description']}" for d in dx_list)[:300])

    back = url_for("claims.new", pid=pid, preauth_id=preauth_id, bill_id=bill_id,
                   resubmit_of=orig_claim["id"] if orig_claim else None)
    if request.method == "POST":
        f = request.form
        pol = _policy_of(db, pid, f.get("insurance_id", type=int), back)
        pa_id = f.get("preauth_id", type=int) or None
        pa_row = None
        if pa_id:
            pa_row = db.execute(
                """SELECT * FROM insurance_preauths
                   WHERE id = ? AND patient_id = ? AND status IN ('Approved', 'Partly approved')""",
                (pa_id, pid)).fetchone()
            if pa_row is None:
                raise RuleError("Choose an approved pre-authorisation of this patient.", back=back)
            if pa_row["insurance_id"] != pol["id"]:
                raise RuleError("The selected pre-authorisation belongs to a different policy.", back=back)
        chosen_ids = [int(x) for x in f.getlist("bill_id") if x.isdigit()]
        if not chosen_ids:
            raise RuleError("Tick at least one Insurance bill to include in the claim.", back=back)
        selected = []
        for bid in dict.fromkeys(chosen_ids):
            b = db.execute("""SELECT b.*, a.final_at AS ip_final_at FROM bills b
                              LEFT JOIN admissions a ON a.bill_id = b.id
                              WHERE b.id = ? AND b.patient_id = ?""", (bid, pid)).fetchone()
            if b is None or b["status"] == "Cancelled":
                raise RuleError("One of the selected bills could not be found or is cancelled.", back=back)
            if b["payer_type"] != "Insurance":
                raise RuleError(f"{b['bill_no']} is not an Insurance bill.", back=back)
            if b["bill_type"] == "IP" and not b["ip_final_at"]:
                raise RuleError(f"Prepare the final bill in IP Billing for {b['bill_no']} before claiming it.", back=back)
            if b["insurance_id"] and b["insurance_id"] != pol["id"]:
                raise RuleError(f"{b['bill_no']} belongs to a different insurance policy.", back=back)
            existing = active_claim_for_bill(db, bid)
            if existing:
                raise RuleError(f"{b['bill_no']} is already on active claim {existing['claim_no']}.", back=back)
            from .contracts import share_figures
            rem = share_figures(db, b)["ins_due"]  # PS: only the insurer's share is claimed
            if rem <= 0.005:
                raise RuleError(f"{b['bill_no']} has no remaining balance to claim.", back=back)
            raw_amt = (f.get(f"claimed_{bid}") or "").strip()
            camt = finite_float(raw_amt) if raw_amt else rem
            if camt is None or camt <= 0:
                raise RuleError(f"{b['bill_no']}: claimed amount must be greater than 0.", back=back)
            camt = round(camt, 2)
            if camt > rem + 0.005:
                raise RuleError(f"{b['bill_no']}: claimed amount ({camt:.2f}) exceeds unpaid balance ({rem:.2f}).", back=back)
            selected.append((b, camt))

        approval_no = f.get("approval_no", "").strip()[:80] or (pa_row["approval_no"] if pa_row else None)
        dx_codes = f.get("diagnosis_codes", "").strip()[:300] or None
        notes = f.get("clinical_notes", "").strip()[:500] or None
        drg_code = f.get("drg_code", "").strip()[:20] or None
        drg_desc = f.get("drg_description", "").strip()[:200] or None
        mdc = f.get("mdc", "").strip()[:20] or None
        try:
            drg_weight = round(float(f.get("drg_weight") or 0), 4) or None
        except ValueError:
            raise RuleError("The DRG weight must be a number.", back=back)
        submit_now = f.get("action") == "submit"
        sub_ref = f.get("submission_ref", "").strip()[:80] or None
        sub_on = (f.get("submitted_on") or date.today().isoformat()).strip()
        if submit_now:
            try:
                date.fromisoformat(sub_on)
            except ValueError:
                raise RuleError("Enter a valid submission date.", back=back)
        now_str = db.execute("SELECT datetime('now', 'localtime')").fetchone()[0]
        cid = db.execute(
            """INSERT INTO insurance_claims
               (claim_no, patient_id, insurance_id, ins_company, ins_policy_number, ins_plan, ins_membership_no,
                preauth_id, approval_no, diagnosis_codes, clinical_notes, drg_code, drg_description, drg_weight, mdc,
                status, submission_ref, submitted_on, submitted_at, submitted_by, resubmitted_from_id, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (next_no(db, "insurance_claims", "claim_no", "CLM"), pid, pol["id"],
             pol["ins_company"] or "Insurance", pol["ins_policy_number"] or "—", pol["ins_plan"],
             pol["ins_membership_no"], pa_id, approval_no, dx_codes, notes, drg_code, drg_desc, drg_weight, mdc,
             "Submitted" if submit_now else "Draft", sub_ref if submit_now else None,
             sub_on if submit_now else None, now_str if submit_now else None,
             g.user["id"] if submit_now else None, orig_claim["id"] if orig_claim else None, g.user["id"])).lastrowid
        for b, camt in selected:
            db.execute(
                """INSERT INTO insurance_claim_bills
                   (claim_id, bill_id, bill_no, bill_type, bill_net, patient_paid, claimed_amount)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (cid, b["id"], b["bill_no"], b["bill_type"], round(b["net"], 2), round(b["paid"], 2), camt))
        _recalc_claim(db, cid)
        audit("resubmit" if orig_claim else ("submit" if submit_now else "create"), "insurance_claim", cid)
        db.commit()
        flash(f"Claim {'submitted' if submit_now else 'created as draft'} with {len(selected)} bill(s).", "success")
        return redirect(url_for("claims.view", cid=cid))

    return render_template("insurance/claim_new.html", patient=patient, policies=pols, preauths=preauths,
                           chosen_pa=chosen_pa, default_ins=default_ins, bills=bills, bill_id=bill_id,
                           preselect_bills=preselect_bills, orig_claim=orig_claim,
                           default_dx=default_dx, today=date.today().isoformat())


@claims.route("/<int:cid>")
@requires("ins_claims", "view")
def view(cid):
    from .fields import lookups
    db = get_db()
    c = get_claim(cid)
    cbills = db.execute(
        """SELECT cb.*, b.gross, b.discount, b.net AS current_net, b.paid AS current_paid, b.status AS bill_status
           FROM insurance_claim_bills cb JOIN bills b ON b.id = cb.bill_id
           WHERE cb.claim_id = ? ORDER BY cb.id""", (cid,)).fetchall()
    rems = db.execute(
        """SELECT r.*, u.full_name AS recorded_by_name FROM insurance_remittances r
           LEFT JOIN users u ON u.id = r.recorded_by WHERE r.claim_id = ? ORDER BY r.id DESC""", (cid,)).fetchall()
    rem_lines = {}
    for ln in db.execute(
            """SELECT l.*, cb.bill_no FROM insurance_remittance_lines l
               JOIN insurance_claim_bills cb ON cb.id = l.claim_bill_id
               JOIN insurance_remittances r ON r.id = l.remittance_id
               WHERE r.claim_id = ? ORDER BY l.id""", (cid,)):
        rem_lines.setdefault(ln["remittance_id"], []).append(ln)
    outstanding = round(max(c["total_claimed"] - c["total_paid"] - c["total_disallowed"], 0), 2)
    nphies_msgs = db.execute("""SELECT id, message_no, msg_type, status, outcome_text, created_at FROM nphies_messages
                                WHERE claim_id = ? ORDER BY id DESC""", (cid,)).fetchall()
    resub_from = db.execute("SELECT id, claim_no FROM insurance_claims WHERE id = ?",
                            (c["resubmitted_from_id"],)).fetchone() if c["resubmitted_from_id"] else None
    resubs = db.execute("SELECT id, claim_no, status FROM insurance_claims WHERE resubmitted_from_id = ? ORDER BY id DESC",
                        (cid,)).fetchall()
    return render_template("insurance/claim_view.html", c=c, cbills=cbills, rems=rems, rem_lines=rem_lines,
                           outstanding=outstanding, nphies_msgs=nphies_msgs, resub_from=resub_from, resubs=resubs,
                           modes=lookups()["payment_mode"], today=date.today().isoformat())


@claims.route("/<int:cid>/submit", methods=("POST",))
@requires("ins_claims", "edit")
def submit(cid):
    db = get_db()
    c = get_claim(cid)
    back = url_for("claims.view", cid=cid)
    if c["status"] != "Draft":
        raise RuleError(f"{c['claim_no']} is {c['status'].lower()}: only Draft claims can be submitted.", back=back)
    sub_on = (request.form.get("submitted_on") or date.today().isoformat()).strip()
    try:
        date.fromisoformat(sub_on)
    except ValueError:
        raise RuleError("Enter a valid submission date.", back=back)
    sub_ref = request.form.get("submission_ref", "").strip()[:80] or None
    approval_no = request.form.get("approval_no", "").strip()[:80] or c["approval_no"]
    db.execute("""UPDATE insurance_claims SET status = 'Submitted', submission_ref = ?, approval_no = ?,
                  submitted_on = ?, submitted_at = datetime('now', 'localtime'), submitted_by = ? WHERE id = ?""",
               (sub_ref, approval_no, sub_on, g.user["id"], cid))
    audit("submit", "insurance_claim", cid)
    db.commit()
    flash(f"{c['claim_no']} submitted to {c['ins_company']}.", "success")
    return redirect(back)


def apply_remittance(db, cid, rem_no, rec_on, mode, is_final, notes, parsed):
    """Post an insurer remittance onto a claim's bills and payments. `parsed` holds
    (claim_bill_row, paid_amount, disallowed_amount, denial_reason[, denial_code]). Caller commits."""
    from .billing import recalc as recalc_bill
    c = db.execute("SELECT * FROM insurance_claims WHERE id = ?", (cid,)).fetchone()
    tot_paid = round(sum(row[1] for row in parsed), 2)
    tot_dis = round(sum(row[2] for row in parsed), 2)
    rem_id = db.execute(
        """INSERT INTO insurance_remittances
           (claim_id, remittance_no, received_on, mode, total_paid, total_disallowed, notes, is_final, recorded_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (cid, rem_no, rec_on, mode, tot_paid, tot_dis, notes, 1 if is_final else 0,
         g.user["id"] if g.get("user") else None)).lastrowid

    for row in parsed:
        cb, pamt, damt, reason = row[0], row[1], row[2], row[3]
        dcode = row[4] if len(row) > 4 else None
        if pamt == 0 and damt == 0:
            continue
        pay_id = None
        if pamt > 0:
            ref = f"Claim {c['claim_no']} ({rem_no})"[:100]
            pay_id = db.execute(
                "INSERT INTO payments (bill_id, amount, mode, reference, received_by, payer) VALUES (?, ?, ?, ?, ?, 'Insurer')",
                (cb["bill_id"], pamt, mode, ref, g.user["id"] if g.get("user") else None)).lastrowid
            recalc_bill(db, cb["bill_id"])
            audit("payment", "bill", cb["bill_id"])
        new_paid = round(cb["paid_amount"] + pamt, 2)
        new_dis = round(cb["disallowed_amount"] + damt, 2)
        new_reason = (f"{cb['denial_reason']}; {reason}" if cb["denial_reason"] and reason else (reason or cb["denial_reason"]))
        new_dcode = dcode or cb["denial_code"]
        db.execute(
            """UPDATE insurance_claim_bills
               SET paid_amount = ?, approved_amount = ?, disallowed_amount = ?, denial_reason = ?, denial_code = ?
               WHERE id = ?""",
            (new_paid, new_paid, new_dis, new_reason[:300] if new_reason else None,
             new_dcode[:40] if new_dcode else None, cb["id"]))
        db.execute(
            """INSERT INTO insurance_remittance_lines
               (remittance_id, claim_bill_id, bill_id, payment_id, paid_amount, disallowed_amount, denial_reason)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (rem_id, cb["id"], cb["bill_id"], pay_id, pamt, damt, reason))

    _recalc_claim(db, cid)
    updated = db.execute("SELECT total_claimed, total_paid, total_disallowed FROM insurance_claims WHERE id = ?",
                         (cid,)).fetchone()
    fully = bool(is_final) or (updated["total_paid"] + updated["total_disallowed"] >= updated["total_claimed"] - 0.005)
    new_status = "Settled" if fully else "Partly settled"
    uid = g.user["id"] if g.get("user") else None
    db.execute(
        """UPDATE insurance_claims SET status = ?,
                  settled_at = CASE WHEN ? = 'Settled' THEN datetime('now', 'localtime') ELSE settled_at END,
                  settled_by = CASE WHEN ? = 'Settled' THEN ? ELSE settled_by END
           WHERE id = ?""",
        (new_status, new_status, new_status, uid, cid))
    audit("reconcile", "insurance_claim", cid)
    return tot_paid, tot_dis, new_status


@claims.route("/<int:cid>/reconcile", methods=("POST",))
@requires("ins_claims", "approve")
def reconcile(cid):
    from .fields import lookups
    db = get_db()
    c = get_claim(cid)
    back = url_for("claims.view", cid=cid)
    if c["status"] not in ("Submitted", "Partly settled"):
        raise RuleError("Only Submitted or Partly settled claims can record a remittance.", back=back)
    f = request.form
    rem_no = f.get("remittance_no", "").strip()[:80]
    if not rem_no:
        raise RuleError("Enter the remittance / payment advice reference.", back=back)
    rec_on = (f.get("received_on") or date.today().isoformat()).strip()
    try:
        date.fromisoformat(rec_on)
    except ValueError:
        raise RuleError("Enter a valid remittance date.", back=back)
    mode = f.get("mode", "")
    if mode not in lookups()["payment_mode"]:
        raise RuleError("Choose the payment mode.", back=back)
    is_final = 1 if f.get("is_final") else 0
    notes = f.get("notes", "").strip()[:300] or None

    cbills = db.execute("SELECT * FROM insurance_claim_bills WHERE claim_id = ? ORDER BY id", (cid,)).fetchall()
    parsed = []
    tot_paid = tot_dis = 0.0
    for cb in cbills:
        raw_p = (f.get(f"paid_{cb['id']}") or "").strip()
        raw_d = (f.get(f"disallowed_{cb['id']}") or "").strip()
        pamt = finite_float(raw_p) if raw_p else 0.0
        damt = finite_float(raw_d) if raw_d else 0.0
        if pamt is None or pamt < 0 or damt is None or damt < 0:
            raise RuleError(f"{cb['bill_no']}: paid and disallowed amounts must be 0 or more.", back=back)
        pamt, damt = round(pamt, 2), round(damt, 2)
        reason = f.get(f"reason_{cb['id']}", "").strip()[:200] or None
        if damt > 0 and not reason:
            raise RuleError(f"{cb['bill_no']}: give a reason for the disallowed amount.", back=back)
        claim_rem = round(cb["claimed_amount"] - cb["paid_amount"] - cb["disallowed_amount"], 2)
        if pamt + damt > claim_rem + 0.005:
            raise RuleError(f"{cb['bill_no']}: paid + disallowed ({pamt + damt:.2f}) exceeds remaining claim ({claim_rem:.2f}).",
                            back=back)
        bill = db.execute("SELECT * FROM bills WHERE id = ?", (cb["bill_id"],)).fetchone()
        bill_rem = round(bill["net"] - bill["paid"], 2)
        if pamt > bill_rem + 0.005:
            raise RuleError(f"{cb['bill_no']}: paid amount ({pamt:.2f}) exceeds bill balance ({bill_rem:.2f}).", back=back)
        parsed.append((cb, pamt, damt, reason, None))
        tot_paid = round(tot_paid + pamt, 2)
        tot_dis = round(tot_dis + damt, 2)

    if tot_paid <= 0 and tot_dis <= 0:
        raise RuleError("Enter at least one paid or disallowed amount.", back=back)

    tot_paid, tot_dis, new_status = apply_remittance(db, cid, rem_no, rec_on, mode, is_final, notes, parsed)
    db.commit()
    flash(f"Remittance {rem_no} recorded: paid {tot_paid:.2f}, disallowed {tot_dis:.2f}. Claim is {new_status}.",
          "success")
    return redirect(back)


@claims.route("/<int:cid>/writeoff/<int:cbid>", methods=("POST",))
@requires("ins_claims", "approve")
def writeoff(cid, cbid):
    from .billing import recalc as recalc_bill
    db = get_db()
    c = get_claim(cid)
    back = url_for("claims.view", cid=cid)
    cb = db.execute("SELECT * FROM insurance_claim_bills WHERE id = ? AND claim_id = ?", (cbid, cid)).fetchone()
    if cb is None:
        abort(404)
    if c["status"] not in ("Partly settled", "Settled"):
        raise RuleError("Disallowed balances can be written off after remittance reconciliation.", back=back)
    unwritten = round(cb["disallowed_amount"] - cb["written_off_amount"], 2)
    if unwritten <= 0.005:
        raise RuleError("No disallowed balance remains to write off on this bill.", back=back)
    bill = db.execute("SELECT * FROM bills WHERE id = ?", (cb["bill_id"],)).fetchone()
    if bill["status"] == "Cancelled":
        raise RuleError("This bill is cancelled.", back=back)
    max_add = round(max(bill["gross"] - bill["discount"] - bill["paid"], 0), 2)
    amt = round(min(unwritten, max_add), 2)
    if amt <= 0.005:
        raise RuleError("This bill has no remaining unpaid balance to write off.", back=back)
    db.execute("UPDATE bills SET discount = ? WHERE id = ?", (round(bill["discount"] + amt, 2), bill["id"]))
    recalc_bill(db, bill["id"])
    db.execute("UPDATE insurance_claim_bills SET written_off_amount = ? WHERE id = ?",
               (round(cb["written_off_amount"] + amt, 2), cb["id"]))
    audit("writeoff", "bill", bill["id"])
    db.commit()
    flash(f"Wrote off {amt:.2f} disallowed balance on {cb['bill_no']}.", "success")
    return redirect(back)


@claims.route("/<int:cid>/deny", methods=("POST",))
@requires("ins_claims", "approve")
def deny(cid):
    db = get_db()
    c = get_claim(cid)
    back = url_for("claims.view", cid=cid)
    if c["status"] != "Submitted" or c["total_paid"] > 0.005:
        raise RuleError("Only a Submitted claim with no payments received can be marked Denied.", back=back)
    reason = request.form.get("denial_reason", "").strip()[:300]
    if not reason:
        raise RuleError("Enter the insurer denial reason.", back=back)
    db.execute("""UPDATE insurance_claims SET status = 'Denied', denial_reason = ?,
                  denied_at = datetime('now', 'localtime'), denied_by = ? WHERE id = ?""",
               (reason, g.user["id"], cid))
    db.execute("UPDATE insurance_claim_bills SET disallowed_amount = claimed_amount, denial_reason = ? WHERE claim_id = ?",
               (reason, cid))
    _recalc_claim(db, cid)
    audit("deny", "insurance_claim", cid)
    db.commit()
    flash(f"{c['claim_no']} marked Denied: its bills are released for resubmission or patient billing.", "success")
    return redirect(back)


@claims.route("/<int:cid>/cancel", methods=("POST",))
@requires("ins_claims", "cancel")
def cancel(cid):
    db = get_db()
    c = get_claim(cid)
    back = url_for("claims.view", cid=cid)
    if c["status"] == "Cancelled":
        raise RuleError("This claim is already cancelled.", back=back)
    if c["total_paid"] > 0.005:
        raise RuleError("Payments have been posted on this claim: it cannot be cancelled.", back=back)
    reason = request.form.get("reason", "").strip()[:200]
    if not reason:
        raise RuleError("Give the reason for cancelling.", back=back)
    db.execute("""UPDATE insurance_claims SET status = 'Cancelled', cancel_reason = ?,
                  cancelled_at = datetime('now', 'localtime'), cancelled_by = ? WHERE id = ?""",
               (reason, g.user["id"], cid))
    audit("cancel", "insurance_claim", cid)
    db.commit()
    flash(f"{c['claim_no']} cancelled.", "success")
    return redirect(back)


@claims.route("/<int:cid>/print")
@requires("ins_claims", "print")
def print_claim(cid):
    db = get_db()
    c = get_claim(cid)
    cbills = db.execute("SELECT * FROM insurance_claim_bills WHERE claim_id = ? ORDER BY id", (cid,)).fetchall()
    rems = db.execute("SELECT * FROM insurance_remittances WHERE claim_id = ? ORDER BY id", (cid,)).fetchall()
    audit("print", "insurance_claim", cid)
    db.commit()
    return render_template("insurance/claim_print.html", c=c, cbills=cbills, rems=rems)


@claims.route("/reconciliation")
@requires("ins_claims", "view")
def reconciliation():
    db = get_db()
    company = request.args.get("company", "").strip()
    where, params = ["p.deleted = 0", "c.status != 'Cancelled'"], []
    if company:
        where.append("c.ins_company = ?")
        params.append(company)
    rows = db.execute(f"{CLAIM_SQL} WHERE {' AND '.join(where)} ORDER BY c.submitted_on, c.id", params).fetchall()
    today_d = date.today()
    by_company = {}
    ageing = {"0-30": 0.0, "31-60": 0.0, "61-90": 0.0, "90+": 0.0}
    open_claims = []
    for r in rows:
        co = by_company.setdefault(r["ins_company"], {
            "company": r["ins_company"], "claims": 0, "open": 0, "settled": 0, "denied": 0,
            "claimed": 0.0, "paid": 0.0, "disallowed": 0.0, "outstanding": 0.0,
        })
        co["claims"] += 1
        if r["status"] in ("Submitted", "Partly settled"):
            co["open"] += 1
        elif r["status"] == "Settled":
            co["settled"] += 1
        elif r["status"] == "Denied":
            co["denied"] += 1
        if r["status"] != "Denied":
            co["claimed"] += r["total_claimed"]
            co["paid"] += r["total_paid"]
            co["disallowed"] += r["total_disallowed"]
            out = max(r["total_claimed"] - r["total_paid"] - r["total_disallowed"], 0.0)
            if r["status"] in ("Submitted", "Partly settled"):
                co["outstanding"] += out
                days_age = (today_d - date.fromisoformat(r["submitted_on"])).days if r["submitted_on"] else 0
                bucket = "0-30" if days_age <= 30 else "31-60" if days_age <= 60 else "61-90" if days_age <= 90 else "90+"
                ageing[bucket] += out
                open_claims.append({**dict(r), "outstanding": round(out, 2), "days": days_age})
    summary = sorted(by_company.values(), key=lambda x: -x["outstanding"])
    companies = [r[0] for r in db.execute("SELECT DISTINCT ins_company FROM insurance_claims ORDER BY ins_company")]
    return render_template("insurance/reconciliation.html", summary=summary, ageing=ageing, open_claims=open_claims,
                           company=company, companies=companies)
