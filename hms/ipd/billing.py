"""IP Billing (blueprint `ipbilling`, /ip-billing): running IP accounts, deposits / payments, final bill, discount,
reopen and billing clearance."""

from flask import abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..modules import requires

from . import (bed_charges, get_admission, inpatients, ipbill, money, now, open_account, stay_days, stays)


# ---------------- IP Billing ----------------

@ipbill.route("/")
@requires("ip_billing", "view")
def index():
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in ("current", "advised", "cleared") else "advised"
    q = request.args.get("q", "").strip()
    where, params = "", []
    if q:
        where, params = "AND (p.full_name LIKE ? OR p.mrn LIKE ? OR e.encounter_no LIKE ? OR b.bill_no LIKE ?)", [f"%{q}%"] * 4
    if tab == "advised":
        rows = inpatients(db, where, params, statuses=("Discharge advised",))
    elif tab == "current":
        rows = inpatients(db, where, params)
    else:
        rows = inpatients(db, where + " AND a.cleared_at >= datetime('now', 'localtime', '-30 days')", params,
                          statuses=("Discharge advised", "Discharged"))
    accounts = {r["id"]: open_account(db, r) for r in rows}
    counts = {"advised": len(inpatients(db, statuses=("Discharge advised",))), "current": len(inpatients(db))}
    return render_template("ip/billing_list.html", rows=rows, accounts=accounts, tab=tab, q=q, counts=counts, days=stay_days)


@ipbill.route("/<int:aid>")
@requires("ip_billing", "view")
def account(aid):
    from ..fields import lookups
    db = get_db()
    a = get_admission(aid)
    return render_template("ip/account.html", a=a, acct=open_account(db, a), stays=stays(db, aid), days=stay_days(a),
                           modes=lookups()["payment_mode"])


def _acct_back(aid):
    return redirect(url_for("ipbilling.account", aid=aid))


@ipbill.route("/<int:aid>/payment", methods=("POST",))
@requires("ip_billing", "create")
def payment(aid):
    from ..billing import recalc
    from ..fields import lookups
    db = get_db()
    a = get_admission(aid)
    acct = open_account(db, a)
    kind = request.form.get("kind")
    amount = money(request.form.get("amount"))
    mode = request.form.get("mode")
    if a["status"] == "Cancelled":
        flash("This admission is cancelled.", "error")
    elif a["cleared_at"]:
        flash("The account is cleared.", "error")
    elif kind not in ("Deposit", "Payment", "Refund"):
        abort(400)
    elif not amount or amount <= 0:
        flash("Enter the amount.", "error")
    elif mode not in lookups()["payment_mode"]:
        flash("Choose the payment mode.", "error")
    elif kind == "Refund" and amount > acct["paid"] + 0.005:
        flash(f"The refund is more than what was paid ({acct['paid']:.2f}).", "error")
    elif kind == "Refund" and a["final_at"] and amount > -acct["balance"] + 0.005:
        flash(f"Only the excess ({max(-acct['balance'], 0):.2f}) can be refunded after the final bill.", "error")
    elif kind == "Payment" and a["final_at"] and amount > acct["balance"] + 0.005:
        flash(f"The amount is more than the balance ({acct['balance']:.2f}).", "error")
    else:
        ref = (kind + " " + request.form.get("reference", "").strip()).strip()[:100]
        db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)",
                   (a["bill_id"], -amount if kind == "Refund" else amount, mode, ref, g.user["id"]))
        recalc(db, a["bill_id"])
        audit("refund" if kind == "Refund" else "payment", "bill", a["bill_id"])
        db.commit()
        flash(f"{kind} of {amount:.2f} recorded.", "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/finalise", methods=("POST",))
@requires("ip_billing", "edit")
def finalise(aid):
    from ..billing import recalc
    db = get_db()
    a = get_admission(aid)
    if a["status"] != "Discharge advised":
        flash("The final bill is prepared after the doctor (or ADT) advises discharge.", "error")
    elif a["final_at"]:
        flash("The final bill is already prepared.", "error")
    else:
        at = now()
        db.execute("DELETE FROM bill_items WHERE bill_id = ? AND service = 'bed'", (a["bill_id"],))
        for line in bed_charges(db, a, at):
            sbs = line.get("sbs_code")
            db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, code_system, item_code)
                          VALUES (?, 'bed', ?, ?, ?, ?, ?, ?)""", (a["bill_id"], line["description"], line["qty"], line["rate"],
                                                                line["amount"], "SBS" if sbs else None, sbs))
        db.execute("UPDATE admissions SET final_at = ?, final_by = ? WHERE id = ?", (at, g.user["id"], aid))
        recalc(db, a["bill_id"])
        audit("finalise", "admission", aid)
        db.commit()
        flash("Final bill prepared: bed charges posted up to now. Collect the balance (or refund the excess) and clear the account.",
              "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/reopen", methods=("POST",))
@requires("ip_billing", "edit")
def reopen(aid):
    from ..billing import recalc
    db = get_db()
    a = get_admission(aid)
    if not a["final_at"] or a["status"] == "Discharged":
        flash("Only a final bill of a patient not yet discharged can be reopened.", "error")
    else:
        from ..einvoice import credit_on_cancel
        credit_on_cancel(db, db.execute("SELECT * FROM bills WHERE id = ?", (a["bill_id"],)).fetchone(),
                         "Final bill reopened")  # an invoiced final bill: credit note, re-invoiced when finalised
        db.execute("DELETE FROM bill_items WHERE bill_id = ? AND service = 'bed'", (a["bill_id"],))
        db.execute("UPDATE admissions SET final_at = NULL, final_by = NULL, cleared_at = NULL, cleared_by = NULL, "
                   "clearance_note = NULL WHERE id = ?", (aid,))
        recalc(db, a["bill_id"])
        audit("reopen", "admission", aid)
        db.commit()
        flash("Final bill reopened: charges can be added; bed charges are estimated again.", "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/discount", methods=("POST",))
@requires("ip_billing", "edit")
def discount(aid):
    from ..billing import recalc
    db = get_db()
    a = get_admission(aid)
    acct = open_account(db, a)
    value = money(request.form.get("discount"))
    reason = request.form.get("reason", "").strip()[:200]
    gross = acct["service_total"] + acct["bed_total"]
    if not a["final_at"] or a["cleared_at"]:
        flash("A discount is given on the final bill, before clearance.", "error")
    elif value is None or value < 0 or value > gross:
        flash("The discount must be between 0 and the bill total.", "error")
    elif value and not reason:
        flash("Enter the reason for the discount.", "error")
    else:
        db.execute("UPDATE bills SET discount = ? WHERE id = ?", (value, a["bill_id"]))
        recalc(db, a["bill_id"])
        audit("discount", "bill", a["bill_id"])
        db.commit()
        flash(f"Discount {value:.2f} applied" + (f" ({reason})." if reason else "."), "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/clear", methods=("POST",))
@requires("ip_billing", "approve")
def clear(aid):
    db = get_db()
    a = get_admission(aid)
    acct = open_account(db, a)
    note = request.form.get("note", "").strip()[:200] or None
    credit = a["payer_type"] in ("Insurance", "Corporate")
    if not a["final_at"]:
        flash("Prepare the final bill first.", "error")
    elif a["cleared_at"]:
        flash("The account is already cleared.", "error")
    elif acct["balance"] < -0.005:
        flash(f"Refund the excess of {-acct['balance']:.2f} first.", "error")
    elif (acct["balance"] > 0.005 or acct["others_due"] > 0.005) and not credit:
        flash(f"Balance due: {acct['balance'] + acct['others_due']:.2f}. Collect it before clearance.", "error")
    elif (acct["balance"] > 0.005 or acct["others_due"] > 0.005) and not note:
        flash("The balance goes to the payer's credit: enter a note (e.g. claim / approval number).", "error")
    else:
        db.execute("UPDATE admissions SET cleared_at = ?, cleared_by = ?, clearance_note = ? WHERE id = ?",
                   (now(), g.user["id"], note, aid))
        audit("clear", "admission", aid)
        db.commit()
        flash(f"Billing clearance given for {a['patient_name']}: ADT can discharge the patient.", "success")
        from .. import einvoice  # self-pay: at clearance (after any discount) the account becomes a simplified tax invoice (others: issued by hand)
        bill = db.execute("SELECT payer_type FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()
        if einvoice.enabled(db) and (bill["payer_type"] or "Self pay") == "Self pay":
            from ..errors import RuleError
            try:
                einvoice.issue(db, a["bill_id"])
                db.commit()
            except RuleError as e:
                db.rollback()
                flash(f"The tax invoice was not issued: {e.message}", "warning")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/print")
@requires("ip_billing", "print")
def print_bill(aid):
    db = get_db()
    a = get_admission(aid)
    return render_template("ip/account_print.html", a=a, acct=open_account(db, a), days=stay_days(a))
