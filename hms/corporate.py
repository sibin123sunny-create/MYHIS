"""Corporate credit accounts (FA3).

Companies that pay for their employees directly (not through an insurer) – employers, embassies, government entities
with a direct agreement. A visit with payer *Corporate* names the company (`encounters.corporate_id`, copied to its
bills); the visit is refused when the company's open balance has reached its credit limit or the account is on hold.
Monthly (or any period) statements group the company's unpaid corporate bills (CST…, due after the credit days);
the company's payment is allocated to the statement's bills oldest first (payments with `payer = 'Company'`, so
patient receipts and cashier shifts leave them out). Ageing by due date (0–30, 31–60, 61–90, 90+).
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("corporate", __name__, url_prefix="/billing/corporate")

STATEMENT_STATUSES = ["Issued", "Partly paid", "Paid", "Cancelled"]
AGE_BANDS = ["0–30", "31–60", "61–90", "90+"]


def open_balance(db, cid):
    """Unpaid amount on the company's non-cancelled corporate bills."""
    return round(db.execute("""SELECT COALESCE(SUM(net - paid), 0) FROM bills WHERE corporate_id = ? AND status != 'Cancelled'
                               AND payer_type = 'Corporate'""", (cid,)).fetchone()[0], 2)


def credit_problem(db, cid):
    """Why a new visit can't be charged to the company (None when it can)."""
    a = db.execute("SELECT * FROM corporate_accounts WHERE id = ?", (cid,)).fetchone()
    if a is None or not a["active"]:
        return "Choose an active corporate account."
    if a["on_hold"]:
        return f"{a['name']} is on hold: bill the visit as Self pay or ask finance."
    if a["credit_limit"] is not None and open_balance(db, cid) >= a["credit_limit"] - 0.004:
        return f"{a['name']} has reached its credit limit ({a['credit_limit']:.2f}): bill the visit as Self pay or ask finance."
    return None


def _next(db):
    year = date.today().year
    last = db.execute("SELECT statement_no FROM corporate_statements WHERE statement_no LIKE ? ORDER BY id DESC LIMIT 1",
                      (f"CST{year}-%",)).fetchone()
    n = int(last["statement_no"].rsplit("-", 1)[1]) + 1 if last else 1
    return f"CST{year}-{n:05d}"


def ageing(db, cid):
    """Unpaid statement amounts by days past due."""
    bands = {b: 0.0 for b in AGE_BANDS}
    today = date.today()
    for s in db.execute("""SELECT s.due_date, SUM(b.net - b.paid) AS due FROM corporate_statements s
                           JOIN corporate_statement_bills x ON x.statement_id = s.id JOIN bills b ON b.id = x.bill_id
                           WHERE s.account_id = ? AND s.status IN ('Issued', 'Partly paid') AND b.status != 'Cancelled'
                           GROUP BY s.id""", (cid,)).fetchall():
        days = (today - date.fromisoformat(s["due_date"])).days
        key = "0–30" if days <= 30 else "31–60" if days <= 60 else "61–90" if days <= 90 else "90+"
        bands[key] = round(bands[key] + (s["due"] or 0), 2)
    return bands


def refresh_statement(db, sid):
    s = db.execute("SELECT * FROM corporate_statements WHERE id = ?", (sid,)).fetchone()
    if s is None or s["status"] == "Cancelled":
        return
    # a bill cancelled after the statement was issued drops out of what the company owes (and of the total)
    due = db.execute("""SELECT COALESCE(SUM(b.net - b.paid), 0) FROM corporate_statement_bills x JOIN bills b ON b.id = x.bill_id
                        WHERE x.statement_id = ? AND b.status != 'Cancelled'""", (sid,)).fetchone()[0]
    total = db.execute("""SELECT COALESCE(SUM(x.amount), 0) FROM corporate_statement_bills x JOIN bills b ON b.id = x.bill_id
                          WHERE x.statement_id = ? AND b.status != 'Cancelled'""", (sid,)).fetchone()[0]
    paid = db.execute("SELECT COALESCE(SUM(amount), 0) FROM corporate_receipts WHERE statement_id = ?", (sid,)).fetchone()[0]
    status = "Paid" if due <= 0.004 else ("Partly paid" if paid > 0.004 else "Issued")
    db.execute("UPDATE corporate_statements SET status = ?, paid = ?, total = ? WHERE id = ?",
               (status, round(paid, 2), round(total, 2), sid))


def statements_of_bill(db, bid):
    return [r[0] for r in db.execute("""SELECT s.id FROM corporate_statement_bills x JOIN corporate_statements s ON s.id = x.statement_id
                                        WHERE x.bill_id = ? AND s.status IN ('Issued', 'Partly paid')""", (bid,))]


def cancel_problem(db, bid):
    """Why a corporate bill can't be cancelled: the company has paid part of it (that money isn't the patient's)."""
    if db.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ? AND payer = 'Company'", (bid,)).fetchone()[0] > 0.004:
        return "The company has paid part of this bill: a credit to the company is agreed with finance; the bill can't be cancelled here."
    return None


@bp.route("/", methods=("GET", "POST"))
@requires("corporate_accounts", "view")
def index():
    db = get_db()
    if request.method == "POST":
        if not can("corporate_accounts", "create"):
            abort(403)
        f = request.form
        name = (f.get("name") or "").strip()[:150]
        code = (f.get("code") or "").strip().upper()[:20]
        if not name or not code:
            raise RuleError("Enter the company's code and name.", back=url_for("corporate.index"))
        if db.execute("SELECT 1 FROM corporate_accounts WHERE code = ?", (code,)).fetchone():
            raise RuleError("A corporate account with this code exists.", back=url_for("corporate.index"))
        vat = (f.get("vat_number") or "").strip()
        if vat:
            from .einvoice import vat_number_problem
            if vat_number_problem(vat):
                raise RuleError("The VAT number must be 15 digits, starting and ending with 3.", back=url_for("corporate.index"))
        cid = db.execute("""INSERT INTO corporate_accounts (code, name, vat_number, cr_number, contact, credit_limit, credit_days)
                            VALUES (?, ?, ?, ?, ?, ?, ?)""",
                         (code, name, vat or None, (f.get("cr_number") or "").strip()[:20] or None,
                          (f.get("contact") or "").strip()[:200] or None, f.get("credit_limit", type=finite_float),
                          f.get("credit_days", type=int) or 30)).lastrowid
        audit("create", "corporate_account", cid)
        db.commit()
        flash(f"Corporate account {name} added.", "success")
        return redirect(url_for("corporate.view", cid=cid))
    rows = db.execute("SELECT * FROM corporate_accounts ORDER BY active DESC, name").fetchall()
    return render_template("billing/corporate_index.html", rows=[{"a": a, "bal": open_balance(db, a["id"])} for a in rows])


@bp.route("/<int:cid>", methods=("GET", "POST"))
@requires("corporate_accounts", "view")
def view(cid):
    db = get_db()
    a = db.execute("SELECT * FROM corporate_accounts WHERE id = ?", (cid,)).fetchone()
    if a is None:
        abort(404)
    back = url_for("corporate.view", cid=cid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "edit":
            if not can("corporate_accounts", "edit"):
                abort(403)
            db.execute("""UPDATE corporate_accounts SET credit_limit = ?, credit_days = ?, contact = ?, on_hold = ?, active = ?
                          WHERE id = ?""", (f.get("credit_limit", type=finite_float), f.get("credit_days", type=int) or 30,
                                            (f.get("contact") or "").strip()[:200] or None, 1 if f.get("on_hold") else 0,
                                            1 if f.get("active") else 0, cid))
            flash("Saved.", "success")
        elif what == "statement":
            if not can("corporate_accounts", "create"):
                abort(403)
            frm, to = (f.get("from") or "")[:10], (f.get("to") or "")[:10]
            try:
                date.fromisoformat(frm), date.fromisoformat(to)
            except ValueError:
                raise RuleError("Choose the statement period.", back=back)
            bills = db.execute("""SELECT b.* FROM bills b WHERE b.corporate_id = ? AND b.payer_type = 'Corporate'
                                  AND b.status IN ('Unpaid', 'Partly paid') AND date(b.bill_at) BETWEEN ? AND ?
                                  AND NOT EXISTS (SELECT 1 FROM corporate_statement_bills x JOIN corporate_statements s ON s.id = x.statement_id
                                                  WHERE x.bill_id = b.id AND s.status != 'Cancelled') ORDER BY b.bill_at""",
                               (cid, frm, to)).fetchall()
            if not bills:
                raise RuleError("No unpaid corporate bills in the period that aren't on a statement.", back=back)
            total = round(sum(b["net"] - b["paid"] for b in bills), 2)
            no = _next(db)
            sid = db.execute("""INSERT INTO corporate_statements (statement_no, account_id, period_from, period_to, total, due_date, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                             (no, cid, frm, to, total, (date.today() + timedelta(days=a["credit_days"] or 30)).isoformat(),
                              g.user["id"])).lastrowid
            db.executemany("INSERT INTO corporate_statement_bills (statement_id, bill_id, amount) VALUES (?, ?, ?)",
                           [(sid, b["id"], round(b["net"] - b["paid"], 2)) for b in bills])
            audit("create", "corporate_statement", sid, no)
            flash(f"Statement {no} issued: {len(bills)} bills, {total:.2f}.", "success")
        elif what == "receipt":
            if not can("corporate_accounts", "edit"):
                abort(403)
            from .billing import recalc
            from .fields import lookups
            s = db.execute("SELECT * FROM corporate_statements WHERE id = ? AND account_id = ? AND status IN ('Issued', 'Partly paid')",
                           (f.get("statement_id", type=int), cid)).fetchone()
            amount = f.get("amount", type=finite_float)
            mode = f.get("mode")
            if s is None:
                raise RuleError("Choose an open statement.", back=back)
            if amount is None or amount <= 0:
                raise RuleError("Enter the amount received.", back=back)
            if mode not in lookups()["payment_mode"]:
                raise RuleError("Choose the payment mode.", back=back)
            left = amount
            ref = (f.get("reference") or "").strip()[:100] or s["statement_no"]
            for b in db.execute("""SELECT b.* FROM corporate_statement_bills x JOIN bills b ON b.id = x.bill_id WHERE x.statement_id = ?
                                   AND b.status IN ('Unpaid', 'Partly paid') ORDER BY b.bill_at, b.id""", (s["id"],)).fetchall():
                if left <= 0.004:
                    break
                part = round(min(left, b["net"] - b["paid"]), 2)
                if part <= 0:
                    continue
                db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by, payer) VALUES (?, ?, ?, ?, ?, 'Company')",
                           (b["id"], part, mode, ref, g.user["id"]))
                recalc(db, b["id"])
                left = round(left - part, 2)
            if left > 0.004:
                raise RuleError(f"The amount is more than the statement's balance by {left:.2f}.", back=back)
            db.execute("INSERT INTO corporate_receipts (statement_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)",
                       (s["id"], round(amount, 2), mode, ref, g.user["id"]))
            refresh_statement(db, s["id"])
            audit("corporate_receipt", "corporate_statement", s["id"], f"{amount:.2f}")
            flash(f"Payment of {amount:.2f} allocated to {s['statement_no']}.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    statements = db.execute("SELECT * FROM corporate_statements WHERE account_id = ? ORDER BY id DESC", (cid,)).fetchall()
    unbilled = db.execute("""SELECT b.*, p.full_name AS patient_name, p.mrn FROM bills b JOIN patients p ON p.id = b.patient_id
                             WHERE b.corporate_id = ? AND b.payer_type = 'Corporate' AND b.status IN ('Unpaid', 'Partly paid')
                             AND NOT EXISTS (SELECT 1 FROM corporate_statement_bills x JOIN corporate_statements s ON s.id = x.statement_id
                                             WHERE x.bill_id = b.id AND s.status != 'Cancelled') ORDER BY b.bill_at""", (cid,)).fetchall()
    from .fields import lookups
    return render_template("billing/corporate_view.html", a=a, bal=open_balance(db, cid), statements=statements, unbilled=unbilled,
                           ages=ageing(db, cid), modes=lookups()["payment_mode"], first=date.today().replace(day=1).isoformat(),
                           today_iso=date.today().isoformat())


@bp.route("/statement/<int:sid>")
@requires("corporate_accounts", "view")
def statement(sid):
    """Statement print for the company (bills, patients, amounts, paid, due date)."""
    db = get_db()
    s = db.execute("""SELECT s.*, a.name AS company, a.vat_number, a.cr_number, a.contact FROM corporate_statements s
                      JOIN corporate_accounts a ON a.id = s.account_id WHERE s.id = ?""", (sid,)).fetchone()
    if s is None:
        abort(404)
    lines = db.execute("""SELECT x.amount, b.bill_no, b.bill_at, b.net, b.paid, b.status, p.full_name AS patient_name, p.mrn FROM corporate_statement_bills x
                          JOIN bills b ON b.id = x.bill_id JOIN patients p ON p.id = b.patient_id WHERE x.statement_id = ? ORDER BY b.bill_at""",
                       (sid,)).fetchall()
    receipts = db.execute("SELECT * FROM corporate_receipts WHERE statement_id = ? ORDER BY id", (sid,)).fetchall()
    audit("print", "corporate_statement", sid)
    db.commit()
    return render_template("billing/corporate_statement.html", s=s, lines=lines, receipts=receipts)
