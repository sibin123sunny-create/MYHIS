"""Financial statements and the VAT return figures (GL4).

Income statement for a period (revenue, discounts and expenses from the ledger; optional cost centre), balance sheet at
a date (assets, liabilities, equity plus the profit not yet closed to retained earnings) and the ZATCA VAT return boxes
for a period, worked out from the documents (bills by VAT category with the e-invoice rules; supplier invoices and
petty cash receipts for input VAT) with the ledger's VAT accounts beside them as a check. SOCPA-endorsed IFRS (IFRS for
SMEs) presentation by nature; zakat and the statutory notes are left to the accountant.
"""
from datetime import date

from flask import Blueprint, render_template, request

from .db import audit, get_db
from .modules import requires

bp = Blueprint("glreports", __name__, url_prefix="/finance/statements")

VAT_BOXES = ["Standard rated sales", "Private healthcare to citizens (VAT borne by the state)", "Zero rated domestic sales",
             "Exports", "Exempt sales", "Total sales", "Standard rated domestic purchases", "Imports subject to VAT paid at customs",
             "Imports under the reverse charge", "Zero rated purchases", "Exempt purchases", "Total purchases",
             "Total VAT due for the period"]


def _dates():
    today = date.today()
    frm = request.args.get("from") or today.replace(day=1).isoformat()
    to = request.args.get("to") or today.isoformat()
    return frm[:10], to[:10]


def _movement(db, frm, to, types, cc=None):
    """Per account of the types: credit − debit (revenue positive) or debit − credit (others) in the period."""
    where, params = "", [frm, to]
    if cc:
        where, params = " AND l.cost_centre_id = ?", [frm, to, cc]
    marks = ",".join("?" * len(types))
    return db.execute(f"""SELECT a.id, a.code, a.name, a.name_ar, a.type, ROUND(SUM(l.debit - l.credit), 2) AS dr_cr
                          FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id JOIN gl_accounts a ON a.id = l.account_id
                          WHERE j.status IN ('Posted', 'Reversed') AND j.entry_date BETWEEN ? AND ?{where} AND a.type IN ({marks})
                          GROUP BY a.id HAVING ABS(SUM(l.debit - l.credit)) > 0.004 ORDER BY a.code""", (*params, *types)).fetchall()


def income_statement(db, frm, to, cc=None):
    rows = _movement(db, frm, to, ("Revenue", "Expense"), cc)
    revenue = [{"a": r, "amount": -r["dr_cr"]} for r in rows if r["type"] == "Revenue"]
    expenses = [{"a": r, "amount": r["dr_cr"]} for r in rows if r["type"] == "Expense"]
    tr_ = round(sum(x["amount"] for x in revenue), 2)
    te = round(sum(x["amount"] for x in expenses), 2)
    return {"revenue": revenue, "expenses": expenses, "total_revenue": tr_, "total_expenses": te, "profit": round(tr_ - te, 2)}


def balance_sheet(db, at):
    rows = db.execute("""SELECT a.id, a.code, a.name, a.name_ar, a.type, ROUND(SUM(l.debit - l.credit), 2) AS bal
                         FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id JOIN gl_accounts a ON a.id = l.account_id
                         WHERE j.status IN ('Posted', 'Reversed') AND j.entry_date <= ?
                         GROUP BY a.id HAVING ABS(SUM(l.debit - l.credit)) > 0.004 ORDER BY a.code""", (at,)).fetchall()
    assets = [{"a": r, "amount": r["bal"]} for r in rows if r["type"] == "Asset"]
    liabilities = [{"a": r, "amount": -r["bal"]} for r in rows if r["type"] == "Liability"]
    equity = [{"a": r, "amount": -r["bal"]} for r in rows if r["type"] == "Equity"]
    profit = round(-sum(r["bal"] for r in rows if r["type"] in ("Revenue", "Expense")), 2)
    ta = round(sum(x["amount"] for x in assets), 2)
    tl = round(sum(x["amount"] for x in liabilities), 2)
    te = round(sum(x["amount"] for x in equity) + profit, 2)
    return {"assets": assets, "liabilities": liabilities, "equity": equity, "profit": profit, "total_assets": ta,
            "total_liabilities": tl, "total_equity": te, "balanced": abs(ta - tl - te) < 0.01}


def vat_return(db, frm, to):
    """{box: [amount, vat]} from the documents of the period, plus the ledger VAT accounts' movement."""
    from . import einvoice
    st = einvoice.settings(db)
    rate = float(st.get("vat_rate") or 15)
    box = {b: [0.0, 0.0] for b in VAT_BOXES}
    for b in db.execute("""SELECT * FROM bills WHERE status != 'Cancelled' AND date(bill_at) BETWEEN ? AND ? AND gross > 0""",
                        (frm, to)).fetchall():
        patient = db.execute("SELECT * FROM patients WHERE id = ?", (b["patient_id"],)).fetchone()
        ratio = b["net"] / b["gross"] if b["gross"] else 1
        citizen = einvoice.citizen_id(db, patient)
        for it in db.execute("""SELECT bi.*, d.item_type FROM bill_items bi LEFT JOIN drug_items d ON d.id = bi.item_id
                                WHERE bi.bill_id = ?""", (b["id"],)).fetchall():
            cat, pct, code = einvoice.line_category(dict(it), citizen, rate)
            inc = (it["amount"] or 0) * ratio
            excl = inc / (1 + pct / 100)
            if cat == "S":
                key, vat = VAT_BOXES[0], inc - excl
            elif code == "VATEX-SA-HEA":
                key, vat = VAT_BOXES[1], excl * rate / 100
            else:
                key, vat = VAT_BOXES[2], 0.0
            box[key][0] += excl
            box[key][1] += vat
    for s in db.execute("""SELECT s.payable,
                                  (SELECT COALESCE(SUM(l.tax_amount), 0) FROM grn_lines l JOIN grns g ON g.id = l.grn_id WHERE g.invoice_id = s.id)
                                - (SELECT COALESCE(SUM(tax), 0) FROM purchase_returns pr WHERE pr.invoice_id = s.id) AS tax
                           FROM supplier_invoices s WHERE s.status IN ('Approved', 'Partly paid', 'Paid') AND s.invoice_date BETWEEN ? AND ?""",
                        (frm, to)).fetchall():
        tax = max(min(s["tax"] or 0, s["payable"]), 0)
        key = VAT_BOXES[6] if tax > 0.004 else VAT_BOXES[9]
        box[key][0] += s["payable"] - tax
        box[key][1] += tax
    for v in db.execute("""SELECT v.amount, v.vat FROM petty_vouchers v JOIN petty_replenishments c ON c.id = v.replenishment_id
                           WHERE c.status = 'Paid' AND date(c.paid_at) BETWEEN ? AND ?""", (frm, to)).fetchall():
        key = VAT_BOXES[6] if (v["vat"] or 0) > 0.004 else VAT_BOXES[9]
        box[key][0] += v["amount"] - (v["vat"] or 0)
        box[key][1] += v["vat"] or 0
    for k in box:
        box[k] = [round(box[k][0], 2), round(box[k][1], 2)]
    box[VAT_BOXES[5]] = [round(sum(box[k][0] for k in VAT_BOXES[0:5]), 2), round(box[VAT_BOXES[0]][1], 2)]
    box[VAT_BOXES[11]] = [round(sum(box[k][0] for k in VAT_BOXES[6:11]), 2), round(sum(box[k][1] for k in VAT_BOXES[6:9]), 2)]
    box[VAT_BOXES[12]] = [0.0, round(box[VAT_BOXES[5]][1] - box[VAT_BOXES[11]][1], 2)]
    ledger = {r["code"]: r["bal"] for r in db.execute(
        """SELECT a.code, ROUND(SUM(l.credit - l.debit), 2) AS bal FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id
           JOIN gl_accounts a ON a.id = l.account_id WHERE j.status IN ('Posted', 'Reversed') AND j.entry_date BETWEEN ? AND ?
           AND a.code IN ('2200', '1400') GROUP BY a.code""", (frm, to))}
    return {"boxes": box, "ledger_output": ledger.get("2200", 0.0), "ledger_input": -ledger.get("1400", 0.0),
            "enabled": bool(st.get("enabled")), "rate": rate}


@bp.route("/income")
@requires("gl_reports", "view")
def income():
    db = get_db()
    frm, to = _dates()
    cc = request.args.get("cc", type=int)
    return render_template("finance/gl_income.html", r=income_statement(db, frm, to, cc), frm=frm, to=to, cc=cc,
                           centres=db.execute("SELECT * FROM gl_cost_centres ORDER BY code").fetchall())


@bp.route("/balance-sheet")
@requires("gl_reports", "view")
def balance():
    db = get_db()
    at = (request.args.get("at") or date.today().isoformat())[:10]
    return render_template("finance/gl_balance.html", r=balance_sheet(db, at), at=at)


@bp.route("/vat-return")
@requires("gl_reports", "view")
def vat():
    db = get_db()
    frm, to = _dates()
    r = vat_return(db, frm, to)
    audit("view", "vat_return", None, f"{frm}..{to}")
    db.commit()
    return render_template("finance/gl_vat.html", r=r, frm=frm, to=to, boxes=VAT_BOXES)
