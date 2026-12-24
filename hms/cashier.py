"""Cashier shifts and hand-over to finance (CS), and authorised payment-method changes.

A cashier opens a shift (opening float); every payment and refund the cashier records is stamped with that shift
(`payments.shift_id`). Closing the shift shows the system's totals per payment mode (collections, refunds, net), the
cashier declares the cash counted (variance shown, a variance needs a note) and submits it; finance
(`cashier_shifts:approve`) receives it (or returns it for correction with a reason). The shift report (Z-report) prints.
`compliance_settings.require_cashier_shift` (off by default) refuses collecting money without an open shift.

Payment-method change: an authorised user (`cashier_shifts:edit`) changes a payment's mode (e.g. cash → card) with a
reason while its shift is not yet received by finance; the old and new modes are kept in `payment_mode_changes`.
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("cashier", __name__, url_prefix="/billing/cashier")

SHIFT_STATUSES = ["Open", "Submitted", "Received", "Returned"]


def open_shift(db, user_id):
    return db.execute("SELECT * FROM cashier_shifts WHERE user_id = ? AND status IN ('Open', 'Returned') ORDER BY id DESC LIMIT 1",
                      (user_id,)).fetchone()


def shift_required(db):
    r = db.execute("SELECT require_cashier_shift FROM compliance_settings WHERE id = 1").fetchone()
    return bool(r and r["require_cashier_shift"])


def stamp_payment(db, payment_id):
    """billing: stamp a payment / refund the signed-in user records with their open shift (if any)."""
    if not g.get("user"):
        return
    s = open_shift(db, g.user["id"])
    if s is not None:
        db.execute("UPDATE payments SET shift_id = ? WHERE id = ?", (s["id"], payment_id))


def collect_problem(db):
    """Why the signed-in user can't collect money now (None when they can)."""
    if shift_required(db) and g.get("user") and open_shift(db, g.user["id"]) is None:
        return "Open your cashier shift first (Billing → Cashier shift)."
    return None


def totals(db, sid):
    """Per payment mode: collections, refunds, net; and the overall figures."""
    rows = db.execute("""SELECT mode, COALESCE(SUM(CASE WHEN amount > 0 THEN amount END), 0) AS collected,
                                COALESCE(-SUM(CASE WHEN amount < 0 THEN amount END), 0) AS refunded, COUNT(*) AS n
                         FROM (SELECT mode, amount FROM payments WHERE shift_id = ? AND mode != 'Advance'
                               UNION ALL SELECT mode, amount FROM patient_advances WHERE shift_id = ? AND status = 'Done') AS flow
                         GROUP BY mode ORDER BY mode""", (sid, sid)).fetchall()
    modes = [{"mode": r["mode"], "collected": round(r["collected"], 2), "refunded": round(r["refunded"], 2),
              "net": round(r["collected"] - r["refunded"], 2), "n": r["n"]} for r in rows]
    cash = next((m["net"] for m in modes if (m["mode"] or "").lower() == "cash"), 0.0)
    return {"modes": modes, "collected": round(sum(m["collected"] for m in modes), 2),
            "refunded": round(sum(m["refunded"] for m in modes), 2), "net": round(sum(m["net"] for m in modes), 2), "cash": cash}


def _shift(db, sid):
    s = db.execute("""SELECT s.*, u.full_name AS cashier_name, r.full_name AS received_by_name FROM cashier_shifts s
                      JOIN users u ON u.id = s.user_id LEFT JOIN users r ON r.id = s.received_by WHERE s.id = ?""", (sid,)).fetchone()
    if s is None:
        abort(404)
    return s


@bp.route("/", methods=("GET", "POST"))
@requires("cashier_shifts", "view")
def index():
    """The signed-in cashier's shift (open / close and submit) and, for finance, shifts waiting to be received."""
    db = get_db()
    mine = open_shift(db, g.user["id"])
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        back = url_for("cashier.index")
        if what == "open":
            if not can("cashier_shifts", "create"):
                abort(403)
            if mine:
                raise RuleError("You already have an open shift.", back=back)
            fl = f.get("opening_float", type=finite_float)
            if fl is None or fl < 0:
                raise RuleError("Enter the opening cash float (0 or more).", back=back)
            sid = db.execute("INSERT INTO cashier_shifts (user_id, opening_float) VALUES (?, ?)", (g.user["id"], fl)).lastrowid
            audit("open", "cashier_shift", sid)
            flash("Shift opened: your payments and refunds are recorded on it.", "success")
        elif what == "submit":
            if not can("cashier_shifts", "create"):
                abort(403)
            if mine is None:
                raise RuleError("You have no open shift.", back=back)
            counted = f.get("cash_counted", type=finite_float)
            if counted is None or counted < 0:
                raise RuleError("Enter the cash counted in the drawer.", back=back)
            t = totals(db, mine["id"])
            expected = round(mine["opening_float"] + t["cash"], 2)
            variance = round(counted - expected, 2)
            note = (f.get("note") or "").strip()[:300]
            if abs(variance) > 0.004 and not note:
                raise RuleError(f"The cash counted differs from the expected {expected:.2f} by {variance:.2f}: explain the difference.", back=back)
            db.execute("""UPDATE cashier_shifts SET status = 'Submitted', closed_at = datetime('now', 'localtime'), cash_counted = ?,
                          cash_expected = ?, variance = ?, note = ?, total_collected = ?, total_refunded = ? WHERE id = ?""",
                       (counted, expected, variance, note or None, t["collected"], t["refunded"], mine["id"]))
            audit("submit", "cashier_shift", mine["id"], f"variance {variance:.2f}")
            flash("Shift closed and submitted to finance.", "success")
        elif what in ("receive", "return"):
            if not can("cashier_shifts", "approve"):
                abort(403)
            s = db.execute("SELECT * FROM cashier_shifts WHERE id = ? AND status = 'Submitted'", (f.get("id", type=int),)).fetchone()
            if s is None:
                raise RuleError("This shift is not waiting for finance.", back=back)
            if s["user_id"] == g.user["id"]:
                raise RuleError("Another person must receive your own shift.", back=back)
            why = (f.get("finance_note") or "").strip()[:300]
            if what == "return" and not why:
                raise RuleError("Enter what the cashier must correct.", back=back)
            db.execute("""UPDATE cashier_shifts SET status = ?, received_by = ?, received_at = datetime('now', 'localtime'),
                          finance_note = ? WHERE id = ?""", ("Received" if what == "receive" else "Returned", g.user["id"], why or None, s["id"]))
            audit(what, "cashier_shift", s["id"], why)
            flash("Shift received by finance." if what == "receive" else "Shift returned to the cashier for correction.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    waiting = db.execute("""SELECT s.*, u.full_name AS cashier_name FROM cashier_shifts s JOIN users u ON u.id = s.user_id
                            WHERE s.status = 'Submitted' ORDER BY s.closed_at""").fetchall() if can("cashier_shifts", "approve") else []
    recent = db.execute("""SELECT s.*, u.full_name AS cashier_name FROM cashier_shifts s JOIN users u ON u.id = s.user_id
                           WHERE s.user_id = ? OR ? ORDER BY s.id DESC LIMIT 30""",
                        (g.user["id"], 1 if can("cashier_shifts", "approve") else 0)).fetchall()
    return render_template("billing/cashier.html", mine=mine, t=totals(db, mine["id"]) if mine else None, waiting=waiting,
                           recent=recent, required=shift_required(db))


@bp.route("/<int:sid>")
@requires("cashier_shifts", "view")
def view(sid):
    """Shift report (Z-report): totals per mode, every payment and refund, mode changes."""
    db = get_db()
    s = _shift(db, sid)
    if s["user_id"] != g.user["id"] and not can("cashier_shifts", "approve"):
        abort(403)
    pays = db.execute("""SELECT py.*, b.bill_no, p.full_name AS patient_name, p.mrn FROM payments py JOIN bills b ON b.id = py.bill_id
                         JOIN patients p ON p.id = b.patient_id WHERE py.shift_id = ? ORDER BY py.id""", (sid,)).fetchall()
    changes = db.execute("""SELECT c.*, u.full_name AS by_name FROM payment_mode_changes c JOIN payments py ON py.id = c.payment_id
                            LEFT JOIN users u ON u.id = c.changed_by WHERE py.shift_id = ? ORDER BY c.id""", (sid,)).fetchall()
    if request.args.get("print"):
        audit("print", "cashier_shift", sid)
        db.commit()
    return render_template("billing/cashier_shift.html", s=s, t=totals(db, sid), pays=pays, changes=changes,
                           printing=bool(request.args.get("print")))


@bp.route("/payment/<int:pid>/mode", methods=("POST",))
@requires("cashier_shifts", "edit")
def change_mode(pid):
    """Change a payment's method (e.g. cash → card) with a reason, while its shift is not yet received by finance."""
    from .fields import lookups
    db = get_db()
    py = db.execute("SELECT * FROM payments WHERE id = ?", (pid,)).fetchone()
    if py is None:
        abort(404)
    back = request.form.get("back") or url_for("billing.view", bid=py["bill_id"])
    from .auth import safe_path
    back = safe_path(back)
    new, reason = request.form.get("mode"), (request.form.get("reason") or "").strip()[:300]
    if new not in lookups()["payment_mode"]:
        raise RuleError("Choose the new payment method.", back=back)
    if new == py["mode"]:
        raise RuleError("The payment already has this method.", back=back)
    if not reason:
        raise RuleError("Enter the reason for changing the payment method.", back=back)
    if py["mode"] == "Advance":
        raise RuleError("A payment from the patient's advance can't change method.", back=back)
    if py["payer"] == "Insurer":
        raise RuleError("An insurer's remittance is changed in Insurance → Reconciliation.", back=back)
    if py["shift_id"]:
        s = db.execute("SELECT status FROM cashier_shifts WHERE id = ?", (py["shift_id"],)).fetchone()
        if s and s["status"] == "Received":
            raise RuleError("Finance has already received this payment's shift: it can't be changed.", back=back)
    db.execute("INSERT INTO payment_mode_changes (payment_id, old_mode, new_mode, reason, changed_by) VALUES (?, ?, ?, ?, ?)",
               (pid, py["mode"], new, reason, g.user["id"]))
    db.execute("UPDATE payments SET mode = ?, reference = COALESCE(?, reference) WHERE id = ?",
               (new, (request.form.get("reference") or "").strip()[:100] or None, pid))
    audit("change_mode", "payment", pid, f"{py['mode']} → {new}: {reason}")
    db.commit()
    flash(f"Payment method changed from {py['mode']} to {new}.", "success")
    return redirect(back)
