"""Line-level cancellation and refund of outpatient bills (BC).

One line of a Services / Consultation / Pharmacy bill is cancelled instead of the whole bill: the line is removed from
the bill (its details kept in `bill_line_cancellations`), the money paid beyond the new net is refunded as a negative
payment, the service order is cancelled (or a medicine's stock goes back to its batches and the order returns to
pending), and the patient share is recalculated. An issued ZATCA tax invoice is credited in full (381) and the remaining
lines are invoiced again (388) – the credit-and-reissue practice for a partial cancellation.

Approval: a cancellation above `compliance_settings.refund_approval_limit` or on a bill from an earlier day (after that
day's cash is closed) needs a supervisor (`billing:approve`); a requester without it leaves the request Pending for a
supervisor, who approves (it is carried out then) or rejects it with a reason.
"""
import csv
import io
import json
from datetime import date

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .security import csv_writer as safe_csv_writer
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("billcancel", __name__, url_prefix="/billing/cancellations")

LINE_BILL_TYPES = ("Services", "Consultation", "Pharmacy")
STATUSES = ["Pending", "Done", "Rejected"]
DEFAULT_LIMIT = 500


def approval_limit(db):
    r = db.execute("SELECT refund_approval_limit FROM compliance_settings WHERE id = 1").fetchone()
    return DEFAULT_LIMIT if r is None or r["refund_approval_limit"] is None else r["refund_approval_limit"]


def needs_approval(db, b, amount):
    return amount > approval_limit(db) + 0.004 or (b["bill_at"] or "")[:10] < date.today().isoformat()


def line_problem(db, b, it, ignore_id=0):
    """Why this bill line can't be cancelled on its own (None when it can)."""
    from .diagnostics import started_message, started_services
    from .insurance import active_claim_for_bill
    if b["status"] == "Cancelled":
        return "This bill is cancelled."
    if b["bill_type"] not in LINE_BILL_TYPES:
        return "Only a line of an outpatient services, consultation or pharmacy bill can be cancelled on its own."
    if it["service"] == "consultation" and b["bill_type"] == "Consultation":
        return "The consultation fee goes with the visit: cancel the encounter or the whole bill."
    if it["order_id"]:
        started = started_services(db, "o.id = ?", it["order_id"])
        if started:
            return started_message(started)
    cl = active_claim_for_bill(db, b["id"])
    if cl:
        return f"This bill is on insurance claim {cl['claim_no']} ({cl['status']}): cancel the claim first."
    if db.execute("SELECT 1 FROM bill_line_cancellations WHERE bill_item_id = ? AND status = 'Pending' AND id != ?",
                  (it["id"], ignore_id)).fetchone():
        return "A cancellation of this line is already waiting for approval."
    if db.execute("SELECT COUNT(*) FROM bill_items WHERE bill_id = ?", (b["id"],)).fetchone()[0] <= 1:
        return "This is the bill's only line: cancel the whole bill instead."
    return None


def execute(db, req, approver_id=None):
    """Carry out a cancellation request: remove the line, refund, cancel the order / return the stock, reissue the
    tax invoice. The caller commits."""
    from .billing import recalc
    from .einvoice import issue, live_invoice
    from .inventory import log_move
    b = db.execute("SELECT * FROM bills WHERE id = ?", (req["bill_id"],)).fetchone()
    it = db.execute("SELECT * FROM bill_items WHERE id = ? AND bill_id = ?", (req["bill_item_id"], b["id"])).fetchone()
    if it is None:
        raise RuleError("The line is no longer on the bill.")
    problem = line_problem(db, b, it, ignore_id=req["id"])  # checked again at approval
    if problem:
        raise RuleError(problem)
    inv = live_invoice(db, b["id"])
    if inv is not None:  # ZATCA: credit the whole invoice, reissue for the remaining lines below
        issue(db, b["id"], inv["kind"], json.loads(inv["buyer"]), doc_type="381", reason=f"Line cancelled: {req['reason']}", ref=inv)
    for d in db.execute("""SELECT d.*, s.store_id, s.item_id FROM dispense_batches d JOIN stock_batches s ON s.id = d.batch_id
                           WHERE d.bill_item_id = ?""", (it["id"],)).fetchall():
        db.execute("UPDATE stock_batches SET qty = qty + ? WHERE id = ?", (d["qty"], d["batch_id"]))
        log_move(db, d["store_id"], d["item_id"], d["batch_id"], d["qty"], "Dispense return", b["bill_no"], b["id"],
                 f"Bill line cancelled: {req['reason']}")
        db.execute("DELETE FROM dispense_batches WHERE id = ?", (d["id"],))
    db.execute("DELETE FROM bill_items WHERE id = ?", (it["id"],))
    if it["order_id"]:
        db.execute("""UPDATE service_orders SET status = 'Cancelled', bill_id = NULL, cancelled_by = ?, cancelled_at = datetime('now', 'localtime'),
                      cancel_reason = ? WHERE id = ? AND status = 'Ordered'""", (req["requested_by"], f"Bill line cancelled: {req['reason']}"[:200], it["order_id"]))
    if it["medication_id"]:
        db.execute("UPDATE medications SET bill_id = NULL, dispense_status = 'Pending' WHERE id = ?", (it["medication_id"],))
    recalc(db, b["id"])
    b = db.execute("SELECT * FROM bills WHERE id = ?", (b["id"],)).fetchone()
    refund = round(max((b["paid"] or 0) - (b["net"] or 0), 0), 2)
    from .receipts import refund_mode_problem
    prob = refund_mode_problem(db, refund, req["refund_mode"] or "Cash") if refund > 0.004 else None
    if prob:
        raise RuleError(prob)
    if refund > 0.004:
        db.execute("""INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)""",
                   (b["id"], -refund, req["refund_mode"] or "Cash", f"Refund – line cancelled ({it['description'][:60]})", g.user["id"]))
        recalc(db, b["id"])
    if inv is not None:
        issue(db, b["id"], inv["kind"], json.loads(inv["buyer"]))
    db.execute("""UPDATE bill_line_cancellations SET status = 'Done', refund_amount = ?, approved_by = ?,
                  done_at = datetime('now', 'localtime') WHERE id = ?""", (refund, approver_id, req["id"]))
    audit("cancel_line", "bill", b["id"], f"{it['description'][:80]} – {req['reason']}")
    return refund


@bp.route("/bill/<int:bid>/line", methods=("POST",))
@requires("billing", "cancel")
def cancel_line(bid):
    """Request (and, within the limit or by a supervisor, carry out) the cancellation of one bill line."""
    from .fields import lookups
    iid = request.form.get("item_id", type=int)
    db = get_db()
    b = db.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone()
    it = db.execute("SELECT * FROM bill_items WHERE id = ? AND bill_id = ?", (iid, bid)).fetchone()
    if b is None or it is None:
        abort(404)
    back = url_for("billing.view", bid=bid)
    f = request.form
    reason = f.get("reason")
    note = (f.get("note") or "").strip()[:300]
    if reason not in lookups()["bill_cancel_reason"]:
        raise RuleError("Choose the reason for cancelling the line.", back=back)
    if reason == "Other" and not note:
        raise RuleError("Describe the reason.", back=back)
    mode = f.get("refund_mode") or None
    if b["paid"] > 0 and mode not in lookups()["payment_mode"]:
        raise RuleError("Choose how the money is refunded.", back=back)
    problem = line_problem(db, b, it)
    if problem:
        raise RuleError(problem, back=back)
    rid = db.execute("""INSERT INTO bill_line_cancellations (bill_id, bill_item_id, description, qty, rate, amount, order_id,
                            medication_id, reason, note, refund_mode, status, requested_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?)""",
                     (bid, iid, it["description"], it["qty"], it["rate"], it["amount"], it["order_id"], it["medication_id"],
                      reason, note or None, mode, g.user["id"])).lastrowid
    req = db.execute("SELECT * FROM bill_line_cancellations WHERE id = ?", (rid,)).fetchone()
    if needs_approval(db, b, it["amount"]) and not can("billing", "approve"):
        audit("request_cancel_line", "bill", bid, it["description"][:80])
        db.commit()
        flash("The cancellation needs a supervisor's approval (above the limit, or a bill from an earlier day): it is waiting in "
              "Billing → Cancellations & refunds.", "info")
        return redirect(back)
    refund = execute(db, req, g.user["id"] if needs_approval(db, b, it["amount"]) else None)
    db.commit()
    flash(f"{it['description']} cancelled.", "success")
    if refund > 0:
        flash(f"Refund {refund:.2f} to the patient.", "success")
    return redirect(back)


@bp.route("/", methods=("GET", "POST"))
@requires("billing", "view")
def index():
    """Pending cancellations (supervisor approves / rejects) and the cancellations & refunds report."""
    db = get_db()
    if request.method == "POST":
        if not can("billing", "approve"):
            abort(403)
        f = request.form
        req = db.execute("SELECT * FROM bill_line_cancellations WHERE id = ? AND status = 'Pending'", (f.get("id", type=int),)).fetchone()
        back = url_for("billcancel.index")
        if req is None:
            raise RuleError("This request is no longer pending.", back=back)
        if req["requested_by"] == g.user["id"]:
            raise RuleError("Another supervisor must approve your own request.", back=back)
        if f.get("decision") == "approve":
            refund = execute(db, req, g.user["id"])
            flash(f"Cancellation approved: {req['description']}.", "success")
            if refund > 0:
                flash(f"Refund {refund:.2f} to the patient.", "success")
        elif f.get("decision") == "reject":
            why = (f.get("reject_reason") or "").strip()[:300]
            if not why:
                raise RuleError("Enter the reason for rejecting.", back=back)
            db.execute("""UPDATE bill_line_cancellations SET status = 'Rejected', reject_reason = ?, approved_by = ?,
                          done_at = datetime('now', 'localtime') WHERE id = ?""", (why, g.user["id"], req["id"]))
            audit("reject_cancel_line", "bill", req["bill_id"], why)
            flash("Cancellation rejected.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    frm = request.args.get("from") or date.today().replace(day=1).isoformat()
    to = request.args.get("to") or date.today().isoformat()
    sql = """SELECT c.*, b.bill_no, b.payer_type, p.full_name AS patient_name, p.mrn, u.full_name AS requested_by_name,
                    a.full_name AS approved_by_name FROM bill_line_cancellations c JOIN bills b ON b.id = c.bill_id
             JOIN patients p ON p.id = b.patient_id LEFT JOIN users u ON u.id = c.requested_by LEFT JOIN users a ON a.id = c.approved_by"""
    pending = db.execute(f"{sql} WHERE c.status = 'Pending' ORDER BY c.id").fetchall()
    rows = db.execute(f"{sql} WHERE c.status != 'Pending' AND date(c.requested_at) BETWEEN ? AND ? ORDER BY c.id DESC",
                      (frm, to)).fetchall()
    bill_cancels = db.execute("""SELECT b.bill_no, b.bill_type, b.cancel_reason, b.gross, p.full_name AS patient_name, p.mrn, x.at,
                                        (SELECT COALESCE(-SUM(amount), 0) FROM payments WHERE bill_id = b.id AND amount < 0) AS refunded
                                 FROM bills b JOIN patients p ON p.id = b.patient_id
                                 LEFT JOIN (SELECT entity_id, MAX(at) AS at FROM audit_log WHERE entity = 'bill' AND action = 'cancel'
                                            GROUP BY entity_id) x ON x.entity_id = b.id
                                 WHERE b.status = 'Cancelled' AND date(COALESCE(x.at, b.bill_at)) BETWEEN ? AND ?
                                 ORDER BY b.id DESC LIMIT 500""", (frm, to)).fetchall()
    if request.args.get("format") == "csv":
        buf = io.StringIO()
        w = safe_csv_writer(buf)
        w.writerow(["Kind", "Bill", "MRN", "Patient", "Line", "Amount", "Refund", "Reason", "Status", "Requested by", "Approved by", "Date"])
        for r in rows:
            w.writerow(["Line", r["bill_no"], r["mrn"], r["patient_name"], r["description"], r["amount"], r["refund_amount"] or 0,
                        r["reason"] + (f" – {r['note']}" if r["note"] else ""), r["status"], r["requested_by_name"] or "",
                        r["approved_by_name"] or "", (r["done_at"] or r["requested_at"])[:16]])
        for r in bill_cancels:
            w.writerow(["Whole bill", r["bill_no"], r["mrn"], r["patient_name"], r["bill_type"], r["gross"], r["refunded"],
                        r["cancel_reason"] or "", "Cancelled", "", "", (r["at"] or "")[:16]])
        audit("export", "bill_cancellations", None)
        db.commit()
        return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=cancellations.csv"})
    totals = {"lines": round(sum(r["amount"] for r in rows if r["status"] == "Done"), 2),
              "refunds": round(sum(r["refund_amount"] or 0 for r in rows if r["status"] == "Done") + sum(r["refunded"] or 0 for r in bill_cancels), 2)}
    reasons = {}
    for r in rows:
        if r["status"] == "Done":
            reasons[r["reason"]] = reasons.get(r["reason"], 0) + 1
    return render_template("billing/cancellations.html", pending=pending, rows=rows, bill_cancels=bill_cancels, frm=frm, to=to,
                           totals=totals, reasons=sorted(reasons.items(), key=lambda x: -x[1]), limit=approval_limit(db))


@bp.route("/limit", methods=("POST",))
@requires("billing", "approve")
def set_limit():
    db = get_db()
    v = request.form.get("limit", type=float)
    if v is None or v < 0:
        raise RuleError("Enter the approval limit (0 or more).", back=url_for("billcancel.index"))
    db.execute("UPDATE compliance_settings SET refund_approval_limit = ? WHERE id = 1", (v,))
    audit("update", "compliance_settings", 1, f"refund_approval_limit={v}")
    db.commit()
    flash("Approval limit saved.", "success")
    return redirect(url_for("billcancel.index"))
