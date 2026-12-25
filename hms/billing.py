"""Front Office → Billing: bills (invoices) and payments.

Bill types:
- *Consultation* – generated with every encounter, with the doctor's consultation fee.
- *Services* – made by the front office from the services the doctor ordered in the EMR
  (Billing → New invoice: pick the patient, tick the unbilled services). INV numbers, like
  consultation bills.
- *Pharmacy* – made in Pharmacy → OP Panel for dispensed medicines (PHM numbers).
- *IVF* – a treatment cycle's package charges (IVB numbers, `ivf_billing.py`).
- *Dialysis* – one haemodialysis session with its sections (DLB numbers, `dialysis_billing.py`).

Payments are recorded against a bill (status Unpaid → Partly paid → Paid). Cancelling a bill that
has money on it records the refund; its services and medicines go back to "to be billed".
Cancelling an encounter cancels its bills (only once any money collected has been refunded)."""
from datetime import date

from .db import finite_float
from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from . import price_lists
from .diagnostics import next_no, started_message, started_services
from .holds import saves_for
from .modules import requires

bp = Blueprint("billing", __name__, url_prefix="/billing")

STATUSES = ["Unpaid", "Partly paid", "Paid", "Cancelled"]
BILL_TYPES = ["Consultation", "Services", "Pharmacy", "IP", "IVF", "Dialysis", "Ambulance"]
PAYMENT_CHANNELS = ("mada", "Apple Pay", "STC Pay")


BILL_SERIES = {"Consultation": "bill", "Services": "bill", "Pharmacy": "bill_pharmacy", "IP": "bill_ip", "IVF": "bill_ivf",
               "Dialysis": "bill_dialysis", "Ambulance": "bill_ambulance"}


def next_bill_no(db, bill_type="Consultation"):
    from .numbering import take
    return take(db, BILL_SERIES[bill_type])


def consultation_line(db, e):
    """Description and fee of the visit's consultation: the payer price list for the encounter type, else the
    doctor's fee for the encounter type (Master → Encounter Types), else the doctor's consultation fee."""
    d = db.execute("SELECT full_name, consultation_fee FROM doctors WHERE id = ?", (e["doctor_id"],)).fetchone()
    pl = price_lists.for_encounter(db, e)
    if e["encounter_type_id"]:
        fee = price_lists.consultation_fee(db, pl, e["encounter_type_id"])
        if fee is not None:
            return f"Consultation ({e['encounter_type_name']}) – {d['full_name']}", float(fee)
        f = db.execute("SELECT fee FROM doctor_fees WHERE doctor_id = ? AND encounter_type_id = ?",
                       (e["doctor_id"], e["encounter_type_id"])).fetchone()
        if f is not None:
            return f"Consultation ({e['encounter_type_name']}) – {d['full_name']}", float(f["fee"] or 0)
    kind = "Emergency consultation" if e["encounter_type"] == "ER" else "Consultation"
    return f"{kind} – {d['full_name']} ({e['visit_type']} visit)", float(d["consultation_fee"] or 0)


def consultation_code(db, e):
    """(code_system, item_code) snapshotted from the encounter type's SBS code, if set."""
    if e["encounter_type_id"]:
        r = db.execute("SELECT sbs_code FROM encounter_types WHERE id = ?", (e["encounter_type_id"],)).fetchone()
        if r and r["sbs_code"]:
            return "SBS", r["sbs_code"]
    return None, None


def recalc(db, bid):
    """Totals and status from the bill's items and payments."""
    b = db.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone()
    db.must_hold("patient", ("patients", b["patient_id"]))
    gross = db.execute("SELECT COALESCE(SUM(amount), 0) FROM bill_items WHERE bill_id = ?", (bid,)).fetchone()[0]
    paid = db.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ?", (bid,)).fetchone()[0]
    net = max(round(gross - b["discount"], 2), 0)
    from .einvoice import check_locked
    check_locked(db, b, round(gross, 2), net)  # a tax invoice fixes the bill's amounts (ZATCA)
    if b["status"] == "Cancelled":
        status = "Cancelled"
    elif paid >= net - 0.005:
        status = "Paid"
    else:
        status = "Partly paid" if paid > 0 else "Unpaid"
    db.execute("UPDATE bills SET gross = ?, net = ?, paid = ?, status = ? WHERE id = ?",
               (round(gross, 2), net, round(paid, 2), status, bid))
    if g.get("user"):  # CS: payments / refunds the signed-in user recorded go on their open cashier shift
        sh = db.execute("SELECT id FROM cashier_shifts WHERE user_id = ? AND status IN ('Open', 'Returned') ORDER BY id DESC LIMIT 1",
                        (g.user["id"],)).fetchone()
        if sh:
            db.execute("""UPDATE payments SET shift_id = ? WHERE bill_id = ? AND shift_id IS NULL AND received_by = ?
                          AND payer = 'Patient'""", (sh["id"], bid, g.user["id"]))
    if b["payer_type"] == "Corporate" and not b["corporate_id"] and b["encounter_id"]:  # FA3: the visit's company
        db.execute("UPDATE bills SET corporate_id = (SELECT corporate_id FROM encounters WHERE id = ?) WHERE id = ?",
                   (b["encounter_id"], bid))
    from .receipts import number_payments
    number_payments(db, bid)  # FA1: receipt (RCT…) / refund voucher (RFV…) numbers
    if b["payer_type"] == "Insurance" or b["patient_share"]:
        from .contracts import apply_share
        apply_share(db, bid)  # PS: the patient's co-payment (fail open: no contract rule = no share)


def create_for_encounter(db, eid):
    """The encounter's bill, with the consultation fee. Returns the bill id."""
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
    pl = price_lists.for_encounter(db, e)
    bid = db.execute(
        """INSERT INTO bills (bill_no, patient_id, encounter_id, payer_type, insurance_id, created_by, price_list_id)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (next_bill_no(db), e["patient_id"], eid, e["payer_type"], e["insurance_id"],
         g.user["id"] if g.get("user") else None, pl["id"] if pl else None)).lastrowid
    desc, fee = consultation_line(db, e)
    cs, ic = consultation_code(db, e)
    db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, code_system, item_code)
                  VALUES (?, 'consultation', ?, 1, ?, ?, ?, ?)""", (bid, desc, fee, fee, cs, ic))
    recalc(db, bid)
    audit("create", "bill", bid)
    return bid


def encounter_bill(db, eid):
    """The encounter's consultation bill (made at check-in)."""
    return db.execute("""SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Consultation'
                         ORDER BY id DESC LIMIT 1""", (eid,)).fetchone()


def encounter_changed(db, eid):
    """After an encounter is edited: an untouched bill follows the new doctor, visit type and payer."""
    b = encounter_bill(db, eid)
    if b is None or b["status"] == "Cancelled":
        return
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
    pl = price_lists.for_encounter(db, e, b["bill_at"])
    db.execute("UPDATE bills SET payer_type = ?, insurance_id = ?, price_list_id = ? WHERE id = ?",
               (e["payer_type"], e["insurance_id"], pl["id"] if pl else None, b["id"]))
    if not db.execute("SELECT 1 FROM payments WHERE bill_id = ?", (b["id"],)).fetchone():
        desc, fee = consultation_line(db, e)
        cs, ic = consultation_code(db, e)
        db.execute("""UPDATE bill_items SET description = ?, rate = ?, amount = qty * ?,
                                            code_system = ?, item_code = ?
                      WHERE bill_id = ? AND service = 'consultation'""", (desc, fee, fee, cs, ic, b["id"]))
        recalc(db, b["id"])


def cancel(db, b, reason, refund_mode=None):
    """Cancel a bill; money already collected is refunded (a negative payment). An issued tax invoice gets its
    credit note first (ZATCA)."""
    from .einvoice import credit_on_cancel
    credit_on_cancel(db, b, reason)
    adv = db.execute("SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ? AND mode = 'Advance'", (b["id"],)).fetchone()[0]
    if adv > 0.004:  # FA2: the part paid from the patient's advance goes back to the advance balance
        pay = db.execute("""INSERT INTO payments (bill_id, amount, mode, reference, received_by)
                            VALUES (?, ?, 'Advance', 'Returned to the patient advance', ?)""", (b["id"], -adv, g.user["id"])).lastrowid
        db.execute("INSERT INTO advance_allocations (patient_id, bill_id, payment_id, amount, created_by) VALUES (?, ?, ?, ?, ?)",
                   (b["patient_id"], b["id"], pay, -adv, g.user["id"]))
    if b["paid"] - adv > 0.004:
        db.execute("""INSERT INTO payments (bill_id, amount, mode, reference, received_by)
                      VALUES (?, ?, ?, 'Refund on cancellation', ?)""",
                   (b["id"], -(b["paid"] - adv), refund_mode or "Cash", g.user["id"]))
    db.execute("UPDATE bills SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, b["id"]))
    recalc(db, b["id"])
    audit("cancel", "bill", b["id"])
    from .corporate import refresh_statement, statements_of_bill
    for sid in statements_of_bill(db, b["id"]):  # a corporate statement no longer counts the cancelled bill
        refresh_statement(db, sid)
    # its services and medicines can be billed again
    db.execute("UPDATE service_orders SET bill_id = NULL WHERE bill_id = ? AND status = 'Ordered'", (b["id"],))
    db.execute("UPDATE medications SET bill_id = NULL, dispense_status = 'Pending' WHERE bill_id = ?", (b["id"],))
    # medicines issued from stock go back into the batches they came from
    from .inventory import log_move
    for d in db.execute("""SELECT d.*, s.store_id, s.item_id FROM dispense_batches d JOIN bill_items i ON i.id = d.bill_item_id
                           JOIN stock_batches s ON s.id = d.batch_id WHERE i.bill_id = ?""", (b["id"],)).fetchall():
        db.execute("UPDATE stock_batches SET qty = qty + ? WHERE id = ?", (d["qty"], d["batch_id"]))
        log_move(db, d["store_id"], d["item_id"], d["batch_id"], d["qty"], "Dispense return", b["bill_no"], b["id"],
                 "Pharmacy invoice cancelled")
        # SFDA RSD: a dispense that was queued gets its matching return event
        db.execute("""INSERT INTO rsd_events (bill_item_id, item_id, gtin, batch_no, expiry_date, event, qty, status)
                      SELECT r.bill_item_id, r.item_id, r.gtin, r.batch_no, r.expiry_date, 'Return', ?, r.status
                      FROM rsd_events r JOIN stock_batches sb ON sb.id = ? WHERE r.bill_item_id = ? AND r.event = 'Dispense'
                      AND r.batch_no IS NOT DISTINCT FROM sb.batch_no ORDER BY r.id LIMIT 1""", (d["qty"], d["batch_id"], d["bill_item_id"]))
        db.execute("DELETE FROM dispense_batches WHERE id = ?", (d["id"],))
    # an operation charged on this bill goes back to "to charge" (OT Charges); its implants were returned above
    for ch in db.execute("SELECT id, request_id FROM ot_charges WHERE bill_id = ?", (b["id"],)).fetchall():
        db.execute("DELETE FROM ot_charge_items WHERE request_id = ?", (ch["request_id"],))
        db.execute("DELETE FROM ot_charges WHERE id = ?", (ch["id"],))
        audit("ot_charge_released", "ot_request", ch["request_id"])


def cancel_orders(db, where, value, reason):
    """Service orders still to be done are cancelled with their bill or encounter."""
    db.execute(f"""UPDATE service_orders SET status = 'Cancelled', cancelled_by = ?,
                   cancelled_at = datetime('now', 'localtime'), cancel_reason = ?
                   WHERE {where} AND status = 'Ordered'""", (g.user["id"] if g.get("user") else None, reason[:200], value))


def new_bill(db, patient_id, e, bill_type):
    """An empty bill of the given type for the patient (and encounter, if any), recording the payer's price list in
    force today (`price_lists.resolve`). Returns its id."""
    pl = price_lists.for_encounter(db, e)
    return db.execute(
        """INSERT INTO bills (bill_no, patient_id, encounter_id, payer_type, insurance_id, created_by, bill_type, price_list_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (next_bill_no(db, bill_type=bill_type), patient_id, e["id"] if e else None, e["payer_type"] if e else None,
         e["insurance_id"] if e else None, g.user["id"], bill_type, pl["id"] if pl else None)).lastrowid


def bill_order(db, bid, oid):
    """Put an ordered service on the bill at its snapshot rate / amount and mark the order billed."""
    o = db.execute("SELECT o.*, s.sbs_code FROM service_orders o LEFT JOIN services s ON s.id = o.service_id "
                   "WHERE o.id = ?", (oid,)).fetchone()
    db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id, code_system, item_code)
                  VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?)""",
               (bid, f"{o['category_name']} – {o['service_name']} ({o['service_code']})", o["qty"], o["rate"],
                o["amount"], oid, "SBS" if o["sbs_code"] else None, o["sbs_code"]))
    db.execute("UPDATE service_orders SET bill_id = ? WHERE id = ?", (bid, oid))


def get_bill(bid):
    b = get_db().execute(
        """SELECT b.*, p.full_name AS patient_name, p.mrn, p.phone, p.date_of_birth, p.gender,
                  e.encounter_no, e.token_no, e.doctor_id, d.full_name AS doctor_name, u.full_name AS created_by_name,
                  i.ins_company, i.ins_policy_number, pl.name AS price_list
           FROM bills b JOIN patients p ON p.id = b.patient_id LEFT JOIN price_lists pl ON pl.id = b.price_list_id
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
    btype = request.args.get("type", "")
    if btype in BILL_TYPES:
        where.append("b.bill_type = ?")
        params.append(btype)
    rows = get_db().execute(
        f"""SELECT b.*, p.full_name AS patient_name, p.mrn, e.encounter_no, e.token_no
            FROM bills b JOIN patients p ON p.id = b.patient_id LEFT JOIN encounters e ON e.id = b.encounter_id
            WHERE {' AND '.join(where)} ORDER BY b.bill_at DESC LIMIT 300""", params).fetchall()
    live = [r for r in rows if r["status"] != "Cancelled"]
    totals = {"net": sum(r["net"] for r in live), "paid": sum(r["paid"] for r in live),
              "due": sum(r["net"] - r["paid"] for r in live)}
    unbilled = get_db().execute(f"SELECT COUNT(DISTINCT o.patient_id) FROM ({UNBILLED_SQL}) o").fetchone()[0]
    return render_template("billing/index.html", rows=rows, day=day, status=status, q=q, btype=btype,
                           statuses=STATUSES, bill_types=BILL_TYPES, totals=totals, unbilled=unbilled)


UNBILLED_SQL = """SELECT o.*, e.encounter_no, e.encounter_at, e.payer_type, e.status AS enc_status,
                         d.full_name AS doctor_name, u.full_name AS ordered_by_name, dep.name AS department,
                         s.sbs_code AS sbs_code
                  FROM service_orders o JOIN encounters e ON e.id = o.encounter_id
                  JOIN doctors d ON d.id = e.doctor_id LEFT JOIN services s ON s.id = o.service_id
                  LEFT JOIN users u ON u.id = o.ordered_by LEFT JOIN departments dep ON dep.id = o.department_id
                  LEFT JOIN bills b ON b.id = o.bill_id
                  WHERE o.status = 'Ordered' AND (o.bill_id IS NULL OR b.status = 'Cancelled')
                    AND e.status != 'Cancelled'"""


def unbilled_orders(db, pid):
    return db.execute(f"{UNBILLED_SQL} AND o.patient_id = ? ORDER BY e.encounter_at DESC, o.order_no, o.id",
                      (pid,)).fetchall()


@bp.route("/new", methods=("GET", "POST"))
@saves_for("patient", ids=lambda: [request.values.get("pid", type=int)])
@requires("billing", "create")
def new():
    """New invoice for ordered services: pick the patient, tick the unbilled services, save.
    One invoice per encounter (each encounter has its own payer)."""
    db = get_db()
    pid = request.values.get("pid", type=int)
    q = request.args.get("q", "").strip()
    patient = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None
    if pid and patient is None:
        abort(404)
    if request.method == "POST" and patient is not None:
        from .contracts import HELD, bill_as_cash, create_order_preauth
        chosen = {int(x) for x in request.form.getlist("order_id") if x.isdigit()}
        rows = [o for o in unbilled_orders(db, pid) if o["id"] in chosen]
        action = request.form.get("action") or "bill"
        held = [o for o in rows if o["payer_type"] == "Insurance" and o["approval_status"] in HELD]
        if not chosen:
            flash("Tick the services to bill.", "error")
        elif len(rows) != len(chosen):
            flash("Some services were billed or cancelled meanwhile; check the list again.", "error")
        elif action in ("request_approval", "cash"):
            if len(held) != len(rows):
                flash("Tick only services waiting for the insurer's approval or not covered.", "error")
            elif action == "request_approval" and any(o["approval_status"] not in ("Required", "Rejected") for o in rows):
                flash("Approval is requested only for services that need it and are not requested yet.", "error")
            else:
                for eid in dict.fromkeys(o["encounter_id"] for o in rows):
                    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
                    mine = [o for o in rows if o["encounter_id"] == eid]
                    if action == "cash":
                        bill_as_cash(db, e, mine, g.user["id"])
                    else:
                        create_order_preauth(db, e, mine, g.user["id"])
                db.commit()
                flash("Billed to the patient as cash." if action == "cash" else
                      "Pre-authorisation prepared: submit it to the insurer from Insurance → Pre-authorisation.", "success")
                return redirect(url_for("billing.new", pid=pid))
        elif held:
            flash(f"{held[0]['service_name']} needs the insurer's approval (or is not covered): request approval or bill it to the patient.", "error")
        else:
            made = []
            for eid in dict.fromkeys(o["encounter_id"] for o in rows):
                e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
                bid = new_bill(db, pid, e, "Services")
                for o in (o for o in rows if o["encounter_id"] == eid):
                    sbs = o["sbs_code"]
                    db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id, code_system, item_code)
                                  VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?)""",
                               (bid, f"{o['category_name']} – {o['service_name']} ({o['service_code']})",
                                o["qty"], o["rate"], o["amount"], o["id"], "SBS" if sbs else None, sbs))
                    db.execute("UPDATE service_orders SET bill_id = ? WHERE id = ?", (bid, o["id"]))
                recalc(db, bid)
                audit("create", "bill", bid)
                made.append(bid)
            db.commit()
            nos = [db.execute("SELECT bill_no FROM bills WHERE id = ?", (b,)).fetchone()[0] for b in made]
            flash(f"Invoice{'s' if len(nos) > 1 else ''} {', '.join(nos)} created for {len(rows)} "
                  f"service{'s' if len(rows) != 1 else ''}.", "success")
            return redirect(url_for("billing.view", bid=made[0]))
    patients, orders = [], []
    if patient is not None:
        orders = unbilled_orders(db, pid)
    else:
        where, params = "", []
        if q:
            where = "AND (p.mrn LIKE ? OR p.full_name LIKE ? OR p.phone LIKE ?)"
            params = [f"%{q}%"] * 3
        patients = db.execute(
            f"""SELECT p.id, p.full_name, p.mrn, p.phone, p.gender, p.date_of_birth, COUNT(o.id) AS n,
                       COALESCE(SUM(o.amount), 0) AS total, MAX(o.ordered_at) AS last_at
                FROM patients p JOIN ({UNBILLED_SQL}) o ON o.patient_id = p.id
                WHERE p.deleted = 0 {where}
                GROUP BY p.id ORDER BY last_at DESC LIMIT 100""", params).fetchall()
    return render_template("billing/new.html", patient=patient, orders=orders, patients=patients, q=q)


@bp.route("/<int:bid>")
@requires("billing", "view")
def view(bid):
    return view_page(get_bill(bid), "billing", "billing")


def pay_bill(b, back):
    from .cashier import collect_problem
    from .fields import lookups
    bid = b["id"]
    balance = round(b["net"] - b["paid"], 2)
    amount = request.form.get("amount", type=finite_float)
    mode = request.form.get("mode", "")
    if b["status"] == "Cancelled":
        flash("This bill is cancelled.", "error")
    elif not amount or amount <= 0:
        flash("Enter the amount received.", "error")
    elif amount > balance + 0.005:
        flash(f"The amount is more than the balance ({balance:.2f}).", "error")
    elif mode not in lookups()["payment_mode"]:
        flash("Choose the payment mode.", "error")
    elif collect_problem(get_db()):
        flash(collect_problem(get_db()), "error")
    else:
        db = get_db()
        pay_id = db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)",
                            (bid, round(amount, 2), mode, request.form.get("reference", "").strip()[:100] or None,
                             g.user["id"])).lastrowid
        recalc(db, bid)
        # the bill's pending payment links close once nothing is left to pay (a part payment leaves them open)
        left = db.execute("SELECT net - paid FROM bills WHERE id = ?", (bid,)).fetchone()[0]
        if left <= 0.005:
            db.execute("""UPDATE payment_links SET status = 'Paid', paid_at = datetime('now', 'localtime'), payment_id = ?
                          WHERE bill_id = ? AND status = 'Pending'""", (pay_id, bid))
        audit("payment", "bill", bid)
        db.commit()
        flash(f"Payment of {amount:.2f} recorded.", "success")
    return redirect(back)


def discount_bill(b, back):
    from .receipts import discount_problem
    bid = b["id"]
    value = request.form.get("discount", type=finite_float)
    if b["status"] == "Cancelled":
        flash("This bill is cancelled.", "error")
    elif value is None or value < 0 or value > b["gross"]:
        flash("The discount must be between 0 and the bill total.", "error")
    elif b["gross"] - value < b["paid"] - 0.005:
        flash("The discount would make the bill less than what's already paid.", "error")
    elif value > (b["discount"] or 0) + 0.004 and not request.form.get("discount_reason", "").strip():
        flash("Enter the reason for the discount.", "error")
    elif discount_problem(get_db(), b, value):
        flash(discount_problem(get_db(), b, value), "error")
    else:
        db = get_db()
        db.execute("UPDATE bills SET discount = ?, discount_reason = COALESCE(?, discount_reason) WHERE id = ?",
                   (round(value, 2), request.form.get("discount_reason", "").strip()[:200] or None, bid))
        recalc(db, bid)
        audit("discount", "bill", bid)
        db.commit()
        flash("Discount applied.", "success")
    return redirect(back)


def cancel_bill_view(b, back):
    from .fields import lookups
    from .receipts import refund_mode_problem
    reason = request.form.get("reason", "").strip()[:200]
    mode = request.form.get("refund_mode") or None
    if b["status"] == "Cancelled":
        flash("This bill is already cancelled.", "error")
    elif b["bill_type"] == "IP":
        flash("This is an inpatient account: it is settled in IP Billing (or ends when ADT cancels the admission).", "error")
    elif not reason:
        flash("Give a reason for cancelling the bill.", "error")
    elif b["paid"] > 0 and mode not in lookups()["payment_mode"]:
        flash("Choose how the money is refunded.", "error")
    elif b["paid"] > 0 and refund_mode_problem(get_db(), b["paid"], mode):
        flash(refund_mode_problem(get_db(), b["paid"], mode), "error")
    elif started_services(get_db(), "o.bill_id = ?", b["id"]):
        flash(started_message(started_services(get_db(), "o.bill_id = ?", b["id"])), "error")
    else:
        db = get_db()
        from .insurance import active_claim_for_bill
        cl = active_claim_for_bill(db, b["id"])
        if cl:
            flash(f"This bill is on insurance claim {cl['claim_no']} ({cl['status']}): cancel the claim first.", "error")
            return redirect(back)
        from .corporate import cancel_problem
        prob = cancel_problem(db, b["id"])
        if prob:
            flash(prob, "error")
            return redirect(back)
        cancel(db, b, reason, mode)
        if b["bill_type"] == "IVF":
            from .ivf_billing import release
            release(db, b["id"])
        db.commit()
        flash(f"Bill {b['bill_no']} cancelled." + (f" Refund {b['paid']:.2f} to the patient." if b["paid"] > 0 else "") +
              (" Its services can be billed again." if b["bill_type"] == "Services" else "") +
              (" Its medicines are back to pending." if b["bill_type"] == "Pharmacy" else "") +
              (" Its IVF package charges go on a new bill at the next cycle step." if b["bill_type"] == "IVF" else ""),
              "success")
    return redirect(back)


def view_page(b, ep, menu):
    from .fields import lookups
    items, pays = bill_lines(b["id"])
    links = get_db().execute("""SELECT l.*, u.full_name AS by_name FROM payment_links l
                                LEFT JOIN users u ON u.id = l.created_by
                                WHERE l.bill_id = ? ORDER BY l.id DESC""", (b["id"],)).fetchall()
    return render_template("billing/view.html", b=b, items=items, pays=pays, modes=lookups()["payment_mode"],
                           cancel_reasons=lookups()["bill_cancel_reason"], links=links, channels=PAYMENT_CHANNELS,
                           balance=round(b["net"] - b["paid"], 2), ep=ep, menu=menu)


def print_page(b):
    items, pays = bill_lines(b["id"])
    audit("print", "bill", b["id"])
    get_db().commit()
    return render_template("billing/print.html", b=b, items=items, pays=pays)


@bp.route("/<int:bid>/pay", methods=("POST",))
@saves_for("bill")
@requires("billing", "edit")
def pay(bid):
    return pay_bill(get_bill(bid), url_for("billing.view", bid=bid))


@bp.route("/<int:bid>/discount", methods=("POST",))
@saves_for("bill")
@requires("billing", "edit")
def discount(bid):
    return discount_bill(get_bill(bid), url_for("billing.view", bid=bid))


@bp.route("/<int:bid>/payment-link", methods=("POST",))
@requires("billing", "edit")
def payment_link(bid):
    """Record an online payment link (mada / Apple Pay / STC Pay) and its patient message. A gateway sends and
    confirms it once one is integrated; a payment recorded at the desk closes it."""
    db = get_db()
    b = get_bill(bid)
    amount = request.form.get("amount", type=finite_float)
    channel = request.form.get("channel")
    phone = (request.form.get("phone") or b["phone"] or "").strip()[:30]
    balance = round((b["net"] or 0) - (b["paid"] or 0), 2)
    if b["status"] == "Cancelled":
        flash("This bill is cancelled.", "error")
    elif not amount or amount <= 0 or amount > balance + 0.005:
        flash(f"Enter an amount up to the balance ({balance:.2f}).", "error")
    elif channel not in PAYMENT_CHANNELS:
        flash("Choose the payment channel.", "error")
    else:
        no = next_no(db, "payment_links", "link_no", "PL")
        text = f"Hayah Hospital: pay {amount:.2f} SAR for invoice {b['bill_no']} by {channel}."
        lid = db.execute("""INSERT INTO payment_links (link_no, bill_id, amount, channel, phone, text, created_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?)""",
                         (no, bid, round(amount, 2), channel, phone or None, text, g.user["id"])).lastrowid
        audit("create", "payment_link", lid, f"{no} {channel} {amount:.2f}")
        db.commit()
        flash(f"Payment link {no} created ({channel}). It is sent and confirmed by the gateway once one is integrated.",
              "success")
    return redirect(url_for("billing.view", bid=bid))


@bp.route("/payment-link/<int:lid>/cancel", methods=("POST",))
@requires("billing", "edit")
def payment_link_cancel(lid):
    db = get_db()
    link = db.execute("SELECT * FROM payment_links WHERE id = ?", (lid,)).fetchone()
    if link is None:
        abort(404)
    if link["status"] == "Pending":
        db.execute("""UPDATE payment_links SET status = 'Cancelled', cancelled_at = datetime('now', 'localtime'),
                      cancelled_by = ? WHERE id = ?""", (g.user["id"], lid))
        audit("cancel", "payment_link", lid)
        db.commit()
        flash("Payment link cancelled.", "success")
    else:
        flash("Only a pending payment link can be cancelled.", "error")
    return redirect(url_for("billing.view", bid=link["bill_id"]))


@bp.route("/<int:bid>/cancel", methods=("POST",))
@requires("billing", "cancel")
def cancel_view(bid):
    return cancel_bill_view(get_bill(bid), url_for("billing.view", bid=bid))


@bp.route("/<int:bid>/einvoice", methods=("POST",))
@requires("billing", "edit")
def einvoice_issue(bid):
    """Issue the bill as a ZATCA tax invoice (simplified to the patient, standard to a company with its VAT number),
    or one portion of it: the patient share (Simplified) or the insurer share (Standard)."""
    from . import einvoice
    b = get_bill(bid)
    f = request.form
    kind = "Standard" if f.get("kind") == "Standard" else "Simplified"
    portion = f.get("portion") if f.get("portion") in ("Patient", "Insurer") else None
    buyer = {"name": " ".join(f.get("buyer_name", "").split())[:120], "vat_number": f.get("buyer_vat", "").strip(),
             "address": f.get("buyer_address", "").strip()[:200]}
    db = get_db()
    if portion == "Insurer" and not buyer["name"]:  # the insurer master fills the Standard invoice's buyer
        from .nphies import payer_for
        pol = db.execute("SELECT ins_company FROM patient_insurance WHERE id = ?",
                         (b["insurance_id"],)).fetchone() if b["insurance_id"] else None
        pay = payer_for(db, pol["ins_company"]) if pol else None
        if pay is not None:
            buyer = {"name": pay["payer_name"] or pay["company"], "vat_number": pay["vat_number"] or "",
                     "address": (pay["address"] if "address" in pay.keys() else None) or ""}
    eid = einvoice.issue(db, bid, kind, buyer, portion=portion)
    db.commit()
    no = db.execute("SELECT number FROM einvoices WHERE id = ?", (eid,)).fetchone()[0]
    flash(f"Tax invoice {no} issued for {b['bill_no']}. Its amounts are now fixed.", "success")
    return redirect(url_for("billing.view", bid=bid))


@bp.route("/<int:bid>/einvoice/credit", methods=("POST",))
@requires("billing", "edit")
def einvoice_credit(bid):
    """A (partial) credit note for the bill's live invoice."""
    import json

    from . import einvoice
    db = get_db()
    get_bill(bid)
    inv = einvoice.live_invoice(db, bid)
    amount = request.form.get("amount", type=finite_float)
    reason = (request.form.get("reason") or "").strip()[:200]
    if inv is None:
        flash("There is no live tax invoice to credit.", "error")
    elif not amount or amount <= 0:
        flash("Enter the credit amount.", "error")
    elif not reason:
        flash("Enter why the invoice is credited.", "error")
    else:
        eid = einvoice.issue(db, bid, inv["kind"], json.loads(inv["buyer"]), doc_type="381", reason=reason,
                             ref=inv, amount=amount)
        db.commit()
        no = db.execute("SELECT number FROM einvoices WHERE id = ?", (eid,)).fetchone()[0]
        flash(f"Credit note {no} issued ({amount:.2f}).", "success")
    return redirect(url_for("billing.view", bid=bid))


@bp.route("/einvoice/<int:eid>.xml")
@requires("billing", "view")
def einvoice_xml(eid):
    db = get_db()
    r = db.execute("SELECT * FROM einvoices WHERE id = ?", (eid,)).fetchone()
    if r is None:
        abort(404)
    audit("download", "einvoice", eid, r["number"])
    db.commit()
    return Response(r["xml"], mimetype="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{r["number"]}.xml"'})


@bp.route("/einvoice/<int:eid>/submit", methods=("POST",))
@requires("billing", "edit")
def einvoice_submit(eid):
    """Submit the issued invoice to ZATCA (reporting / clearance) once onboarding is complete."""
    from . import einvoice
    db = get_db()
    row = db.execute("SELECT bill_id FROM einvoices WHERE id = ?", (eid,)).fetchone()
    if row is None:
        abort(404)
    note = einvoice.fatoora_submit(db, eid)
    db.commit()
    flash(note or "Submitted to ZATCA.", "error" if note else "success")
    return redirect(url_for("billing.view", bid=row["bill_id"]))


@bp.route("/<int:bid>/print")
@requires("billing", "print")
def print_bill(bid):
    return print_page(get_bill(bid))
