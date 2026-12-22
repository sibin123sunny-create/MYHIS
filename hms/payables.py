"""Purchase & Inventory → Accounts payable: supplier invoices (matched to the approved GRNs they
bill, less approved purchase returns as debit notes) with approval, and supplier payments.

Invoice  Pending → Approved → Partly paid → Paid      (Pending → Rejected; Pending / Approved
         without payments → Cancelled. Rejecting or cancelling frees its GRNs and returns.)
"""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .inventory import PAYMENT_MODES, doc_no, num, r2, uid
from .modules import can, require
from .purchase import USERS_SQL, fmt, q3, tab_counts, trail, vendor_opts

sinvoice = Blueprint("sinvoice", __name__, url_prefix="/payables/invoices")
spay = Blueprint("spay", __name__, url_prefix="/payables/payments")

INV_TABS = ["Pending", "Approved", "Partly paid", "Paid", "Rejected", "Cancelled", "All"]
TOLERANCE = 1.0   # invoice may differ from the GRN total by this much without an explanation


def get_invoice(db, iid):
    x = db.execute(f"""SELECT x.*, v.name AS vendor, v.code AS vendor_code, v.bank_details,
                              cu.full_name AS created_name, au.full_name AS approved_name
                       FROM supplier_invoices x JOIN vendors v ON v.id = x.vendor_id {USERS_SQL} WHERE x.id = ?""",
                   (iid,)).fetchone()
    if x is None:
        abort(404)
    return x


def create_service_invoice(db, vendor_id, supplier_invoice_no, invoice_date, amount, remarks, user_id):
    """A supplier invoice for a service (an external dental lab, a workshop) without goods receipts.
    Returns its id; the caller commits. Raises RuleError when the vendor or the details are invalid."""
    from .errors import RuleError
    v = db.execute("SELECT * FROM vendors WHERE id = ? AND active = 1", (vendor_id,)).fetchone() if vendor_id else None
    if v is None:
        raise RuleError("Choose an active vendor for the outside service.")
    no = (supplier_invoice_no or "").strip()[:40]
    amount = r2(amount or 0)
    if not no or amount <= 0:
        raise RuleError("The supplier invoice needs its number and a positive amount.")
    if db.execute("""SELECT 1 FROM supplier_invoices WHERE vendor_id = ? AND supplier_invoice_no = ?
                     AND status NOT IN ('Cancelled', 'Rejected')""", (vendor_id, no)).fetchone():
        raise RuleError(f"Invoice {no} of {v['name']} is already booked.")
    due = (date.fromisoformat(invoice_date) + timedelta(days=v["payment_terms_days"] or 0)).isoformat()
    iid = db.execute("""INSERT INTO supplier_invoices (doc_no, vendor_id, supplier_invoice_no, invoice_date, due_date,
                            grn_total, invoice_amount, returns_total, payable, remarks, created_by)
                        VALUES (?, ?, ?, ?, ?, 0, ?, 0, ?, ?, ?)""",
                     (doc_no(db, "supplier_invoices", "doc_no", "SIN"), vendor_id, no, invoice_date, due,
                      amount, amount, (remarks or "")[:500] or None, user_id)).lastrowid
    audit("create", "supplier_invoice", iid, f"service {no}")
    return iid


def open_grns(db, vendor_id):
    return db.execute("""SELECT n.*, s.name AS store, p.po_no FROM grns n JOIN inv_stores s ON s.id = n.store_id
                         LEFT JOIN purchase_orders p ON p.id = n.po_id
                         WHERE n.vendor_id = ? AND n.status = 'Approved' AND n.invoice_id IS NULL AND n.consignment = 0
                         ORDER BY n.received_date, n.id""", (vendor_id,)).fetchall()


def open_returns(db, vendor_id):
    return db.execute("""SELECT * FROM purchase_returns WHERE vendor_id = ? AND status = 'Approved' AND invoice_id IS NULL
                         AND consignment = 0 ORDER BY id""", (vendor_id,)).fetchall()


def release(db, iid):
    db.execute("UPDATE grns SET invoice_id = NULL WHERE invoice_id = ?", (iid,))
    db.execute("UPDATE purchase_returns SET invoice_id = NULL WHERE invoice_id = ?", (iid,))
    db.execute("UPDATE stock_moves SET invoice_id = NULL WHERE invoice_id = ?", (iid,))  # consignment use


@sinvoice.route("/")
def index():
    db = get_db()
    tab = request.args.get("tab", "Pending")
    tab = tab if tab in INV_TABS else "Pending"
    q = request.args.get("q", "").strip()
    where, params = [], []
    if tab != "All":
        where.append("x.status = ?")
        params.append(tab)
    if q:
        where.append("(x.doc_no LIKE ? OR x.supplier_invoice_no LIKE ? OR v.name LIKE ?)")
        params += [f"%{q}%"] * 3
    rows = db.execute(f"""SELECT x.*, v.name AS vendor FROM supplier_invoices x JOIN vendors v ON v.id = x.vendor_id
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY x.id DESC LIMIT 300""", params).fetchall()
    today = date.today().isoformat()
    rows = [{**dict(r), "_url": url_for("sinvoice.view", iid=r["id"]), "payable_s": fmt(r["payable"]),
             "balance_s": fmt(r["payable"] - r["paid"]),
             "variance_s": fmt(r["invoice_amount"] - r["grn_total"]) if abs(r["invoice_amount"] - r["grn_total"]) >= 0.005 else "",
             "type": "Consignment" if r["consignment"] else "",
             "_cls": "warn" if r["status"] in ("Approved", "Partly paid") and r["due_date"] and r["due_date"] < today else ""}
            for r in rows]
    return render_template("inv/list.html", title="Supplier Invoices", tabs=INV_TABS, tab=tab, q=q, rows=rows,
                           counts=tab_counts(db, "supplier_invoices", INV_TABS), search_hint="Doc no., invoice no. or vendor",
                           help="Book the vendor's invoice against the goods received (GRNs); approved purchase returns are set off. "
                                "Approved invoices are paid in Supplier Payments; overdue ones are highlighted.",
                           new=[("New supplier invoice", url_for("sinvoice.new"))] if can("inv_invoices", "create") else [],
                           cols=[("Doc no.", "doc_no", ""), ("Type", "type", ""), ("Vendor", "vendor", ""),
                                 ("Invoice no.", "supplier_invoice_no", ""),
                                 ("Invoice date", "invoice_date", ""), ("Due", "due_date", ""),
                                 ("Variance", "variance_s", "right"), ("Payable", "payable_s", "right"),
                                 ("Balance", "balance_s", "right"), ("Status", "status", "")])


@sinvoice.route("/new", methods=("GET", "POST"))
def new():
    require("inv_invoices", "create")
    db = get_db()
    vendor_id = request.values.get("vendor_id", type=int)
    vendor = db.execute("SELECT * FROM vendors WHERE id = ?", (vendor_id,)).fetchone() if vendor_id else None
    grns = open_grns(db, vendor_id) if vendor else []
    rets = open_returns(db, vendor_id) if vendor else []
    f = request.form
    if request.method == "POST" and vendor and f.get("action") == "save":
        gids = {int(x) for x in f.getlist("grn_ids") if x.isdigit()}
        rids = {int(x) for x in f.getlist("return_ids") if x.isdigit()}
        sel_g = [g_ for g_ in grns if g_["id"] in gids]
        sel_r = [r for r in rets if r["id"] in rids]
        inv_no = f.get("supplier_invoice_no", "").strip()[:40]
        inv_date = f.get("invoice_date") or ""
        due = f.get("due_date") or None
        amount = num(f.get("invoice_amount"))
        remarks = f.get("remarks", "").strip()[:500] or None
        grn_total = r2(sum(g_["net"] for g_ in sel_g))
        ret_total = r2(sum(r["net"] for r in sel_r))
        errors = []
        if not sel_g:
            errors.append("Tick the goods receipts this invoice bills.")
        if not inv_no:
            errors.append("Enter the supplier's invoice number.")
        elif db.execute("""SELECT 1 FROM supplier_invoices WHERE vendor_id = ? AND supplier_invoice_no = ?
                           AND status NOT IN ('Cancelled', 'Rejected')""", (vendor_id, inv_no)).fetchone():
            errors.append(f"Invoice {inv_no} of {vendor['name']} is already booked.")
        if not inv_date or inv_date > date.today().isoformat():
            errors.append("Enter the invoice date (not in the future).")
        if amount is None or amount is False or amount <= 0:
            errors.append("Enter the invoice amount.")
        elif abs(amount - grn_total) > TOLERANCE and not remarks:
            errors.append(f"The invoice amount {fmt(amount)} differs from the goods received {fmt(grn_total)}: "
                          "explain the difference in Remarks (or correct the GRNs first).")
        elif amount - ret_total <= 0:
            errors.append("The returns set off are more than the invoice amount.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            if not due:
                due = (date.fromisoformat(inv_date) + timedelta(days=vendor["payment_terms_days"] or 0)).isoformat()
            no = doc_no(db, "supplier_invoices", "doc_no", "SIN")
            iid = db.execute("""INSERT INTO supplier_invoices (doc_no, vendor_id, supplier_invoice_no, invoice_date, due_date,
                                grn_total, invoice_amount, returns_total, payable, remarks, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (no, vendor_id, inv_no, inv_date, due, grn_total, r2(amount), ret_total, r2(amount - ret_total),
                              remarks, uid())).lastrowid
            db.executemany("UPDATE grns SET invoice_id = ? WHERE id = ?", [(iid, g_["id"]) for g_ in sel_g])
            db.executemany("UPDATE purchase_returns SET invoice_id = ? WHERE id = ?", [(iid, r["id"]) for r in sel_r])
            audit("create", "supplier_invoice", iid)
            db.commit()
            flash(f"{no} booked: waiting for approval.", "success")
            return redirect(url_for("sinvoice.view", iid=iid))
    return render_template("inv/invoice_form.html", vendors=vendor_opts(db, vendor_id), vendor=vendor, grns=grns,
                           rets=rets, form=f, tolerance=TOLERANCE)


@sinvoice.route("/<int:iid>")
def view(iid):
    db = get_db()
    x = get_invoice(db, iid)
    grns = db.execute("""SELECT n.*, s.name AS store, p.po_no FROM grns n JOIN inv_stores s ON s.id = n.store_id
                         LEFT JOIN purchase_orders p ON p.id = n.po_id WHERE n.invoice_id = ? ORDER BY n.id""", (iid,)).fetchall()
    rets = db.execute("SELECT * FROM purchase_returns WHERE invoice_id = ? ORDER BY id", (iid,)).fetchall()
    pays = db.execute("""SELECT p.*, u.full_name AS created_name FROM supplier_payments p LEFT JOIN users u ON u.id = p.created_by
                         WHERE p.invoice_id = ? ORDER BY p.id""", (iid,)).fetchall()
    lines = [{"doc": g_["grn_no"], "kind": "Goods receipt", "date": g_["received_date"],
              "ref": " · ".join(v for v in (g_["po_no"], g_["supplier_doc_no"], g_["store"]) if v), "amt": fmt(g_["net"])}
             for g_ in grns]
    if x["consignment"]:
        from .consignment import invoice_lines
        lines += [{"doc": ln["code"] or "", "kind": "Consignment used", "date": ln["period"],
                   "ref": f"{ln['brand_name']} · batch {ln['batch_no'] or '—'} · {q3(ln['qty'])} × {fmt(ln['cost_rate'])}",
                   "amt": fmt(ln["value"])} for ln in invoice_lines(db, iid)]
    lines += [{"doc": r["return_no"], "kind": "Purchase return (debit note)", "date": (r["approved_at"] or "")[:10],
               "ref": r["reason"], "amt": fmt(-r["net"])} for r in rets]
    lines += [{"doc": p["pay_no"], "kind": f"Payment · {p['mode']}", "date": p["paid_on"],
               "ref": p["reference"] or "", "amt": fmt(-p["amount"])} for p in pays]
    st = x["status"]
    a = []
    if st in ("Approved", "Partly paid") and can("inv_payments", "create"):
        a.append({"label": "Record payment", "url": url_for("spay.pay", iid=iid), "cls": "primary"})
    if st == "Pending" and can("inv_invoices", "approve"):
        a += [{"label": "Approve for payment", "post": True, "url": url_for("sinvoice.decide_view", iid=iid), "name": "approve",
               "cls": "primary", "reason": "Note (optional)"},
              {"label": "Reject", "post": True, "url": url_for("sinvoice.decide_view", iid=iid), "name": "reject",
               "cls": "danger", "reason": "Reason for rejecting", "reason_required": True}]
    if st in ("Pending", "Approved") and not pays and can("inv_invoices", "cancel"):
        a.append({"label": "Cancel invoice", "post": True, "url": url_for("sinvoice.cancel", iid=iid), "cls": "danger",
                  "reason": "Reason", "reason_required": True, "confirm": f"Cancel {x['doc_no']}? Its GRNs become free to invoice again."})
    variance = r2(x["invoice_amount"] - x["grn_total"])
    return render_template(
        "inv/doc_view.html", title="Supplier invoice", number=x["doc_no"], status=st, back=url_for("sinvoice.index"),
        subtitle="Consignment stock used: rejecting or cancelling frees the use to be invoiced again."
                 if x["consignment"] else None,
        facts=[("Vendor", f"{x['vendor']} ({x['vendor_code']})"), ("Supplier invoice no.", x["supplier_invoice_no"]),
               ("Invoice date", x["invoice_date"]), ("Due date", x["due_date"]),
               ("Consignment stock used" if x["consignment"] else "Goods received (GRNs)", fmt(x["grn_total"])),
               ("Invoice amount", fmt(x["invoice_amount"])),
               ("Variance", (("+" if variance > 0 else "") + fmt(variance)) if abs(variance) >= 0.005
                else "None — matches " + ("the stock used" if x["consignment"] else "the GRNs")),
               ("Returns set off", fmt(x["returns_total"]) if x["returns_total"] else ""), ("Remarks", x["remarks"]),
               ("Rejected / cancelled because" if st in ("Rejected", "Cancelled") else "Approval note", x["decision_note"]),
               ("Vendor bank details", x["bank_details"])],
        cols=[("Document", "doc", "mono"), ("Type", "kind", ""), ("Date", "date", ""), ("Reference", "ref", ""),
              ("Amount", "amt", "right")],
        lines=lines, totals=[("Payable", x["payable"]), ("Paid", x["paid"]), ("Balance", x["payable"] - x["paid"])],
        taxes={}, actions=a, trail=trail(x))


@sinvoice.route("/<int:iid>/decide", methods=("POST",))
def decide_view(iid):
    require("inv_invoices", "approve")
    db = get_db()
    x = get_invoice(db, iid)
    approve = request.form.get("action") == "approve"
    note = request.form.get("note", "").strip()[:300]
    if x["status"] != "Pending":
        flash(f"{x['doc_no']} is {x['status']}.", "error")
    elif not approve and not note:
        flash("Give the reason for rejecting.", "error")
    else:
        db.execute("""UPDATE supplier_invoices SET status = ?, decision_note = ?, approved_by = ?,
                      approved_at = datetime('now', 'localtime') WHERE id = ?""",
                   ("Approved" if approve else "Rejected", note or None, uid(), iid))
        if not approve:
            release(db, iid)
        audit("approve" if approve else "reject", "supplier_invoice", iid)
        db.commit()
        flash(f"{x['doc_no']} " + ("approved for payment." if approve else "rejected; " + ("the stock use" if x["consignment"] else "its GRNs")
                                                       + " can be invoiced again."), "success")
    return redirect(url_for("sinvoice.view", iid=iid))


@sinvoice.route("/<int:iid>/cancel", methods=("POST",))
def cancel(iid):
    require("inv_invoices", "cancel")
    db = get_db()
    x = get_invoice(db, iid)
    note = request.form.get("note", "").strip()[:300]
    if x["status"] not in ("Pending", "Approved") or x["paid"] > 0:
        flash(f"{x['doc_no']} is {x['status']}{' and has payments' if x['paid'] else ''}; it cannot be cancelled.", "error")
    elif not note:
        flash("Give the reason.", "error")
    else:
        db.execute("UPDATE supplier_invoices SET status = 'Cancelled', decision_note = ? WHERE id = ?", (note, iid))
        release(db, iid)
        audit("cancel", "supplier_invoice", iid)
        db.commit()
        flash(f"{x['doc_no']} cancelled.", "success")
    return redirect(url_for("sinvoice.view", iid=iid))


# ---------------- supplier payments ----------------

PAY_TABS = ["To pay", "Payments"]


@spay.route("/")
def index():
    db = get_db()
    tab = request.args.get("tab", "To pay")
    tab = tab if tab in PAY_TABS else "To pay"
    q = request.args.get("q", "").strip()
    today = date.today().isoformat()
    if tab == "To pay":
        params = []
        where = "x.status IN ('Approved', 'Partly paid')"
        if q:
            where += " AND (x.doc_no LIKE ? OR x.supplier_invoice_no LIKE ? OR v.name LIKE ?)"
            params += [f"%{q}%"] * 3
        rows = db.execute(f"""SELECT x.*, v.name AS vendor FROM supplier_invoices x JOIN vendors v ON v.id = x.vendor_id
                              WHERE {where} ORDER BY x.due_date IS NULL, x.due_date, x.id""", params).fetchall()
        rows = [{**dict(r), "_url": url_for("sinvoice.view", iid=r["id"]), "payable_s": fmt(r["payable"]),
                 "paid_s": fmt(r["paid"]), "balance_s": fmt(r["payable"] - r["paid"]),
                 "_cls": "warn" if r["due_date"] and r["due_date"] < today else "",
                 "_actions": [("Pay", url_for("spay.pay", iid=r["id"]))] if can("inv_payments", "create") else []} for r in rows]
        cols = [("Doc no.", "doc_no", ""), ("Vendor", "vendor", ""), ("Invoice no.", "supplier_invoice_no", ""),
                ("Due", "due_date", ""), ("Payable", "payable_s", "right"), ("Paid", "paid_s", "right"),
                ("Balance", "balance_s", "right"), ("Status", "status", "")]
        total = sum(r["payable"] - r["paid"] for r in rows)
        help_ = f"Approved supplier invoices with a balance: {fmt(total)} outstanding. Overdue invoices are highlighted."
    else:
        params = []
        where = "1 = 1"
        if q:
            where += " AND (p.pay_no LIKE ? OR x.doc_no LIKE ? OR v.name LIKE ? OR p.reference LIKE ?)"
            params += [f"%{q}%"] * 4
        rows = db.execute(f"""SELECT p.*, x.doc_no, x.supplier_invoice_no, v.name AS vendor FROM supplier_payments p
                              JOIN supplier_invoices x ON x.id = p.invoice_id JOIN vendors v ON v.id = p.vendor_id
                              WHERE {where} ORDER BY p.id DESC LIMIT 300""", params).fetchall()
        rows = [{**dict(r), "_url": url_for("spay.voucher", pid=r["id"]) if can("inv_payments", "print") else None,
                 "amount_s": fmt(r["amount"])} for r in rows]
        cols = [("Payment no.", "pay_no", ""), ("Paid on", "paid_on", ""), ("Vendor", "vendor", ""),
                ("Invoice", "doc_no", "mono"), ("Supplier inv.", "supplier_invoice_no", ""), ("Mode", "mode", ""),
                ("Reference", "reference", ""), ("Amount", "amount_s", "right")]
        help_ = "Payments made to vendors."
    return render_template("inv/list.html", title="Supplier Payments", tabs=PAY_TABS, tab=tab, q=q, rows=rows, cols=cols,
                           help=help_, search_hint="Invoice, vendor or reference")


@spay.route("/invoice/<int:iid>", methods=("GET", "POST"))
def pay(iid):
    require("inv_payments", "create")
    db = get_db()
    x = get_invoice(db, iid)
    balance = r2(x["payable"] - x["paid"])
    if x["status"] not in ("Approved", "Partly paid") or balance <= 0:
        flash(f"{x['doc_no']} is {x['status']}; only approved invoices with a balance can be paid.", "error")
        return redirect(url_for("sinvoice.view", iid=iid))
    f = request.form
    if request.method == "POST":
        amount = num(f.get("amount"))
        mode = f.get("mode", "")
        paid_on = f.get("paid_on") or date.today().isoformat()
        ref = f.get("reference", "").strip()[:60] or None
        errors = []
        if amount is None or amount is False or amount <= 0:
            errors.append("Enter the amount paid.")
        elif amount > balance + 0.004:
            errors.append(f"The balance is {fmt(balance)}; the payment cannot be more.")
        if mode not in PAYMENT_MODES:
            errors.append("Choose the payment mode.")
        if mode in ("Bank transfer", "Cheque") and not ref:
            errors.append("Enter the transfer / cheque reference.")
        if paid_on > date.today().isoformat():
            errors.append("The payment date cannot be in the future.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            no = doc_no(db, "supplier_payments", "pay_no", "PAY")
            pid = db.execute("""INSERT INTO supplier_payments (pay_no, invoice_id, vendor_id, amount, mode, reference, paid_on,
                                created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (no, iid, x["vendor_id"], r2(amount), mode, ref, paid_on, uid())).lastrowid
            paid = r2(x["paid"] + amount)
            db.execute("UPDATE supplier_invoices SET paid = ?, status = ? WHERE id = ?",
                       (paid, "Paid" if paid >= x["payable"] - 0.004 else "Partly paid", iid))
            audit("create", "supplier_payment", pid)
            db.commit()
            flash(f"{no}: {fmt(amount)} paid to {x['vendor']}.", "success")
            return redirect(url_for("sinvoice.view", iid=iid))
    return render_template(
        "inv/doc_form.html", title=f"Pay {x['doc_no']} · {x['vendor']}", back=url_for("sinvoice.view", iid=iid),
        help=f"Invoice {x['supplier_invoice_no']} · payable {fmt(x['payable'])} · paid {fmt(x['paid'])} · balance {fmt(balance)}"
             + (f" · bank: {x['bank_details']}" if x["bank_details"] else ""),
        fields=[{"name": "amount", "label": "Amount", "type": "number", "required": True, "value": f.get("amount", balance)},
                {"name": "mode", "label": "Mode", "type": "select", "required": True, "options": [(m, m) for m in PAYMENT_MODES],
                 "value": f.get("mode", "Bank transfer"), "no_blank": True},
                {"name": "reference", "label": "Reference (UTR / cheque no.)", "value": f.get("reference"), "max": 60},
                {"name": "paid_on", "label": "Paid on", "type": "date", "value": f.get("paid_on", date.today().isoformat())}],
        cols=None, buttons=[("save", "Record payment", "primary")], taxes=[])


@spay.route("/<int:pid>/voucher")
def voucher(pid):
    require("inv_payments", "print")
    db = get_db()
    p = db.execute("""SELECT p.*, x.doc_no, x.supplier_invoice_no, x.invoice_date, x.payable, x.paid, v.name AS vendor,
                             v.code AS vendor_code, v.address, u.full_name AS created_name
                      FROM supplier_payments p JOIN supplier_invoices x ON x.id = p.invoice_id
                      JOIN vendors v ON v.id = p.vendor_id LEFT JOIN users u ON u.id = p.created_by WHERE p.id = ?""",
                   (pid,)).fetchone()
    if p is None:
        abort(404)
    audit("print", "supplier_payment", pid)
    db.commit()
    return render_template("inv/payment_print.html", p=p)
