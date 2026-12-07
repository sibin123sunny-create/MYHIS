"""Purchase & Inventory → Stock: stock levels per store (with reorder alerts), batches and expiry,
the movement ledger, manual stock entry (item, batch, expiry, cost, selling price, tax), store
requests (a sub-store asks its main store for items; the main store issues them), stock transfers
from main stores to sub-stores (first expiry first out) and stock adjustments (physical count
differences, damage, expiry write-off)."""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .inventory import (ITEM_TYPES, available, check_item, check_qty, doc_no, form_lines, num, stock_in, stock_levels,
                        stock_out, stores, tax_options, transfer, uid, with_labels)
from .modules import can, require
from .purchase import PRIORITIES, fmt, q3, store_opts, tab_counts, vendor_opts

stock = Blueprint("stock", __name__, url_prefix="/stock")
transfers = Blueprint("transfers", __name__, url_prefix="/stock/transfers")
adjust = Blueprint("adjust", __name__, url_prefix="/stock/adjustments")
entry = Blueprint("stockentry", __name__, url_prefix="/stock/entries")
sreq = Blueprint("storereq", __name__, url_prefix="/stock/requests")

ADJ_REASONS = ["Physical count", "Damaged", "Expired write-off", "Consumed (department use)", "Other"]


@stock.route("/")
def index():
    db = get_db()
    store_id = request.args.get("store_id", type=int)
    item_type = request.args.get("type", "")
    q = request.args.get("q", "").strip()
    low = request.args.get("low") == "1"
    in_stock = request.args.get("all") != "1"
    rows = stock_levels(db, store_id, item_type if item_type in ITEM_TYPES else None, q, low)
    if in_stock and not low:
        rows = [r for r in rows if r["qty"] > 0]
    soon = (date.today() + timedelta(days=90)).isoformat()
    today = date.today().isoformat()
    out = []
    for r in rows:
        cls = ""
        if r["reorder_level"] and r["qty"] - r["expired_qty"] <= r["reorder_level"]:
            cls = "warn"
        if r["expired_qty"] > 0:
            cls = "bad"
        out.append({**dict(r), "cls": cls, "expiring": r["next_expiry"] and r["next_expiry"] <= soon,
                    "expired": r["next_expiry"] and r["next_expiry"] < today})
    total = sum(r["value"] for r in rows)
    return render_template("inv/stock_levels.html", rows=out, stores=stores(db), store_id=store_id, item_type=item_type,
                           item_types=ITEM_TYPES, q=q, low=low, in_stock=in_stock, total=total)


@stock.route("/item/<int:iid>")
def item(iid):
    db = get_db()
    it = db.execute("SELECT * FROM drug_items WHERE id = ?", (iid,)).fetchone()
    if it is None:
        abort(404)
    store_id = request.args.get("store_id", type=int)
    batches = db.execute("""SELECT b.*, s.name AS store, v.name AS vendor FROM stock_batches b JOIN inv_stores s ON s.id = b.store_id
                            LEFT JOIN vendors v ON v.id = b.vendor_id WHERE b.item_id = ? AND b.qty != 0
                            AND (? IS NULL OR b.store_id = ?) ORDER BY s.name, b.expiry_date IS NULL, b.expiry_date""",
                         (iid, store_id, store_id)).fetchall()
    moves = db.execute("""SELECT m.*, s.name AS store, b.batch_no, u.full_name AS user_name FROM stock_moves m
                          JOIN inv_stores s ON s.id = m.store_id LEFT JOIN stock_batches b ON b.id = m.batch_id
                          LEFT JOIN users u ON u.id = m.user_id WHERE m.item_id = ? AND (? IS NULL OR m.store_id = ?)
                          ORDER BY m.id DESC LIMIT 200""", (iid, store_id, store_id)).fetchall()
    return render_template("inv/stock_item.html", it=it, batches=batches, moves=moves, stores=stores(db), store_id=store_id,
                           today=date.today().isoformat())


@stock.route("/expiry")
def expiry():
    db = get_db()
    days = request.args.get("days", 90, type=int)
    store_id = request.args.get("store_id", type=int)
    until = (date.today() + timedelta(days=max(days, 0))).isoformat()
    rows = db.execute("""SELECT b.*, i.brand_name, i.code, i.uom, s.name AS store, v.name AS vendor
                         FROM stock_batches b JOIN drug_items i ON i.id = b.item_id JOIN inv_stores s ON s.id = b.store_id
                         LEFT JOIN vendors v ON v.id = b.vendor_id
                         WHERE b.qty > 0 AND b.expiry_date IS NOT NULL AND b.expiry_date <= ? AND (? IS NULL OR b.store_id = ?)
                         ORDER BY b.expiry_date, i.brand_name""", (until, store_id, store_id)).fetchall()
    return render_template("inv/stock_expiry.html", rows=rows, days=days, stores=stores(db), store_id=store_id,
                           today=date.today().isoformat(), value=sum(r["qty"] * r["cost_rate"] for r in rows))


@stock.route("/moves")
def moves():
    db = get_db()
    store_id = request.args.get("store_id", type=int)
    kind = request.args.get("kind", "")
    d_from = request.args.get("from") or (date.today() - timedelta(days=30)).isoformat()
    d_to = request.args.get("to") or date.today().isoformat()
    q = request.args.get("q", "").strip()
    where, params = ["date(m.at) BETWEEN ? AND ?"], [d_from, d_to]
    if store_id:
        where.append("m.store_id = ?")
        params.append(store_id)
    if kind:
        where.append("m.kind = ?")
        params.append(kind)
    if q:
        where.append("(i.brand_name LIKE ? OR i.code LIKE ? OR m.ref_no LIKE ?)")
        params += [f"%{q}%", q + "%", f"%{q}%"]
    rows = db.execute(f"""SELECT m.*, i.brand_name, i.code, s.name AS store, b.batch_no, u.full_name AS user_name
                          FROM stock_moves m JOIN drug_items i ON i.id = m.item_id JOIN inv_stores s ON s.id = m.store_id
                          LEFT JOIN stock_batches b ON b.id = m.batch_id LEFT JOIN users u ON u.id = m.user_id
                          WHERE {' AND '.join(where)} ORDER BY m.id DESC LIMIT 500""", params).fetchall()
    kinds = [r[0] for r in db.execute("SELECT DISTINCT kind FROM stock_moves ORDER BY kind")]
    return render_template("inv/stock_moves.html", rows=rows, stores=stores(db), store_id=store_id, kind=kind, kinds=kinds,
                           d_from=d_from, d_to=d_to, q=q)


# ---------------- transfers ----------------

def get_transfer(db, tid):
    x = db.execute("""SELECT t.*, a.name AS from_store, b.name AS to_store, u.full_name AS created_name, r.req_no
                      FROM stock_transfers t JOIN inv_stores a ON a.id = t.from_store_id JOIN inv_stores b ON b.id = t.to_store_id
                      LEFT JOIN users u ON u.id = t.created_by LEFT JOIN store_requests r ON r.id = t.request_id
                      WHERE t.id = ?""", (tid,)).fetchone()
    if x is None:
        abort(404)
    return x


@transfers.route("/")
def index():
    db = get_db()
    q = request.args.get("q", "").strip()
    rows = db.execute("""SELECT t.*, a.name AS from_store, b.name AS to_store, u.full_name AS created_name,
                                (SELECT COUNT(DISTINCT item_id) FROM stock_moves m WHERE m.kind = 'Transfer in' AND m.ref_id = t.id) AS n_items
                         FROM stock_transfers t JOIN inv_stores a ON a.id = t.from_store_id JOIN inv_stores b ON b.id = t.to_store_id
                         LEFT JOIN users u ON u.id = t.created_by WHERE t.transfer_no LIKE ? ORDER BY t.id DESC LIMIT 300""",
                      (f"%{q}%",)).fetchall()
    rows = [{**dict(r), "_url": url_for("transfers.view", tid=r["id"]), "at": r["created_at"][:16]} for r in rows]
    return render_template("inv/list.html", title="Stock Transfers", rows=rows, q=q,
                           help="Stock moved from main stores to sub-stores, directly or to issue a store request. Batches are taken first expiry first; expired stock is not transferred.",
                           new=[("New transfer", url_for("transfers.new"))] if can("inv_transfers", "create") else [],
                           cols=[("Transfer no.", "transfer_no", ""), ("From", "from_store", ""), ("To", "to_store", ""),
                                 ("Items", "n_items", "right"), ("Remarks", "remarks", ""), ("By", "created_name", ""),
                                 ("At", "at", "nowrap")])


@transfers.route("/new", methods=("GET", "POST"))
def new():
    require("inv_transfers", "create")
    db = get_db()
    main = db.execute("SELECT id FROM inv_stores WHERE store_type = 'Main' AND active = 1 ORDER BY id LIMIT 1").fetchone()
    mains = [(s_["id"], s_["name"]) for s_ in stores(db, kind="Main")]
    subs = [(s_["id"], s_["name"]) for s_ in stores(db, kind="Sub")]
    head = {"from_store_id": request.args.get("from", type=int) or (main["id"] if main else None),
            "to_store_id": request.args.get("to", type=int), "remarks": None}
    rows = [{}]
    if request.method == "POST":
        f = request.form
        head = {"from_store_id": f.get("from_store_id", type=int), "to_store_id": f.get("to_store_id", type=int),
                "remarks": f.get("remarks", "").strip()[:300] or None}
        rows = form_lines(f, ["item_id", "qty"])
        errors, lines = [], []
        for k, label in (("from_store_id", "from"), ("to_store_id", "to")):
            if not head[k] or not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND active = 1", (head[k],)).fetchone():
                errors.append(f"Choose the store to transfer {label}.")
        if not errors and not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND store_type = 'Main'",
                                         (head["from_store_id"],)).fetchone():
            errors.append("Transfers go from a main store: a sub-store asks for items with a store request.")
        if not errors and not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND store_type = 'Sub'",
                                         (head["to_store_id"],)).fetchone():
            errors.append("Transfer to a sub-store.")
        for n, r in enumerate(rows, 1):
            it = check_item(db, r["item_id"], errors, n, active=False)
            qty = check_qty(r["qty"], errors, n)
            lines.append((it, qty))
        if not rows:
            errors.append("Add at least one item.")
        if not errors:
            no = doc_no(db, "stock_transfers", "transfer_no", "TRF")
            tid = db.execute("INSERT INTO stock_transfers (transfer_no, from_store_id, to_store_id, remarks, created_by) "
                             "VALUES (?, ?, ?, ?, ?)", (no, *head.values(), uid())).lastrowid
            for n, (it, qty) in enumerate(lines, 1):
                if transfer(db, head["from_store_id"], head["to_store_id"], it["id"], qty, no, tid) is None:
                    errors.append(f"Line {n}: not enough usable stock of {it['brand_name']} in the source store.")
            if not errors:
                audit("create", "stock_transfer", tid)
                db.commit()
                flash(f"{no}: stock moved.", "success")
                return redirect(url_for("transfers.view", tid=tid))
            db.rollback()
        for m in errors:
            flash(m, "error")
        rows = with_labels(db, rows)
    return render_template(
        "inv/doc_form.html", title="New stock transfer", back=url_for("transfers.index"),
        help="From a main store to a sub-store. Stock leaves first expiry first and arrives with the same batch, expiry, cost and selling price.",
        fields=[{"name": "from_store_id", "label": "From main store", "type": "select", "required": True,
                 "options": mains, "value": head["from_store_id"]},
                {"name": "to_store_id", "label": "To sub-store", "type": "select", "required": True,
                 "options": subs, "value": head["to_store_id"]},
                {"name": "remarks", "label": "Remarks", "type": "textarea", "value": head["remarks"], "max": 300}],
        cols=[{"name": "item_id", "label": "Item", "type": "item"}, {"name": "uom", "label": "Unit", "type": "static", "fill": "uom"},
              {"name": "stock", "label": "In source store", "type": "static", "fill": "stock", "cls": "right"},
              {"name": "qty", "label": "Quantity", "type": "num"}],
        rows=rows or [{}], store_sel="from_store_id", taxes=[], buttons=[("save", "Transfer", "primary")])


@transfers.route("/<int:tid>")
def view(tid):
    db = get_db()
    x = get_transfer(db, tid)
    lines = db.execute("""SELECT m.*, i.brand_name, i.code, i.uom, b.batch_no, b.expiry_date FROM stock_moves m
                          JOIN drug_items i ON i.id = m.item_id LEFT JOIN stock_batches b ON b.id = m.batch_id
                          WHERE m.kind = 'Transfer in' AND m.ref_id = ? ORDER BY m.id""", (tid,)).fetchall()
    return render_template(
        "inv/doc_view.html", title="Stock transfer", number=x["transfer_no"], status="Done", back=url_for("transfers.index"),
        facts=[("From", x["from_store"]), ("To", x["to_store"]), ("Store request", x["req_no"]), ("Remarks", x["remarks"])],
        cols=[("Item", "brand_name", ""), ("Batch", "batch_no", "mono"), ("Expiry", "expiry_date", ""),
              ("Quantity", "qty_s", "right"), ("Unit", "uom", "")],
        lines=[dict(r, qty_s=q3(r["qty"])) for r in lines], actions=[],
        trail=[f"By {x['created_name'] or '—'} on {x['created_at']}"])


# ---------------- adjustments ----------------

@adjust.route("/")
def index():
    db = get_db()
    q = request.args.get("q", "").strip()
    rows = db.execute("""SELECT a.*, s.name AS store, u.full_name AS created_name,
                                (SELECT COUNT(*) FROM stock_moves m WHERE m.kind = 'Adjustment' AND m.ref_id = a.id) AS n_lines,
                                (SELECT COALESCE(SUM(m.qty * b.cost_rate), 0) FROM stock_moves m JOIN stock_batches b ON b.id = m.batch_id
                                 WHERE m.kind = 'Adjustment' AND m.ref_id = a.id) AS value
                         FROM stock_adjustments a JOIN inv_stores s ON s.id = a.store_id LEFT JOIN users u ON u.id = a.created_by
                         WHERE a.adj_no LIKE ? ORDER BY a.id DESC LIMIT 300""", (f"%{q}%",)).fetchall()
    rows = [{**dict(r), "_url": url_for("adjust.view", aid=r["id"]), "value_s": fmt(r["value"]), "at": r["created_at"][:16]}
            for r in rows]
    return render_template("inv/list.html", title="Stock Adjustments", rows=rows, q=q,
                           help="Physical count differences, damage and expiry write-offs. Positive quantities add stock (enter batch, expiry and cost); negative quantities take it out of the batch given, or first expiry first. New stock is entered in Stock Entry.",
                           new=[("New adjustment", url_for("adjust.new"))] if can("inv_adjust", "create") else [],
                           cols=[("Adjustment no.", "adj_no", ""), ("Store", "store", ""), ("Reason", "reason", ""),
                                 ("Lines", "n_lines", "right"), ("Value", "value_s", "right"), ("By", "created_name", ""),
                                 ("At", "at", "nowrap")])


@adjust.route("/new", methods=("GET", "POST"))
def new():
    require("inv_adjust", "create")
    db = get_db()
    head = {"store_id": request.args.get("store_id", type=int), "reason": "Physical count", "note": None}
    rows = [{}]
    if request.method == "POST":
        f = request.form
        head = {"store_id": f.get("store_id", type=int), "reason": f.get("reason", ""), "note": f.get("note", "").strip()[:200] or None}
        rows = form_lines(f, ["item_id", "batch_no", "expiry_date", "qty", "cost", "mrp"])
        errors, lines = [], []
        if not head["store_id"] or not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND active = 1",
                                                  (head["store_id"],)).fetchone():
            errors.append("Choose the store.")
        if head["reason"] not in ADJ_REASONS:
            errors.append("Choose the reason.")
        for n, r in enumerate(rows, 1):
            it = check_item(db, r["item_id"], errors, n, active=False)
            qty = check_qty(r["qty"], errors, n, negative=True)
            cost, mrp = num(r["cost"], 0), num(r["mrp"])
            if qty and qty > 0:
                if cost is False or cost < 0:
                    errors.append(f"Line {n}: cost must be a number.")
                if it and it["track_expiry"] and (not r["batch_no"] or not r["expiry_date"]):
                    errors.append(f"Line {n}: {it['brand_name']} needs the batch number and expiry date.")
            lines.append((it, qty, r, cost if cost is not False else 0, mrp if mrp is not False else None))
        if not rows:
            errors.append("Add at least one item.")
        if not errors:
            no = doc_no(db, "stock_adjustments", "adj_no", "ADJ")
            reason = head["reason"] + (f": {head['note']}" if head["note"] else "")
            aid = db.execute("INSERT INTO stock_adjustments (adj_no, store_id, reason, created_by) VALUES (?, ?, ?, ?)",
                             (no, head["store_id"], reason, uid())).lastrowid
            for n, (it, qty, r, cost, mrp) in enumerate(lines, 1):
                if qty > 0:
                    stock_in(db, head["store_id"], it["id"], qty, "Adjustment", no, aid, r["batch_no"][:40] or None,
                             r["expiry_date"] or None, cost, mrp, note=head["reason"])
                    continue
                need = -qty
                if r["batch_no"]:
                    b = db.execute("""SELECT * FROM stock_batches WHERE store_id = ? AND item_id = ? AND batch_no = ? AND qty > 0
                                      ORDER BY expiry_date LIMIT 1""", (head["store_id"], it["id"], r["batch_no"])).fetchone()
                    if not b or not stock_out(db, b["id"], need, "Adjustment", no, aid, head["reason"]):
                        errors.append(f"Line {n}: batch {r['batch_no']} of {it['brand_name']} does not hold {q3(need)} in this store.")
                else:
                    # expired stock can be written off too: take from any batch, earliest expiry first
                    left = need
                    for b in db.execute("""SELECT * FROM stock_batches WHERE store_id = ? AND item_id = ? AND qty > 0
                                           ORDER BY expiry_date IS NULL, expiry_date, id""", (head["store_id"], it["id"])).fetchall():
                        take = min(b["qty"], left)
                        stock_out(db, b["id"], take, "Adjustment", no, aid, head["reason"])
                        left -= take
                        if left <= 1e-9:
                            break
                    if left > 1e-9:
                        errors.append(f"Line {n}: the store holds less than {q3(need)} of {it['brand_name']}.")
            if not errors:
                audit("create", "stock_adjustment", aid)
                db.commit()
                flash(f"{no} saved.", "success")
                return redirect(url_for("adjust.view", aid=aid))
            db.rollback()
        for m in errors:
            flash(m, "error")
        rows = with_labels(db, rows)
    return render_template(
        "inv/doc_form.html", title="New stock adjustment", back=url_for("adjust.index"),
        help="Enter + quantities to add stock (opening stock, count surplus) with batch, expiry and unit cost; "
             "− quantities to take stock out (count shortage, damage, expiry). Leave the batch empty to take the earliest expiry first.",
        fields=[{"name": "store_id", "label": "Store", "type": "select", "required": True,
                 "options": store_opts(db, head["store_id"]), "value": head["store_id"]},
                {"name": "reason", "label": "Reason", "type": "select", "required": True, "no_blank": True,
                 "options": [(r, r) for r in ADJ_REASONS], "value": head["reason"]},
                {"name": "note", "label": "Details", "value": head["note"], "max": 200}],
        cols=[{"name": "item_id", "label": "Item", "type": "item"},
              {"name": "stock", "label": "In store", "type": "static", "fill": "stock", "cls": "right"},
              {"name": "batch_no", "label": "Batch", "type": "text", "w": "7rem", "max": 40},
              {"name": "expiry_date", "label": "Expiry (for +)", "type": "date"},
              {"name": "qty", "label": "± Quantity", "type": "num", "negative": True},
              {"name": "cost", "label": "Unit cost (for +)", "type": "num", "fill": "rate"},
              {"name": "mrp", "label": "MRP", "type": "num", "w": "5.5rem"}],
        rows=rows or [{}], store_sel="store_id", taxes=[], buttons=[("save", "Save adjustment", "primary")])


@adjust.route("/<int:aid>")
def view(aid):
    db = get_db()
    x = db.execute("""SELECT a.*, s.name AS store, u.full_name AS created_name FROM stock_adjustments a
                      JOIN inv_stores s ON s.id = a.store_id LEFT JOIN users u ON u.id = a.created_by WHERE a.id = ?""",
                   (aid,)).fetchone()
    if x is None:
        abort(404)
    lines = db.execute("""SELECT m.*, i.brand_name, i.uom, b.batch_no, b.expiry_date, b.cost_rate FROM stock_moves m
                          JOIN drug_items i ON i.id = m.item_id LEFT JOIN stock_batches b ON b.id = m.batch_id
                          WHERE m.kind = 'Adjustment' AND m.ref_id = ? ORDER BY m.id""", (aid,)).fetchall()
    return render_template(
        "inv/doc_view.html", title="Stock adjustment", number=x["adj_no"], status="Done", back=url_for("adjust.index"),
        facts=[("Store", x["store"]), ("Reason", x["reason"])],
        cols=[("Item", "brand_name", ""), ("Batch", "batch_no", "mono"), ("Expiry", "expiry_date", ""),
              ("Quantity", "qty_s", "right"), ("Unit cost", "cost_s", "right"), ("Value", "value_s", "right")],
        lines=[dict(r, qty_s=("+" if r["qty"] > 0 else "") + q3(r["qty"]), cost_s=fmt(r["cost_rate"]),
                    value_s=fmt(r["qty"] * (r["cost_rate"] or 0))) for r in lines],
        actions=[], trail=[f"By {x['created_name'] or '—'} on {x['created_at']}"])


# ---------------- manual stock entry ----------------

ENTRY_FIELDS = ["item_id", "batch_no", "expiry_date", "qty", "cost", "sale_price", "tax_group_id"]


@entry.route("/")
def index():
    db = get_db()
    q = request.args.get("q", "").strip()
    rows = db.execute("""SELECT x.*, s.name AS store, v.name AS vendor, u.full_name AS created_name,
                                (SELECT COUNT(*) FROM stock_moves m WHERE m.kind = 'Stock entry' AND m.ref_id = x.id) AS n_lines,
                                (SELECT COALESCE(SUM(m.qty * b.cost_rate), 0) FROM stock_moves m JOIN stock_batches b ON b.id = m.batch_id
                                 WHERE m.kind = 'Stock entry' AND m.ref_id = x.id) AS value
                         FROM stock_entries x JOIN inv_stores s ON s.id = x.store_id LEFT JOIN vendors v ON v.id = x.vendor_id
                         LEFT JOIN users u ON u.id = x.created_by
                         WHERE x.entry_no LIKE ? OR x.reference LIKE ? ORDER BY x.id DESC LIMIT 300""",
                      (f"%{q}%", f"%{q}%")).fetchall()
    rows = [{**dict(r), "_url": url_for("stockentry.view", xid=r["id"]), "value_s": fmt(r["value"]), "at": r["created_at"][:16]}
            for r in rows]
    return render_template("inv/list.html", title="Stock Entry", rows=rows, q=q, search_hint="Entry no. or reference",
                           help="Add stock manually (opening stock, a local purchase, a donation): item, batch, expiry, cost, selling price and tax.",
                           new=[("New stock entry", url_for("stockentry.new"))] if can("inv_entry", "create") else [],
                           cols=[("Entry no.", "entry_no", ""), ("Store", "store", ""), ("Supplier", "vendor", ""),
                                 ("Reference", "reference", ""), ("Lines", "n_lines", "right"), ("Value (cost)", "value_s", "right"),
                                 ("By", "created_name", ""), ("At", "at", "nowrap")])


@entry.route("/new", methods=("GET", "POST"))
def new():
    require("inv_entry", "create")
    db = get_db()
    head = {"store_id": request.args.get("store_id", type=int), "vendor_id": None, "reference": None, "remarks": None}
    rows = [{}]
    if request.method == "POST":
        f = request.form
        head = {"store_id": f.get("store_id", type=int), "vendor_id": f.get("vendor_id", type=int),
                "reference": f.get("reference", "").strip()[:60] or None, "remarks": f.get("remarks", "").strip()[:300] or None}
        rows = form_lines(f, ENTRY_FIELDS)
        errors, lines = [], []
        if not head["store_id"] or not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND active = 1",
                                                  (head["store_id"],)).fetchone():
            errors.append("Choose the store the stock goes into.")
        if head["vendor_id"] and not db.execute("SELECT 1 FROM vendors WHERE id = ?", (head["vendor_id"],)).fetchone():
            errors.append("Choose the supplier from the list.")
        today = date.today().isoformat()
        for n, r in enumerate(rows, 1):
            it = check_item(db, r["item_id"], errors, n)
            qty = check_qty(r["qty"], errors, n)
            cost, price = num(r["cost"]), num(r["sale_price"])
            tax = int(r["tax_group_id"]) if r["tax_group_id"].isdigit() else None
            if not r["batch_no"]:
                errors.append(f"Line {n}: enter the batch number.")
            if it and it["track_expiry"] and not r["expiry_date"]:
                errors.append(f"Line {n}: enter the expiry date of {it['brand_name']}.")
            elif r["expiry_date"] and r["expiry_date"] <= today:
                errors.append(f"Line {n}: the expiry date is already past.")
            if cost is None or cost is False or cost < 0:
                errors.append(f"Line {n}: enter the cost price.")
            if price is None or price is False or price < 0:
                errors.append(f"Line {n}: enter the selling price.")
            elif cost not in (None, False) and price < cost:
                errors.append(f"Line {n}: the selling price is below the cost price.")
            if not tax or not db.execute("SELECT 1 FROM tax_groups WHERE id = ?", (tax,)).fetchone():
                errors.append(f"Line {n}: choose the tax (VAT / GST); use Nil (0%) for items without tax.")
            lines.append((it, qty, r, cost, price, tax))
        if not rows:
            errors.append("Add at least one item.")
        if errors:
            for m in errors:
                flash(m, "error")
            rows = with_labels(db, rows)
        else:
            no = doc_no(db, "stock_entries", "entry_no", "SE")
            xid = db.execute("""INSERT INTO stock_entries (entry_no, store_id, vendor_id, reference, remarks, created_by)
                                VALUES (?, ?, ?, ?, ?, ?)""", (no, *head.values(), uid())).lastrowid
            for it, qty, r, cost, price, tax in lines:
                stock_in(db, head["store_id"], it["id"], qty, "Stock entry", no, xid, r["batch_no"][:40],
                         r["expiry_date"] or None, round(cost, 4), price, head["vendor_id"], sale_price=price, tax_group_id=tax)
            audit("create", "stock_entry", xid)
            db.commit()
            flash(f"{no}: stock added.", "success")
            return redirect(url_for("stockentry.view", xid=xid))
    return render_template(
        "inv/doc_form.html", title="New stock entry", back=url_for("stockentry.index"),
        help="Every column is required (expiry only for items that track it). The selling price and tax stay with the batch: "
             "the pharmacy bills medicines at their batch's selling price.",
        fields=[{"name": "store_id", "label": "Store", "type": "select", "required": True,
                 "options": store_opts(db, head["store_id"]), "value": head["store_id"]},
                {"name": "vendor_id", "label": "Supplier (optional)", "type": "select",
                 "options": vendor_opts(db, head["vendor_id"]), "value": head["vendor_id"]},
                {"name": "reference", "label": "Reference (bill / note no.)", "value": head["reference"], "max": 60},
                {"name": "remarks", "label": "Remarks", "type": "textarea", "value": head["remarks"], "max": 300}],
        cols=[{"name": "item_id", "label": "Item", "type": "item"},
              {"name": "uom", "label": "Unit", "type": "static", "fill": "uom"},
              {"name": "batch_no", "label": "Batch no.", "type": "text", "w": "7rem", "max": 40},
              {"name": "expiry_date", "label": "Expiry", "type": "date"},
              {"name": "qty", "label": "Quantity", "type": "num", "w": "5.5rem"},
              {"name": "cost", "label": "Cost price", "type": "num", "fill": "rate"},
              {"name": "sale_price", "label": "Selling price", "type": "num", "fill": "price"},
              {"name": "tax_group_id", "label": "Tax (VAT / GST)", "type": "tax"}],
        rows=rows or [{}], store_sel="store_id", taxes=tax_options(db), buttons=[("save", "Add stock", "primary")])


@entry.route("/<int:xid>")
def view(xid):
    db = get_db()
    x = db.execute("""SELECT x.*, s.name AS store, v.name AS vendor, u.full_name AS created_name FROM stock_entries x
                      JOIN inv_stores s ON s.id = x.store_id LEFT JOIN vendors v ON v.id = x.vendor_id
                      LEFT JOIN users u ON u.id = x.created_by WHERE x.id = ?""", (xid,)).fetchone()
    if x is None:
        abort(404)
    lines = db.execute("""SELECT m.qty, i.brand_name, i.uom, b.batch_no, b.expiry_date, b.cost_rate, b.sale_price, t.name AS tax_name
                          FROM stock_moves m JOIN drug_items i ON i.id = m.item_id JOIN stock_batches b ON b.id = m.batch_id
                          LEFT JOIN tax_groups t ON t.id = b.tax_group_id
                          WHERE m.kind = 'Stock entry' AND m.ref_id = ? ORDER BY m.id""", (xid,)).fetchall()
    return render_template(
        "inv/doc_view.html", title="Stock entry", number=x["entry_no"], status="Done", back=url_for("stockentry.index"),
        facts=[("Store", x["store"]), ("Supplier", x["vendor"]), ("Reference", x["reference"]), ("Remarks", x["remarks"])],
        cols=[("Item", "brand_name", ""), ("Batch", "batch_no", "mono"), ("Expiry", "expiry_date", ""),
              ("Quantity", "qty_s", "right"), ("Cost price", "cost_s", "right"), ("Selling price", "price_s", "right"),
              ("Tax", "tax_name", ""), ("Value (cost)", "value_s", "right")],
        lines=[dict(r, qty_s=q3(r["qty"]), cost_s=fmt(r["cost_rate"]), price_s=fmt(r["sale_price"]),
                    value_s=fmt(r["qty"] * r["cost_rate"])) for r in lines],
        actions=[], trail=[f"By {x['created_name'] or '—'} on {x['created_at']}"])


# ---------------- store requests (sub-store → main store) ----------------

REQ_TABS = ["Pending", "Partly issued", "Issued", "Closed", "Rejected", "Cancelled", "All"]


def get_request(db, rid):
    x = db.execute("""SELECT x.*, a.name AS from_store, b.name AS to_store, cu.full_name AS created_name,
                             au.full_name AS closed_name
                      FROM store_requests x JOIN inv_stores a ON a.id = x.from_store_id JOIN inv_stores b ON b.id = x.to_store_id
                      LEFT JOIN users cu ON cu.id = x.created_by LEFT JOIN users au ON au.id = x.closed_by WHERE x.id = ?""",
                   (rid,)).fetchone()
    if x is None:
        abort(404)
    return x


def request_lines(db, x):
    return db.execute("""SELECT l.*, i.brand_name, i.code, i.uom,
                                (SELECT COALESCE(SUM(qty), 0) FROM stock_batches b WHERE b.item_id = l.item_id
                                 AND b.store_id = ?) AS from_stock
                         FROM store_request_lines l JOIN drug_items i ON i.id = l.item_id
                         WHERE l.request_id = ? ORDER BY l.id""", (x["from_store_id"], x["id"])).fetchall()


@sreq.route("/")
def index():
    db = get_db()
    tab = request.args.get("tab", "Pending")
    tab = tab if tab in REQ_TABS else "Pending"
    q = request.args.get("q", "").strip()
    where, params = [], []
    if tab != "All":
        where.append("x.status = ?")
        params.append(tab)
    if q:
        where.append("x.req_no LIKE ?")
        params.append(f"%{q}%")
    rows = db.execute(f"""SELECT x.*, a.name AS from_store, b.name AS to_store, cu.full_name AS created_name,
                                 (SELECT COUNT(*) FROM store_request_lines l WHERE l.request_id = x.id) AS n_lines
                          FROM store_requests x JOIN inv_stores a ON a.id = x.from_store_id JOIN inv_stores b ON b.id = x.to_store_id
                          LEFT JOIN users cu ON cu.id = x.created_by
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY x.id DESC LIMIT 300""", params).fetchall()
    rows = [{**dict(r), "_url": url_for("storereq.view", rid=r["id"]), "at": r["created_at"][:16],
             "_cls": "warn" if r["priority"] == "Urgent" and r["status"] in ("Pending", "Partly issued") else ""} for r in rows]
    return render_template("inv/list.html", title="Store Requests", tabs=REQ_TABS, tab=tab, q=q, rows=rows,
                           counts=tab_counts(db, "store_requests", REQ_TABS) | {
                               "Partly issued": db.execute("SELECT COUNT(*) FROM store_requests WHERE status = 'Partly issued'").fetchone()[0]},
                           help="Sub-stores ask their main store for items; the main store issues them (a stock transfer), in full or in part.",
                           new=[("New request", url_for("storereq.new"))] if can("inv_requests", "create") else [],
                           cols=[("Request no.", "req_no", ""), ("From sub-store", "from_store", ""), ("To main store", "to_store", ""),
                                 ("Lines", "n_lines", "right"), ("Priority", "priority", ""), ("By", "created_name", ""),
                                 ("At", "at", "nowrap"), ("Status", "status", "")])


@sreq.route("/new", methods=("GET", "POST"))
def new():
    require("inv_requests", "create")
    db = get_db()
    subs = db.execute("""SELECT s.id, s.name, m.name AS main FROM inv_stores s JOIN inv_stores m ON m.id = s.main_store_id
                         WHERE s.store_type = 'Sub' AND s.active = 1 ORDER BY s.name""").fetchall()
    head = {"from_store_id": request.args.get("store_id", type=int), "priority": "Normal", "remarks": None}
    rows = [{}]
    if request.method == "POST":
        f = request.form
        head = {"from_store_id": f.get("from_store_id", type=int), "priority": f.get("priority", "Normal"),
                "remarks": f.get("remarks", "").strip()[:300] or None}
        rows = form_lines(f, ["item_id", "qty", "remarks"])
        errors, lines, seen = [], [], set()
        sub = db.execute("""SELECT s.*, m.active AS main_active FROM inv_stores s JOIN inv_stores m ON m.id = s.main_store_id
                            WHERE s.id = ? AND s.store_type = 'Sub' AND s.active = 1""", (head["from_store_id"],)).fetchone()
        if sub is None:
            errors.append("Choose the sub-store asking for the items.")
        elif not sub["main_active"]:
            errors.append("The main store supplying this sub-store is inactive.")
        if head["priority"] not in PRIORITIES:
            head["priority"] = "Normal"
        for n, r in enumerate(rows, 1):
            it = check_item(db, r["item_id"], errors, n)
            qty = check_qty(r["qty"], errors, n)
            if it and it["id"] in seen:
                errors.append(f"Line {n}: {it['brand_name']} is listed twice.")
            if it:
                seen.add(it["id"])
            lines.append((it["id"] if it else None, qty, r["remarks"][:200] or None))
        if not rows:
            errors.append("Add at least one item.")
        if errors:
            for m in errors:
                flash(m, "error")
            rows = with_labels(db, rows)
        else:
            no = doc_no(db, "store_requests", "req_no", "SR")
            rid = db.execute("""INSERT INTO store_requests (req_no, from_store_id, to_store_id, priority, remarks, created_by)
                                VALUES (?, ?, ?, ?, ?, ?)""",
                             (no, sub["id"], sub["main_store_id"], head["priority"], head["remarks"], uid())).lastrowid
            db.executemany("INSERT INTO store_request_lines (request_id, item_id, qty, remarks) VALUES (?, ?, ?, ?)",
                           [(rid, *ln) for ln in lines])
            audit("create", "store_request", rid)
            db.commit()
            flash(f"{no} sent to the main store.", "success")
            return redirect(url_for("storereq.view", rid=rid))
    return render_template(
        "inv/doc_form.html", title="New store request", back=url_for("storereq.index"),
        help="The request goes to the main store that supplies the sub-store (set in Master → Stores & Taxes).",
        fields=[{"name": "from_store_id", "label": "Sub-store asking", "type": "select", "required": True,
                 "options": [(s_["id"], f"{s_['name']} (from {s_['main']})") for s_ in subs], "value": head["from_store_id"]},
                {"name": "priority", "label": "Priority", "type": "select", "no_blank": True,
                 "options": [(p, p) for p in PRIORITIES], "value": head["priority"]},
                {"name": "remarks", "label": "Remarks", "type": "textarea", "value": head["remarks"], "max": 300}],
        cols=[{"name": "item_id", "label": "Item", "type": "item"}, {"name": "uom", "label": "Unit", "type": "static", "fill": "uom"},
              {"name": "stock", "label": "In this sub-store", "type": "static", "fill": "stock", "cls": "right"},
              {"name": "qty", "label": "Quantity", "type": "num"},
              {"name": "remarks", "label": "Remarks", "type": "text", "w": "12rem", "max": 200}],
        rows=rows or [{}], store_sel="from_store_id", taxes=[], buttons=[("save", "Send request", "primary")])


@sreq.route("/<int:rid>")
def view(rid):
    db = get_db()
    x = get_request(db, rid)
    lines = request_lines(db, x)
    open_ = x["status"] in ("Pending", "Partly issued")
    issuable = []
    for ln in lines:
        due = max(ln["qty"] - ln["issued_qty"], 0)
        have = available(db, x["to_store_id"], ln["item_id"])
        issuable.append({**dict(ln), "due": due, "main_stock": have, "suggest": min(due, have)})
    transfers_ = db.execute("SELECT id, transfer_no, created_at FROM stock_transfers WHERE request_id = ? ORDER BY id",
                            (rid,)).fetchall()
    return render_template("inv/store_request.html", x=x, lines=issuable, open_=open_, transfers=transfers_)


@sreq.route("/<int:rid>/issue", methods=("POST",))
def issue(rid):
    """The main store issues (part of) the request: a stock transfer to the sub-store."""
    require("inv_requests", "approve")
    db = get_db()
    x = get_request(db, rid)
    if x["status"] not in ("Pending", "Partly issued"):
        flash(f"{x['req_no']} is {x['status']}.", "error")
        return redirect(url_for("storereq.view", rid=rid))
    errors, picks = [], []
    for ln in request_lines(db, x):
        raw = request.form.get(f"issue_{ln['id']}", "").strip()
        if not raw:
            continue
        qv = num(raw)
        due = ln["qty"] - ln["issued_qty"]
        if qv is False or qv is None or qv < 0:
            errors.append(f"{ln['brand_name']}: enter a quantity.")
        elif qv > due + 1e-9:
            errors.append(f"{ln['brand_name']}: only {q3(due)} still requested.")
        elif qv > 0:
            picks.append((ln, qv))
    if not picks and not errors:
        errors.append("Enter the quantity to issue for at least one item.")
    if not errors:
        no = doc_no(db, "stock_transfers", "transfer_no", "TRF")
        tid = db.execute("""INSERT INTO stock_transfers (transfer_no, from_store_id, to_store_id, remarks, created_by, request_id)
                            VALUES (?, ?, ?, ?, ?, ?)""",
                         (no, x["to_store_id"], x["from_store_id"], f"Issue against {x['req_no']}", uid(), rid)).lastrowid
        for ln, qv in picks:
            if transfer(db, x["to_store_id"], x["from_store_id"], ln["item_id"], qv, no, tid) is None:
                errors.append(f"{ln['brand_name']}: not enough usable stock in {x['to_store']}.")
            else:
                db.execute("UPDATE store_request_lines SET issued_qty = issued_qty + ? WHERE id = ?", (qv, ln["id"]))
    if errors:
        db.rollback()
        for m in errors:
            flash(m, "error")
        return redirect(url_for("storereq.view", rid=rid))
    left = db.execute("SELECT COUNT(*) FROM store_request_lines WHERE request_id = ? AND issued_qty < qty - 1e-9",
                      (rid,)).fetchone()[0]
    db.execute("UPDATE store_requests SET status = ? WHERE id = ?", ("Partly issued" if left else "Issued", rid))
    if not left:
        db.execute("UPDATE store_requests SET closed_by = ?, closed_at = datetime('now', 'localtime') WHERE id = ?", (uid(), rid))
    audit("issue", "store_request", rid)
    db.commit()
    flash(f"{no}: items issued to {x['from_store']}" + (" (the rest is still pending)." if left else "."), "success")
    return redirect(url_for("storereq.view", rid=rid))


@sreq.route("/<int:rid>/close", methods=("POST",))
def close(rid):
    """Main store: reject a pending request, or close a partly issued one (the rest won't be issued).
    Requester: cancel a request nothing was issued for."""
    db = get_db()
    x = get_request(db, rid)
    action = request.form.get("action")
    note = request.form.get("note", "").strip()[:300]
    if action == "cancel":
        require("inv_requests", "cancel")
        ok, status = x["status"] == "Pending", "Cancelled"
    else:
        require("inv_requests", "approve")
        ok, status = x["status"] in ("Pending", "Partly issued"), "Rejected" if x["status"] == "Pending" else "Closed"
    if not ok:
        flash(f"{x['req_no']} is {x['status']}.", "error")
    elif not note and action != "cancel":
        flash("Give the reason.", "error")
    else:
        db.execute("""UPDATE store_requests SET status = ?, decision_note = ?, closed_by = ?,
                      closed_at = datetime('now', 'localtime') WHERE id = ?""", (status, note or None, uid(), rid))
        audit(status.lower(), "store_request", rid)
        db.commit()
        flash(f"{x['req_no']} {status.lower()}.", "success")
    return redirect(url_for("storereq.view", rid=rid))
