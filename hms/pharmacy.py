"""Pharmacy → OP Panel: bill (dispense) the medicines doctors prescribed in the EMR.

A medicine prescribed during a visit starts as *Pending*. The pharmacist opens the visit, ticks the
medicines being given, chooses the brand (Item Master; the doctor's brand is preselected) and the
quantity, and saves: one pharmacy invoice (PHM<year><seq>) is made at the item prices and the medicines
become *Dispensed*. A medicine the patient doesn't take is marked *Not dispensed* (with a reason) and can
be put back to pending. Cancelling a pharmacy invoice puts its medicines back to pending.

Medicines are issued from the pharmacy store (Master → Stores & Taxes), first expiry first; expired
batches are never issued and a medicine without enough stock cannot be billed. The batches used
are kept per bill line (dispense_batches) and go back into stock if the invoice is cancelled."""
import re
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .billing import (cancel_bill_view, discount_bill, get_bill, new_bill, pay_bill, print_page, recalc,
                      view_page)
from .db import audit, get_db
from .drugs import ITEM_SQL
from .inventory import available, issue_fefo, pharmacy_store
from .modules import requires

bp = Blueprint("pharmacy", __name__, url_prefix="/pharmacy")

MENU = "pharmacy_op"
MAX_QTY = 9999
PER_DAY = {"OD": 1, "BD": 2, "TDS": 3, "QID": 4, "HS": 1, "WEEKLY": 1 / 7}
COUNTABLE = {"Tablet", "Capsule", "Sachet", "Suppository", "Patch"}


def suggest_qty(m):
    """Units to give: dose × times a day × days, for tablets and the like; one pack otherwise."""
    if m["dosage_form"] not in COUNTABLE:
        return 1
    freq = (m["frequency"] or "").split(" ")[0].upper()
    per_dose = re.match(r"\s*(\d+(?:\.\d+)?)", m["dose"] or "")
    per_dose = float(per_dose.group(1)) if per_dose else 1
    if freq == "STAT":
        return max(round(per_dose), 1)
    days = re.match(r"\s*(\d+)\s*(day|week|month)?", (m["duration"] or "").lower())
    if freq not in PER_DAY or not days:
        return max(round(per_dose), 1)
    n = int(days.group(1)) * {"week": 7, "month": 30}.get(days.group(2), 1)
    return min(max(round(per_dose * PER_DAY[freq] * n + 0.49), 1), MAX_QTY)


def get_visit(eid):
    e = get_db().execute(
        """SELECT e.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.phone,
                  d.full_name AS doctor_name
           FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
           WHERE e.id = ? AND p.deleted = 0""", (eid,)).fetchone()
    if e is None:
        abort(404)
    return e


def visit_meds(db, eid):
    return db.execute(
        """SELECT m.*, dd.dosage_form, b.bill_no, b.status AS bill_status, u.full_name AS prescriber
           FROM medications m LEFT JOIN drug_doses dd ON dd.id = m.dose_id LEFT JOIN bills b ON b.id = m.bill_id
           LEFT JOIN users u ON u.id = m.created_by
           WHERE m.encounter_id = ? AND m.dispense_status IS NOT NULL ORDER BY m.id""", (eid,)).fetchall()


def back(eid):
    return redirect(url_for("pharmacy.dispense", eid=eid))


@bp.route("/")
@requires(MENU, "view")
def index():
    day = request.args.get("date", date.today().isoformat())
    q = request.args.get("q", "").strip()
    show = request.args.get("show", "pending")
    where, params = ["p.deleted = 0", "e.status != 'Cancelled'"], []
    if q:
        where.append("(p.mrn LIKE ? OR p.full_name LIKE ? OR p.phone LIKE ? OR e.encounter_no LIKE ?)")
        params += [f"%{q}%"] * 4
    else:
        where.append("date(e.encounter_at) = ?")
        params.append(day)
    having = "HAVING pending > 0" if show == "pending" and not q else ""
    rows = get_db().execute(
        f"""SELECT e.id, e.encounter_no, e.encounter_at, e.token_no, e.status, e.payer_type,
                   p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, d.full_name AS doctor_name,
                   SUM(m.dispense_status = 'Pending' AND m.status = 'Active' AND m.deleted = 0) AS pending,
                   SUM(m.dispense_status = 'Dispensed') AS dispensed,
                   SUM(m.dispense_status = 'Not dispensed') AS not_dispensed
            FROM medications m JOIN encounters e ON e.id = m.encounter_id
            JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
            WHERE m.dispense_status IS NOT NULL AND {' AND '.join(where)}
            GROUP BY e.id {having} ORDER BY e.encounter_at DESC LIMIT 200""", params).fetchall()
    return render_template("pharmacy/index.html", rows=rows, day=day, q=q, show=show)


@bp.route("/encounter/<int:eid>", methods=("GET", "POST"))
@requires(MENU, "view")
def dispense(eid):
    from .modules import require
    db = get_db()
    e = get_visit(eid)
    meds = visit_meds(db, eid)
    pending = [m for m in meds if m["dispense_status"] == "Pending" and m["status"] == "Active" and not m["deleted"]]
    store = pharmacy_store(db)
    brands, stock = {}, {}
    for m in pending:
        if m["dose_id"]:
            brands[m["id"]] = db.execute(f"{ITEM_SQL} WHERE i.dose_id = ? AND (i.active = 1 OR i.id = ?) "
                                         "ORDER BY i.brand_name", (m["dose_id"], m["item_id"] or 0)).fetchall()
            for b in brands[m["id"]]:
                if b["id"] not in stock:
                    stock[b["id"]] = available(db, store["id"], b["id"]) if store else 0
    if request.method == "POST":
        require(MENU, "create")
        chosen = {int(x) for x in request.form.getlist("med_id") if x.isdigit()}
        lines, errors = [], []
        for m in pending:
            if m["id"] not in chosen:
                continue
            opts = {b["id"]: b for b in brands.get(m["id"], [])}
            item = opts.get(request.form.get(f"item_{m['id']}", type=int))
            qty = request.form.get(f"qty_{m['id']}", type=int)
            if not opts:
                errors.append(f"{m['drug']} is not in the Item Master: mark it not dispensed, or add the brand first.")
            elif item is None:
                errors.append(f"Choose the brand for {m['drug']}.")
            elif not qty or not 1 <= qty <= MAX_QTY:
                errors.append(f"Enter the quantity for {m['drug']}.")
            else:
                lines.append((m, item, qty))
        if e["status"] == "Cancelled":
            errors.append("This encounter is cancelled.")
        if store is None:
            errors.append("No pharmacy store is set up: mark one store as the pharmacy store in Master → Stores & Taxes.")
        else:
            need = {}
            for m, item, qty in lines:
                need[item["id"]] = need.get(item["id"], 0) + qty
            for m, item, qty in lines:
                have = stock.get(item["id"], 0)
                if need.get(item["id"], 0) > have + 1e-9:
                    errors.append(f"{item['brand_name']}: only {have:g} in {store['name']} (expired stock excluded).")
                    need.pop(item["id"])
        if not chosen:
            errors.append("Tick the medicines to bill.")
        elif chosen - {m["id"] for m in pending}:
            errors.append("Some medicines were billed or changed meanwhile; check the list again.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            return back(eid)
        bid = new_bill(db, e["patient_id"], e, "Pharmacy")
        bill_no = db.execute("SELECT bill_no FROM bills WHERE id = ?", (bid,)).fetchone()[0]
        for m, item, qty in lines:
            amount = round(item["price"] * qty, 2)
            line_id = db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, medication_id,
                                    item_id) VALUES (?, 'medicine', ?, ?, ?, ?, ?, ?)""",
                                 (bid, f"{item['brand_name']} ({item['dose_label']})", qty, item["price"], amount, m["id"],
                                  item["id"])).lastrowid
            taken = issue_fefo(db, store["id"], item["id"], qty, "Dispense", bill_no, bid, e["mrn"])
            if taken is None:   # stock changed since it was checked
                db.rollback()
                flash(f"{item['brand_name']}: not enough stock any more; check the quantities again.", "error")
                return back(eid)
            db.executemany("INSERT INTO dispense_batches (bill_item_id, batch_id, qty) VALUES (?, ?, ?)",
                           [(line_id, b, q) for b, q in taken])
            db.execute("UPDATE medications SET dispense_status = 'Dispensed', dispense_note = NULL, bill_id = ? "
                       "WHERE id = ?", (bid, m["id"]))
        recalc(db, bid)
        audit("create", "bill", bid)
        db.commit()
        flash(f"Pharmacy invoice {bill_no} created for {len(lines)} medicine{'s' if len(lines) != 1 else ''}.",
              "success")
        return redirect(url_for("pharmacy.view", bid=bid))
    qty = {m["id"]: suggest_qty(m) for m in pending}
    others = [m for m in meds if m not in pending]
    bills = db.execute("""SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Pharmacy'
                          ORDER BY id DESC""", (eid,)).fetchall()
    return render_template("pharmacy/dispense.html", e=e, pending=pending, others=others, brands=brands, qty=qty,
                           bills=bills, billable=any(brands.values()), stock=stock, store=store)


def get_med(mid):
    m = get_db().execute("SELECT * FROM medications WHERE id = ? AND dispense_status IS NOT NULL", (mid,)).fetchone()
    if m is None:
        abort(404)
    return m


@bp.route("/medication/<int:mid>/not-dispensed", methods=("POST",))
@requires(MENU, "edit")
def not_dispensed(mid):
    m = get_med(mid)
    reason = request.form.get("reason", "").strip()[:200]
    if m["dispense_status"] != "Pending":
        flash(f"{m['drug']} is not pending.", "error")
    elif not reason:
        flash("Enter the reason it is not dispensed.", "error")
    else:
        db = get_db()
        db.execute("UPDATE medications SET dispense_status = 'Not dispensed', dispense_note = ? WHERE id = ?",
                   (reason, mid))
        audit("not_dispensed", "medication", mid)
        db.commit()
        flash(f"{m['drug']} marked not dispensed.", "success")
    return back(m["encounter_id"])


@bp.route("/medication/<int:mid>/pending", methods=("POST",))
@requires(MENU, "edit")
def to_pending(mid):
    m = get_med(mid)
    if m["dispense_status"] != "Not dispensed":
        flash(f"{m['drug']} can't be put back to pending.", "error")
    else:
        db = get_db()
        db.execute("UPDATE medications SET dispense_status = 'Pending', dispense_note = NULL WHERE id = ?", (mid,))
        audit("to_pending", "medication", mid)
        db.commit()
        flash(f"{m['drug']} is pending again.", "success")
    return back(m["encounter_id"])


# ---------------- pharmacy invoices (the Billing screens, with the pharmacy's privileges) ----------------

def pharmacy_bill(bid):
    b = get_bill(bid)
    if b["bill_type"] != "Pharmacy":
        abort(404)
    return b


@bp.route("/bill/<int:bid>")
@requires(MENU, "view")
def view(bid):
    return view_page(pharmacy_bill(bid), "pharmacy", MENU)


@bp.route("/bill/<int:bid>/pay", methods=("POST",))
@requires(MENU, "edit")
def pay(bid):
    return pay_bill(pharmacy_bill(bid), url_for("pharmacy.view", bid=bid))


@bp.route("/bill/<int:bid>/discount", methods=("POST",))
@requires(MENU, "edit")
def discount(bid):
    return discount_bill(pharmacy_bill(bid), url_for("pharmacy.view", bid=bid))


@bp.route("/bill/<int:bid>/cancel", methods=("POST",))
@requires(MENU, "cancel")
def cancel_view(bid):
    return cancel_bill_view(pharmacy_bill(bid), url_for("pharmacy.view", bid=bid))


@bp.route("/bill/<int:bid>/print")
@requires(MENU, "print")
def print_bill(bid):
    return print_page(pharmacy_bill(bid))
