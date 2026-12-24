"""Purchase & Inventory → Consignment: vendor-owned stock held in the hospital, invoiced only when used.

A consignment GRN (receiving.py) puts batches with stock_batches.consignment = 1 into the store. They are issued like
any stock (dispensing, IP issue, transfers keep the flag). What was used = the batch's movements of USED_KINDS
(Dispense, Dispense return, Adjustment); transfers and returns to the vendor are not use. Each used movement is
invoiced exactly once: the supplier invoice made here stamps stock_moves.invoice_id; rejecting or cancelling the
invoice clears it (payables.release). Unused stock goes back on a consignment purchase return (no debit note).
Consignment batches are left out of the owned stock value (inventory.stock_levels).
"""
from datetime import date, timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .inventory import doc_no, num, r2, uid
from .modules import require
from .purchase import fmt, q3, vendor_opts

bp = Blueprint("consign", __name__, url_prefix="/payables/consignment")

USED_KINDS = ("Dispense", "Dispense return", "Adjustment")
TOLERANCE = 1.0   # the vendor's amount may differ from the stock used by this much without an explanation
_KINDS_SQL = ", ".join("'" + k + "'" for k in USED_KINDS)


def used_moves(db, vendor_id=None, date_from=None, date_to=None, state="open"):
    """Movements that use consignment stock. state: open (not invoiced) | invoiced | all."""
    where, params = [f"b.consignment = 1 AND m.kind IN ({_KINDS_SQL})"], []
    if vendor_id:
        where.append("b.vendor_id = ?")
        params.append(vendor_id)
    if date_from:
        where.append("date(m.at) >= ?")
        params.append(date_from)
    if date_to:
        where.append("date(m.at) <= ?")
        params.append(date_to)
    if state == "open":
        where.append("m.invoice_id IS NULL")
    elif state == "invoiced":
        where.append("m.invoice_id IS NOT NULL")
    return db.execute(f"""SELECT m.*, b.vendor_id, b.batch_no, b.expiry_date, b.cost_rate
                          FROM stock_moves m JOIN stock_batches b ON b.id = m.batch_id
                          WHERE {' AND '.join(where)} ORDER BY m.id""", params).fetchall()


def summarise(db, moves):
    """Used quantity and value per vendor → item / batch (a dispense return counts back)."""
    out = {}
    for m in moves:
        key = (m["vendor_id"], m["item_id"], m["batch_id"])
        r = out.setdefault(key, {"vendor_id": m["vendor_id"], "item_id": m["item_id"], "batch_id": m["batch_id"],
                                 "batch_no": m["batch_no"], "cost_rate": m["cost_rate"], "qty": 0, "first": m["at"][:10],
                                 "last": m["at"][:10], "invoices": set()})
        r["qty"] += -m["qty"]
        r["first"], r["last"] = min(r["first"], m["at"][:10]), max(r["last"], m["at"][:10])
        if m["invoice_id"]:
            r["invoices"].add(m["invoice_id"])
    rows = [r for r in out.values() if abs(r["qty"]) > 1e-9]
    if not rows:
        return []
    items = {i["id"]: i for i in db.execute(
        f"SELECT id, brand_name, code, uom FROM drug_items WHERE id IN ({','.join('?' * len(rows))})",
        [r["item_id"] for r in rows])}
    vendors = {v["id"]: v["name"] for v in db.execute("SELECT id, name FROM vendors")}
    docs = {}
    ids = {i for r in rows for i in r["invoices"]}
    if ids:
        docs = {d["id"]: d["doc_no"] for d in db.execute(
            f"SELECT id, doc_no FROM supplier_invoices WHERE id IN ({','.join('?' * len(ids))})", list(ids))}
    for r in rows:
        it = items[r["item_id"]]
        r.update(brand_name=it["brand_name"], code=it["code"], uom=it["uom"], vendor=vendors.get(r["vendor_id"], "—"),
                 value=r2(r["qty"] * r["cost_rate"]), invoice_nos=", ".join(sorted(docs[i] for i in r["invoices"])))
    rows.sort(key=lambda r: (r["vendor"], r["brand_name"], r["batch_no"] or ""))
    return rows


def invoice_lines(db, iid):
    """What a consignment supplier invoice bills, per item / batch, with the period of use."""
    moves = db.execute("""SELECT m.*, b.vendor_id, b.batch_no, b.expiry_date, b.cost_rate FROM stock_moves m
                          JOIN stock_batches b ON b.id = m.batch_id WHERE m.invoice_id = ? ORDER BY m.id""", (iid,)).fetchall()
    rows = summarise(db, moves)
    for r in rows:
        r["period"] = r["first"] if r["first"] == r["last"] else f"{r['first']} – {r['last']}"
    return rows


def held(db, vendor_id=None):
    """Consignment stock still in the stores, per vendor and item."""
    return db.execute("""SELECT b.vendor_id, v.name AS vendor, i.brand_name, i.code, i.uom, s.name AS store,
                                SUM(b.qty) AS qty, SUM(b.qty * b.cost_rate) AS value, MIN(b.expiry_date) AS next_expiry
                         FROM stock_batches b JOIN drug_items i ON i.id = b.item_id JOIN inv_stores s ON s.id = b.store_id
                         LEFT JOIN vendors v ON v.id = b.vendor_id
                         WHERE b.consignment = 1 AND b.qty > 0 AND (? IS NULL OR b.vendor_id = ?)
                         GROUP BY b.vendor_id, b.item_id, b.store_id, v.id, i.id, s.id ORDER BY v.name, i.brand_name, s.name""",
                      (vendor_id, vendor_id)).fetchall()


def _period():
    today = date.today()
    f = request.values.get("date_from") or today.replace(day=1).isoformat()
    t = request.values.get("date_to") or today.isoformat()
    try:
        date.fromisoformat(f), date.fromisoformat(t)
    except ValueError:
        f, t = today.replace(day=1).isoformat(), today.isoformat()
    return (f, t) if f <= t else (t, f)


@bp.route("/")
def index():
    db = get_db()
    vendor_id = request.args.get("vendor_id", type=int)
    state = request.args.get("state", "open")
    state = state if state in ("open", "invoiced", "all") else "open"
    date_from, date_to = _period()
    rows = summarise(db, used_moves(db, vendor_id, date_from, date_to, state))
    by_vendor = {}
    for r in rows:
        v = by_vendor.setdefault(r["vendor_id"], {"vendor_id": r["vendor_id"], "vendor": r["vendor"], "rows": [], "value": 0})
        v["rows"].append(r)
        v["value"] = r2(v["value"] + r["value"])
    return render_template("inv/consignment.html", vendors=vendor_opts(db, vendor_id), vendor_id=vendor_id, state=state,
                           date_from=date_from, date_to=date_to, groups=list(by_vendor.values()),
                           total=r2(sum(r["value"] for r in rows)), held=held(db, vendor_id))


@bp.route("/invoice", methods=("GET", "POST"))
def invoice():
    """Book the vendor's invoice for the consignment stock used in a period (each use is invoiced once)."""
    require("inv_consignment", "create")
    db = get_db()
    vendor_id = request.values.get("vendor_id", type=int)
    vendor = db.execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone() if vendor_id else None
    date_from, date_to = _period()
    back = url_for("consign.index", vendor_id=vendor_id, date_from=date_from, date_to=date_to)
    if vendor is None:
        raise RuleError("Choose the vendor whose consignment stock was used.", back=url_for("consign.index"))
    moves = used_moves(db, vendor_id, date_from, date_to, "open")
    rows = summarise(db, moves)
    used = r2(sum(r["value"] for r in rows))
    f = request.form
    if request.method == "POST":
        inv_no = f.get("supplier_invoice_no", "").strip()[:40]
        inv_date = f.get("invoice_date") or ""
        due = f.get("due_date") or None
        amount = num(f.get("invoice_amount"))
        remarks = f.get("remarks", "").strip()[:500] or None
        errors = []
        if used <= 0:
            errors.append(f"No consignment stock of {vendor['name']} used from {date_from} to {date_to} is waiting for an invoice.")
        if not inv_no:
            errors.append("Enter the supplier's invoice number.")
        elif db.execute("""SELECT 1 FROM supplier_invoices WHERE vendor_id = ? AND supplier_invoice_no = ?
                           AND status NOT IN ('Cancelled', 'Rejected')""", (vendor_id, inv_no)).fetchone():
            errors.append(f"Invoice {inv_no} of {vendor['name']} is already booked.")
        if not inv_date or inv_date > date.today().isoformat():
            errors.append("Enter the invoice date (not in the future).")
        if amount is None or amount is False or amount <= 0:
            errors.append("Enter the invoice amount.")
        elif abs(amount - used) > TOLERANCE and not remarks:
            errors.append(f"The invoice amount {fmt(amount)} differs from the stock used {fmt(used)}: explain the difference "
                          "in Remarks.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            if not due:
                due = (date.fromisoformat(inv_date) + timedelta(days=vendor["payment_terms_days"] or 0)).isoformat()
            no = doc_no(db, "supplier_invoices", "doc_no", "SIN")
            iid = db.execute("""INSERT INTO supplier_invoices (doc_no, vendor_id, supplier_invoice_no, invoice_date, due_date,
                                grn_total, invoice_amount, returns_total, payable, remarks, consignment, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 1, ?)""",
                             (no, vendor_id, inv_no, inv_date, due, used, r2(amount), r2(amount),
                              remarks or f"Consignment stock used {date_from} – {date_to}", uid())).lastrowid
            # stamp exactly these movements; one changed meanwhile (another invoice) fails the count
            ids = [m["id"] for m in moves]
            n = 0
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                n += db.execute(f"""UPDATE stock_moves SET invoice_id = ? WHERE invoice_id IS NULL
                                    AND id IN ({','.join('?' * len(chunk))})""", (iid, *chunk)).rowcount
            if n != len(ids):
                raise RuleError("Some of this use was invoiced meanwhile: open the page again.", back=back)
            audit("create", "supplier_invoice", iid)
            db.commit()
            flash(f"{no} booked for the consignment stock used: waiting for approval.", "success")
            return redirect(url_for("sinvoice.view", iid=iid))
    return render_template("inv/consignment_invoice.html", vendor=vendor, rows=rows, used=used, date_from=date_from,
                           date_to=date_to, form=f, back=back, tolerance=TOLERANCE, q3=q3)
