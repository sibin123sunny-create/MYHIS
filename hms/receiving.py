"""Purchase & Inventory → Goods receipt (GRN) and purchase returns.

GRN      Draft → Pending → Approved (stock posted into the store, PO received quantities updated)
         A consignment GRN puts vendor-owned stock into the store: it is not invoiced itself; what is used is
         invoiced later from Consignment (consignment.py), and unused stock goes back on a consignment return.
                         ↘ Rejected (edited and submitted again) · Draft / Pending / Rejected → Cancelled
Return   Pending → Approved (stock taken out of the batches) or Cancelled; an approved return is
         set off against the vendor's next supplier invoice (debit note). A consignment return sends unused
         vendor-owned stock back: nothing to set off, it was never invoiced.
"""
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .errors import RuleError
from .db import audit, get_db
from .inventory import (check_item, check_qty, doc_no, form_lines, line_calc, num, r2, stock_in, stock_out, tax_options,
                        tax_summary, uid, with_labels)
from .modules import can, require
from .purchase import USERS_SQL, decide, fmt, get_po, po_lines, q3, store_opts, tab_counts, trail, vendor_opts

grn = Blueprint("grn", __name__, url_prefix="/purchase/grn")
preturn = Blueprint("preturn", __name__, url_prefix="/purchase/returns")

GRN_TABS = ["Pending", "Draft", "Approved", "Rejected", "Cancelled", "All"]
GRN_FIELDS = ["item_id", "batch_no", "expiry_date", "qty", "free_qty", "rejected_qty", "rate", "discount_pct",
              "tax_group_id", "mrp", "po_line_id"]


def get_grn(db, gid):
    x = db.execute(f"""SELECT x.*, v.name AS vendor, v.code AS vendor_code, s.name AS store, p.po_no,
                              cu.full_name AS created_name, au.full_name AS approved_name, si.doc_no AS invoice_no
                       FROM grns x JOIN vendors v ON v.id = x.vendor_id JOIN inv_stores s ON s.id = x.store_id
                       LEFT JOIN purchase_orders p ON p.id = x.po_id LEFT JOIN supplier_invoices si ON si.id = x.invoice_id
                       {USERS_SQL} WHERE x.id = ?""", (gid,)).fetchone()
    if x is None:
        abort(404)
    return x


def grn_lines(db, gid):
    return db.execute("""SELECT l.*, i.brand_name, i.code, i.uom, t.name AS tax_name
                         FROM grn_lines l JOIN drug_items i ON i.id = l.item_id LEFT JOIN tax_groups t ON t.id = l.tax_group_id
                         WHERE l.grn_id = ? ORDER BY l.id""", (gid,)).fetchall()


def po_pending(db, po_id, exclude_grn=None):
    """Ordered minus received, minus what other unapproved GRNs of the PO already hold, per PO line."""
    out = {}
    for ln in po_lines(db, po_id):
        held = db.execute("""SELECT COALESCE(SUM(l.qty), 0) FROM grn_lines l JOIN grns n ON n.id = l.grn_id
                             WHERE l.po_line_id = ? AND n.status IN ('Draft', 'Pending', 'Rejected') AND n.id != ?""",
                          (ln["id"], exclude_grn or -1)).fetchone()[0]
        out[ln["id"]] = {**dict(ln), "pending": max(ln["qty"] - ln["received_qty"] - held, 0)}
    return out


def grn_totals(db, gid):
    t = db.execute("""SELECT COALESCE(SUM(qty * rate), 0) AS gross, COALESCE(SUM(qty * rate * discount_pct / 100), 0) AS disc,
                             COALESCE(SUM(tax_amount), 0) AS tax, COALESCE(SUM(amount), 0) AS net FROM grn_lines WHERE grn_id = ?""",
                   (gid,)).fetchone()
    db.execute("UPDATE grns SET gross = ?, discount = ?, tax = ?, net = ? WHERE id = ?",
               (r2(t["gross"]), r2(t["disc"]), r2(t["tax"]), r2(t["net"]), gid))


@grn.route("/")
def index():
    db = get_db()
    tab = request.args.get("tab", "Pending")
    tab = tab if tab in GRN_TABS else "Pending"
    q = request.args.get("q", "").strip()
    where, params = [], []
    if tab != "All":
        where.append("x.status = ?")
        params.append(tab)
    if q:
        where.append("(x.grn_no LIKE ? OR v.name LIKE ? OR x.supplier_doc_no LIKE ?)")
        params += [f"%{q}%"] * 3
    rows = db.execute(f"""SELECT x.*, v.name AS vendor, s.name AS store, p.po_no FROM grns x
                          JOIN vendors v ON v.id = x.vendor_id JOIN inv_stores s ON s.id = x.store_id
                          LEFT JOIN purchase_orders p ON p.id = x.po_id
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY x.id DESC LIMIT 300""", params).fetchall()
    rows = [{**dict(r), "_url": url_for("grn.view", gid=r["id"]), "net_s": fmt(r["net"]),
             "type": "Consignment" if r["consignment"] else ""} for r in rows]
    awaiting = db.execute("""SELECT x.id, x.po_no, v.name AS vendor, x.expected_date FROM purchase_orders x
                             JOIN vendors v ON v.id = x.vendor_id WHERE x.status IN ('Approved', 'Partly received')
                             ORDER BY x.expected_date IS NULL, x.expected_date, x.id""").fetchall()
    new = []
    if can("inv_grn", "create"):
        new.append(("Direct receipt (no PO)", url_for("grn.new")))
        new.append(("Consignment receipt", url_for("grn.new", consignment=1)))
    for p in awaiting[:6] if can("inv_grn", "create") and tab in ("Pending", "Draft") else []:
        new.append((f"Receive {p['po_no']} · {p['vendor']}", url_for("grn.new", po_id=p["id"])))
    return render_template("inv/list.html", title="Goods Receipt (GRN)", tabs=GRN_TABS, tab=tab, q=q, rows=rows,
                           counts=tab_counts(db, "grns", GRN_TABS), search_hint="GRN, vendor or supplier doc no.",
                           help=f"Record what arrived, with batch and expiry. Approving a GRN puts the stock into the store. "
                                f"{len(awaiting)} approved order{'s' if len(awaiting) != 1 else ''} awaiting delivery.",
                           new=new,
                           cols=[("GRN no.", "grn_no", ""), ("Type", "type", ""), ("Vendor", "vendor", ""), ("PO", "po_no", "mono"),
                                 ("Store", "store", ""), ("Supplier doc.", "supplier_doc_no", ""),
                                 ("Received", "received_date", ""), ("Net amount", "net_s", "right"), ("Status", "status", "")])


@grn.route("/new", methods=("GET", "POST"))
@grn.route("/<int:gid>/edit", methods=("GET", "POST"))
def new(gid=None):
    db = get_db()
    require("inv_grn", "edit" if gid else "create")
    x = get_grn(db, gid) if gid else None
    if x and x["status"] not in ("Draft", "Rejected"):
        flash(f"{x['grn_no']} is {x['status']} and can no longer be changed.", "error")
        return redirect(url_for("grn.view", gid=gid))
    po_id = x["po_id"] if x else request.values.get("po_id", type=int)
    p = get_po(db, po_id) if po_id else None
    if p and p["status"] not in ("Approved", "Partly received"):
        flash(f"{p['po_no']} is {p['status']}; goods are received against approved orders.", "error")
        return redirect(url_for("po.view", pid=po_id))
    pending = po_pending(db, po_id, gid) if p else {}
    if x:
        head = dict(x)
        rows = [{**{k: (q3(r[k]) if k in ("qty", "free_qty", "rejected_qty", "rate", "discount_pct") else r[k])
                    for k in GRN_FIELDS}, "mrp": q3(r["mrp"]) if r["mrp"] is not None else "",
                 "item_label": r["brand_name"] + (f" [{r['code']}]" if r["code"] else ""), "uom": r["uom"]}
                for r in grn_lines(db, gid)]
    else:
        head = {"vendor_id": p["vendor_id"] if p else None, "store_id": p["store_id"] if p else None,
                "received_date": date.today().isoformat(), "consignment": 1 if request.args.get("consignment") == "1" else 0}
        rows = [{"item_id": ln["item_id"], "item_label": ln["brand_name"] + (f" [{ln['code']}]" if ln["code"] else ""),
                 "uom": ln["uom"], "qty": q3(ln["pending"]), "free_qty": "", "rejected_qty": "", "rate": q3(ln["rate"]),
                 "discount_pct": q3(ln["discount_pct"]), "tax_group_id": ln["tax_group_id"], "po_line_id": ln["id"],
                 "ordered": f"{q3(ln['qty'])} / rec. {q3(ln['received_qty'])}"}
                for ln in pending.values() if ln["pending"] > 0]
        if p and not rows:
            flash(f"Everything on {p['po_no']} is received or waiting in another GRN.", "error")
            return redirect(url_for("po.view", pid=po_id))
    if request.method == "POST":
        f = request.form
        head = {"vendor_id": p["vendor_id"] if p else f.get("vendor_id", type=int),
                "store_id": p["store_id"] if p else f.get("store_id", type=int),
                "supplier_doc_no": f.get("supplier_doc_no", "").strip()[:40] or None,
                "supplier_doc_date": f.get("supplier_doc_date") or None,
                "received_date": f.get("received_date") or date.today().isoformat(),
                "remarks": f.get("remarks", "").strip()[:500] or None,
                "consignment": 1 if f.get("consignment") == "1" else 0}
        rows = form_lines(f, GRN_FIELDS)
        errors, lines = [], []
        if not head["vendor_id"] or not db.execute("SELECT 1 FROM vendors WHERE id = ? AND active = 1",
                                                   (head["vendor_id"],)).fetchone():
            errors.append("Choose the vendor.")
        if not head["store_id"] or not db.execute("SELECT 1 FROM inv_stores WHERE id = ? AND active = 1",
                                                  (head["store_id"],)).fetchone():
            errors.append("Choose the store receiving the goods.")
        if head["received_date"] > date.today().isoformat():
            errors.append("The received date cannot be in the future.")
        used = {}
        for n, r in enumerate(rows, 1):
            it = check_item(db, r["item_id"], errors, n, active=False)
            qty = check_qty(r["qty"], errors, n, "Accepted quantity", allow_zero=True)
            free = check_qty(r["free_qty"], errors, n, "Free quantity", allow_zero=True)
            rej = check_qty(r["rejected_qty"], errors, n, "Rejected quantity", allow_zero=True)
            rate = check_qty(r["rate"], errors, n, "Rate", allow_zero=True)
            disc = num(r["discount_pct"], 0)
            mrp = num(r["mrp"])
            if disc is False or not 0 <= disc <= 100:
                errors.append(f"Line {n}: discount must be 0–100%.")
                disc = 0
            if mrp is False or (mrp is not None and mrp < 0):
                errors.append(f"Line {n}: MRP must be a number.")
                mrp = None
            if qty is not None and free is not None and qty + free <= 0:
                if p:
                    continue    # item of the order not delivered this time
                errors.append(f"Line {n}: enter the quantity received.")
            pl = int(r["po_line_id"]) if r["po_line_id"].isdigit() else None
            if p:
                if pl not in pending or (it and pending[pl]["item_id"] != it["id"]):
                    errors.append(f"Line {n}: only items of {p['po_no']} can be received on this GRN.")
                elif qty is not None:
                    used[pl] = used.get(pl, 0) + qty
                    if used[pl] > pending[pl]["pending"] + 1e-9:
                        errors.append(f"Line {n}: {q3(used[pl])} is more than the {q3(pending[pl]['pending'])} still due on the order.")
            else:
                pl = None
            if it and it["track_expiry"]:
                if not r["batch_no"] or not r["expiry_date"]:
                    errors.append(f"Line {n}: {it['brand_name']} needs the batch number and expiry date.")
                elif r["expiry_date"] <= head["received_date"]:
                    errors.append(f"Line {n}: {it['brand_name']} batch {r['batch_no']} is already expired.")
            lines.append({"item_id": it["id"] if it else None, "batch_no": r["batch_no"][:40] or None,
                          "expiry_date": r["expiry_date"] or None, "qty": qty or 0, "free_qty": free or 0,
                          "rejected_qty": rej or 0, "rate": rate or 0, "discount_pct": round(disc, 2),
                          "tax_group_id": int(r["tax_group_id"]) if r["tax_group_id"].isdigit() else None,
                          "mrp": mrp, "po_line_id": pl})
        if not lines and not errors:
            errors.append("Enter the quantity received for at least one item.")
        if errors:
            for m in errors:
                flash(m, "error")
            rows = with_labels(db, rows)
        else:
            status = "Pending" if f.get("action") == "submit" else "Draft"
            if gid:
                db.execute("""UPDATE grns SET vendor_id = ?, store_id = ?, supplier_doc_no = ?, supplier_doc_date = ?,
                              received_date = ?, remarks = ?, consignment = ?, status = ?, approved_by = NULL,
                              approved_at = NULL WHERE id = ?""",
                           (*head.values(), status, gid))
                db.execute("DELETE FROM grn_lines WHERE grn_id = ?", (gid,))
                audit("update", "grn", gid)
            else:
                no = doc_no(db, "grns", "grn_no", "GRN")
                gid = db.execute("""INSERT INTO grns (grn_no, po_id, vendor_id, store_id, supplier_doc_no, supplier_doc_date,
                                    received_date, remarks, consignment, status, created_by)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                 (no, po_id, *head.values(), status, uid())).lastrowid
                audit("create", "grn", gid)
            for ln in lines:
                c = line_calc(db, ln["qty"], ln["rate"], ln["discount_pct"], ln["tax_group_id"])
                db.execute(f"""INSERT INTO grn_lines (grn_id, {', '.join(ln)}, tax_rate, tax_amount, tax_detail, amount)
                               VALUES (?, {', '.join('?' * len(ln))}, ?, ?, ?, ?)""",
                           (gid, *ln.values(), c["tax_rate"], c["tax_amount"], c["tax_detail"], c["amount"]))
            grn_totals(db, gid)
            db.commit()
            x = get_grn(db, gid)
            flash(f"{x['grn_no']} " + ("submitted for approval." if status == "Pending" else "saved as draft."), "success")
            return redirect(url_for("grn.view", gid=gid))
    cols = [{"name": "po_line_id", "type": "hidden"}, {"name": "item_id", "label": "Item", "type": "item"}]
    if p:
        cols.append({"name": "ordered", "label": "Ordered", "type": "static", "cls": "small nowrap"})
    cols += [{"name": "batch_no", "label": "Batch", "type": "text", "w": "7rem", "max": 40},
             {"name": "expiry_date", "label": "Expiry", "type": "date"},
             {"name": "qty", "label": "Accepted", "type": "num", "w": "5.5rem"},
             {"name": "free_qty", "label": "Free", "type": "num", "w": "4.5rem"},
             {"name": "rejected_qty", "label": "Rejected", "type": "num", "w": "4.5rem"},
             {"name": "rate", "label": "Rate", "type": "num", "fill": "rate"},
             {"name": "discount_pct", "label": "Disc %", "type": "num", "fill": "discount_pct", "w": "4.5rem"},
             {"name": "tax_group_id", "label": "Tax", "type": "tax"},
             {"name": "mrp", "label": "MRP / selling", "type": "num", "w": "5.5rem"},
             {"name": "amount", "label": "Amount", "type": "amt", "cls": "right"}]
    fields = []
    if p:
        fields += [{"type": "static", "label": "Purchase order", "value": p["po_no"]},
                   {"type": "static", "label": "Vendor", "value": p["vendor"]},
                   {"type": "static", "label": "Store", "value": p["store"]}]
    else:
        fields += [{"name": "vendor_id", "label": "Vendor", "type": "select", "required": True,
                    "options": vendor_opts(db, head.get("vendor_id")), "value": head.get("vendor_id")},
                   {"name": "store_id", "label": "Receiving store", "type": "select", "required": True,
                    "options": store_opts(db, head.get("store_id")), "value": head.get("store_id")}]
    fields += [{"name": "supplier_doc_no", "label": "Supplier invoice / challan no.", "value": head.get("supplier_doc_no"), "max": 40},
               {"name": "supplier_doc_date", "label": "Supplier doc. date", "type": "date", "value": head.get("supplier_doc_date")},
               {"name": "received_date", "label": "Received on", "type": "date", "required": True, "value": head.get("received_date")},
               {"name": "consignment", "label": "Ownership", "type": "select", "no_blank": True, "value": head.get("consignment") or 0,
                "options": [(0, "Purchased (hospital stock, invoiced from the GRN)"),
                            (1, "Consignment (vendor-owned; invoiced only when used)")]},
               {"name": "remarks", "label": "Remarks", "type": "textarea", "value": head.get("remarks"), "max": 500}]
    return render_template(
        "inv/doc_form.html", title=(f"Edit {x['grn_no']}" if x else "Goods receipt") + (f" against {p['po_no']}" if p else " (direct)"),
        back=url_for("grn.view", gid=gid) if gid else (url_for("po.view", pid=po_id) if p else url_for("grn.index")),
        hidden=[("po_id", po_id)], fixed_lines=bool(p),
        help="Accepted quantity is what is billed and put in stock; free quantity goes into stock at no cost; rejected quantity is noted only. "
             "Medicines and other expiry-tracked items need the batch and expiry.",
        fields=fields, cols=cols, rows=rows or [{}], vendor_sel=None if p else "vendor_id", taxes=tax_options(db),
        buttons=[("save", "Save draft", ""), ("submit", "Submit for approval", "primary")])


@grn.route("/<int:gid>")
def view(gid):
    db = get_db()
    x = get_grn(db, gid)
    st = x["status"]
    lines = [dict(r, item=r["brand_name"] + (f" [{r['code']}]" if r["code"] else ""), qty_s=q3(r["qty"]),
                  free_s=q3(r["free_qty"]) if r["free_qty"] else "", rej_s=q3(r["rejected_qty"]) if r["rejected_qty"] else "",
                  rate_s=fmt(r["rate"]), disc_s=q3(r["discount_pct"]) + "%", tax_s=r["tax_name"] or "",
                  mrp_s=fmt(r["mrp"]) if r["mrp"] is not None else "", amt_s=fmt(r["amount"])) for r in grn_lines(db, gid)]
    a = []
    if st in ("Draft", "Rejected") and can("inv_grn", "edit"):
        a.append({"label": "Edit", "url": url_for("grn.new", gid=gid), "cls": "primary"})
    if st == "Approved" and can("inv_grn", "print"):
        a.append({"label": "Print", "url": url_for("grn.print_grn", gid=gid), "blank": True})
    if st == "Pending" and can("inv_grn", "approve"):
        a += [{"label": "Approve and put into stock", "post": True, "url": url_for("grn.decide_view", gid=gid),
               "name": "approve", "cls": "primary", "reason": "Note (optional)"},
              {"label": "Reject", "post": True, "url": url_for("grn.decide_view", gid=gid), "name": "reject", "cls": "danger",
               "reason": "Reason for rejecting", "reason_required": True}]
    if st in ("Draft", "Pending", "Rejected") and can("inv_grn", "cancel"):
        a.append({"label": "Cancel GRN", "post": True, "url": url_for("grn.cancel", gid=gid), "cls": "danger",
                  "confirm": f"Cancel {x['grn_no']}?"})
    return render_template(
        "inv/doc_view.html", title="Consignment receipt" if x["consignment"] else "Goods receipt", number=x["grn_no"],
        status=st, back=url_for("grn.index"),
        subtitle="Vendor-owned stock: not invoiced from this GRN; what is used is invoiced from Consignment."
                 if x["consignment"] else None,
        facts=[("Vendor", f"{x['vendor']} ({x['vendor_code']})"), ("Store", x["store"]), ("Purchase order", x["po_no"]),
               ("Supplier doc.", " · ".join(v for v in (x["supplier_doc_no"], x["supplier_doc_date"]) if v)),
               ("Received on", x["received_date"]), ("Remarks", x["remarks"]), ("Supplier invoice", x["invoice_no"])],
        cols=[("Item", "item", ""), ("Batch", "batch_no", "mono"), ("Expiry", "expiry_date", ""), ("Accepted", "qty_s", "right"),
              ("Free", "free_s", "right"), ("Rejected", "rej_s", "right"), ("Rate", "rate_s", "right"),
              ("Disc", "disc_s", "right"), ("Tax", "tax_s", ""), ("MRP", "mrp_s", "right"), ("Amount", "amt_s", "right")],
        lines=lines, totals=[("Gross", x["gross"]), ("Discount", x["discount"]), ("Tax", x["tax"]), ("Net", x["net"])],
        taxes=tax_summary(grn_lines(db, gid)), actions=a, trail=trail(x))


def post_grn(db, x):
    """Approval: stock into the store per line (landed cost = line amount / units incl. free), PO received qty."""
    errors = []
    if x["po_id"]:
        pending = po_pending(db, x["po_id"], x["id"])
        use = {}
        for ln in grn_lines(db, x["id"]):
            if ln["po_line_id"]:
                use[ln["po_line_id"]] = use.get(ln["po_line_id"], 0) + ln["qty"]
        for pl, q in use.items():
            if pl not in pending or q > pending[pl]["pending"] + 1e-9:
                errors.append("The order no longer has this much due (another GRN was approved meanwhile): edit the GRN.")
                break
    if errors:
        return errors
    for ln in grn_lines(db, x["id"]):
        units = ln["qty"] + ln["free_qty"]
        if units <= 0:
            continue
        cost = round(ln["amount"] / units, 4) if units else 0
        bid = stock_in(db, x["store_id"], ln["item_id"], units, "GRN", x["grn_no"], x["id"], ln["batch_no"],
                       ln["expiry_date"], cost, ln["mrp"], x["vendor_id"], sale_price=ln["mrp"],
                       tax_group_id=ln["tax_group_id"], consignment=x["consignment"])
        db.execute("UPDATE grn_lines SET batch_id = ? WHERE id = ?", (bid, ln["id"]))
        if ln["po_line_id"]:
            db.execute("UPDATE po_lines SET received_qty = received_qty + ? WHERE id = ?", (ln["qty"], ln["po_line_id"]))
    if x["po_id"]:
        left = db.execute("SELECT COUNT(*) FROM po_lines WHERE po_id = ? AND received_qty < qty - 1e-9",
                          (x["po_id"],)).fetchone()[0]
        db.execute("UPDATE purchase_orders SET status = ? WHERE id = ?", ("Partly received" if left else "Received", x["po_id"]))
    return []


@grn.route("/<int:gid>/decide", methods=("POST",))
def decide_view(gid):
    require("inv_grn", "approve")
    db = get_db()
    x = get_grn(db, gid)
    approve = request.form.get("action") == "approve"
    note = request.form.get("note", "").strip()[:300]
    if x["status"] != "Pending":
        flash(f"{x['grn_no']} is {x['status']}; only pending receipts can be approved or rejected.", "error")
    elif not approve and not note:
        flash("Give the reason for rejecting.", "error")
    else:
        errors = post_grn(db, x) if approve else []
        if errors:
            db.rollback()
            for m in errors:
                flash(m, "error")
            return redirect(url_for("grn.view", gid=gid))
        db.execute("""UPDATE grns SET status = ?, approved_by = ?, approved_at = datetime('now', 'localtime'),
                      remarks = CASE WHEN ? != '' THEN COALESCE(remarks || ' · ', '') || ? ELSE remarks END WHERE id = ?""",
                   ("Approved" if approve else "Rejected", uid(), note, ("Rejected: " if not approve else "") + note, gid))
        audit("approve" if approve else "reject", "grn", gid)
        db.commit()
        flash(f"{x['grn_no']} " + (f"approved: {'consignment ' if x['consignment'] else ''}stock added to {x['store']}."
                                   if approve else "rejected."), "success")
    return redirect(url_for("grn.view", gid=gid))


@grn.route("/<int:gid>/cancel", methods=("POST",))
def cancel(gid):
    require("inv_grn", "cancel")
    db = get_db()
    x = get_grn(db, gid)
    if x["status"] in ("Draft", "Pending", "Rejected"):
        db.execute("UPDATE grns SET status = 'Cancelled' WHERE id = ?", (gid,))
        audit("cancel", "grn", gid)
        db.commit()
        flash(f"{x['grn_no']} cancelled.", "success")
    else:
        flash(f"{x['grn_no']} is {x['status']}: approved receipts are corrected with a purchase return.", "error")
    return redirect(url_for("grn.view", gid=gid))


@grn.route("/<int:gid>/print")
def print_grn(gid):
    require("inv_grn", "print")
    db = get_db()
    x = get_grn(db, gid)
    lines = grn_lines(db, gid)
    audit("print", "grn", gid)
    db.commit()
    return render_template("inv/grn_print.html", x=x, lines=lines, taxes=tax_summary(lines))


# ---------------- purchase returns ----------------

RET_TABS = ["Pending", "Approved", "Cancelled", "All"]


def get_return(db, rid):
    x = db.execute(f"""SELECT x.*, v.name AS vendor, v.code AS vendor_code, s.name AS store, n.grn_no,
                              cu.full_name AS created_name, au.full_name AS approved_name, si.doc_no AS invoice_no
                       FROM purchase_returns x JOIN vendors v ON v.id = x.vendor_id JOIN inv_stores s ON s.id = x.store_id
                       LEFT JOIN grns n ON n.id = x.grn_id LEFT JOIN supplier_invoices si ON si.id = x.invoice_id
                       {USERS_SQL} WHERE x.id = ?""", (rid,)).fetchone()
    if x is None:
        abort(404)
    return x


def returnable(db, vendor_id, store_id):
    """Batches in the store that came from the vendor, with the net rate and tax of their GRN line."""
    return db.execute("""SELECT b.*, i.brand_name, i.code, i.uom, l.rate AS grn_rate, l.discount_pct, l.tax_group_id,
                                n.grn_no, n.id AS grn_id
                         FROM stock_batches b JOIN drug_items i ON i.id = b.item_id
                         LEFT JOIN grn_lines l ON l.id = (SELECT MAX(id) FROM grn_lines WHERE batch_id = b.id)
                         LEFT JOIN grns n ON n.id = l.grn_id
                         WHERE b.vendor_id = ? AND b.store_id = ? AND b.qty > 0
                         ORDER BY i.brand_name, b.expiry_date""", (vendor_id, store_id)).fetchall()


@preturn.route("/")
def index():
    db = get_db()
    tab = request.args.get("tab", "Pending")
    tab = tab if tab in RET_TABS else "Pending"
    q = request.args.get("q", "").strip()
    where, params = [], []
    if tab != "All":
        where.append("x.status = ?")
        params.append(tab)
    if q:
        where.append("(x.return_no LIKE ? OR v.name LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    rows = db.execute(f"""SELECT x.*, v.name AS vendor, s.name AS store, si.doc_no AS invoice_no FROM purchase_returns x
                          JOIN vendors v ON v.id = x.vendor_id JOIN inv_stores s ON s.id = x.store_id
                          LEFT JOIN supplier_invoices si ON si.id = x.invoice_id
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY x.id DESC LIMIT 300""", params).fetchall()
    rows = [{**dict(r), "_url": url_for("preturn.view", rid=r["id"]), "net_s": fmt(r["net"]),
             "created": r["created_at"][:16], "type": "Consignment" if r["consignment"] else ""} for r in rows]
    return render_template("inv/list.html", title="Purchase Returns", tabs=RET_TABS, tab=tab, q=q, rows=rows,
                           counts=tab_counts(db, "purchase_returns", RET_TABS), search_hint="Return no. or vendor",
                           help="Goods sent back to the vendor (damaged, near expiry, wrong item). Approval takes the stock out; "
                                "the amount is set off against the vendor's next supplier invoice.",
                           new=[("New purchase return", url_for("preturn.new"))] if can("inv_returns", "create") else [],
                           cols=[("Return no.", "return_no", ""), ("Type", "type", ""), ("Vendor", "vendor", ""), ("Store", "store", ""),
                                 ("Reason", "reason", ""), ("Amount", "net_s", "right"), ("Adjusted in", "invoice_no", "mono"),
                                 ("Created", "created", "nowrap"), ("Status", "status", "")])


@preturn.route("/new", methods=("GET", "POST"))
def new():
    require("inv_returns", "create")
    db = get_db()
    f = request.values
    vendor_id, store_id = f.get("vendor_id", type=int), f.get("store_id", type=int)
    batches = returnable(db, vendor_id, store_id) if vendor_id and store_id else []
    if request.method == "POST" and request.form.get("action") == "save":
        reason = request.form.get("reason", "").strip()[:300]
        errors, picks = [], []
        for b in batches:
            raw = request.form.get(f"qty_{b['id']}", "").strip()
            if not raw:
                continue
            qv = num(raw)
            if qv is False or qv is None or qv < 0:
                errors.append(f"{b['brand_name']} batch {b['batch_no'] or '—'}: enter a quantity.")
            elif qv > b["qty"] + 1e-9:
                errors.append(f"{b['brand_name']} batch {b['batch_no'] or '—'}: only {q3(b['qty'])} in stock.")
            elif qv > 0:
                picks.append((b, qv))
        if len({b["consignment"] for b, _ in picks}) > 1:
            errors.append("Return consignment stock (vendor-owned) and purchased stock on separate returns.")
        if not reason:
            errors.append("Give the reason for the return.")
        if not picks and not errors:
            errors.append("Enter the quantity to return for at least one batch.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            no = doc_no(db, "purchase_returns", "return_no", "PRN")
            rid = db.execute("""INSERT INTO purchase_returns (return_no, vendor_id, store_id, grn_id, reason, consignment, status,
                                created_by) VALUES (?, ?, ?, ?, ?, ?, 'Pending', ?)""",
                             (no, vendor_id, store_id, picks[0][0]["grn_id"] if len({b["grn_id"] for b, _ in picks}) == 1 else None,
                              reason, picks[0][0]["consignment"], uid())).lastrowid
            for b, qv in picks:
                if b["grn_rate"] is not None:
                    c = line_calc(db, qv, b["grn_rate"], b["discount_pct"], b["tax_group_id"])
                    rate = round(b["grn_rate"] * (1 - (b["discount_pct"] or 0) / 100), 4)
                else:   # stock that did not come through a GRN: returned at its cost
                    c = {"tax_rate": 0, "tax_amount": 0, "tax_detail": None, "amount": r2(qv * b["cost_rate"])}
                    rate = b["cost_rate"]
                db.execute("""INSERT INTO purchase_return_lines (return_id, batch_id, item_id, qty, rate, tax_rate, tax_amount,
                              tax_detail, amount) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (rid, b["id"], b["item_id"], qv, rate, c["tax_rate"], c["tax_amount"], c["tax_detail"], c["amount"]))
            db.execute("""UPDATE purchase_returns SET tax = (SELECT COALESCE(SUM(tax_amount), 0) FROM purchase_return_lines
                          WHERE return_id = ?), net = (SELECT COALESCE(SUM(amount), 0) FROM purchase_return_lines
                          WHERE return_id = ?) WHERE id = ?""", (rid, rid, rid))
            audit("create", "purchase_return", rid)
            db.commit()
            flash(f"{no} saved: waiting for approval.", "success")
            return redirect(url_for("preturn.view", rid=rid))
    return render_template("inv/return_form.html", vendors=vendor_opts(db, vendor_id), stores=store_opts(db, store_id),
                           vendor_id=vendor_id, store_id=store_id, batches=batches, form=request.form)


def return_lines(db, rid):
    return db.execute("""SELECT l.*, i.brand_name, i.code, i.uom, b.batch_no, b.expiry_date
                         FROM purchase_return_lines l JOIN drug_items i ON i.id = l.item_id
                         JOIN stock_batches b ON b.id = l.batch_id WHERE l.return_id = ? ORDER BY l.id""", (rid,)).fetchall()


@preturn.route("/<int:rid>")
def view(rid):
    db = get_db()
    x = get_return(db, rid)
    lines = return_lines(db, rid)
    a = []
    if x["status"] == "Pending" and can("inv_returns", "approve"):
        a.append({"label": "Approve and take out of stock", "post": True, "url": url_for("preturn.approve", rid=rid),
                  "cls": "primary", "confirm": f"Approve {x['return_no']}? The quantities leave {x['store']}."})
    if x["status"] == "Pending" and can("inv_returns", "cancel"):
        a.append({"label": "Cancel return", "post": True, "url": url_for("preturn.cancel", rid=rid), "cls": "danger",
                  "confirm": f"Cancel {x['return_no']}?"})
    return render_template(
        "inv/doc_view.html", title="Consignment return" if x["consignment"] else "Purchase return", number=x["return_no"],
        status=x["status"], back=url_for("preturn.index"),
        subtitle="Unused vendor-owned stock sent back: not set off on an invoice (it was never billed)."
                 if x["consignment"] else None,
        facts=[("Vendor", f"{x['vendor']} ({x['vendor_code']})"), ("Store", x["store"]), ("GRN", x["grn_no"]),
               ("Reason", x["reason"]), ("Adjusted in supplier invoice", x["invoice_no"])],
        cols=[("Item", "item", ""), ("Batch", "batch_no", "mono"), ("Expiry", "expiry_date", ""), ("Qty", "qty_s", "right"),
              ("Net rate", "rate_s", "right"), ("Tax", "tax_s", "right"), ("Amount", "amt_s", "right")],
        lines=[dict(r, item=r["brand_name"], qty_s=q3(r["qty"]), rate_s=fmt(r["rate"]), tax_s=fmt(r["tax_amount"]),
                    amt_s=fmt(r["amount"])) for r in lines],
        totals=[("Tax", x["tax"]), ("Return amount", x["net"])], taxes=tax_summary(lines), actions=a, trail=trail(x))


@preturn.route("/<int:rid>/approve", methods=("POST",))
def approve(rid):
    require("inv_returns", "approve")
    db = get_db()
    x = get_return(db, rid)
    if x["status"] != "Pending":
        flash(f"{x['return_no']} is {x['status']}.", "error")
        return redirect(url_for("preturn.view", rid=rid))
    for ln in return_lines(db, rid):
        if not stock_out(db, ln["batch_id"], ln["qty"], "Purchase return", x["return_no"], rid):
            # lines already taken out are rolled back by the RuleError handler
            raise RuleError(f"{ln['brand_name']} batch {ln['batch_no'] or '—'} no longer holds {q3(ln['qty'])}: "
                            "cancel this return and make a new one.", back=url_for("preturn.view", rid=rid))
    db.execute("""UPDATE purchase_returns SET status = 'Approved', approved_by = ?, approved_at = datetime('now', 'localtime')
                  WHERE id = ?""", (uid(), rid))
    audit("approve", "purchase_return", rid)
    db.commit()
    flash(f"{x['return_no']} approved: stock taken out of {x['store']}."
          + ("" if x["consignment"] else " It will be set off on the next supplier invoice."), "success")
    return redirect(url_for("preturn.view", rid=rid))


@preturn.route("/<int:rid>/cancel", methods=("POST",))
def cancel(rid):
    require("inv_returns", "cancel")
    db = get_db()
    x = get_return(db, rid)
    if x["status"] == "Pending":
        db.execute("UPDATE purchase_returns SET status = 'Cancelled' WHERE id = ?", (rid,))
        audit("cancel", "purchase_return", rid)
        db.commit()
        flash(f"{x['return_no']} cancelled.", "success")
    return redirect(url_for("preturn.view", rid=rid))
