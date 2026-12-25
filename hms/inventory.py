"""Purchase & Inventory engine: stores, taxes, stock batches and the stock ledger.

Stock is held per store, item and batch (`stock_batches`); every change writes a movement
(`stock_moves`) with its reference document, so the ledger explains every quantity.
Purchases are received into a store (normally the Main Store), moved to sub-stores by
transfers and issued from there (the pharmacy store dispenses to patients, first expiry first).

Taxes are configurable: a tax group (GST 18%, VAT 15%) is a set of components (CGST 9% +
SGST 9%, or VAT 15%). Document lines keep the rate, amount and component split they were
saved with (`tax_detail`, JSON).
"""
import json
from datetime import date

from flask import g

from .db import finite_float
from .diagnostics import next_no
from .errors import RuleError

ITEM_TYPES = ["Medicine", "Consumable", "Surgical", "Implant", "Lab reagent", "Blood bag", "Instrument",
              "CSSD consumable", "General"]
UOMS = ["Tablet", "Capsule", "Bottle", "Vial", "Ampoule", "Tube", "Sachet", "Piece", "Box", "Pack", "Pair", "Roll",
        "Kit", "ml", "Litre", "g", "kg"]
PAYMENT_MODES = ["Bank transfer", "Cheque", "Cash", "Card", "Other"]
MONEY = 2

PANELS = {"OP": "Outpatient Panel", "IP": "Inpatient Panel"}
# (name, code, type, supplied by, pharmacy panel, is_blood_bank)
SEED_STORES = [("Pharmacy Main Store", "PHMAIN", "Main", None, None, 0),
               ("General Main Store", "GENMAIN", "Main", None, None, 0),
               ("Outpatient Pharmacy Store", "OPPH", "Sub", "Pharmacy Main Store", "OP", 0),
               ("Inpatient Pharmacy Store", "IPPH", "Sub", "Pharmacy Main Store", "IP", 0),
               ("Blood Bank Sub-Store", "BBSTORE", "Sub", "General Main Store", None, 1)]
OLD_SEED = {"Main Store", "OP Pharmacy", "OT Store", "Lab Store"}
STOCK_TABLES = ["stock_batches", "purchase_requests", "rfqs", "purchase_orders", "grns", "stock_transfers",
                "stock_adjustments", "purchase_returns", "stock_entries", "store_requests"]
SEED_TAXES = [
    ("Nil (0%)", []),
    ("GST 5%", [("CGST", 2.5), ("SGST", 2.5)]),
    ("GST 12%", [("CGST", 6), ("SGST", 6)]),
    ("GST 18%", [("CGST", 9), ("SGST", 9)]),
    ("GST 28%", [("CGST", 14), ("SGST", 14)]),
    ("IGST 18%", [("IGST", 18)]),
    ("VAT 5%", [("VAT", 5)]),
    ("VAT 15%", [("VAT", 15)]),
]


def seed_stores(db):
    for name, code, kind, main, panel, is_bb in SEED_STORES:
        main_id = db.execute("SELECT id FROM inv_stores WHERE name = ?", (main,)).fetchone()[0] if main else None
        db.execute("""INSERT INTO inv_stores (name, code, store_type, main_store_id, pharmacy_panel, is_pharmacy, is_blood_bank)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""", (name, code, kind, main_id, panel, 1 if panel else 0, is_bb))


def seed_inventory(db):
    names = {r[0] for r in db.execute("SELECT name FROM inv_stores")}
    if names == OLD_SEED and not any(db.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in STOCK_TABLES):
        # the first stores seeded (never used): replace them with the pharmacy / general main stores
        db.execute("DELETE FROM inv_stores")
        names = set()
    if not names:
        seed_stores(db)
    # stores marked as the pharmacy before panels existed serve the Outpatient Panel
    db.execute("UPDATE inv_stores SET pharmacy_panel = 'OP' WHERE is_pharmacy = 1 AND pharmacy_panel IS NULL")
    if not db.execute("SELECT 1 FROM tax_groups").fetchone():
        for n, (name, comps) in enumerate(SEED_TAXES):
            gid = db.execute("INSERT INTO tax_groups (name, sort_order) VALUES (?, ?)", (name, n * 10)).lastrowid
            db.executemany("INSERT INTO tax_components (group_id, name, rate, sort_order) VALUES (?, ?, ?, ?)",
                           [(gid, c, r, i) for i, (c, r) in enumerate(comps)])


def r2(x):
    return round((x or 0) + 1e-9, MONEY)


def num(raw, default=None):
    """A number from a form field; None when empty, False when it is not a (finite) number."""
    raw = (raw or "").replace(",", "").strip()
    if not raw:
        return default
    try:
        return finite_float(raw)
    except ValueError:
        return False


def doc_no(db, table, col, prefix):
    return next_no(db, table, col, prefix)


def uid():
    return g.user["id"] if g.get("user") else None


# ---------------- lookups ----------------

def stores(db, active_only=True, kind=None):
    where = ["1 = 1"]
    if active_only:
        where.append("active = 1")
    if kind:
        where.append("store_type = 'Main'" if kind == "Main" else "store_type != 'Main'")
    return db.execute(f"SELECT * FROM inv_stores WHERE {' AND '.join(where)} ORDER BY store_type = 'Main' DESC, name").fetchall()


def panel_stores(db, panel):
    """Active stores a pharmacy panel (OP / IP) can dispense from."""
    return db.execute("SELECT * FROM inv_stores WHERE pharmacy_panel = ? AND active = 1 ORDER BY name", (panel,)).fetchall()


def tax_groups(db, active_only=True):
    groups = db.execute("SELECT * FROM tax_groups" + (" WHERE active = 1" if active_only else "") +
                        " ORDER BY sort_order, name").fetchall()
    comps = {}
    for c in db.execute("SELECT * FROM tax_components ORDER BY sort_order, id"):
        comps.setdefault(c["group_id"], []).append(dict(c))
    out = []
    for t in groups:
        cs = comps.get(t["id"], [])
        out.append({**dict(t), "components": cs, "rate": round(sum(c["rate"] for c in cs), 4)})
    return out


def tax_split(db, group_id, taxable):
    """(rate %, amount, detail JSON) of a tax group on a taxable amount."""
    if not group_id:
        return 0, 0, None
    comps = db.execute("SELECT name, rate FROM tax_components WHERE group_id = ? ORDER BY sort_order, id",
                       (group_id,)).fetchall()
    detail = [{"name": c["name"], "rate": c["rate"], "amount": r2(taxable * c["rate"] / 100)} for c in comps]
    return round(sum(c["rate"] for c in comps), 4), r2(sum(d["amount"] for d in detail)), json.dumps(detail)


def line_calc(db, qty, rate, discount_pct, tax_group_id):
    """Amounts of a purchase line: gross, discount, taxable, tax rate/amount/detail, line total."""
    gross = r2(qty * rate)
    disc = r2(gross * (discount_pct or 0) / 100)
    taxable = r2(gross - disc)
    trate, tamt, detail = tax_split(db, tax_group_id, taxable)
    return {"gross": gross, "discount": disc, "taxable": taxable, "tax_rate": trate, "tax_amount": tamt,
            "tax_detail": detail, "amount": r2(taxable + tamt)}


def tax_summary(lines):
    """Tax components totalled over document lines (rows with tax_detail JSON)."""
    out = {}
    for ln in lines:
        for d in json.loads(ln["tax_detail"] or "[]"):
            key = f"{d['name']} {d['rate']:g}%"
            out[key] = r2(out.get(key, 0) + d["amount"])
    return out


ITEM_SQL = """SELECT i.*, t.name AS tax_name,
                     COALESCE(g.name || ' ' || d.strength || ' ' || d.dosage_form, '') AS dose_label
              FROM drug_items i LEFT JOIN drug_doses d ON d.id = i.dose_id
              LEFT JOIN drug_generics g ON g.id = d.generic_id LEFT JOIN tax_groups t ON t.id = i.tax_group_id"""


def item_search(db, q, store_id=None, limit=20):
    """Active items by name / code / generic for the line pickers, with stock in a store."""
    q = (q or "").strip()
    if not q:
        return []
    stock = ("(SELECT COALESCE(SUM(qty), 0) FROM stock_batches s WHERE s.item_id = i.id AND s.store_id = ?)"
             if store_id else "NULL")
    params = ([store_id] if store_id else []) + [f"%{q}%", q + "%", f"%{q}%", limit]
    rows = db.execute(f"""SELECT i.id, i.code, i.brand_name, i.item_type, i.uom, i.pack, i.price, i.tax_group_id,
                                 i.track_expiry, {stock} AS stock,
                                 COALESCE(g.name || ' ' || d.strength || ' ' || d.dosage_form, '') AS dose_label
                          FROM drug_items i LEFT JOIN drug_doses d ON d.id = i.dose_id
                          LEFT JOIN drug_generics g ON g.id = d.generic_id
                          WHERE i.active = 1 AND (i.brand_name LIKE ? OR i.code LIKE ? OR g.name LIKE ?)
                          ORDER BY i.brand_name LIMIT ?""", params).fetchall()
    return [dict(r) for r in rows]


def last_rate(db, item_id, vendor_id=None):
    """Rate to offer when ordering: a valid price agreement with the vendor, else the last GRN rate."""
    today = date.today().isoformat()
    if vendor_id:
        p = db.execute("""SELECT rate, discount_pct FROM vendor_prices WHERE item_id = ? AND vendor_id = ? AND active = 1
                          AND valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?) ORDER BY valid_from DESC LIMIT 1""",
                       (item_id, vendor_id, today, today)).fetchone()
        if p:
            return {"rate": p["rate"], "discount_pct": p["discount_pct"], "source": "Price agreement"}
    p = db.execute("""SELECT l.rate, l.discount_pct FROM grn_lines l JOIN grns n ON n.id = l.grn_id
                      WHERE l.item_id = ? AND n.status = 'Approved' AND (? IS NULL OR n.vendor_id = ?)
                      ORDER BY n.approved_at DESC, l.id DESC LIMIT 1""", (item_id, vendor_id, vendor_id)).fetchone()
    if p:
        return {"rate": p["rate"], "discount_pct": p["discount_pct"], "source": "Last purchase"}
    return None


# ---------------- stock ----------------

def log_move(db, store_id, item_id, batch_id, qty, kind, ref_no=None, ref_id=None, note=None):
    db.must_hold("stock", f"{store_id} {item_id}")
    db.execute("""INSERT INTO stock_moves (store_id, item_id, batch_id, qty, kind, ref_no, ref_id, note, user_id)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (store_id, item_id, batch_id, qty, kind, ref_no, ref_id, note, uid()))


def stock_in(db, store_id, item_id, qty, kind, ref_no=None, ref_id=None, batch_no=None, expiry=None, cost=0,
             mrp=None, vendor_id=None, note=None, sale_price=None, tax_group_id=None, consignment=0):
    """Put stock into a store: into the same batch (number, expiry, cost and ownership) if the store has it, else a
    new one. Consignment stock (vendor-owned) never shares a batch with the hospital's own stock."""
    consignment = 1 if consignment else 0
    b = db.execute("""SELECT id FROM stock_batches WHERE store_id = ? AND item_id = ? AND COALESCE(batch_no, '') = ?
                      AND COALESCE(expiry_date, '') = ? AND abs(cost_rate - ?) < 0.0001 AND consignment = ?
                      AND (? = 0 OR vendor_id IS NOT DISTINCT FROM ?) ORDER BY id LIMIT 1""",
                   (store_id, item_id, batch_no or "", expiry or "", cost or 0, consignment, consignment,
                    vendor_id)).fetchone()
    if b:
        bid = b["id"]
        db.execute("""UPDATE stock_batches SET qty = qty + ?, mrp = COALESCE(?, mrp), sale_price = COALESCE(?, sale_price),
                      tax_group_id = COALESCE(?, tax_group_id) WHERE id = ?""", (qty, mrp, sale_price, tax_group_id, bid))
    else:
        bid = db.execute("""INSERT INTO stock_batches (store_id, item_id, batch_no, expiry_date, qty, cost_rate, mrp, vendor_id,
                                                       sale_price, tax_group_id, consignment)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (store_id, item_id, batch_no or None, expiry or None, qty, cost or 0, mrp, vendor_id,
                          sale_price, tax_group_id, consignment)).lastrowid
    log_move(db, store_id, item_id, bid, qty, kind, ref_no, ref_id, note)
    return bid


def stock_out(db, batch_id, qty, kind, ref_no=None, ref_id=None, note=None):
    """Take a quantity from one batch; False if the batch does not hold it."""
    b = db.execute("SELECT * FROM stock_batches WHERE id = ?", (batch_id,)).fetchone()
    if b is None or b["qty"] + 1e-9 < qty:
        return False
    if not db.execute("UPDATE stock_batches SET qty = qty - ? WHERE id = ? AND qty + 0.000000001 >= ?", (qty, batch_id, qty)).rowcount:
        return False
    log_move(db, b["store_id"], b["item_id"], batch_id, -qty, kind, ref_no, ref_id, note)
    return b


def usable_batches(db, store_id, item_id):
    """Batches that can be issued, first expiry first out (expired batches are skipped)."""
    return db.execute("""SELECT * FROM stock_batches WHERE store_id = ? AND item_id = ? AND qty > 0
                         AND (expiry_date IS NULL OR expiry_date >= date('now', 'localtime'))
                         ORDER BY expiry_date IS NULL, expiry_date, id""", (store_id, item_id)).fetchall()


def sale_rate(b, item_price):
    """Selling price of a batch: its own, else its MRP, else the Item Master price."""
    for v in (b["sale_price"], b["mrp"]):
        if v is not None:
            return v
    return item_price or 0


def available(db, store_id, item_id):
    return sum(b["qty"] for b in usable_batches(db, store_id, item_id))


def pick_fefo(db, store_id, item_id, qty):
    """[(batch row, qty)] covering qty from usable batches, or None when there is not enough."""
    out, left = [], qty
    for b in usable_batches(db, store_id, item_id):
        if left <= 1e-9:
            break
        take = min(b["qty"], left)
        out.append((b, take))
        left -= take
    return out if left <= 1e-9 else None


def issue_fefo(db, store_id, item_id, qty, kind, ref_no=None, ref_id=None, note=None):
    """Issue qty first expiry first; returns [(batch_id, qty)] or None (nothing changed) when short."""
    picks = pick_fefo(db, store_id, item_id, qty)
    if picks is None:
        return None
    for b, take in picks:
        if not stock_out(db, b["id"], take, kind, ref_no, ref_id, note):  # changed since it was picked: never half an issue
            raise RuleError("The stock of an item has just changed. Nothing was saved: check the quantities and try again.")
    return [(b["id"], take) for b, take in picks]


def transfer(db, from_store, to_store, item_id, qty, ref_no, ref_id):
    """Move qty of an item between stores, first expiry first, keeping batch, expiry, cost and price.
    Returns the quantity moved per batch, or None (nothing moved) when the source holds too little."""
    taken = issue_fefo(db, from_store, item_id, qty, "Transfer out", ref_no, ref_id)
    if taken is None:
        return None
    for bid, qv in taken:
        b = db.execute("SELECT * FROM stock_batches WHERE id = ?", (bid,)).fetchone()
        stock_in(db, to_store, item_id, qv, "Transfer in", ref_no, ref_id, b["batch_no"], b["expiry_date"], b["cost_rate"],
                 b["mrp"], b["vendor_id"], sale_price=b["sale_price"], tax_group_id=b["tax_group_id"],
                 consignment=b["consignment"])
    return taken


def stock_levels(db, store_id=None, item_type=None, q=None, only_low=False):
    where, params = ["i.active = 1 OR s.qty > 0"], []
    sw = ""
    if store_id:
        sw = " AND b.store_id = ?"
    sub = f"""SELECT b.item_id, SUM(b.qty) AS qty,
                     SUM(CASE WHEN b.expiry_date < date('now', 'localtime') THEN b.qty ELSE 0 END) AS expired_qty,
                     SUM(CASE WHEN b.consignment = 0 THEN b.qty * b.cost_rate ELSE 0 END) AS value,
                     SUM(CASE WHEN b.consignment = 1 THEN b.qty ELSE 0 END) AS consign_qty,
                     MIN(CASE WHEN b.qty > 0 THEN b.expiry_date END) AS next_expiry
              FROM stock_batches b WHERE 1 = 1 {sw} GROUP BY b.item_id"""
    if store_id:
        params.append(store_id)
    w2 = []
    if item_type:
        w2.append("i.item_type = ?")
        params.append(item_type)
    if q:
        w2.append("(i.brand_name LIKE ? OR i.code LIKE ?)")
        params += [f"%{q}%", q + "%"]
    if only_low:
        w2.append("i.reorder_level > 0 AND COALESCE(s.qty, 0) - COALESCE(s.expired_qty, 0) <= i.reorder_level")
    where = "(" + where[0] + ")" + "".join(" AND " + x for x in w2)
    return db.execute(f"""SELECT i.id, i.code, i.brand_name, i.item_type, i.uom, i.reorder_level, i.active,
                                 COALESCE(s.qty, 0) AS qty, COALESCE(s.expired_qty, 0) AS expired_qty,
                                 COALESCE(s.value, 0) AS value, COALESCE(s.consign_qty, 0) AS consign_qty, s.next_expiry
                          FROM drug_items i LEFT JOIN ({sub}) s ON s.item_id = i.id
                          WHERE {where} ORDER BY i.brand_name""", params).fetchall()


# ---------------- document forms (shared by the purchase and stock views) ----------------

STATUS_CLASS = {"Draft": "", "Pending": "note-pending", "Open": "note-pending", "Approved": "note-verified",
                "Submitted": "appt", "Info requested": "note-pending", "Partly approved": "note-pending",
                "Partly settled": "note-pending", "Settled": "note-verified", "Denied": "allergy",
                "Partly received": "appt", "Received": "note-verified", "Ordered": "note-verified",
                "Closed": "enc-closed", "Partly paid": "appt", "Paid": "note-verified", "Rejected": "allergy",
                "Validated": "appt", "Sent": "note-pending", "Acknowledged": "note-verified", "Error": "allergy",
                "Eligible": "note-verified", "Ineligible": "allergy",
                "Registered": "appt", "Questionnaire sent": "note-pending", "Questionnaire filled": "note-pending",
                "Questionnaire verified": "appt", "Exam passed": "note-verified", "Deferred": "allergy",
                "Collected": "note-verified",
                # Blood Bank units (58b; 58c adds reservation and issue)
                "Quarantine": "note-pending", "Available": "note-verified", "Processed": "enc-closed",
                "Discarded": "allergy", "Reserved": "appt", "Issued": "appt", "Transfused": "enc-closed",
                "Returned": "note-pending", "Completed": "note-verified",
                "Cancelled": "enc-cancelled"}


def form_lines(form, names):
    """Rows of a line table posted as parallel lists (item_id, qty, …); blank rows are skipped."""
    cols = {n: form.getlist(n) for n in names}
    out = []
    for i in range(len(cols[names[0]])):
        row = {n: (cols[n][i] if i < len(cols[n]) else "").strip() for n in names}
        if any(row[n] for n in names if n not in ("tax_group_id", "pr_line_id", "po_line_id")):
            out.append(row)
    return out


def check_item(db, raw, errors, n, active=True):
    it = None
    if str(raw).isdigit():
        it = db.execute("SELECT * FROM drug_items WHERE id = ?" + (" AND active = 1" if active else ""),
                        (int(raw),)).fetchone()
    if it is None:
        errors.append(f"Line {n}: choose the item from the list.")
    return it


def check_qty(raw, errors, n, label="Quantity", allow_zero=False, negative=False):
    v = num(raw, 0)
    if v is False or (v < 0 and not negative) or (v == 0 and not allow_zero):
        errors.append(f"Line {n}: {label.lower()} must be a number{' other than 0' if negative else ' above 0' if not allow_zero else ''}.")
        return None
    return round(v, 3)


def item_labels(db, ids):
    ids = [int(i) for i in ids if str(i).isdigit()]
    if not ids:
        return {}
    rows = db.execute(f"SELECT id, brand_name, code, uom, track_expiry FROM drug_items WHERE id IN ({','.join('?' * len(ids))})",
                      ids).fetchall()
    return {str(r["id"]): dict(r, label=r["brand_name"] + (f" [{r['code']}]" if r["code"] else "")) for r in rows}


def with_labels(db, rows):
    """Posted rows back into the form, with the item names shown in the pickers."""
    labels = item_labels(db, [r.get("item_id") for r in rows])
    out = []
    for r in rows:
        it = labels.get(str(r.get("item_id")))
        out.append({**r, "item_label": it["label"] if it else "", "uom": it["uom"] if it else ""})
    return out


def opts(rows, label="name", value="id"):
    return [(r[value], r[label]) for r in rows]


def tax_options(db, current=None):
    return [(t["id"], t["name"], t["rate"]) for t in tax_groups(db, active_only=False)
            if t["active"] or t["id"] == current]
