"""Payer contracts, eligibility and prior-approval rules (PC).

Fail open: with no contract for the visit's insurer (or a contract without rules) nothing changes. A contract (company,
optional plan) has rules: a service, a sub-category, a category or every medicine, an optional amount threshold, the
settings it applies to (OP / IP / ER) and an action – *Approval required* or *Not covered*. `approval_needed` is the one
rule function the charge paths call. Eligibility is checked after a policy is saved (NPHIES when switched on, otherwise
locally: policy dates and an active contract) and never blocks anything; its latest result is kept on the policy.
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import dbapi
from .db import audit, get_db
from .modules import requires
from . import site_masters

bp = Blueprint("contracts", __name__, url_prefix="/master/payer-contracts")

SCOPES = ["Service", "Sub-category", "Category", "All medicines", "Inpatient admission"]
ORDER_STATUSES = ["Required", "Requested", "Approved", "Partly approved", "Rejected", "Not covered", "Notify", "Notified", "Cash"]
ACTIONS = ["Approval required", "Not covered"]
SETTINGS = ["OP", "IP", "ER"]
ELIGIBILITY = ["Eligible", "Ineligible", "Not verified", "Error"]


def contract_for(db, company, plan=None, day=None, facility=None):
    """The active contract in force for an insurer (and plan): the plan's own first, then the company's general one; in each the location's
    version before the common one (stage SM)."""
    if not company:
        return None
    day = day or date.today().isoformat()
    fid = facility or site_masters.place(db)
    rows = db.execute(f"""SELECT pc.* FROM payer_contracts pc WHERE pc.active = 1 AND pc.company = ? COLLATE NOCASE
                          AND (pc.valid_from IS NULL OR pc.valid_from <= ?) AND (pc.valid_to IS NULL OR pc.valid_to >= ?)
                          AND {site_masters.applies('payer_contracts', 'pc', fid)}
                          ORDER BY (pc.plan IS NULL), CASE WHEN {site_masters.local('payer_contracts', 'pc')} THEN 0 ELSE 1 END, pc.id DESC""",
                      (company, day, day)).fetchall()
    for c in rows:
        if c["plan"] and plan and c["plan"].lower() == plan.lower():
            return c
    return next((c for c in rows if not c["plan"]), None)


def contract_for_encounter(db, e):
    if not e or e["payer_type"] != "Insurance" or not e["insurance_id"]:
        return None
    pol = db.execute("SELECT ins_company, ins_plan FROM patient_insurance WHERE id = ?", (e["insurance_id"],)).fetchone()
    return contract_for(db, pol["ins_company"], pol["ins_plan"], facility=site_masters.place(db, e)) if pol else None


def _setting(e):
    return e["encounter_type"] if e["encounter_type"] in SETTINGS else "OP"


def rule_for(db, contract, e, service=None, medicine=False, amount=0, admission=False):
    """The first matching rule (service, then sub-category, then category, then every medicine) for this setting and
    amount, or None."""
    if contract is None:
        return None
    setting = _setting(e)
    cands = []
    if service is not None:
        cands = [("Service", service["id"]), ("Sub-category", service["subcategory_id"]), ("Category", service["category_id"])]
    if medicine:
        cands.append(("All medicines", None))
    if admission:
        cands.append(("Inpatient admission", None))
    for scope, sid in cands:
        if scope not in ("All medicines", "Inpatient admission") and not sid:
            continue
        r = db.execute(f"""SELECT * FROM payer_contract_rules WHERE contract_id = ? AND scope = ?
                           AND {'scope_id IS NULL' if sid is None else 'scope_id = ?'} AND applies_{setting.lower()} = 1
                           AND (min_amount IS NULL OR ? >= min_amount) ORDER BY id LIMIT 1""",
                       [contract["id"], scope] + ([] if sid is None else [sid]) + [amount or 0]).fetchone()
        if r is not None:
            return r
    return None


def approval_needed(db, e, service=None, medicine=False, amount=0):
    """(action, rule) for a charge on an insured visit: ('Approval required' | 'Not covered' | None, rule).
    An ER visit is never held: an approval rule there means 'notify' (care first)."""
    rule = rule_for(db, contract_for_encounter(db, e), e, service, medicine, amount)
    if rule is None:
        return None, None
    if rule["action"] == "Approval required" and e["encounter_type"] == "ER":
        return "Notify", rule
    return rule["action"], rule


def local_eligibility(db, pol, day=None):
    """Local eligibility check (no NPHIES): (status, note)."""
    day = day or date.today().isoformat()
    if pol["ins_valid_to"] and pol["ins_valid_to"] < day:
        return "Ineligible", f"Policy expired on {pol['ins_valid_to']}."
    if pol["ins_valid_from"] and pol["ins_valid_from"] > day:
        return "Ineligible", f"Policy starts on {pol['ins_valid_from']}."
    if contract_for(db, pol["ins_company"], pol["ins_plan"], day) is None:
        return "Not verified", "No active contract with this insurer: verify the cover with the payer."
    return "Eligible", "Policy dates valid and an active contract (checked locally)."


def check_policy(db, pid, ins_id):
    """Check one policy and store the result on it (NPHIES when switched on, else locally). Never raises; the caller
    commits the result. Run after the registration / policy save: with NPHIES on, it commits before the call and undoes what is
    open when the check fails."""
    pol = db.execute("SELECT * FROM patient_insurance WHERE id = ? AND patient_id = ? AND deleted = 0", (ins_id, pid)).fetchone()
    if pol is None:
        return None
    from .nphies import settings as nphies_settings
    status, note = None, None
    if nphies_settings(db).get("enabled"):
        from .nphies import check_eligibility
        try:
            _eid, status, note = check_eligibility(db, pid, ins_id)
            status = status if status in ELIGIBILITY else "Error"
        except Exception as exc:  # a payer, network or database failure never blocks registration; a message that was sent stays logged
            db.rollback()
            status, note = "Error", str(exc)[:300]
    if status is None:
        status, note = local_eligibility(db, pol)
    db.execute("""UPDATE patient_insurance SET eligibility_status = ?, eligibility_note = ?,
                  eligibility_at = datetime('now', 'localtime') WHERE id = ?""", (status, (note or "")[:300] or None, ins_id))
    audit("eligibility", "patient_insurance", ins_id, status)
    return status, note


def check_patient(db, pid):
    """Check every active policy of the patient (after registration / edit)."""
    out_rows = []
    for p in db.execute("SELECT id FROM patient_insurance WHERE patient_id = ? AND deleted = 0", (pid,)).fetchall():
        out_rows.append(check_policy(db, pid, p["id"]))
        db.commit()  # each policy by itself: a failing check of the next one must not undo it
    return out_rows


# ---------------- Master → Payer Contracts ----------------

def _scope_label(db, r):
    if r["scope"] in ("All medicines", "Inpatient admission"):
        return r["scope"]
    table = {"Service": "services", "Sub-category": "service_subcategories", "Category": "service_categories"}[r["scope"]]
    row = db.execute(f"SELECT name FROM {table} WHERE id = ?", (r["scope_id"],)).fetchone()
    return row["name"] if row else "—"


def version_clash(db, company, plan, start, end, ids, cid=None):
    """Why a contract for the locations `ids` can't stand beside another version, or None. Common contracts: the newest applies, as before."""
    if not ids:
        return None
    for r in db.execute("""SELECT * FROM payer_contracts WHERE active = 1 AND company = ? COLLATE NOCASE AND lower(COALESCE(plan, '')) = lower(?)
                           AND id != ? AND COALESCE(valid_from, '0000-00-00') <= ? AND COALESCE(valid_to, '9999-12-31') >= ? ORDER BY id""",
                        (company, plan or "", cid or 0, end or "9999-12-31", start or "0000-00-00")).fetchall():
        both = ids & site_masters.sites_of(db, "payer_contracts", r["id"])
        if both:
            return f"Another active contract with {company} already covers {site_masters.names(db, both)} in these dates."
    return None


@bp.route("/<int:cid>/version", methods=("GET", "POST"))
@requires("payer_contracts", "view")
def version(cid):
    """The contract with its rules and patient shares again, for some locations (stage SM)."""
    db = get_db()
    src = db.execute("SELECT * FROM payer_contracts WHERE id = ?", (cid,)).fetchone()
    if src is None or not site_masters.several():
        abort(404)
    if not site_masters.may_add(db, "payer_contracts"):
        abort(403)
    if request.method == "POST":
        ids, errors = site_masters.read_sites(db, "payer_contracts", None, "payer_contracts", "create")
        if not ids and not errors:
            errors.append("Tick at least one location: a version is made for chosen locations.")
        clash = version_clash(db, src["company"], src["plan"], src["valid_from"], src["valid_to"], ids)
        if clash:
            errors.append(clash)
        if not errors:
            new = db.execute("""INSERT INTO payer_contracts (company, plan, valid_from, valid_to, notes, active, created_by, based_on_id)
                                VALUES (?, ?, ?, ?, ?, 1, ?, ?)""", (src["company"], src["plan"], src["valid_from"], src["valid_to"], src["notes"],
                                                                     g.user["id"], src["based_on_id"] or cid)).lastrowid
            for table, cols in (("payer_contract_rules", "scope, scope_id, min_amount, action, applies_op, applies_ip, applies_er"),
                                ("payer_contract_shares", "care_type, pct, max_amount")):
                db.execute(f"INSERT INTO {table} (contract_id, {cols}) SELECT ?, {cols} FROM {table} WHERE contract_id = ? ORDER BY id", (new, cid))
            site_masters.save_sites(db, "payer_contracts", new, ids, "payer_contract")
            audit("create", "payer_contract", new, f"version of {cid}")
            db.commit()
            flash("Version created with the same rules and patient shares: change what differs.", "success")
            return redirect(url_for("contracts.view", cid=new))
        for m in errors:
            flash(m, "error")
    return render_template("master/site_version.html", title=src["company"] + (f" · {src['plan']}" if src["plan"] else ""), table="payer_contracts",
                           menu="payer_contracts", with_name=False, with_adjust=False, back=url_for("contracts.view", cid=cid))


@bp.route("/", methods=("GET", "POST"))
@requires("payer_contracts", "view")
def index():
    db = get_db()
    if request.method == "POST":
        if not site_masters.may_add(db, "payer_contracts"):
            abort(403)
        f = request.form
        company = (f.get("company") or "").strip()[:120]
        if not company:
            flash("Choose the insurance company.", "error")
            return redirect(url_for("contracts.index"))
        ids, errors = site_masters.read_sites(db, "payer_contracts", None, "payer_contracts", "create")
        clash = version_clash(db, company, (f.get("plan") or "").strip() or None, (f.get("valid_from") or "")[:10] or None,
                              (f.get("valid_to") or "")[:10] or None, ids)
        if clash:
            errors.append(clash)
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("contracts.index"))
        cid = db.execute("""INSERT INTO payer_contracts (company, plan, valid_from, valid_to, notes, created_by)
                            VALUES (?, ?, ?, ?, ?, ?)""",
                         (company, (f.get("plan") or "").strip()[:80] or None, (f.get("valid_from") or "")[:10] or None,
                          (f.get("valid_to") or "")[:10] or None, (f.get("notes") or "").strip()[:500] or None,
                          g.user["id"])).lastrowid
        audit("create", "payer_contract", cid)
        site_masters.save_sites(db, "payer_contracts", cid, ids, "payer_contract")
        db.commit()
        flash("Contract added: now add its approval rules.", "success")
        return redirect(url_for("contracts.view", cid=cid))
    from .fields import lookups
    cond, at = site_masters.at_filter(db, "payer_contracts", "c")
    rows = db.execute(f"""SELECT c.*, (SELECT COUNT(*) FROM payer_contract_rules r WHERE r.contract_id = c.id) AS rules
                         FROM payer_contracts c {'WHERE ' + cond if cond else ''} ORDER BY c.active DESC, c.company, c.plan""").fetchall()
    return render_template("contracts/index.html", rows=rows, at=at, companies=[c for c in lookups().get("insurance_company", []) if c != "Self pay"])


@bp.route("/<int:cid>", methods=("GET", "POST"))
@requires("payer_contracts", "view")
def view(cid):
    db = get_db()
    c = db.execute("SELECT * FROM payer_contracts WHERE id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    if request.method == "POST":
        site_masters.require_change(db, "payer_contracts", cid, "payer_contracts")
        f = request.form
        what = f.get("what")
        if what == "toggle" or what == "sites":  # one version per location, also when it is switched on again or gets other locations
            ids, errors = site_masters.read_sites(db, "payer_contracts", cid, "payer_contracts", "edit") if what == "sites" else (None, [])
            if what == "sites" or not c["active"]:
                clash = version_clash(db, c["company"], c["plan"], c["valid_from"], c["valid_to"],
                                      site_masters.sites_of(db, "payer_contracts", cid) if ids is None else ids, cid)
                if clash and (c["active"] or what == "toggle"):
                    errors.append(clash)
            if errors:
                for m in errors:
                    flash(m, "error")
                return redirect(url_for("contracts.view", cid=cid))
            site_masters.save_sites(db, "payer_contracts", cid, ids, "payer_contract")
        if what == "sites":
            pass
        elif what == "toggle":
            db.execute("UPDATE payer_contracts SET active = 1 - active WHERE id = ?", (cid,))
        elif what == "delete_rule":
            db.execute("DELETE FROM payer_contract_rules WHERE id = ? AND contract_id = ?", (f.get("rule_id", type=int), cid))
        elif what == "share":  # PS: patient share per type of care, within the CHI ceilings
            care = f.get("care_type")
            pct, cap = f.get("pct", type=float), f.get("max_amount", type=float)
            prob = share_problem(care, pct, cap)
            if prob:
                flash(prob, "error")
                return redirect(url_for("contracts.view", cid=cid) + "#shares")
            db.execute("""INSERT INTO payer_contract_shares (contract_id, care_type, pct, max_amount) VALUES (?, ?, ?, ?)
                          ON CONFLICT (contract_id, care_type) DO UPDATE SET pct = excluded.pct, max_amount = excluded.max_amount""",
                       (cid, care, pct, cap))
        elif what == "chi_shares":
            for care, (mp, mc) in CHI_SHARE.items():
                db.execute("""INSERT INTO payer_contract_shares (contract_id, care_type, pct, max_amount) VALUES (?, ?, ?, ?)
                              ON CONFLICT (contract_id, care_type) DO UPDATE SET pct = excluded.pct, max_amount = excluded.max_amount""",
                           (cid, care, mp, mc))
        elif what == "delete_share":
            db.execute("DELETE FROM payer_contract_shares WHERE id = ? AND contract_id = ?", (f.get("share_id", type=int), cid))
        elif what == "rule":
            scope, action = f.get("scope"), f.get("action")
            sid = f.get("scope_id", type=int)
            errors = []
            if scope not in SCOPES:
                errors.append("Choose what the rule applies to.")
            elif scope not in ("All medicines", "Inpatient admission"):
                table = {"Service": "services", "Sub-category": "service_subcategories", "Category": "service_categories"}[scope]
                if not sid or not db.execute(f"SELECT 1 FROM {table} WHERE id = ?", (sid,)).fetchone():
                    errors.append("Choose the service, sub-category or category.")
            if action not in ACTIONS:
                errors.append("Choose the action.")
            settings = [s for s in SETTINGS if f.get(f"applies_{s.lower()}")]
            if not settings:
                errors.append("Tick at least one of OP, IP and ER.")
            if errors:
                for m in errors:
                    flash(m, "error")
                return redirect(url_for("contracts.view", cid=cid))
            db.execute("""INSERT INTO payer_contract_rules (contract_id, scope, scope_id, min_amount, action, applies_op,
                              applies_ip, applies_er) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                       (cid, scope, None if scope in ("All medicines", "Inpatient admission") else sid, f.get("min_amount", type=float) or None, action,
                        int("OP" in settings), int("IP" in settings), int("ER" in settings)))
        else:
            abort(400)
        audit("update", "payer_contract", cid, what)
        db.commit()
        flash("Saved.", "success")
        return redirect(url_for("contracts.view", cid=cid))
    rules = [{"r": r, "label": _scope_label(db, r)} for r in
             db.execute("SELECT * FROM payer_contract_rules WHERE contract_id = ? ORDER BY scope, id", (cid,)).fetchall()]
    shares = db.execute("SELECT * FROM payer_contract_shares WHERE contract_id = ? ORDER BY care_type", (cid,)).fetchall()
    return render_template("contracts/view.html", c=c, rules=rules, scopes=SCOPES, actions=ACTIONS, shares=shares,
                           share_types=SHARE_TYPES, chi_share=CHI_SHARE,
                           categories=db.execute("SELECT id, name FROM service_categories ORDER BY name").fetchall(),
                           subcategories=db.execute("""SELECT s.id, c.name || ' – ' || s.name AS name FROM service_subcategories s
                                                       JOIN service_categories c ON c.id = s.category_id ORDER BY name""").fetchall(),
                           services=db.execute("SELECT id, code || ' · ' || name AS name FROM services WHERE active = 1 ORDER BY code").fetchall())


# ---------------- PC2: holding orders that need the insurer's approval ----------------

HELD = ("Required", "Requested", "Rejected", "Not covered")   # not billable to the insurer
DEEMED_MINUTES = 60   # CHI: no answer within 60 minutes = deemed approved within the policy benefits


def flag_orders(db, e, order_ids):
    """Mark new orders of an insured visit that the contract holds (called by `orders.place_services`). Fail open."""
    if not order_ids or contract_for_encounter(db, e) is None:
        return {}
    flagged = {}
    for oid in order_ids:
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (oid,)).fetchone()
        s = db.execute("SELECT * FROM services WHERE id = ?", (o["service_id"],)).fetchone()
        action, _rule = approval_needed(db, e, service=s, amount=o["amount"] or 0)
        status = {"Approval required": "Required", "Not covered": "Not covered", "Notify": "Notify"}.get(action)
        if status:
            db.execute("UPDATE service_orders SET approval_status = ? WHERE id = ?", (status, oid))
            flagged[oid] = status
    return flagged


def flag_medication(db, e, mid):
    """Mark an outpatient medicine of an insured visit that the contract holds ('All medicines' rule). IP / ER care is
    never delayed."""
    if not e or e["encounter_type"] != "OP" or contract_for_encounter(db, e) is None:
        return None
    action, _rule = approval_needed(db, e, medicine=True)
    if action == "Approval required":
        db.execute("UPDATE medications SET approval_status = 'Required' WHERE id = ?", (mid,))
        return "Required"
    return None


def create_order_preauth(db, e, orders, user_id, status="Requested"):
    """A pre-authorisation (source Encounter, Draft) with one item per held order; the orders become Requested."""
    from .diagnostics import next_no
    pol = db.execute("SELECT * FROM patient_insurance WHERE id = ?", (e["insurance_id"],)).fetchone()
    dx = db.execute("""SELECT code, description FROM encounter_diagnoses WHERE encounter_id = ?
                       ORDER BY dx_type = 'Primary' DESC, sort_order, id""", (e["id"],)).fetchall()
    diagnosis = "; ".join(f"{d['code']} {d['description']}" for d in dx) or (e["chief_complaint"] or "As per the visit")
    total = round(sum(o["amount"] or 0 for o in orders), 2)
    import json
    paid = db.execute("""INSERT INTO insurance_preauths (preauth_no, patient_id, insurance_id, ins_company, ins_policy_number,
                             ins_plan, ins_membership_no, source_type, admission_id, encounter_id, diagnosis, clinical_summary,
                             items_json, requested_amount, created_by)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (next_no(db, "insurance_preauths", "preauth_no", "PA"), e["patient_id"], pol["id"], pol["ins_company"],
                       pol["ins_policy_number"], pol["ins_plan"], pol["ins_membership_no"],
                       "Admission" if e["encounter_type"] == "IP" else "Encounter",
                       _admission_id(db, e), e["id"], diagnosis[:300], f"Visit {e['encounter_no']}",
                       json.dumps([{"description": o["service_name"], "amount": o["amount"]} for o in orders]), total, user_id)).lastrowid
    for o in orders:
        db.execute("""INSERT INTO insurance_preauth_items (preauth_id, order_id, description, requested_qty, requested_amount)
                      VALUES (?, ?, ?, ?, ?)""", (paid, o["id"], o["service_name"], o["qty"], o["amount"]))
        db.execute("UPDATE service_orders SET approval_status = ?, preauth_id = ? WHERE id = ?", (status, paid, o["id"]))
    audit("create", "preauth", paid, f"{len(orders)} held services")
    return paid


def _admission_id(db, e):
    if e["encounter_type"] != "IP":
        return None
    a = db.execute("SELECT id FROM admissions WHERE encounter_id = ?", (e["id"],)).fetchone()
    return a["id"] if a else None


def apply_item_decisions(db, paid, decision, per_item=None, approval_no=None):
    """Carry the insurer's decision onto the held orders. `per_item` = {item id: (approved qty, approved amount)} for a
    partial decision; Approved approves every item in full, Rejected rejects every item. An order approved for fewer
    units is split: the approved part keeps the order (at the approved amount), the rest becomes a Rejected order."""
    items = db.execute("SELECT * FROM insurance_preauth_items WHERE preauth_id = ?", (paid,)).fetchall()
    for it in items:
        if decision == "Approved":
            qty, amt = it["requested_qty"], it["requested_amount"]
        elif decision == "Rejected":
            qty, amt = 0, 0
        elif per_item and it["id"] in per_item:
            qty, amt = per_item[it["id"]]
        else:
            continue  # partly approved without an allocation: stays Requested until allocated
        status = "Approved" if qty >= it["requested_qty"] else ("Partly approved" if qty > 0 else "Rejected")
        db.execute("UPDATE insurance_preauth_items SET approved_qty = ?, approved_amount = ?, status = ? WHERE id = ?",
                   (qty, round(amt, 2), status, it["id"]))
        if not it["order_id"]:
            continue
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (it["order_id"],)).fetchone()
        if qty <= 0:
            db.execute("UPDATE service_orders SET approval_status = 'Rejected' WHERE id = ?", (o["id"],))
            continue
        rest = (o["qty"] or 0) - qty
        if rest > 0:  # split off the units not approved (cash price, Rejected)
            cols = [k for k in o.keys() if k not in ("id",)]
            row = dict(o)
            row.update({"qty": rest, "amount": round((o["rate"] or 0) * rest, 2), "approval_status": "Rejected", "bill_id": None})
            db.execute(f"INSERT INTO service_orders ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [row[c] for c in cols])
        db.execute("""UPDATE service_orders SET qty = ?, rate = ?, amount = ?, approval_status = 'Approved', approval_no = ?
                      WHERE id = ?""", (qty, round(amt / qty, 2), round(amt, 2), approval_no, o["id"]))


def bill_as_cash(db, e, orders, user_id):
    """Bill held orders to the patient: a Self pay Services bill on the visit (cash price from the master)."""
    from .billing import new_bill, recalc
    from .price_lists import master_price
    bid = new_bill(db, e["patient_id"], {"id": e["id"], "payer_type": "Self pay", "insurance_id": None}, "Services")
    for o in orders:
        price = master_price(db, db.execute("SELECT id, price FROM services WHERE id = ?", (o["service_id"],)).fetchone(), site_masters.place(db, e))
        amount = round(price * (o["qty"] or 1), 2)
        db.execute("UPDATE service_orders SET rate = ?, amount = ?, approval_status = 'Cash', bill_id = ? WHERE id = ?",
                   (price, amount, bid, o["id"]))
        db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id)
                      VALUES (?, 'order', ?, ?, ?, ?, ?)""",
                   (bid, f"{o['category_name']} – {o['service_name']} ({o['service_code']}) · not covered / not approved by the insurer",
                    o["qty"], price, amount, o["id"]))
    recalc(db, bid)
    audit("create", "bill", bid, "held services billed to the patient")
    return bid



# ---------------- PC3: inpatient pre-approval ----------------

def admission_rule(db, ins_id):
    pol = db.execute("SELECT * FROM patient_insurance WHERE id = ?", (ins_id,)).fetchone() if ins_id else None
    c = contract_for(db, pol["ins_company"], pol["ins_plan"]) if pol else None
    r = rule_for(db, c, {"encounter_type": "IP"}, admission=True)
    return r if r is not None and r["action"] == "Approval required" else None


def approved_preauth(db, pid, ins_id):
    """An approved admission pre-authorisation of the patient's policy, valid today and not used by OT / IVF / another
    admission (an approval of specific services – one with item lines – doesn't count)."""
    today = date.today().isoformat()
    return db.execute("""SELECT * FROM insurance_preauths WHERE patient_id = ? AND insurance_id = ?
                         AND status IN ('Approved', 'Partly approved') AND ot_request_id IS NULL AND ivf_cycle_id IS NULL
                         AND admission_id IS NULL AND (valid_from IS NULL OR valid_from <= ?) AND (valid_to IS NULL OR valid_to >= ?)
                         AND NOT EXISTS (SELECT 1 FROM insurance_preauth_items i WHERE i.preauth_id = insurance_preauths.id)
                         ORDER BY id DESC LIMIT 1""", (pid, ins_id, today, today)).fetchone()


def admission_problem(db, pid, ins_id, admission_type):
    """Why a planned admission of an insured patient can't go ahead (None when it can). Emergencies are never held."""
    if admission_type == "Emergency" or admission_rule(db, ins_id) is None:
        return None
    if approved_preauth(db, pid, ins_id) is None:
        return ("This insurer requires pre-approval of a planned admission: get the pre-authorisation approved first "
                "(Insurance → Pre-authorisation), or admit as Emergency if it is one.")
    return None


def after_admission(db, aid, pid, ins_id, admission_type, user_id):
    """Link the approved pre-authorisation of a planned admission, or create the notification draft of an emergency
    admission (due within 24 hours). Returns a note for the user or None."""
    if admission_rule(db, ins_id) is None:
        return None
    a = db.execute("SELECT a.*, e.encounter_no FROM admissions a JOIN encounters e ON e.id = a.encounter_id WHERE a.id = ?", (aid,)).fetchone()
    if admission_type != "Emergency":
        pa = approved_preauth(db, pid, ins_id)
        if pa:
            db.execute("UPDATE insurance_preauths SET admission_id = ? WHERE id = ?", (aid, pa["id"]))
            db.execute("UPDATE admissions SET preauth_id = ? WHERE id = ?", (pa["id"], aid))
            return f"Admission linked to the approved pre-authorisation {pa['preauth_no']}."
        return None
    from .diagnostics import next_no
    pol = db.execute("SELECT * FROM patient_insurance WHERE id = ?", (ins_id,)).fetchone()
    no = next_no(db, "insurance_preauths", "preauth_no", "PA")
    paid = db.execute("""INSERT INTO insurance_preauths (preauth_no, patient_id, insurance_id, ins_company, ins_policy_number, ins_plan,
                             ins_membership_no, source_type, admission_id, encounter_id, diagnosis, clinical_summary, created_by)
                         VALUES (?, ?, ?, ?, ?, ?, ?, 'Admission', ?, ?, ?, ?, ?)""",
                      (no, pid, ins_id, pol["ins_company"], pol["ins_policy_number"], pol["ins_plan"], pol["ins_membership_no"], aid,
                       a["encounter_id"], (a["reason"] or "Emergency admission")[:300],
                       f"Emergency admission {a['encounter_no']}: notification to the insurer", user_id)).lastrowid
    db.execute("UPDATE admissions SET preauth_id = ? WHERE id = ?", (paid, aid))
    audit("create", "preauth", paid, "emergency admission notification")
    return f"Emergency admission: notify the insurer within 24 hours – pre-authorisation {no} prepared."


# ---------------- approvals desk ----------------

def minutes_since(ts, now=None):
    from datetime import datetime
    try:
        return int(((now or datetime.now()) - datetime.strptime(ts[:16], "%Y-%m-%d %H:%M")).total_seconds() // 60)
    except (TypeError, ValueError):
        return None


@bp.route("/desk", methods=("GET", "POST"))
@requires(("billing", "ins_preauth"), "view")
def desk():
    """Insurance approvals desk: requests waiting for the insurer (60-minute rule), inpatient services posted but
    awaiting approval, ER services to notify, emergency admissions to notify, medicines needing approval."""
    from .modules import can
    db = get_db()
    if request.method == "POST":
        if not (can("ins_preauth", "create") or can("billing", "create")):
            abort(403)
        f = request.form
        what = f.get("what")
        if what == "deemed":
            pa = db.execute("SELECT * FROM insurance_preauths WHERE id = ? AND status = 'Submitted'", (f.get("preauth_id", type=int),)).fetchone()
            waited = minutes_since(pa["submitted_at"]) if pa else None
            if pa is None or waited is None or waited < DEEMED_MINUTES:
                flash("A request counts as approved only after 60 minutes without the insurer's answer.", "error")
            else:
                ref = f"DEEMED-{pa['preauth_no']}"
                db.execute("""UPDATE insurance_preauths SET status = 'Approved', approval_no = ?, approved_amount = requested_amount,
                              decision_note = ?, decision_at = datetime('now', 'localtime'), decision_by = ? WHERE id = ?""",
                           (ref, "No answer within 60 minutes: deemed approved within the policy benefits (CHI).", g.user["id"], pa["id"]))
                apply_item_decisions(db, pa["id"], "Approved", approval_no=ref)
                audit("deemed_approved", "preauth", pa["id"])
                db.commit()
                flash(f"{pa['preauth_no']} recorded as deemed approved.", "success")
        elif what in ("ip_preauth", "er_notify"):
            e = db.execute("SELECT * FROM encounters WHERE id = ?", (f.get("encounter_id", type=int),)).fetchone()
            status_from = "Required" if what == "ip_preauth" else "Notify"
            orders = db.execute("SELECT * FROM service_orders WHERE encounter_id = ? AND approval_status = ? AND status = 'Ordered'",
                                (e["id"] if e else 0, status_from)).fetchall()
            if not orders:
                flash("Nothing to send for this visit.", "error")
            else:
                paid = create_order_preauth(db, e, orders, g.user["id"], status="Requested" if what == "ip_preauth" else "Notified")
                db.commit()
                flash("Pre-authorisation prepared: submit it to the insurer.", "success")
                return redirect(url_for("preauth.view", paid=paid))
        elif what == "medicine":
            ref = (f.get("approval_no") or "").strip()[:60]
            mid = f.get("medication_id", type=int)
            if not ref:
                flash("Enter the insurer's approval number.", "error")
            else:
                db.execute("UPDATE medications SET approval_status = 'Approved', approval_no = ? WHERE id = ? AND approval_status = 'Required'",
                           (ref, mid))
                audit("insurance_approval", "medication", mid, ref)
                db.commit()
                flash("Medicine approval recorded.", "success")
        else:
            abort(400)
        return redirect(url_for("contracts.desk"))
    waiting = [{"p": p, "minutes": minutes_since(p["submitted_at"])} for p in db.execute(
        """SELECT pa.*, p.full_name AS patient_name, p.mrn FROM insurance_preauths pa JOIN patients p ON p.id = pa.patient_id
           WHERE pa.status = 'Submitted' ORDER BY pa.submitted_at""").fetchall()]
    held = db.execute("""SELECT e.id AS encounter_id, e.encounter_no, e.encounter_type, o.approval_status, p.full_name AS patient_name, p.mrn,
                                COUNT(*) AS n, SUM(o.amount) AS total, GROUP_CONCAT(o.service_name, ', ') AS services
                         FROM service_orders o JOIN encounters e ON e.id = o.encounter_id JOIN patients p ON p.id = o.patient_id
                         WHERE o.status = 'Ordered' AND ((e.encounter_type = 'IP' AND o.approval_status = 'Required')
                                                         OR o.approval_status = 'Notify')
                         GROUP BY e.id, o.approval_status, p.id ORDER BY e.id""").fetchall()
    notify_adm = db.execute("""SELECT a.id, a.admitted_at, pa.id AS preauth_id, pa.preauth_no, pa.status, p.full_name AS patient_name, p.mrn
                               FROM admissions a JOIN insurance_preauths pa ON pa.id = a.preauth_id JOIN patients p ON p.id = a.patient_id
                               WHERE pa.status = 'Draft' ORDER BY a.admitted_at""").fetchall()
    meds = db.execute("""SELECT m.id, m.drug, m.created_at, p.full_name AS patient_name, p.mrn, e.encounter_no FROM medications m
                         JOIN patients p ON p.id = m.patient_id JOIN encounters e ON e.id = m.encounter_id
                         WHERE m.approval_status = 'Required' ORDER BY m.id DESC LIMIT 200""").fetchall()
    return render_template("contracts/desk.html", waiting=waiting, held=held, notify_adm=notify_adm, meds=meds,
                           deemed_minutes=DEEMED_MINUTES, minutes_since=minutes_since)


# ---------------- PS: patient share (deductible / co-payment) ----------------

# CHI unified policy, Health Benefits Schedule: (maximum %, maximum SAR per visit); emergency carries no co-payment
CHI_SHARE = {"Primary care visit": (5, 25), "Specialist visit (referred)": (10, 75), "Specialist visit (not referred)": (50, 500),
             "Outpatient medicines": (20, 30)}
SHARE_TYPES = list(CHI_SHARE) + ["Inpatient"]
VISIT_CATEGORIES = ["Primary care visit", "Specialist visit (referred)", "Specialist visit (not referred)"]
DEFAULT_CATEGORY = "Specialist visit (referred)"


def share_problem(care_type, pct, cap):
    """Why a share rule can't be saved (None when it can): CHI ceilings for the outpatient care types."""
    if care_type not in SHARE_TYPES:
        return "Choose the type of care."
    if pct is None or not 0 <= pct <= 100:
        return "Enter the patient's share as a percentage from 0 to 100."
    if cap is not None and cap < 0:
        return "The maximum per visit can't be negative."
    if care_type in CHI_SHARE:
        mp, mc = CHI_SHARE[care_type]
        if pct > mp:
            return f"{care_type}: the CHI unified policy allows at most {mp} %."
        if cap is None or cap > mc:
            return f"{care_type}: enter a maximum per visit of at most SAR {mc} (CHI unified policy)."
    return None


def bill_care_type(db, b, e):
    """The care type whose share applies to an insurance bill (None: no share – emergency, no visit, not insured)."""
    if b["payer_type"] != "Insurance" or not e:
        return None
    if e["encounter_type"] == "ER":
        return None            # CHI: emergency treatment carries no co-payment
    if e["encounter_type"] == "IP":
        return "Inpatient"
    if b["bill_type"] == "Pharmacy":
        return "Outpatient medicines"
    return (e["share_category"] if "share_category" in e.keys() else None) or DEFAULT_CATEGORY


def apply_share(db, bid):
    """Patient share of an insurance bill: % of the net, capped by the visit's maximum less the share already on the
    visit's other bills of the same care type. Fail open: no contract / rule = no share."""
    b = db.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone()
    if b is None:
        return
    share, care = 0.0, None
    if b["status"] != "Cancelled" and b["payer_type"] == "Insurance" and b["encounter_id"]:
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (b["encounter_id"],)).fetchone()
        care = bill_care_type(db, b, e)
        c = contract_for_encounter(db, e) if care else None
        r = db.execute("SELECT * FROM payer_contract_shares WHERE contract_id = ? AND care_type = ?",
                       (c["id"], care)).fetchone() if c else None
        if r and r["pct"]:
            share = round((b["net"] or 0) * r["pct"] / 100, 2)
            if r["max_amount"] is not None:
                other = db.execute("""SELECT COALESCE(SUM(patient_share), 0) FROM bills WHERE encounter_id = ? AND id != ?
                                      AND share_care = ? AND status != 'Cancelled'""", (b["encounter_id"], bid, care)).fetchone()[0]
                share = min(share, max(round(r["max_amount"] - other, 2), 0))
            share = max(min(share, b["net"] or 0), 0)
    if abs((b["patient_share"] or 0) - share) > 0.004 or (b["share_care"] or None) != (care if share else None):
        db.execute("UPDATE bills SET patient_share = ?, share_care = ? WHERE id = ?", (share, care if share else None, bid))


def share_figures(db, b):
    """(patient share, patient paid, patient due, insurer share, insurer paid, insurer due) of a bill."""
    share = b["patient_share"] or 0
    ins_paid = db.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ? AND payer = 'Insurer'", (b["id"],)).fetchone()[0]
    pat_paid = round((b["paid"] or 0) - ins_paid, 2)
    ins_share = round((b["net"] or 0) - share, 2)
    return {"share": share, "pat_paid": pat_paid, "pat_due": max(round(share - pat_paid, 2), 0), "ins_share": ins_share,
            "ins_paid": round(ins_paid, 2), "ins_due": max(round(ins_share - ins_paid - max(pat_paid - share, 0), 2), 0)}
