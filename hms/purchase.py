"""Purchase & Inventory → Purchase: purchase requests (PR) and their approval, requests for
quotation (RFQ) with quotation comparison and vendor selection, and purchase orders (PO) with
approval and print. Goods receipt and returns are in receiving.py; supplier invoices and
payments in payables.py.

PR   Draft → Pending → Approved → Ordered          (or Rejected → edited again, or Cancelled)
RFQ  Open → Closed (purchase orders made for the selected quotes) or Cancelled
PO   Draft → Pending → Approved → Partly received → Received (or Closed short, Rejected, Cancelled)
"""
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .errors import json_endpoint
from .auth import login_required
from .db import audit, get_db
from .inventory import (check_item, check_qty, doc_no, form_lines, item_search, last_rate, line_calc, num, r2,
                        sale_rate, stores, tax_options, tax_summary, uid, usable_batches, with_labels)
from .modules import MODULES, can, require

api = Blueprint("invapi", __name__, url_prefix="/inventory/api")
pr = Blueprint("pr", __name__, url_prefix="/purchase/requests")
rfq = Blueprint("rfq", __name__, url_prefix="/purchase/rfq")
po = Blueprint("po", __name__, url_prefix="/purchase/orders")

PRIORITIES = ["Normal", "Urgent"]
USERS_SQL = "LEFT JOIN users cu ON cu.id = x.created_by LEFT JOIN users au ON au.id = x.approved_by"


def fmt(v):
    return f"{(v or 0):,.2f}"


def q3(v):
    return f"{(v or 0):g}"


def vendors_list(db, current=None):
    return db.execute("SELECT id, code, name FROM vendors WHERE active = 1 OR id = ? ORDER BY name", (current or -1,)).fetchall()


def vendor_opts(db, current=None):
    return [(v["id"], f"{v['name']} ({v['code']})") for v in vendors_list(db, current)]


def store_opts(db, current=None):
    rows = stores(db, active_only=False)
    return [(s["id"], s["name"] + (" (Main)" if s["store_type"] == "Main" else "")) for s in rows
            if s["active"] or s["id"] == current]


def main_store_id(db):
    s = db.execute("SELECT id FROM inv_stores WHERE store_type = 'Main' AND active = 1 ORDER BY id LIMIT 1").fetchone()
    return s["id"] if s else None


def trail(x):
    out = [f"Created by {x['created_name'] or '—'} on {x['created_at']}"]
    if x["approved_at"]:
        out.append(f"{'Rejected' if x['status'] == 'Rejected' else 'Approved'} by {x['approved_name'] or '—'} on {x['approved_at']}")
    return out


def decide(db, table, rid, approve, note):
    db.execute(f"""UPDATE {table} SET status = ?, decision_note = ?, approved_by = ?,
                   approved_at = datetime('now', 'localtime') WHERE id = ?""",
               ("Approved" if approve else "Rejected", note or None, uid(), rid))


def tab_counts(db, table, tabs):
    rows = dict(db.execute(f"SELECT status, COUNT(*) FROM {table} GROUP BY status").fetchall())
    return {t: rows.get(t, 0) for t in tabs if t in ("Pending", "Draft", "Open", "Approved", "Partly received")}


# ---------------- item search for the line pickers ----------------

@api.route("/items")
@login_required
@json_endpoint
def items():
    if not any(can(m["key"], "view") for m in MODULES["inventory"]["menu"]) and not can("pharmacy_op", "view") and not can("pharmacy_ip", "view")             and not can("nursing_indent", "view"):
        abort(403)
    db = get_db()
    store_id = request.args.get("store_id", type=int)
    vendor_id = request.args.get("vendor_id", type=int)
    rows = item_search(db, request.args.get("q", ""), store_id)
    buyer = any(can(m["key"], "view") for m in MODULES["inventory"]["menu"])  # purchase prices only for purchasing users
    for r in rows:
        lr = last_rate(db, r["id"], vendor_id) if buyer else None
        r["rate"] = lr["rate"] if lr else None
        r["discount_pct"] = lr["discount_pct"] if lr else None
        r["stock"] = None if store_id is None else r["stock"]
        if store_id:   # what the next unit sells at in this store: the first batch to issue
            bs = usable_batches(db, store_id, r["id"])
            r["sale"] = sale_rate(bs[0], r["price"]) if bs else r["price"]
    return {"results": rows}


# ---------------- purchase requests ----------------

PR_TABS = ["Pending", "Draft", "Approved", "Ordered", "Rejected", "Cancelled", "All"]


def get_pr(db, pid):
    x = db.execute(f"""SELECT x.*, s.name AS store, cu.full_name AS created_name, au.full_name AS approved_name
                       FROM purchase_requests x JOIN inv_stores s ON s.id = x.store_id {USERS_SQL}
                       WHERE x.id = ?""", (pid,)).fetchone()
    if x is None:
        abort(404)
    return x


def pr_lines(db, pid):
    return db.execute("""SELECT l.*, i.brand_name, i.code, i.uom, i.item_type,
                                (SELECT COALESCE(SUM(b.qty), 0) FROM stock_batches b
                                 WHERE b.item_id = l.item_id AND b.store_id = x.store_id) AS store_stock
                         FROM pr_lines l JOIN drug_items i ON i.id = l.item_id
                         JOIN purchase_requests x ON x.id = l.pr_id WHERE l.pr_id = ? ORDER BY l.id""", (pid,)).fetchall()


@pr.route("/")
def index():
    db = get_db()
    tab = request.args.get("tab", "Pending")
    tab = tab if tab in PR_TABS else "Pending"
    q = request.args.get("q", "").strip()
    where, params = [], []
    if tab != "All":
        where.append("x.status = ?")
        params.append(tab)
    if q:
        where.append("x.pr_no LIKE ?")
        params.append(f"%{q}%")
    rows = db.execute(f"""SELECT x.*, s.name AS store, cu.full_name AS created_name,
                                 (SELECT COUNT(*) FROM pr_lines l WHERE l.pr_id = x.id) AS n_lines
                          FROM purchase_requests x JOIN inv_stores s ON s.id = x.store_id {USERS_SQL}
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY x.id DESC LIMIT 300""",
                      params).fetchall()
    rows = [{**dict(r), "_url": url_for("pr.view", pid=r["id"]), "created": r["created_at"][:16],
             "_cls": "warn" if r["priority"] == "Urgent" and r["status"] in ("Pending", "Approved") else ""} for r in rows]
    return render_template("inv/list.html", title="Purchase Requests", tabs=PR_TABS, tab=tab, q=q, rows=rows,
                           counts=tab_counts(db, "purchase_requests", PR_TABS),
                           help="Stores ask for items; an approver approves the request before quotations or orders are made.",
                           new=[("New request", url_for("pr.edit"))] if can("inv_pr", "create") else [],
                           cols=[("PR no.", "pr_no", ""), ("Store", "store", ""), ("Lines", "n_lines", "right"),
                                 ("Priority", "priority", ""), ("Required by", "required_by", ""),
                                 ("Requested by", "created_name", ""), ("Created", "created", "nowrap"),
                                 ("Status", "status", "")])


@pr.route("/new", methods=("GET", "POST"))
@pr.route("/<int:pid>/edit", methods=("GET", "POST"))
def edit(pid=None):
    db = get_db()
    x = get_pr(db, pid) if pid else None
    require("inv_pr", "edit" if pid else "create")
    if x and x["status"] not in ("Draft", "Rejected"):
        flash(f"{x['pr_no']} is {x['status']} and can no longer be changed.", "error")
        return redirect(url_for("pr.view", pid=pid))
    head = dict(x) if x else {"store_id": request.args.get("store_id", type=int), "priority": "Normal"}
    rows = [dict(r, item_label=r["brand_name"] + (f" [{r['code']}]" if r["code"] else ""), stock=q3(r["store_stock"]))
            for r in pr_lines(db, pid)] if pid else []
    if request.method == "POST":
        f = request.form
        head = {"store_id": f.get("store_id", type=int), "required_by": f.get("required_by") or None,
                "priority": f.get("priority", "Normal"), "remarks": f.get("remarks", "").strip()[:500] or None}
        rows = form_lines(f, ["item_id", "qty", "remarks"])
        errors, lines, seen = [], [], set()
        if not head["store_id"] or not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND active = 1",
                                                  (head["store_id"],)).fetchone():
            errors.append("Choose the store the items are for.")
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
            status = "Pending" if f.get("action") == "submit" else "Draft"
            if pid:
                db.execute("""UPDATE purchase_requests SET store_id = ?, required_by = ?, priority = ?, remarks = ?,
                              status = ?, decision_note = NULL, approved_by = NULL, approved_at = NULL WHERE id = ?""",
                           (*head.values(), status, pid))
                db.execute("DELETE FROM pr_lines WHERE pr_id = ?", (pid,))
                audit("update", "purchase_request", pid)
            else:
                no = doc_no(db, "purchase_requests", "pr_no", "PR")
                pid = db.execute("""INSERT INTO purchase_requests (pr_no, store_id, required_by, priority, remarks, status,
                                    created_by) VALUES (?, ?, ?, ?, ?, ?, ?)""", (no, *head.values(), status, uid())).lastrowid
                audit("create", "purchase_request", pid)
            db.executemany("INSERT INTO pr_lines (pr_id, item_id, qty, remarks) VALUES (?, ?, ?, ?)",
                           [(pid, *ln) for ln in lines])
            db.commit()
            x = get_pr(db, pid)
            flash(f"{x['pr_no']} " + ("submitted for approval." if status == "Pending" else "saved as draft."), "success")
            return redirect(url_for("pr.view", pid=pid))
    return render_template(
        "inv/doc_form.html", title=f"Edit {x['pr_no']}" if x else "New purchase request",
        back=url_for("pr.view", pid=pid) if pid else url_for("pr.index"),
        help="List the items the store needs. Submit it for approval when it is complete.",
        fields=[{"name": "store_id", "label": "For store", "type": "select", "required": True,
                 "options": store_opts(db, head.get("store_id")), "value": head.get("store_id")},
                {"name": "required_by", "label": "Required by", "type": "date", "value": head.get("required_by")},
                {"name": "priority", "label": "Priority", "type": "select", "no_blank": True,
                 "options": [(p, p) for p in PRIORITIES], "value": head.get("priority")},
                {"name": "remarks", "label": "Remarks", "type": "textarea", "value": head.get("remarks"), "max": 500}],
        cols=[{"name": "item_id", "label": "Item", "type": "item"},
              {"name": "uom", "label": "Unit", "type": "static", "fill": "uom"},
              {"name": "stock", "label": "Store stock", "type": "static", "fill": "stock", "cls": "right"},
              {"name": "qty", "label": "Quantity", "type": "num"},
              {"name": "remarks", "label": "Remarks", "type": "text", "w": "14rem", "max": 200}],
        rows=rows or [{}], store_sel="store_id", taxes=[],
        buttons=[("save", "Save draft", ""), ("submit", "Submit for approval", "primary")])


@pr.route("/<int:pid>")
def view(pid):
    db = get_db()
    x = get_pr(db, pid)
    lines = [dict(r, item=r["brand_name"] + (f" [{r['code']}]" if r["code"] else ""), qty_s=q3(r["qty"]),
                  stock_s=q3(r["store_stock"])) for r in pr_lines(db, pid)]
    actions = []
    if x["status"] in ("Draft", "Rejected") and can("inv_pr", "edit"):
        actions.append({"label": "Edit", "url": url_for("pr.edit", pid=pid), "cls": "primary"})
    if x["status"] == "Approved":
        if can("inv_rfq", "create"):
            actions.append({"label": "Request quotations", "url": url_for("rfq.new", pr_id=pid)})
        if can("inv_po", "create"):
            actions.append({"label": "Create purchase order", "url": url_for("po.edit", pr_id=pid), "cls": "primary"})
    if x["status"] == "Pending" and can("inv_pr", "approve"):
        actions += [{"label": "Approve", "post": True, "url": url_for("pr.decide_view", pid=pid), "name": "approve",
                     "cls": "primary", "reason": "Note (optional)"},
                    {"label": "Reject", "post": True, "url": url_for("pr.decide_view", pid=pid), "name": "reject",
                     "cls": "danger", "reason": "Reason for rejecting", "reason_required": True}]
    if x["status"] in ("Draft", "Pending", "Approved", "Rejected") and can("inv_pr", "cancel"):
        actions.append({"label": "Cancel request", "post": True, "url": url_for("pr.cancel", pid=pid), "cls": "danger",
                        "confirm": f"Cancel {x['pr_no']}?"})
    related = db.execute("""SELECT 'RFQ' AS kind, id, rfq_no AS no, status FROM rfqs WHERE pr_id = ?
                            UNION ALL SELECT 'PO', id, po_no, status FROM purchase_orders WHERE pr_id = ?""",
                         (pid, pid)).fetchall()
    return render_template(
        "inv/doc_view.html", title="Purchase request", number=x["pr_no"], status=x["status"], back=url_for("pr.index"),
        facts=[("Store", x["store"]), ("Priority", x["priority"]), ("Required by", x["required_by"]),
               ("Remarks", x["remarks"]), ("Approval note" if x["status"] != "Rejected" else "Rejected because", x["decision_note"]),
               ("Quotations / orders", ", ".join(f"{r['no']} ({r['status']})" for r in related))],
        cols=[("Item", "item", ""), ("Unit", "uom", ""), ("Store stock", "stock_s", "right"),
              ("Requested", "qty_s", "right"), ("Remarks", "remarks", "")],
        lines=lines, actions=actions, trail=trail(x))


@pr.route("/<int:pid>/decide", methods=("POST",))
def decide_view(pid):
    require("inv_pr", "approve")
    db = get_db()
    x = get_pr(db, pid)
    approve = request.form.get("action") == "approve"
    note = request.form.get("note", "").strip()[:300]
    if x["status"] != "Pending":
        flash(f"{x['pr_no']} is {x['status']}; only pending requests can be approved or rejected.", "error")
    elif not approve and not note:
        flash("Give the reason for rejecting.", "error")
    else:
        decide(db, "purchase_requests", pid, approve, note)
        audit("approve" if approve else "reject", "purchase_request", pid)
        db.commit()
        flash(f"{x['pr_no']} {'approved' if approve else 'rejected'}.", "success")
    return redirect(url_for("pr.view", pid=pid))


@pr.route("/<int:pid>/cancel", methods=("POST",))
def cancel(pid):
    require("inv_pr", "cancel")
    db = get_db()
    x = get_pr(db, pid)
    if x["status"] not in ("Draft", "Pending", "Approved", "Rejected"):
        flash(f"{x['pr_no']} is {x['status']} and cannot be cancelled.", "error")
    elif db.execute("SELECT 1 FROM rfqs WHERE pr_id = ? AND status = 'Open'", (pid,)).fetchone():
        flash("Cancel the open quotation request made from it first.", "error")
    else:
        db.execute("UPDATE purchase_requests SET status = 'Cancelled' WHERE id = ?", (pid,))
        audit("cancel", "purchase_request", pid)
        db.commit()
        flash(f"{x['pr_no']} cancelled.", "success")
    return redirect(url_for("pr.view", pid=pid))


def mark_pr_ordered(db, pr_id):
    if pr_id:
        db.execute("UPDATE purchase_requests SET status = 'Ordered' WHERE id = ? AND status = 'Approved'", (pr_id,))


# ---------------- requests for quotation ----------------

RFQ_TABS = ["Open", "Closed", "Cancelled", "All"]


def get_rfq(db, rid):
    x = db.execute("""SELECT x.*, s.name AS store, p.pr_no, cu.full_name AS created_name
                      FROM rfqs x JOIN inv_stores s ON s.id = x.store_id LEFT JOIN purchase_requests p ON p.id = x.pr_id
                      LEFT JOIN users cu ON cu.id = x.created_by WHERE x.id = ?""", (rid,)).fetchone()
    if x is None:
        abort(404)
    return x


@rfq.route("/")
def index():
    db = get_db()
    tab = request.args.get("tab", "Open")
    tab = tab if tab in RFQ_TABS else "Open"
    q = request.args.get("q", "").strip()
    where, params = [], []
    if tab != "All":
        where.append("x.status = ?")
        params.append(tab)
    if q:
        where.append("x.rfq_no LIKE ?")
        params.append(f"%{q}%")
    rows = db.execute(f"""SELECT x.*, s.name AS store, p.pr_no,
                                 (SELECT COUNT(*) FROM rfq_lines l WHERE l.rfq_id = x.id) AS n_lines,
                                 (SELECT COUNT(*) FROM rfq_vendors v WHERE v.rfq_id = x.id) AS n_vendors,
                                 (SELECT COUNT(*) FROM rfq_vendors v WHERE v.rfq_id = x.id AND v.quoted_at IS NOT NULL) AS n_quoted
                          FROM rfqs x JOIN inv_stores s ON s.id = x.store_id LEFT JOIN purchase_requests p ON p.id = x.pr_id
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY x.id DESC LIMIT 300""", params).fetchall()
    rows = [{**dict(r), "_url": url_for("rfq.view", rid=r["id"]), "quotes": f"{r['n_quoted']} of {r['n_vendors']}",
             "created": r["created_at"][:16]} for r in rows]
    return render_template("inv/list.html", title="Quotations (RFQ)", tabs=RFQ_TABS, tab=tab, q=q, rows=rows,
                           counts=tab_counts(db, "rfqs", RFQ_TABS),
                           help="Ask several vendors for prices, enter their quotations, compare them and order from the vendor chosen for each item.",
                           new=[("New RFQ", url_for("rfq.new"))] if can("inv_rfq", "create") else [],
                           cols=[("RFQ no.", "rfq_no", ""), ("From PR", "pr_no", "mono"), ("Store", "store", ""),
                                 ("Items", "n_lines", "right"), ("Quotations", "quotes", ""), ("Due", "due_date", ""),
                                 ("Created", "created", "nowrap"), ("Status", "status", "")])


@rfq.route("/new", methods=("GET", "POST"))
def new():
    require("inv_rfq", "create")
    db = get_db()
    pr_id = request.values.get("pr_id", type=int)
    src = get_pr(db, pr_id) if pr_id else None
    if src and src["status"] != "Approved":
        flash(f"{src['pr_no']} is {src['status']}; quotations are requested for approved requests.", "error")
        return redirect(url_for("pr.view", pid=pr_id))
    head = {"store_id": src["store_id"] if src else main_store_id(db), "due_date": None, "remarks": None, "vendors": []}
    rows = [{"item_id": r["item_id"], "qty": q3(r["qty"]), "pr_line_id": r["id"], "uom": r["uom"],
             "item_label": r["brand_name"] + (f" [{r['code']}]" if r["code"] else "")} for r in pr_lines(db, pr_id)] if src else [{}]
    if request.method == "POST":
        f = request.form
        head = {"store_id": f.get("store_id", type=int), "due_date": f.get("due_date") or None,
                "remarks": f.get("remarks", "").strip()[:500] or None,
                "vendors": [int(v) for v in f.getlist("vendor_ids") if v.isdigit()]}
        rows = form_lines(f, ["item_id", "qty", "pr_line_id"])
        errors, lines, seen = [], [], set()
        if not head["store_id"] or not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND active = 1",
                                                  (head["store_id"],)).fetchone():
            errors.append("Choose the store to deliver to.")
        vids = [v for v in head["vendors"] if db.execute("SELECT 1 FROM vendors WHERE id = ? AND active = 1", (v,)).fetchone()]
        if not vids:
            errors.append("Choose the vendors to ask for quotations.")
        for n, r in enumerate(rows, 1):
            it = check_item(db, r["item_id"], errors, n)
            qty = check_qty(r["qty"], errors, n)
            if it and it["id"] in seen:
                errors.append(f"Line {n}: {it['brand_name']} is listed twice.")
            if it:
                seen.add(it["id"])
            lines.append((it["id"] if it else None, qty, int(r["pr_line_id"]) if r["pr_line_id"].isdigit() else None))
        if not rows:
            errors.append("Add at least one item.")
        if errors:
            for m in errors:
                flash(m, "error")
            rows = with_labels(db, rows)
        else:
            no = doc_no(db, "rfqs", "rfq_no", "RFQ")
            rid = db.execute("INSERT INTO rfqs (rfq_no, pr_id, store_id, due_date, remarks, created_by) VALUES (?, ?, ?, ?, ?, ?)",
                             (no, pr_id, head["store_id"], head["due_date"], head["remarks"], uid())).lastrowid
            db.executemany("INSERT INTO rfq_lines (rfq_id, item_id, qty, pr_line_id) VALUES (?, ?, ?, ?)",
                           [(rid, *ln) for ln in lines])
            db.executemany("INSERT INTO rfq_vendors (rfq_id, vendor_id) VALUES (?, ?)", [(rid, v) for v in vids])
            audit("create", "rfq", rid)
            db.commit()
            flash(f"{no} created for {len(vids)} vendor{'s' if len(vids) != 1 else ''}. Enter their quotations as they arrive.",
                  "success")
            return redirect(url_for("rfq.view", rid=rid))
    return render_template(
        "inv/doc_form.html", title="New request for quotation" + (f" from {src['pr_no']}" if src else ""),
        back=url_for("pr.view", pid=pr_id) if src else url_for("rfq.index"), hidden=[("pr_id", pr_id)],
        fields=[{"name": "store_id", "label": "Deliver to store", "type": "select", "required": True,
                 "options": store_opts(db, head["store_id"]), "value": head["store_id"]},
                {"name": "due_date", "label": "Quotations due by", "type": "date", "value": head["due_date"]},
                {"name": "remarks", "label": "Remarks", "type": "textarea", "value": head["remarks"], "max": 500},
                {"name": "vendor_ids", "label": "Vendors", "type": "checks", "required": True, "value": head["vendors"],
                 "options": vendor_opts(db), "empty": "No active vendors: add them in Vendor Master first."}],
        cols=[{"name": "pr_line_id", "type": "hidden"}, {"name": "item_id", "label": "Item", "type": "item"},
              {"name": "uom", "label": "Unit", "type": "static", "fill": "uom"},
              {"name": "qty", "label": "Quantity", "type": "num"}],
        rows=rows, taxes=[], buttons=[("save", "Create RFQ", "primary")])


def rfq_grid(db, rid):
    lines = db.execute("""SELECT l.*, i.brand_name, i.code, i.uom, i.tax_group_id AS item_tax
                          FROM rfq_lines l JOIN drug_items i ON i.id = l.item_id WHERE l.rfq_id = ? ORDER BY l.id""",
                       (rid,)).fetchall()
    vendors = db.execute("""SELECT rv.*, v.name, v.code FROM rfq_vendors rv JOIN vendors v ON v.id = rv.vendor_id
                            WHERE rv.rfq_id = ? ORDER BY v.name""", (rid,)).fetchall()
    quotes = {}
    for q in db.execute("""SELECT q.* FROM rfq_quotes q JOIN rfq_lines l ON l.id = q.rfq_line_id WHERE l.rfq_id = ?""", (rid,)):
        c = line_calc(db, 1, q["rate"], q["discount_pct"], q["tax_group_id"])
        quotes[(q["rfq_line_id"], q["vendor_id"])] = {**dict(q), "unit_net": c["amount"]}
    best, totals = {}, {}
    for ln in lines:
        offers = [(quotes[(ln["id"], v["vendor_id"])]["unit_net"], v["vendor_id"]) for v in vendors
                  if (ln["id"], v["vendor_id"]) in quotes]
        if offers:
            best[ln["id"]] = min(offers)[1]
        for v in vendors:
            qt = quotes.get((ln["id"], v["vendor_id"]))
            if qt:
                totals[v["vendor_id"]] = totals.get(v["vendor_id"], 0) + qt["unit_net"] * ln["qty"]
    return lines, vendors, quotes, best, totals


@rfq.route("/<int:rid>")
def view(rid):
    db = get_db()
    x = get_rfq(db, rid)
    lines, vendors, quotes, best, totals = rfq_grid(db, rid)
    pos = db.execute("SELECT id, po_no, status FROM purchase_orders WHERE rfq_id = ? ORDER BY id", (rid,)).fetchall()
    others = db.execute("""SELECT id, code, name FROM vendors WHERE active = 1 AND id NOT IN
                           (SELECT vendor_id FROM rfq_vendors WHERE rfq_id = ?) ORDER BY name""", (rid,)).fetchall()
    return render_template("inv/rfq_view.html", x=x, lines=lines, vendors=vendors, quotes=quotes, best=best,
                           totals=totals, pos=pos, others=others, taxes=tax_options(db),
                           vendor_id=request.args.get("vendor", type=int))


@rfq.route("/<int:rid>/quote", methods=("POST",))
def quote(rid):
    """Enter (or correct) one vendor's quotation: rate, discount and tax per item."""
    require("inv_rfq", "edit")
    db = get_db()
    x = get_rfq(db, rid)
    f = request.form
    vid = f.get("vendor_id", type=int)
    rv = db.execute("SELECT * FROM rfq_vendors WHERE rfq_id = ? AND vendor_id = ?", (rid, vid)).fetchone()
    if x["status"] != "Open" or rv is None:
        flash("This quotation can no longer be changed.", "error")
        return redirect(url_for("rfq.view", rid=rid))
    errors, saved = [], 0
    for ln in db.execute("SELECT l.*, i.brand_name FROM rfq_lines l JOIN drug_items i ON i.id = l.item_id WHERE l.rfq_id = ?",
                         (rid,)).fetchall():
        rate, disc = num(f.get(f"rate_{ln['id']}")), num(f.get(f"disc_{ln['id']}"), 0)
        tax = f.get(f"tax_{ln['id']}", type=int)
        if rate is None:   # vendor did not quote this item
            db.execute("DELETE FROM rfq_quotes WHERE rfq_line_id = ? AND vendor_id = ?", (ln["id"], vid))
            continue
        if rate is False or rate < 0 or disc is False or not 0 <= disc <= 100:
            errors.append(f"{ln['brand_name']}: rate must be a number of 0 or more and discount 0–100%.")
            continue
        db.execute("""INSERT INTO rfq_quotes (rfq_line_id, vendor_id, rate, discount_pct, tax_group_id) VALUES (?, ?, ?, ?, ?)
                      ON CONFLICT(rfq_line_id, vendor_id) DO UPDATE SET rate = excluded.rate,
                      discount_pct = excluded.discount_pct, tax_group_id = excluded.tax_group_id""",
                   (ln["id"], vid, round(rate, 4), round(disc, 2), tax))
        saved += 1
    if errors:
        db.rollback()
        for m in errors:
            flash(m, "error")
        return redirect(url_for("rfq.view", rid=rid, vendor=vid))
    db.execute("""UPDATE rfq_vendors SET quote_ref = ?, delivery_days = ?, remarks = ?,
                  quoted_at = CASE WHEN ? > 0 THEN COALESCE(quoted_at, datetime('now', 'localtime')) END WHERE id = ?""",
               (f.get("quote_ref", "").strip()[:40] or None, f.get("delivery_days", type=int),
                f.get("remarks", "").strip()[:300] or None, saved, rv["id"]))
    audit("quote", "rfq", rid)
    db.commit()
    flash(f"Quotation saved ({saved} item{'s' if saved != 1 else ''} priced).", "success")
    return redirect(url_for("rfq.view", rid=rid))


@rfq.route("/<int:rid>/vendor", methods=("POST",))
def add_vendor(rid):
    require("inv_rfq", "edit")
    db = get_db()
    x = get_rfq(db, rid)
    vid = request.form.get("vendor_id", type=int)
    if x["status"] == "Open" and vid and db.execute("SELECT 1 FROM vendors WHERE id = ? AND active = 1", (vid,)).fetchone():
        db.execute("INSERT OR IGNORE INTO rfq_vendors (rfq_id, vendor_id) VALUES (?, ?)", (rid, vid))
        audit("update", "rfq", rid)
        db.commit()
    return redirect(url_for("rfq.view", rid=rid))


@rfq.route("/<int:rid>/select", methods=("POST",))
def select(rid):
    """Vendor selection: the chosen quote per item; 'order' also makes one draft PO per chosen vendor."""
    require("inv_rfq", "edit")
    db = get_db()
    x = get_rfq(db, rid)
    if x["status"] != "Open":
        flash(f"{x['rfq_no']} is {x['status']}.", "error")
        return redirect(url_for("rfq.view", rid=rid))
    lines, vendors, quotes, best, totals = rfq_grid(db, rid)
    f = request.form
    chosen = {}
    for ln in lines:
        v = f.get(f"sel_{ln['id']}", type=int)
        if v and (ln["id"], v) in quotes:
            chosen[ln["id"]] = v
    db.execute("UPDATE rfq_quotes SET selected = 0 WHERE rfq_line_id IN (SELECT id FROM rfq_lines WHERE rfq_id = ?)", (rid,))
    for lid, v in chosen.items():
        db.execute("UPDATE rfq_quotes SET selected = 1 WHERE rfq_line_id = ? AND vendor_id = ?", (lid, v))
    if f.get("action") != "order":
        audit("select", "rfq", rid)
        db.commit()
        flash("Vendor selection saved.", "success")
        return redirect(url_for("rfq.view", rid=rid))
    require("inv_po", "create")
    if not chosen:
        flash("Choose a quotation for at least one item before ordering.", "error")
        return redirect(url_for("rfq.view", rid=rid))
    made = []
    by_vendor = {}
    for ln in lines:
        if ln["id"] in chosen:
            by_vendor.setdefault(chosen[ln["id"]], []).append(ln)
    for vid, lns in by_vendor.items():
        terms = db.execute("SELECT payment_terms_days FROM vendors WHERE id = ?", (vid,)).fetchone()[0]
        no = doc_no(db, "purchase_orders", "po_no", "PO")
        pid = db.execute("""INSERT INTO purchase_orders (po_no, vendor_id, store_id, pr_id, rfq_id, terms, created_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?)""",
                         (no, vid, x["store_id"], x["pr_id"], rid, f"Payment within {terms} days", uid())).lastrowid
        for ln in lns:
            qt = quotes[(ln["id"], vid)]
            add_po_line(db, pid, ln["item_id"], ln["qty"], qt["rate"], qt["discount_pct"], qt["tax_group_id"], ln["pr_line_id"])
        po_totals(db, pid)
        audit("create", "purchase_order", pid)
        made.append(no)
    db.execute("UPDATE rfqs SET status = 'Closed' WHERE id = ?", (rid,))
    mark_pr_ordered(db, x["pr_id"])
    audit("order", "rfq", rid)
    db.commit()
    flash(f"Draft purchase order{'s' if len(made) != 1 else ''} {', '.join(made)} created. Check and submit them for approval.",
          "success")
    return redirect(url_for("po.index", tab="Draft"))


@rfq.route("/<int:rid>/cancel", methods=("POST",))
def cancel_rfq(rid):
    require("inv_rfq", "cancel")
    db = get_db()
    x = get_rfq(db, rid)
    if x["status"] == "Open":
        db.execute("UPDATE rfqs SET status = 'Cancelled' WHERE id = ?", (rid,))
        audit("cancel", "rfq", rid)
        db.commit()
        flash(f"{x['rfq_no']} cancelled.", "success")
    return redirect(url_for("rfq.view", rid=rid))


# ---------------- purchase orders ----------------

PO_TABS = ["Pending", "Draft", "Approved", "Partly received", "Received", "Closed", "Rejected", "Cancelled", "All"]


def add_po_line(db, po_id, item_id, qty, rate, disc, tax_group_id, pr_line_id=None):
    c = line_calc(db, qty, rate, disc, tax_group_id)
    db.execute("""INSERT INTO po_lines (po_id, item_id, qty, rate, discount_pct, tax_group_id, tax_rate, tax_amount,
                                        tax_detail, amount, pr_line_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (po_id, item_id, qty, rate, disc or 0, tax_group_id, c["tax_rate"], c["tax_amount"], c["tax_detail"],
                c["amount"], pr_line_id))


def po_totals(db, po_id):
    t = db.execute("""SELECT COALESCE(SUM(qty * rate), 0) AS gross, COALESCE(SUM(qty * rate * discount_pct / 100), 0) AS disc,
                             COALESCE(SUM(tax_amount), 0) AS tax, COALESCE(SUM(amount), 0) AS net
                      FROM po_lines WHERE po_id = ?""", (po_id,)).fetchone()
    db.execute("UPDATE purchase_orders SET gross = ?, discount = ?, tax = ?, net = ? WHERE id = ?",
               (r2(t["gross"]), r2(t["disc"]), r2(t["tax"]), r2(t["net"]), po_id))


def get_po(db, pid):
    x = db.execute(f"""SELECT x.*, v.name AS vendor, v.code AS vendor_code, v.address AS vendor_address,
                              v.phone AS vendor_phone, v.tax_no AS vendor_tax_no, s.name AS store, p.pr_no, r.rfq_no,
                              cu.full_name AS created_name, au.full_name AS approved_name
                       FROM purchase_orders x JOIN vendors v ON v.id = x.vendor_id JOIN inv_stores s ON s.id = x.store_id
                       LEFT JOIN purchase_requests p ON p.id = x.pr_id LEFT JOIN rfqs r ON r.id = x.rfq_id {USERS_SQL}
                       WHERE x.id = ?""", (pid,)).fetchone()
    if x is None:
        abort(404)
    return x


def po_lines(db, pid):
    return db.execute("""SELECT l.*, i.brand_name, i.code, i.uom, i.hsn_code, t.name AS tax_name
                         FROM po_lines l JOIN drug_items i ON i.id = l.item_id LEFT JOIN tax_groups t ON t.id = l.tax_group_id
                         WHERE l.po_id = ? ORDER BY l.id""", (pid,)).fetchall()


@po.route("/")
def index():
    db = get_db()
    tab = request.args.get("tab", "Pending")
    tab = tab if tab in PO_TABS else "Pending"
    q = request.args.get("q", "").strip()
    where, params = [], []
    if tab != "All":
        where.append("x.status = ?")
        params.append(tab)
    if q:
        where.append("(x.po_no LIKE ? OR v.name LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    rows = db.execute(f"""SELECT x.*, v.name AS vendor, s.name AS store FROM purchase_orders x
                          JOIN vendors v ON v.id = x.vendor_id JOIN inv_stores s ON s.id = x.store_id
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY x.id DESC LIMIT 300""", params).fetchall()
    today = date.today().isoformat()
    rows = [{**dict(r), "_url": url_for("po.view", pid=r["id"]), "net_s": fmt(r["net"]),
             "_cls": "warn" if r["status"] in ("Approved", "Partly received") and r["expected_date"]
             and r["expected_date"] < today else "",
             "_actions": [("Receive", url_for("grn.new", po_id=r["id"]))]
             if r["status"] in ("Approved", "Partly received") and can("inv_grn", "create") else []} for r in rows]
    return render_template("inv/list.html", title="Purchase Orders", tabs=PO_TABS, tab=tab, q=q, rows=rows,
                           counts=tab_counts(db, "purchase_orders", PO_TABS), search_hint="PO no. or vendor",
                           help="Orders to vendors. Approved orders are received with a GRN; overdue deliveries are highlighted.",
                           new=[("New purchase order", url_for("po.edit"))] if can("inv_po", "create") else [],
                           cols=[("PO no.", "po_no", ""), ("Vendor", "vendor", ""), ("Store", "store", ""),
                                 ("Order date", "order_date", ""), ("Expected", "expected_date", ""),
                                 ("Net amount", "net_s", "right"), ("Status", "status", "")])


@po.route("/new", methods=("GET", "POST"))
@po.route("/<int:pid>/edit", methods=("GET", "POST"))
def edit(pid=None):
    db = get_db()
    require("inv_po", "edit" if pid else "create")
    x = get_po(db, pid) if pid else None
    if x and x["status"] not in ("Draft", "Rejected"):
        flash(f"{x['po_no']} is {x['status']} and can no longer be changed.", "error")
        return redirect(url_for("po.view", pid=pid))
    pr_id = x["pr_id"] if x else request.values.get("pr_id", type=int)
    src = get_pr(db, pr_id) if pr_id and not x else None
    if src and src["status"] != "Approved":
        flash(f"{src['pr_no']} is {src['status']}; orders are made from approved requests.", "error")
        return redirect(url_for("pr.view", pid=pr_id))
    if x:
        head = dict(x)
        rows = [{"item_id": r["item_id"], "item_label": r["brand_name"] + (f" [{r['code']}]" if r["code"] else ""),
                 "uom": r["uom"], "qty": q3(r["qty"]), "rate": q3(r["rate"]), "discount_pct": q3(r["discount_pct"]),
                 "tax_group_id": r["tax_group_id"], "pr_line_id": r["pr_line_id"]} for r in po_lines(db, pid)]
    else:
        head = {"store_id": src["store_id"] if src else main_store_id(db), "vendor_id": request.args.get("vendor_id", type=int)}
        rows = []
        for r in (pr_lines(db, pr_id) if src else []):
            lr = last_rate(db, r["item_id"])
            it = db.execute("SELECT tax_group_id FROM drug_items WHERE id = ?", (r["item_id"],)).fetchone()
            rows.append({"item_id": r["item_id"], "item_label": r["brand_name"] + (f" [{r['code']}]" if r["code"] else ""),
                         "uom": r["uom"], "qty": q3(r["qty"]), "rate": q3(lr["rate"]) if lr else "",
                         "discount_pct": q3(lr["discount_pct"]) if lr else "", "tax_group_id": it["tax_group_id"],
                         "pr_line_id": r["id"]})
    if request.method == "POST":
        f = request.form
        head = {"vendor_id": f.get("vendor_id", type=int), "store_id": f.get("store_id", type=int),
                "expected_date": f.get("expected_date") or None, "terms": f.get("terms", "").strip()[:500] or None,
                "remarks": f.get("remarks", "").strip()[:500] or None}
        rows = form_lines(f, ["item_id", "qty", "rate", "discount_pct", "tax_group_id", "pr_line_id"])
        errors, lines = [], []
        if not head["vendor_id"] or not db.execute("SELECT 1 FROM vendors WHERE id = ? AND active = 1",
                                                   (head["vendor_id"],)).fetchone():
            errors.append("Choose the vendor.")
        if not head["store_id"] or not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND active = 1",
                                                  (head["store_id"],)).fetchone():
            errors.append("Choose the store to deliver to.")
        for n, r in enumerate(rows, 1):
            it = check_item(db, r["item_id"], errors, n)
            qty = check_qty(r["qty"], errors, n)
            rate = check_qty(r["rate"], errors, n, "Rate", allow_zero=True) if r["rate"] else None
            if not r["rate"]:
                errors.append(f"Line {n}: enter the rate.")
            disc = num(r["discount_pct"], 0)
            if disc is False or not 0 <= disc <= 100:
                errors.append(f"Line {n}: discount must be 0–100%.")
                disc = 0
            tax = int(r["tax_group_id"]) if r["tax_group_id"].isdigit() else None
            lines.append((it["id"] if it else None, qty, rate, disc, tax,
                          int(r["pr_line_id"]) if r["pr_line_id"].isdigit() else None))
        if not rows:
            errors.append("Add at least one item.")
        if errors:
            for m in errors:
                flash(m, "error")
            rows = with_labels(db, rows)
        else:
            status = "Pending" if f.get("action") == "submit" else "Draft"
            if pid:
                db.execute("""UPDATE purchase_orders SET vendor_id = ?, store_id = ?, expected_date = ?, terms = ?, remarks = ?,
                              status = ?, decision_note = NULL, approved_by = NULL, approved_at = NULL WHERE id = ?""",
                           (*head.values(), status, pid))
                db.execute("DELETE FROM po_lines WHERE po_id = ?", (pid,))
                audit("update", "purchase_order", pid)
            else:
                no = doc_no(db, "purchase_orders", "po_no", "PO")
                pid = db.execute("""INSERT INTO purchase_orders (po_no, vendor_id, store_id, expected_date, terms, remarks,
                                    status, pr_id, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                 (no, *head.values(), status, pr_id, uid())).lastrowid
                audit("create", "purchase_order", pid)
                mark_pr_ordered(db, pr_id)
            for ln in lines:
                add_po_line(db, pid, *ln)
            po_totals(db, pid)
            db.commit()
            x = get_po(db, pid)
            flash(f"{x['po_no']} " + ("submitted for approval." if status == "Pending" else "saved as draft."), "success")
            return redirect(url_for("po.view", pid=pid))
    return render_template(
        "inv/doc_form.html", title=f"Edit {x['po_no']}" if x else "New purchase order" + (f" from {src['pr_no']}" if src else ""),
        back=url_for("po.view", pid=pid) if pid else (url_for("pr.view", pid=pr_id) if src else url_for("po.index")),
        hidden=[("pr_id", pr_id)],
        help="Rates are offered from the vendor's price agreement, or the last purchase rate. Submit the order for approval when it is complete.",
        fields=[{"name": "vendor_id", "label": "Vendor", "type": "select", "required": True,
                 "options": vendor_opts(db, head.get("vendor_id")), "value": head.get("vendor_id")},
                {"name": "store_id", "label": "Deliver to store", "type": "select", "required": True,
                 "options": store_opts(db, head.get("store_id")), "value": head.get("store_id")},
                {"name": "expected_date", "label": "Expected delivery", "type": "date", "value": head.get("expected_date")},
                {"name": "terms", "label": "Terms", "type": "textarea", "value": head.get("terms"), "max": 500},
                {"name": "remarks", "label": "Remarks", "type": "textarea", "value": head.get("remarks"), "max": 500}],
        cols=[{"name": "pr_line_id", "type": "hidden"}, {"name": "item_id", "label": "Item", "type": "item"},
              {"name": "uom", "label": "Unit", "type": "static", "fill": "uom"},
              {"name": "qty", "label": "Quantity", "type": "num"},
              {"name": "rate", "label": "Rate", "type": "num", "fill": "rate"},
              {"name": "discount_pct", "label": "Disc %", "type": "num", "fill": "discount_pct", "w": "4.5rem"},
              {"name": "tax_group_id", "label": "Tax", "type": "tax"},
              {"name": "amount", "label": "Amount", "type": "amt", "cls": "right"}],
        rows=rows or [{}], vendor_sel="vendor_id", store_sel="store_id", taxes=tax_options(db),
        buttons=[("save", "Save draft", ""), ("submit", "Submit for approval", "primary")])


@po.route("/<int:pid>")
def view(pid):
    db = get_db()
    x = get_po(db, pid)
    lines = [dict(r, item=r["brand_name"] + (f" [{r['code']}]" if r["code"] else ""), qty_s=q3(r["qty"]),
                  rec_s=q3(r["received_qty"]), rate_s=fmt(r["rate"]), disc_s=q3(r["discount_pct"]) + "%",
                  tax_s=r["tax_name"] or "", amt_s=fmt(r["amount"]),
                  _cls="" if r["received_qty"] >= r["qty"] or x["status"] not in ("Partly received",) else "warn")
             for r in po_lines(db, pid)]
    a = []
    st = x["status"]
    if st in ("Draft", "Rejected") and can("inv_po", "edit"):
        a.append({"label": "Edit", "url": url_for("po.edit", pid=pid), "cls": "primary"})
    if st in ("Approved", "Partly received") and can("inv_grn", "create"):
        a.append({"label": "Receive goods (GRN)", "url": url_for("grn.new", po_id=pid), "cls": "primary"})
    if st in ("Approved", "Partly received", "Received", "Closed") and can("inv_po", "print"):
        a.append({"label": "Print", "url": url_for("po.print_po", pid=pid), "blank": True})
    if st == "Pending" and can("inv_po", "approve"):
        a += [{"label": "Approve", "post": True, "url": url_for("po.decide_view", pid=pid), "name": "approve",
               "cls": "primary", "reason": "Note (optional)"},
              {"label": "Reject", "post": True, "url": url_for("po.decide_view", pid=pid), "name": "reject", "cls": "danger",
               "reason": "Reason for rejecting", "reason_required": True}]
    if st == "Partly received" and can("inv_po", "cancel"):
        a.append({"label": "Close short (nothing more will be delivered)", "post": True, "name": "close",
                  "url": url_for("po.cancel", pid=pid), "reason": "Reason", "reason_required": True,
                  "confirm": f"Close {x['po_no']}? The remaining quantity will not be received."})
    if st in ("Draft", "Pending", "Approved", "Rejected") and can("inv_po", "cancel"):
        a.append({"label": "Cancel order", "post": True, "url": url_for("po.cancel", pid=pid), "name": "cancel",
                  "cls": "danger", "reason": "Reason", "reason_required": True, "confirm": f"Cancel {x['po_no']}?"})
    grns = db.execute("SELECT grn_no, status FROM grns WHERE po_id = ? ORDER BY id", (pid,)).fetchall()
    return render_template(
        "inv/doc_view.html", title="Purchase order", number=x["po_no"], status=st, back=url_for("po.index"),
        facts=[("Vendor", f"{x['vendor']} ({x['vendor_code']})"), ("Deliver to", x["store"]), ("Order date", x["order_date"]),
               ("Expected delivery", x["expected_date"]), ("From PR", x["pr_no"]), ("From RFQ", x["rfq_no"]),
               ("Terms", x["terms"]), ("Remarks", x["remarks"]),
               ("Rejected because" if st == "Rejected" else "Note", x["decision_note"]),
               ("Goods receipts", ", ".join(f"{g_['grn_no']} ({g_['status']})" for g_ in grns))],
        cols=[("Item", "item", ""), ("Unit", "uom", ""), ("Ordered", "qty_s", "right"), ("Received", "rec_s", "right"),
              ("Rate", "rate_s", "right"), ("Disc", "disc_s", "right"), ("Tax", "tax_s", ""), ("Amount", "amt_s", "right")],
        lines=lines, totals=[("Gross", x["gross"]), ("Discount", x["discount"]), ("Tax", x["tax"]), ("Net", x["net"])],
        taxes=tax_summary(po_lines(db, pid)), actions=a, trail=trail(x))


@po.route("/<int:pid>/decide", methods=("POST",))
def decide_view(pid):
    require("inv_po", "approve")
    db = get_db()
    x = get_po(db, pid)
    approve = request.form.get("action") == "approve"
    note = request.form.get("note", "").strip()[:300]
    if x["status"] != "Pending":
        flash(f"{x['po_no']} is {x['status']}; only pending orders can be approved or rejected.", "error")
    elif not approve and not note:
        flash("Give the reason for rejecting.", "error")
    else:
        decide(db, "purchase_orders", pid, approve, note)
        audit("approve" if approve else "reject", "purchase_order", pid)
        db.commit()
        flash(f"{x['po_no']} {'approved: it can now be printed and received' if approve else 'rejected'}.", "success")
    return redirect(url_for("po.view", pid=pid))


@po.route("/<int:pid>/cancel", methods=("POST",))
def cancel(pid):
    require("inv_po", "cancel")
    db = get_db()
    x = get_po(db, pid)
    note = request.form.get("note", "").strip()[:300]
    close = request.form.get("action") == "close"
    open_grn = db.execute("SELECT grn_no FROM grns WHERE po_id = ? AND status IN ('Draft', 'Pending', 'Rejected')",
                          (pid,)).fetchone()
    if not note:
        flash("Give the reason.", "error")
    elif open_grn:
        flash(f"Goods receipt {open_grn['grn_no']} for this order is not approved yet: approve or cancel it first.", "error")
    elif close and x["status"] == "Partly received":
        db.execute("UPDATE purchase_orders SET status = 'Closed', decision_note = ? WHERE id = ?", (note, pid))
        audit("close", "purchase_order", pid)
        db.commit()
        flash(f"{x['po_no']} closed short.", "success")
    elif not close and x["status"] in ("Draft", "Pending", "Approved", "Rejected"):
        db.execute("UPDATE purchase_orders SET status = 'Cancelled', decision_note = ? WHERE id = ?", (note, pid))
        audit("cancel", "purchase_order", pid)
        db.commit()
        flash(f"{x['po_no']} cancelled.", "success")
    else:
        flash(f"{x['po_no']} is {x['status']}.", "error")
    return redirect(url_for("po.view", pid=pid))


@po.route("/<int:pid>/print")
def print_po(pid):
    require("inv_po", "print")
    db = get_db()
    x = get_po(db, pid)
    if x["status"] not in ("Approved", "Partly received", "Received", "Closed"):
        flash("Only approved orders can be printed.", "error")
        return redirect(url_for("po.view", pid=pid))
    lines = po_lines(db, pid)
    audit("print", "purchase_order", pid)
    db.commit()
    return render_template("inv/po_print.html", x=x, lines=lines, taxes=tax_summary(lines))
