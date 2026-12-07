"""Purchase & Inventory → Stock: stock levels per store (with reorder alerts), batches and expiry,
the movement ledger, stock transfers between stores (Main Store → sub-stores, first expiry
first out) and stock adjustments (opening stock, physical count differences, damage, expiry
write-off)."""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .inventory import (ITEM_TYPES, check_item, check_qty, doc_no, form_lines, issue_fefo, num, stock_in, stock_levels,
                        stock_out, stores, uid, with_labels)
from .modules import can, require
from .purchase import fmt, q3, store_opts

stock = Blueprint("stock", __name__, url_prefix="/stock")
transfers = Blueprint("transfers", __name__, url_prefix="/stock/transfers")
adjust = Blueprint("adjust", __name__, url_prefix="/stock/adjustments")

ADJ_REASONS = ["Opening stock", "Physical count", "Damaged", "Expired write-off", "Consumed (department use)", "Other"]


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
    x = db.execute("""SELECT t.*, a.name AS from_store, b.name AS to_store, u.full_name AS created_name
                      FROM stock_transfers t JOIN inv_stores a ON a.id = t.from_store_id JOIN inv_stores b ON b.id = t.to_store_id
                      LEFT JOIN users u ON u.id = t.created_by WHERE t.id = ?""", (tid,)).fetchone()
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
                           help="Move stock between stores, e.g. from the Main Store to the pharmacy. Batches are taken first expiry first; expired stock is not transferred.",
                           new=[("New transfer", url_for("transfers.new"))] if can("inv_transfers", "create") else [],
                           cols=[("Transfer no.", "transfer_no", ""), ("From", "from_store", ""), ("To", "to_store", ""),
                                 ("Items", "n_items", "right"), ("Remarks", "remarks", ""), ("By", "created_name", ""),
                                 ("At", "at", "nowrap")])


@transfers.route("/new", methods=("GET", "POST"))
def new():
    require("inv_transfers", "create")
    db = get_db()
    main = db.execute("SELECT id FROM inv_stores WHERE store_type = 'Main' AND active = 1 ORDER BY id LIMIT 1").fetchone()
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
        if head["from_store_id"] and head["from_store_id"] == head["to_store_id"]:
            errors.append("Choose two different stores.")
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
                taken = issue_fefo(db, head["from_store_id"], it["id"], qty, "Transfer out", no, tid)
                if taken is None:
                    errors.append(f"Line {n}: not enough usable stock of {it['brand_name']} in the source store.")
                    continue
                for bid, qv in taken:
                    b = db.execute("SELECT * FROM stock_batches WHERE id = ?", (bid,)).fetchone()
                    stock_in(db, head["to_store_id"], it["id"], qv, "Transfer in", no, tid, b["batch_no"], b["expiry_date"],
                             b["cost_rate"], b["mrp"], b["vendor_id"])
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
        help="Stock leaves the source store first expiry first and arrives in the destination with the same batch, expiry and cost.",
        fields=[{"name": "from_store_id", "label": "From store", "type": "select", "required": True,
                 "options": store_opts(db, head["from_store_id"]), "value": head["from_store_id"]},
                {"name": "to_store_id", "label": "To store", "type": "select", "required": True,
                 "options": store_opts(db, head["to_store_id"]), "value": head["to_store_id"]},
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
        facts=[("From", x["from_store"]), ("To", x["to_store"]), ("Remarks", x["remarks"])],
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
                           help="Opening stock, physical count differences, damage and expiry write-offs. Positive quantities add stock (enter batch, expiry and cost); negative quantities take it out of the batch given, or first expiry first.",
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
