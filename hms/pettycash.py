"""Petty cash – imprest floats per custodian (FA5), Finance module.

Finance sets up a float (fund) for a custodian (e.g. a department secretary) with an imprest amount. The custodian
records vouchers (PCV…: payee, expense category, amount, VAT on the receipt, receipt reference) up to the cash in hand;
vouchers above the fund's single-voucher limit need finance approval first. A replenishment claim gathers the approved
vouchers not yet replenished; finance approves it (not the custodian) and the cash goes back up to the imprest. A cash
count at any time compares cash counted with imprest − unreplenished vouchers (difference needs a note).
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("pettycash", __name__, url_prefix="/finance/petty-cash")

CATEGORIES = ["Transport", "Office supplies", "Refreshments / hospitality", "Minor repairs", "Postage / courier",
              "Government fees", "Other"]
VOUCHER_STATUSES = ["Pending approval", "Approved", "Rejected", "Replenished"]


def _next(db, prefix, table, col):
    year = date.today().year
    last = db.execute(f"SELECT {col} FROM {table} WHERE {col} LIKE ? ORDER BY id DESC LIMIT 1", (f"{prefix}{year}-%",)).fetchone()
    n = int(last[col].rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{year}-{n:05d}"


def cash_in_hand(db, fid):
    f = db.execute("SELECT imprest FROM petty_funds WHERE id = ?", (fid,)).fetchone()
    spent = db.execute("""SELECT COALESCE(SUM(amount), 0) FROM petty_vouchers WHERE fund_id = ?
                          AND status IN ('Approved', 'Pending approval')""", (fid,)).fetchone()[0]
    return round(f["imprest"] - spent, 2)


def _fund(db, fid):
    f = db.execute("""SELECT f.*, u.full_name AS custodian_name FROM petty_funds f JOIN users u ON u.id = f.custodian_id
                      WHERE f.id = ?""", (fid,)).fetchone()
    if f is None:
        abort(404)
    if f["custodian_id"] != g.user["id"] and not can("petty_cash", "approve"):
        abort(403)
    return f


@bp.route("/", methods=("GET", "POST"))
@requires("petty_cash", "view")
def index():
    db = get_db()
    if request.method == "POST":
        if not can("petty_cash", "approve"):
            abort(403)
        f = request.form
        u = db.execute("SELECT id FROM users WHERE id = ? AND active = 1", (f.get("custodian_id", type=int),)).fetchone()
        name = (f.get("name") or "").strip()[:100]
        imprest, limit = f.get("imprest", type=finite_float), f.get("voucher_limit", type=finite_float)
        if u is None or not name or not imprest or imprest <= 0:
            raise RuleError("Enter the fund name, the custodian and the imprest amount.", back=url_for("pettycash.index"))
        fid = db.execute("INSERT INTO petty_funds (name, custodian_id, imprest, voucher_limit, created_by) VALUES (?, ?, ?, ?, ?)",
                         (name, u["id"], round(imprest, 2), limit, g.user["id"])).lastrowid
        audit("create", "petty_fund", fid)
        db.commit()
        flash(f"Petty cash fund {name} set up.", "success")
        return redirect(url_for("pettycash.view", fid=fid))
    where = "" if can("petty_cash", "approve") else " WHERE f.custodian_id = ?"
    funds = db.execute(f"""SELECT f.*, u.full_name AS custodian_name FROM petty_funds f JOIN users u ON u.id = f.custodian_id{where}
                           ORDER BY f.active DESC, f.name""", () if not where else (g.user["id"],)).fetchall()
    claims = db.execute("""SELECT c.*, f.name AS fund FROM petty_replenishments c JOIN petty_funds f ON f.id = c.fund_id
                           WHERE c.status = 'Submitted' ORDER BY c.id""").fetchall() if can("petty_cash", "approve") else []
    return render_template("finance/petty_index.html", funds=[{"f": x, "cash": cash_in_hand(db, x["id"])} for x in funds],
                           claims=claims, users=db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall())


@bp.route("/<int:fid>", methods=("GET", "POST"))
@requires("petty_cash", "view")
def view(fid):
    db = get_db()
    fund = _fund(db, fid)
    back = url_for("pettycash.view", fid=fid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "voucher":
            if fund["custodian_id"] != g.user["id"] or not can("petty_cash", "create"):
                abort(403)
            amount = f.get("amount", type=finite_float)
            vat = f.get("vat", type=finite_float) or 0
            payee, cat = (f.get("payee") or "").strip()[:100], f.get("category")
            if not fund["active"]:
                raise RuleError("The fund is closed.", back=back)
            if not payee or cat not in CATEGORIES or amount is None or amount <= 0:
                raise RuleError("Enter the payee, the category and the amount.", back=back)
            if vat < 0 or vat > amount:
                raise RuleError("The VAT can't be more than the amount.", back=back)
            if not (f.get("receipt_ref") or "").strip():
                raise RuleError("Enter the receipt / invoice number of the expense.", back=back)
            if amount > cash_in_hand(db, fid) + 0.004:
                raise RuleError(f"Only {cash_in_hand(db, fid):.2f} is left in the fund: claim a replenishment.", back=back)
            pending = fund["voucher_limit"] is not None and amount > fund["voucher_limit"] + 0.004
            no = _next(db, "PCV", "petty_vouchers", "voucher_no")
            db.execute("""INSERT INTO petty_vouchers (voucher_no, fund_id, payee, category, amount, vat, receipt_ref, description, status, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (no, fid, payee, cat, round(amount, 2), round(vat, 2), (f.get("receipt_ref") or "").strip()[:60],
                        (f.get("description") or "").strip()[:300] or None, "Pending approval" if pending else "Approved", g.user["id"]))
            audit("create", "petty_voucher", fid, no)
            flash(f"Voucher {no} needs finance approval (above the single-voucher limit)." if pending else f"Voucher {no} recorded.",
                  "info" if pending else "success")
        elif what in ("approve_voucher", "reject_voucher"):
            if not can("petty_cash", "approve"):
                abort(403)
            v = db.execute("SELECT * FROM petty_vouchers WHERE id = ? AND fund_id = ? AND status = 'Pending approval'",
                           (f.get("id", type=int), fid)).fetchone()
            if v is None:
                raise RuleError("This voucher is not waiting for approval.", back=back)
            if v["created_by"] == g.user["id"]:
                raise RuleError("Another person must approve your own voucher.", back=back)
            db.execute("UPDATE petty_vouchers SET status = ?, approved_by = ? WHERE id = ?",
                       ("Approved" if what == "approve_voucher" else "Rejected", g.user["id"], v["id"]))
            audit(what, "petty_voucher", v["id"])
            flash("Voucher approved." if what == "approve_voucher" else "Voucher rejected.", "success")
        elif what == "claim":
            if fund["custodian_id"] != g.user["id"]:
                abort(403)
            vs = db.execute("""SELECT * FROM petty_vouchers WHERE fund_id = ? AND status = 'Approved' AND replenishment_id IS NULL""",
                            (fid,)).fetchall()
            if not vs:
                raise RuleError("No approved vouchers to claim.", back=back)
            if db.execute("SELECT 1 FROM petty_replenishments WHERE fund_id = ? AND status = 'Submitted'", (fid,)).fetchone():
                raise RuleError("A replenishment claim is already waiting for finance.", back=back)
            no = _next(db, "PCR", "petty_replenishments", "claim_no")
            total = round(sum(v["amount"] for v in vs), 2)
            cid = db.execute("INSERT INTO petty_replenishments (claim_no, fund_id, amount, created_by) VALUES (?, ?, ?, ?)",
                             (no, fid, total, g.user["id"])).lastrowid
            db.execute("UPDATE petty_vouchers SET replenishment_id = ? WHERE fund_id = ? AND status = 'Approved' AND replenishment_id IS NULL",
                       (cid, fid))
            audit("create", "petty_replenishment", cid, no)
            flash(f"Replenishment claim {no} of {total:.2f} submitted to finance.", "success")
        elif what in ("replenish", "return_claim"):
            if not can("petty_cash", "approve"):
                abort(403)
            c = db.execute("SELECT * FROM petty_replenishments WHERE id = ? AND fund_id = ? AND status = 'Submitted'",
                           (f.get("id", type=int), fid)).fetchone()
            if c is None:
                raise RuleError("This claim is not waiting for finance.", back=back)
            if c["created_by"] == g.user["id"]:
                raise RuleError("Another person must approve your own claim.", back=back)
            if what == "replenish":
                db.execute("""UPDATE petty_replenishments SET status = 'Paid', paid_by = ?, paid_at = datetime('now', 'localtime'),
                              mode = ?, reference = ? WHERE id = ?""",
                           (g.user["id"], f.get("mode") or "Cash", (f.get("reference") or "").strip()[:60] or None, c["id"]))
                db.execute("UPDATE petty_vouchers SET status = 'Replenished' WHERE replenishment_id = ?", (c["id"],))
                flash("Replenishment paid: the fund is back to its imprest.", "success")
            else:
                why = (f.get("note") or "").strip()[:300]
                if not why:
                    raise RuleError("Enter what the custodian must correct.", back=back)
                db.execute("UPDATE petty_replenishments SET status = 'Returned', note = ? WHERE id = ?", (why, c["id"]))
                db.execute("UPDATE petty_vouchers SET replenishment_id = NULL WHERE replenishment_id = ?", (c["id"],))
                flash("Claim returned to the custodian.", "success")
            audit(what, "petty_replenishment", c["id"])
        elif what == "count":
            counted = f.get("counted", type=finite_float)
            if counted is None or counted < 0:
                raise RuleError("Enter the cash counted.", back=back)
            expected = cash_in_hand(db, fid)
            diff = round(counted - expected, 2)
            note = (f.get("note") or "").strip()[:300]
            if abs(diff) > 0.004 and not note:
                raise RuleError(f"The count differs from the expected {expected:.2f} by {diff:.2f}: explain the difference.", back=back)
            db.execute("INSERT INTO petty_counts (fund_id, expected, counted, difference, note, counted_by) VALUES (?, ?, ?, ?, ?, ?)",
                       (fid, expected, round(counted, 2), diff, note or None, g.user["id"]))
            audit("count", "petty_fund", fid, f"{diff:.2f}")
            flash("Cash count recorded.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    vouchers = db.execute("""SELECT v.*, u.full_name AS by_name FROM petty_vouchers v LEFT JOIN users u ON u.id = v.created_by
                             WHERE v.fund_id = ? ORDER BY v.id DESC LIMIT 200""", (fid,)).fetchall()
    claims = db.execute("SELECT * FROM petty_replenishments WHERE fund_id = ? ORDER BY id DESC", (fid,)).fetchall()
    counts = db.execute("""SELECT c.*, u.full_name AS by_name FROM petty_counts c LEFT JOIN users u ON u.id = c.counted_by
                           WHERE c.fund_id = ? ORDER BY c.id DESC LIMIT 20""", (fid,)).fetchall()
    from .fields import lookups
    return render_template("finance/petty_fund.html", fund=fund, vouchers=vouchers, claims=claims, counts=counts,
                           cash=cash_in_hand(db, fid), categories=CATEGORIES, modes=lookups()["payment_mode"],
                           custodian=fund["custodian_id"] == g.user["id"])
