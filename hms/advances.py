"""Patient advances – deposits on account for outpatients (FA2).

A cashier takes a deposit from a patient (advance receipt ADV + year + sequence, printable), not tied to a bill. The
balance is applied to the patient's unpaid bills (each application is a bill payment with mode *Advance*, so the bill's
paid / status / receipt work as usual and claims keep working). The unused balance is refunded on request: within the
cash refund limit by the cashier, otherwise (or by bank transfer / cheque) – and always above the refund approval limit –
by a supervisor (`billing:approve`). Deposits and refunds the cashier takes go on the open cashier shift.
IP deposits stay on the IP account (ADT / IP Billing); ZATCA prepayment invoices (386) for advances against taxable
services come with e-invoicing completion (phase 49).
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("advances", __name__, url_prefix="/billing/advances")

ADVANCE_MODE = "Advance"


def _next(db):
    year = date.today().year
    last = db.execute("SELECT adv_no FROM patient_advances WHERE adv_no LIKE ? ORDER BY id DESC LIMIT 1", (f"ADV{year}-%",)).fetchone()
    n = int(last["adv_no"].rsplit("-", 1)[1]) + 1 if last else 1
    return f"ADV{year}-{n:06d}"


def balance(db, pid):
    """The patient's unused advance: deposits − applied − refunded (refund rows are negative)."""
    dep = db.execute("SELECT COALESCE(SUM(amount), 0) FROM patient_advances WHERE patient_id = ? AND status = 'Done'", (pid,)).fetchone()[0]
    used = db.execute("SELECT COALESCE(SUM(amount), 0) FROM advance_allocations WHERE patient_id = ?", (pid,)).fetchone()[0]
    return round(dep - used, 2)


def _shift_id(db):
    from .cashier import open_shift
    s = open_shift(db, g.user["id"]) if g.get("user") else None
    return s["id"] if s else None


def _patient(db, pid):
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    return p


@bp.route("/")
@requires("billing", "view")
def index():
    """Find a patient by MRN; patients holding an advance balance."""
    db = get_db()
    mrn = (request.args.get("mrn") or "").strip()
    if mrn:
        p = db.execute("SELECT id FROM patients WHERE mrn = ? AND deleted = 0", (mrn,)).fetchone()
        if p:
            return redirect(url_for("advances.patient", pid=p["id"]))
        flash("No patient with this MRN.", "error")
    holders = db.execute("""SELECT p.id, p.full_name, p.mrn,
                                   (SELECT COALESCE(SUM(amount), 0) FROM patient_advances a WHERE a.patient_id = p.id AND a.status = 'Done')
                                 - (SELECT COALESCE(SUM(amount), 0) FROM advance_allocations x WHERE x.patient_id = p.id) AS bal
                            FROM patients p WHERE p.deleted = 0 AND p.id IN (SELECT patient_id FROM patient_advances)
                            ORDER BY p.full_name""").fetchall()
    pending = db.execute("""SELECT a.*, p.full_name, p.mrn, u.full_name AS by_name FROM patient_advances a JOIN patients p ON p.id = a.patient_id
                            LEFT JOIN users u ON u.id = a.created_by WHERE a.status = 'Pending' ORDER BY a.id""").fetchall()
    return render_template("billing/advances.html", holders=[h for h in holders if h["bal"] > 0.004], pending=pending, mrn=mrn)


@bp.route("/patient/<int:pid>", methods=("GET", "POST"))
@requires("billing", "view")
def patient(pid):
    from .cashier import collect_problem
    from .fields import lookups
    from .receipts import refund_mode_problem
    from .bill_cancel import approval_limit
    from .billing import recalc
    db = get_db()
    p = _patient(db, pid)
    back = url_for("advances.patient", pid=pid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        amount = f.get("amount", type=finite_float)
        mode = f.get("mode")
        if what == "deposit":
            if not can("billing", "create"):
                abort(403)
            if amount is None or amount <= 0:
                raise RuleError("Enter the amount received.", back=back)
            if mode not in lookups()["payment_mode"]:
                raise RuleError("Choose the payment mode.", back=back)
            prob = collect_problem(db)
            if prob:
                raise RuleError(prob, back=back)
            no = _next(db)
            aid = db.execute("""INSERT INTO patient_advances (adv_no, patient_id, amount, mode, reference, note, shift_id, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (no, pid, round(amount, 2), mode, (f.get("reference") or "").strip()[:100] or None,
                              (f.get("note") or "").strip()[:200] or None, _shift_id(db), g.user["id"])).lastrowid
            audit("advance", "patient", pid, f"{no} {amount:.2f}")
            db.commit()
            flash(f"Advance {no} of {amount:.2f} received.", "success")
        elif what == "apply":
            if not can("billing", "edit"):
                abort(403)
            b = db.execute("SELECT * FROM bills WHERE id = ? AND patient_id = ?", (f.get("bill_id", type=int), pid)).fetchone()
            if b is None or b["status"] in ("Cancelled", "Paid"):
                raise RuleError("Choose an unpaid bill of the patient.", back=back)
            if b["bill_type"] == "IP":
                raise RuleError("An inpatient account takes deposits in IP Billing.", back=back)
            due = round(b["net"] - b["paid"], 2)
            amt = round(min(amount if amount and amount > 0 else due, due, balance(db, pid)), 2)
            if amt <= 0.004:
                raise RuleError("No advance balance to apply." if balance(db, pid) <= 0.004 else "The bill has nothing left to pay.", back=back)
            pay = db.execute("""INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)""",
                             (b["id"], amt, ADVANCE_MODE, "Patient advance", g.user["id"])).lastrowid
            db.execute("INSERT INTO advance_allocations (patient_id, bill_id, payment_id, amount, created_by) VALUES (?, ?, ?, ?, ?)",
                       (pid, b["id"], pay, amt, g.user["id"]))
            recalc(db, b["id"])
            audit("apply_advance", "bill", b["id"], f"{amt:.2f}")
            db.commit()
            flash(f"{amt:.2f} of the advance applied to {b['bill_no']}.", "success")
        elif what == "refund":
            if not can("billing", "cancel"):
                abort(403)
            bal = balance(db, pid)
            reason = (f.get("note") or "").strip()[:200]
            if amount is None or amount <= 0 or amount > bal + 0.004:
                raise RuleError(f"Enter an amount up to the balance ({bal:.2f}).", back=back)
            if mode not in lookups()["payment_mode"]:
                raise RuleError("Choose how the money is refunded.", back=back)
            if not reason:
                raise RuleError("Enter the reason for the refund.", back=back)
            prob = refund_mode_problem(db, amount, mode)
            if prob:
                raise RuleError(prob, back=back)
            pending = amount > approval_limit(db) + 0.004 and not can("billing", "approve")
            no = _next(db)
            db.execute("""INSERT INTO patient_advances (adv_no, patient_id, amount, mode, reference, note, status, shift_id, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (no, pid, -round(amount, 2), mode, (f.get("reference") or "").strip()[:100] or None, reason,
                        "Pending" if pending else "Done", None if pending else _shift_id(db), g.user["id"]))
            audit("advance_refund", "patient", pid, f"{no} {amount:.2f}")
            db.commit()
            flash("The refund needs a supervisor's approval: it is waiting in Billing → Patient advances." if pending
                  else f"Refund {no} of {amount:.2f} recorded.", "info" if pending else "success")
        else:
            abort(400)
        return redirect(back)
    rows = db.execute("""SELECT a.*, u.full_name AS by_name, v.full_name AS approved_by_name FROM patient_advances a
                         LEFT JOIN users u ON u.id = a.created_by LEFT JOIN users v ON v.id = a.approved_by
                         WHERE a.patient_id = ? ORDER BY a.id DESC""", (pid,)).fetchall()
    allocs = db.execute("""SELECT x.*, b.bill_no FROM advance_allocations x JOIN bills b ON b.id = x.bill_id WHERE x.patient_id = ?
                           ORDER BY x.id DESC""", (pid,)).fetchall()
    bills = db.execute("""SELECT * FROM bills WHERE patient_id = ? AND status IN ('Unpaid', 'Partly paid') AND bill_type != 'IP'
                          ORDER BY id DESC""", (pid,)).fetchall()
    return render_template("billing/advance_patient.html", p=p, rows=rows, allocs=allocs, bills=bills, bal=balance(db, pid),
                           modes=lookups()["payment_mode"])


@bp.route("/refund/<int:aid>", methods=("POST",))
@requires("billing", "approve")
def decide(aid):
    """A supervisor approves (not the requester) or rejects a pending advance refund."""
    db = get_db()
    a = db.execute("SELECT * FROM patient_advances WHERE id = ? AND status = 'Pending'", (aid,)).fetchone()
    back = url_for("advances.index")
    if a is None:
        raise RuleError("This refund is no longer pending.", back=back)
    if a["created_by"] == g.user["id"]:
        raise RuleError("Another supervisor must approve your own request.", back=back)
    if request.form.get("decision") == "approve":
        if -a["amount"] > balance(db, a["patient_id"]) + 0.004:
            raise RuleError("The advance balance is now smaller than the refund.", back=back)
        db.execute("""UPDATE patient_advances SET status = 'Done', approved_by = ?, approved_at = datetime('now', 'localtime'), shift_id = ?
                      WHERE id = ?""", (g.user["id"], _shift_id(db), aid))
        flash("Refund approved.", "success")
    else:
        why = (request.form.get("reject_reason") or "").strip()[:200]
        if not why:
            raise RuleError("Enter the reason for rejecting.", back=back)
        db.execute("""UPDATE patient_advances SET status = 'Rejected', approved_by = ?, approved_at = datetime('now', 'localtime'),
                      note = COALESCE(note, '') || ' – rejected: ' || ? WHERE id = ?""", (g.user["id"], why, aid))
        flash("Refund rejected.", "success")
    audit("advance_refund_decision", "patient_advance", aid)
    db.commit()
    return redirect(back)


@bp.route("/receipt/<int:aid>")
@requires("billing", "view")
def receipt(aid):
    db = get_db()
    a = db.execute("""SELECT a.*, p.full_name AS patient_name, p.mrn, u.full_name AS by_name FROM patient_advances a
                      JOIN patients p ON p.id = a.patient_id LEFT JOIN users u ON u.id = a.created_by WHERE a.id = ?""", (aid,)).fetchone()
    if a is None or a["status"] != "Done":
        abort(404)
    copy = (a["print_count"] or 0) > 0
    db.execute("UPDATE patient_advances SET print_count = COALESCE(print_count, 0) + 1 WHERE id = ?", (aid,))
    audit("print_receipt", "patient_advance", aid, a["adv_no"])
    db.commit()
    return render_template("billing/advance_receipt.html", a=a, copy=copy, bal=balance(db, a["patient_id"]))
