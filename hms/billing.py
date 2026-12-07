"""Front Office → Billing: bills (invoices) and payments.

A bill is generated with every encounter, with the doctor's consultation fee as its first line.
Payments are recorded against it (status Unpaid → Partly paid → Paid). Cancelling a bill that
has money on it records the refund. Cancelling an encounter cancels its bill (only once any
money collected has been refunded)."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("billing", __name__, url_prefix="/billing")

STATUSES = ["Unpaid", "Partly paid", "Paid", "Cancelled"]


def next_bill_no(db, year=None):
    prefix = f"INV{year or date.today().year}"
    row = db.execute("SELECT bill_no FROM bills WHERE bill_no LIKE ? ORDER BY bill_no DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    seq = int(row["bill_no"][len(prefix):]) + 1 if row else 1
    return f"{prefix}{seq:06d}"


def consultation_line(db, e):
    d = db.execute("SELECT full_name, consultation_fee FROM doctors WHERE id = ?", (e["doctor_id"],)).fetchone()
    kind = "Emergency consultation" if e["encounter_type"] == "ER" else "Consultation"
    return f"{kind} – {d['full_name']} ({e['visit_type']} visit)", float(d["consultation_fee"] or 0)


def recalc(db, bid):
    """Totals and status from the bill's items and payments."""
    b = db.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone()
    gross = db.execute("SELECT COALESCE(SUM(amount), 0) FROM bill_items WHERE bill_id = ?", (bid,)).fetchone()[0]
    paid = db.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ?", (bid,)).fetchone()[0]
    net = max(round(gross - b["discount"], 2), 0)
    if b["status"] == "Cancelled":
        status = "Cancelled"
    elif paid >= net - 0.005:
        status = "Paid"
    else:
        status = "Partly paid" if paid > 0 else "Unpaid"
    db.execute("UPDATE bills SET gross = ?, net = ?, paid = ?, status = ? WHERE id = ?",
               (round(gross, 2), net, round(paid, 2), status, bid))


def create_for_encounter(db, eid):
    """The encounter's bill, with the consultation fee. Returns the bill id."""
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
    bid = db.execute(
        """INSERT INTO bills (bill_no, patient_id, encounter_id, payer_type, insurance_id, created_by)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (next_bill_no(db), e["patient_id"], eid, e["payer_type"], e["insurance_id"],
         g.user["id"] if g.get("user") else None)).lastrowid
    desc, fee = consultation_line(db, e)
    db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount)
                  VALUES (?, 'consultation', ?, 1, ?, ?)""", (bid, desc, fee, fee))
    recalc(db, bid)
    audit("create", "bill", bid)
    return bid


def encounter_bill(db, eid):
    return db.execute("SELECT * FROM bills WHERE encounter_id = ? ORDER BY id DESC LIMIT 1", (eid,)).fetchone()


def encounter_changed(db, eid):
    """After an encounter is edited: an untouched bill follows the new doctor, visit type and payer."""
    b = encounter_bill(db, eid)
    if b is None or b["status"] == "Cancelled":
        return
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
    db.execute("UPDATE bills SET payer_type = ?, insurance_id = ? WHERE id = ?",
               (e["payer_type"], e["insurance_id"], b["id"]))
    if not db.execute("SELECT 1 FROM payments WHERE bill_id = ?", (b["id"],)).fetchone():
        desc, fee = consultation_line(db, e)
        db.execute("""UPDATE bill_items SET description = ?, rate = ?, amount = qty * ?
                      WHERE bill_id = ? AND service = 'consultation'""", (desc, fee, fee, b["id"]))
        recalc(db, b["id"])


def cancel(db, b, reason, refund_mode=None):
    """Cancel a bill; money already collected is refunded (a negative payment)."""
    if b["paid"] > 0:
        db.execute("""INSERT INTO payments (bill_id, amount, mode, reference, received_by)
                      VALUES (?, ?, ?, 'Refund on cancellation', ?)""",
                   (b["id"], -b["paid"], refund_mode or "Cash", g.user["id"]))
    db.execute("UPDATE bills SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, b["id"]))
    recalc(db, b["id"])
    audit("cancel", "bill", b["id"])
    cancel_orders(db, "bill_id = ?", b["id"], f"Bill {b['bill_no']} cancelled: {reason}")


def cancel_orders(db, where, value, reason):
    """Service orders still to be done are cancelled with their bill or encounter."""
    db.execute(f"""UPDATE service_orders SET status = 'Cancelled', cancelled_by = ?,
                   cancelled_at = datetime('now', 'localtime'), cancel_reason = ?
                   WHERE {where} AND status = 'Ordered'""", (g.user["id"] if g.get("user") else None, reason[:200], value))


def get_bill(bid):
    b = get_db().execute(
        """SELECT b.*, p.full_name AS patient_name, p.mrn, p.phone, p.date_of_birth, p.gender,
                  e.encounter_no, e.token_no, e.doctor_id, d.full_name AS doctor_name, u.full_name AS created_by_name,
                  i.ins_company, i.ins_policy_number
           FROM bills b JOIN patients p ON p.id = b.patient_id
           LEFT JOIN encounters e ON e.id = b.encounter_id LEFT JOIN doctors d ON d.id = e.doctor_id
           LEFT JOIN users u ON u.id = b.created_by LEFT JOIN patient_insurance i ON i.id = b.insurance_id
           WHERE b.id = ? AND p.deleted = 0""", (bid,)).fetchone()
    if b is None:
        abort(404)
    return b


def bill_lines(bid):
    db = get_db()
    items = db.execute("SELECT * FROM bill_items WHERE bill_id = ? ORDER BY id", (bid,)).fetchall()
    pays = db.execute("""SELECT py.*, u.full_name AS received_by_name FROM payments py
                         LEFT JOIN users u ON u.id = py.received_by WHERE bill_id = ? ORDER BY py.id""",
                      (bid,)).fetchall()
    return items, pays


@bp.route("/")
@requires("billing", "view")
def index():
    day = request.args.get("date", date.today().isoformat())
    status = request.args.get("status", "")
    q = request.args.get("q", "").strip()
    where, params = ["p.deleted = 0"], []
    if q:
        where.append("(b.bill_no LIKE ? OR p.mrn LIKE ? OR p.full_name LIKE ? OR e.encounter_no LIKE ?)")
        params += [f"%{q}%"] * 4
    else:
        where.append("date(b.bill_at) = ?")
        params.append(day)
    if status in STATUSES:
        where.append("b.status = ?")
        params.append(status)
    rows = get_db().execute(
        f"""SELECT b.*, p.full_name AS patient_name, p.mrn, e.encounter_no, e.token_no
            FROM bills b JOIN patients p ON p.id = b.patient_id LEFT JOIN encounters e ON e.id = b.encounter_id
            WHERE {' AND '.join(where)} ORDER BY b.bill_at DESC LIMIT 300""", params).fetchall()
    live = [r for r in rows if r["status"] != "Cancelled"]
    totals = {"net": sum(r["net"] for r in live), "paid": sum(r["paid"] for r in live),
              "due": sum(r["net"] - r["paid"] for r in live)}
    return render_template("billing/index.html", rows=rows, day=day, status=status, q=q,
                           statuses=STATUSES, totals=totals)


@bp.route("/<int:bid>")
@requires("billing", "view")
def view(bid):
    from .fields import lookups
    b = get_bill(bid)
    items, pays = bill_lines(bid)
    return render_template("billing/view.html", b=b, items=items, pays=pays, modes=lookups()["payment_mode"],
                           balance=round(b["net"] - b["paid"], 2))


@bp.route("/<int:bid>/pay", methods=("POST",))
@requires("billing", "edit")
def pay(bid):
    from .fields import lookups
    b = get_bill(bid)
    balance = round(b["net"] - b["paid"], 2)
    amount = request.form.get("amount", type=float)
    mode = request.form.get("mode", "")
    if b["status"] == "Cancelled":
        flash("This bill is cancelled.", "error")
    elif not amount or amount <= 0:
        flash("Enter the amount received.", "error")
    elif amount > balance + 0.005:
        flash(f"The amount is more than the balance ({balance:.2f}).", "error")
    elif mode not in lookups()["payment_mode"]:
        flash("Choose the payment mode.", "error")
    else:
        db = get_db()
        db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)",
                   (bid, round(amount, 2), mode, request.form.get("reference", "").strip()[:100] or None,
                    g.user["id"]))
        recalc(db, bid)
        audit("payment", "bill", bid)
        db.commit()
        flash(f"Payment of {amount:.2f} recorded.", "success")
    return redirect(url_for("billing.view", bid=bid))


@bp.route("/<int:bid>/discount", methods=("POST",))
@requires("billing", "edit")
def discount(bid):
    b = get_bill(bid)
    value = request.form.get("discount", type=float)
    if b["status"] == "Cancelled":
        flash("This bill is cancelled.", "error")
    elif value is None or value < 0 or value > b["gross"]:
        flash("The discount must be between 0 and the bill total.", "error")
    elif b["gross"] - value < b["paid"] - 0.005:
        flash("The discount would make the bill less than what's already paid.", "error")
    else:
        db = get_db()
        db.execute("UPDATE bills SET discount = ? WHERE id = ?", (round(value, 2), bid))
        recalc(db, bid)
        audit("discount", "bill", bid)
        db.commit()
        flash("Discount applied.", "success")
    return redirect(url_for("billing.view", bid=bid))


@bp.route("/<int:bid>/cancel", methods=("POST",))
@requires("billing", "cancel")
def cancel_view(bid):
    from .fields import lookups
    b = get_bill(bid)
    reason = request.form.get("reason", "").strip()[:200]
    mode = request.form.get("refund_mode") or None
    if b["status"] == "Cancelled":
        flash("This bill is already cancelled.", "error")
    elif not reason:
        flash("Give a reason for cancelling the bill.", "error")
    elif b["paid"] > 0 and mode not in lookups()["payment_mode"]:
        flash("Choose how the money is refunded.", "error")
    else:
        db = get_db()
        cancel(db, b, reason, mode)
        db.commit()
        flash(f"Bill {b['bill_no']} cancelled." + (f" Refund {b['paid']:.2f} to the patient." if b["paid"] > 0 else ""),
              "success")
    return redirect(url_for("billing.view", bid=bid))


@bp.route("/<int:bid>/print")
@requires("billing", "print")
def print_bill(bid):
    b = get_bill(bid)
    items, pays = bill_lines(bid)
    audit("print", "bill", bid)
    get_db().commit()
    return render_template("billing/print.html", b=b, items=items, pays=pays)
