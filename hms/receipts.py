"""Payment receipts, refund vouchers and discount authority (FA1).

Every patient payment gets a receipt number (RCT + year + sequence) and every refund a refund voucher number (RFV…),
assigned in `billing.recalc` (`number_payments`), printable as a bilingual patient print (a reprint is marked COPY;
printing is audited). Discount authority: `discount_authority` gives a user a maximum % and a maximum amount per bill;
`billing:approve` holders are unlimited; a user without a row keeps the old behaviour unless
`compliance_settings.discount_authority_required` is on. Refunds above `compliance_settings.cash_refund_limit`
(default SAR 5,000) can't be paid in cash (Saudi hospital practice: cheque / bank transfer).
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("receipts", __name__, url_prefix="/billing/receipts")

DEFAULT_CASH_REFUND_LIMIT = 5000


def _next(db, prefix):
    year = date.today().year
    like = f"{prefix}{year}-%"
    last = db.execute("SELECT receipt_no FROM payments WHERE receipt_no LIKE ? ORDER BY id DESC LIMIT 1", (like,)).fetchone()
    n = int(last["receipt_no"].rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{year}-{n:06d}"


def number_payments(db, bid):
    """billing.recalc: give the bill's new patient payments their receipt / refund voucher numbers."""
    for p in db.execute("""SELECT id, amount FROM payments WHERE bill_id = ? AND receipt_no IS NULL AND payer = 'Patient'
                           AND amount != 0 AND mode != 'Advance' ORDER BY id""", (bid,)).fetchall():
        db.execute("UPDATE payments SET receipt_no = ? WHERE id = ?", (_next(db, "RCT" if p["amount"] > 0 else "RFV"), p["id"]))


def settings(db):
    r = db.execute("SELECT discount_authority_required, cash_refund_limit FROM compliance_settings WHERE id = 1").fetchone()
    return {"required": bool(r and r["discount_authority_required"]),
            "cash_refund_limit": DEFAULT_CASH_REFUND_LIMIT if r is None or r["cash_refund_limit"] is None else r["cash_refund_limit"]}


def refund_mode_problem(db, amount, mode):
    """Cash refunds above the limit are refused (cheque / bank transfer instead)."""
    lim = settings(db)["cash_refund_limit"]
    if (mode or "").lower() == "cash" and amount > lim + 0.004:
        return f"A refund above {lim:.2f} can't be paid in cash: choose a cheque or bank transfer."
    return None


def discount_problem(db, b, value):
    """Why the signed-in user can't give this discount on the bill (None when they can)."""
    if value <= (b["discount"] or 0) + 0.004 or can("billing", "approve"):
        return None
    a = db.execute("SELECT * FROM discount_authority WHERE user_id = ?", (g.user["id"],)).fetchone()
    if a is None:
        return "Your discount authority isn't set: ask a supervisor." if settings(db)["required"] else None
    gross = b["gross"] or 0
    pct = 100 * value / gross if gross else 0
    if a["max_pct"] is not None and pct > a["max_pct"] + 0.004:
        return f"The discount is {pct:.1f} % of the bill; your authority is up to {a['max_pct']:g} %: ask a supervisor."
    if a["max_amount"] is not None and value > a["max_amount"] + 0.004:
        return f"The discount is {value:.2f}; your authority is up to {a['max_amount']:.2f}: ask a supervisor."
    return None


@bp.route("/<int:pid>")
@requires("billing", "view")
def receipt(pid):
    """Receipt (payment) or refund voucher (refund) print; a reprint is marked COPY."""
    db = get_db()
    p = db.execute("""SELECT py.*, b.bill_no, b.bill_type, b.net, b.paid, b.payer_type, pt.full_name AS patient_name, pt.mrn,
                             u.full_name AS received_by_name FROM payments py JOIN bills b ON b.id = py.bill_id
                      JOIN patients pt ON pt.id = b.patient_id LEFT JOIN users u ON u.id = py.received_by WHERE py.id = ?""",
                   (pid,)).fetchone()
    if p is None or not p["receipt_no"]:
        abort(404)
    copy = (p["print_count"] or 0) > 0
    db.execute("UPDATE payments SET print_count = COALESCE(print_count, 0) + 1 WHERE id = ?", (pid,))
    audit("print_receipt", "payment", pid, p["receipt_no"])
    db.commit()
    return render_template("billing/receipt.html", p=p, copy=copy)


@bp.route("/discount-authority", methods=("GET", "POST"))
@requires("billing", "approve")
def authority():
    """Discount authority per user, the cash refund limit and whether authority is required."""
    db = get_db()
    if request.method == "POST":
        f = request.form
        back = url_for("receipts.authority")
        if f.get("what") == "settings":
            lim = f.get("cash_refund_limit", type=finite_float)
            if lim is None or lim < 0:
                raise RuleError("Enter the cash refund limit (0 or more).", back=back)
            db.execute("UPDATE compliance_settings SET discount_authority_required = ?, cash_refund_limit = ? WHERE id = 1",
                       (1 if f.get("required") else 0, lim))
        elif f.get("what") == "user":
            u = db.execute("SELECT id FROM users WHERE id = ? AND active = 1", (f.get("user_id", type=int),)).fetchone()
            pct = f.get("max_pct", type=finite_float) if f.get("max_pct") else None
            amt = f.get("max_amount", type=finite_float) if f.get("max_amount") else None
            if u is None:
                raise RuleError("Choose the user.", back=back)
            if pct is None and amt is None:
                raise RuleError("Enter a maximum % or a maximum amount.", back=back)
            if (pct is not None and not 0 <= pct <= 100) or (amt is not None and amt < 0):
                raise RuleError("The maximum % is 0–100 and the amount 0 or more.", back=back)
            db.execute("""INSERT INTO discount_authority (user_id, max_pct, max_amount, set_by) VALUES (?, ?, ?, ?)
                          ON CONFLICT (user_id) DO UPDATE SET max_pct = excluded.max_pct, max_amount = excluded.max_amount,
                          set_by = excluded.set_by, set_at = datetime('now', 'localtime')""", (u["id"], pct, amt, g.user["id"]))
        elif f.get("what") == "remove":
            db.execute("DELETE FROM discount_authority WHERE user_id = ?", (f.get("user_id", type=int),))
        else:
            abort(400)
        audit("update", "discount_authority", None, f.get("what"))
        db.commit()
        flash("Saved.", "success")
        return redirect(back)
    rows = db.execute("""SELECT a.*, u.full_name, u.username FROM discount_authority a JOIN users u ON u.id = a.user_id
                         ORDER BY u.full_name""").fetchall()
    users = db.execute("SELECT id, full_name, username FROM users WHERE active = 1 ORDER BY full_name").fetchall()
    return render_template("billing/discount_authority.html", rows=rows, users=users, st=settings(db))
