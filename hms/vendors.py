"""Purchase & Inventory → Vendors: vendor master, contracts (with the signed document), price
agreements (agreed rate per item, offered on purchase orders) and performance evaluation
(on-time delivery, rejections and returns from the purchase records, plus periodic ratings)."""
import os
import re
import secrets
from datetime import date, timedelta

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for

from .db import audit, get_db
from .inventory import check_item, form_lines, num, uid, with_labels
from .modules import can, require

bp = Blueprint("vendors", __name__, url_prefix="/vendors")
CODE_RE = re.compile(r"[A-Z0-9_-]{1,20}")
CONTRACT_EXT = {"pdf", "jpg", "jpeg", "png", "webp", "doc", "docx"}
CRITERIA = [("quality", "Quality"), ("delivery", "Delivery"), ("price", "Price"), ("service", "Service")]


def get_vendor(db, vid):
    v = db.execute("SELECT * FROM vendors WHERE id = ?", (vid,)).fetchone()
    if v is None:
        abort(404)
    return v


def metrics(db, vid=None):
    """Purchase-record performance per vendor: orders, receipts, on-time %, rejection %, returns."""
    where = "WHERE v.id = ?" if vid else ""
    rows = db.execute(f"""
        SELECT v.id, v.code, v.name, v.active,
               (SELECT COUNT(*) FROM purchase_orders p WHERE p.vendor_id = v.id
                  AND p.status IN ('Approved', 'Partly received', 'Received', 'Closed')) AS n_po,
               (SELECT COALESCE(SUM(net), 0) FROM grns n WHERE n.vendor_id = v.id AND n.status = 'Approved') AS purchased,
               (SELECT COUNT(*) FROM grns n WHERE n.vendor_id = v.id AND n.status = 'Approved') AS n_grn,
               (SELECT COUNT(*) FROM grns n JOIN purchase_orders p ON p.id = n.po_id WHERE n.vendor_id = v.id
                  AND n.status = 'Approved' AND p.expected_date IS NOT NULL) AS n_due,
               (SELECT COUNT(*) FROM grns n JOIN purchase_orders p ON p.id = n.po_id WHERE n.vendor_id = v.id
                  AND n.status = 'Approved' AND p.expected_date IS NOT NULL AND n.received_date <= p.expected_date) AS n_ontime,
               (SELECT COALESCE(SUM(l.rejected_qty), 0) FROM grn_lines l JOIN grns n ON n.id = l.grn_id
                  WHERE n.vendor_id = v.id AND n.status = 'Approved') AS rej,
               (SELECT COALESCE(SUM(l.qty + l.rejected_qty), 0) FROM grn_lines l JOIN grns n ON n.id = l.grn_id
                  WHERE n.vendor_id = v.id AND n.status = 'Approved') AS delivered,
               (SELECT COALESCE(SUM(net), 0) FROM purchase_returns r WHERE r.vendor_id = v.id AND r.status = 'Approved') AS returned,
               (SELECT AVG((quality + delivery + price + service) / 4.0) FROM vendor_evaluations e WHERE e.vendor_id = v.id) AS rating,
               (SELECT MAX(period_to) FROM vendor_evaluations e WHERE e.vendor_id = v.id) AS last_eval
        FROM vendors v {where} ORDER BY v.active DESC, v.name""", (vid,) if vid else ()).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["ontime_pct"] = round(100 * r["n_ontime"] / r["n_due"]) if r["n_due"] else None
        d["reject_pct"] = round(100 * r["rej"] / r["delivered"], 1) if r["delivered"] else None
        d["return_pct"] = round(100 * r["returned"] / r["purchased"], 1) if r["purchased"] else None
        d["rating"] = round(r["rating"], 1) if r["rating"] is not None else None
        out.append(d)
    return out


@bp.route("/")
def index():
    db = get_db()
    q = request.args.get("q", "").strip()
    rows = db.execute("""SELECT v.*,
                                (SELECT COUNT(*) FROM vendor_contracts c WHERE c.vendor_id = v.id AND c.active = 1
                                   AND c.end_date >= date('now', 'localtime')) AS n_contracts,
                                (SELECT COUNT(*) FROM vendor_prices p WHERE p.vendor_id = v.id AND p.active = 1
                                   AND (p.valid_to IS NULL OR p.valid_to >= date('now', 'localtime'))) AS n_prices
                         FROM vendors v WHERE v.name LIKE ? OR v.code LIKE ? OR v.phone LIKE ?
                         ORDER BY v.active DESC, v.name""", (f"%{q}%", q + "%", q + "%")).fetchall()
    return render_template("inv/vendors.html", rows=rows, q=q)


@bp.route("/new", methods=("GET", "POST"))
@bp.route("/<int:vid>/edit", methods=("GET", "POST"))
def edit(vid=None):
    db = get_db()
    require("vendors", "edit" if vid else "create")
    current = dict(get_vendor(db, vid)) if vid else {"active": 1, "payment_terms_days": 30}
    if request.method == "POST":
        f = request.form
        d = {"code": f.get("code", "").strip().upper()[:20], "name": " ".join(f.get("name", "").split())[:120],
             "contact_person": f.get("contact_person", "").strip()[:80] or None,
             "phone": f.get("phone", "").strip()[:30] or None, "email": f.get("email", "").strip()[:120] or None,
             "address": f.get("address", "").strip()[:300] or None, "tax_no": f.get("tax_no", "").strip().upper()[:30] or None,
             "payment_terms_days": f.get("payment_terms_days", type=int),
             "bank_details": f.get("bank_details", "").strip()[:300] or None, "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Enter the vendor name.")
        if not CODE_RE.fullmatch(d["code"]):
            errors.append("Code: up to 20 letters, digits, dash or underscore.")
        elif db.execute("SELECT 1 FROM vendors WHERE code = ? AND id != ?", (d["code"], vid or -1)).fetchone():
            errors.append(f"Code {d['code']} is already used.")
        if d["payment_terms_days"] is None or not 0 <= d["payment_terms_days"] <= 365:
            errors.append("Payment terms: 0 to 365 days.")
        if d["email"] and "@" not in d["email"]:
            errors.append("Enter a valid e-mail address.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**current, **d}
        else:
            if vid:
                db.execute(f"UPDATE vendors SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), vid])
                audit("update", "vendor", vid)
            else:
                vid = db.execute(f"INSERT INTO vendors ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "vendor", vid)
            db.commit()
            flash(f"{d['name']} saved.", "success")
            return redirect(url_for("vendors.view", vid=vid))
    if not vid and not current.get("code"):
        n = db.execute("SELECT COUNT(*) FROM vendors").fetchone()[0] + 1
        while db.execute("SELECT 1 FROM vendors WHERE code = ?", (f"V{n:04d}",)).fetchone():
            n += 1
        current["code"] = f"V{n:04d}"
    return render_template("inv/vendor_form.html", current=current, vid=vid)


@bp.route("/<int:vid>")
def view(vid):
    db = get_db()
    v = get_vendor(db, vid)
    tab = request.args.get("tab", "contracts")
    contracts = db.execute("""SELECT c.*, u.full_name AS created_name FROM vendor_contracts c LEFT JOIN users u ON u.id = c.created_by
                              WHERE c.vendor_id = ? ORDER BY c.active DESC, c.end_date DESC""", (vid,)).fetchall()
    prices = db.execute("""SELECT p.*, i.brand_name, i.code, i.uom FROM vendor_prices p JOIN drug_items i ON i.id = p.item_id
                           WHERE p.vendor_id = ? ORDER BY p.active DESC, i.brand_name, p.valid_from DESC""", (vid,)).fetchall()
    evals = db.execute("""SELECT e.*, u.full_name AS evaluated_name FROM vendor_evaluations e
                          LEFT JOIN users u ON u.id = e.evaluated_by WHERE e.vendor_id = ? ORDER BY e.period_to DESC""",
                       (vid,)).fetchall()
    pos = db.execute("""SELECT id, po_no, order_date, status, net FROM purchase_orders WHERE vendor_id = ?
                        ORDER BY id DESC LIMIT 20""", (vid,)).fetchall()
    edit_c = request.args.get("contract", type=int)
    current_c = next((dict(c) for c in contracts if c["id"] == edit_c), None) or {"active": 1, "start_date": date.today().isoformat()}
    edit_p = request.args.get("price", type=int)
    current_p = next((dict(p, item_label=p["brand_name"]) for p in prices if p["id"] == edit_p), None) or \
        {"active": 1, "valid_from": date.today().isoformat()}
    return render_template("inv/vendor_view.html", v=v, tab=tab, contracts=contracts, prices=prices, evals=evals, pos=pos,
                           m=metrics(db, vid)[0], current_c=current_c, current_p=current_p, criteria=CRITERIA,
                           today=date.today().isoformat(), soon=(date.today() + timedelta(days=30)).isoformat())


@bp.route("/<int:vid>/contract", methods=("POST",))
@bp.route("/<int:vid>/contract/<int:cid>", methods=("POST",))
def contract(vid, cid=None):
    require("vendors", "edit")
    db = get_db()
    get_vendor(db, vid)
    old = None
    if cid:
        old = db.execute("SELECT * FROM vendor_contracts WHERE id = ? AND vendor_id = ?", (cid, vid)).fetchone()
        if old is None:
            abort(404)
    f = request.form
    d = {"contract_no": f.get("contract_no", "").strip()[:40] or None, "title": " ".join(f.get("title", "").split())[:120],
         "start_date": f.get("start_date", ""), "end_date": f.get("end_date", ""),
         "terms": f.get("terms", "").strip()[:2000] or None, "active": 1 if f.get("active") else 0}
    up = request.files.get("file")
    errors = []
    if not d["title"]:
        errors.append("Enter the contract title.")
    if not d["start_date"] or not d["end_date"] or d["end_date"] < d["start_date"]:
        errors.append("Enter the start and end dates (end on or after start).")
    ext = up.filename.rsplit(".", 1)[-1].lower() if up and up.filename and "." in up.filename else ""
    if up and up.filename and ext not in CONTRACT_EXT:
        errors.append("Attach the contract as PDF, Word or an image.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("vendors.view", vid=vid, tab="contracts", contract=cid))
    if up and up.filename:
        name = f"contract-{vid}-{secrets.token_hex(6)}.{ext}"
        up.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
        d["file"] = name
    if cid:
        db.execute(f"UPDATE vendor_contracts SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), cid])
        audit("update", "vendor_contract", cid)
    else:
        cid = db.execute(f"INSERT INTO vendor_contracts (vendor_id, created_by, {', '.join(d)}) VALUES (?, ?, {', '.join('?' * len(d))})",
                         [vid, uid(), *d.values()]).lastrowid
        audit("create", "vendor_contract", cid)
    db.commit()
    flash(f"Contract {d['title']} saved.", "success")
    return redirect(url_for("vendors.view", vid=vid, tab="contracts"))


@bp.route("/contract-file/<int:cid>")
def contract_file(cid):
    db = get_db()
    c = db.execute("SELECT * FROM vendor_contracts WHERE id = ?", (cid,)).fetchone()
    if c is None or not c["file"]:
        abort(404)
    return send_from_directory(current_app.config["UPLOAD_DIR"], os.path.basename(c["file"]),
                               download_name=f"contract-{c['contract_no'] or c['id']}.{c['file'].rsplit('.', 1)[-1]}")


@bp.route("/<int:vid>/price", methods=("POST",))
@bp.route("/<int:vid>/price/<int:pid>", methods=("POST",))
def price(vid, pid=None):
    require("vendors", "edit")
    db = get_db()
    get_vendor(db, vid)
    if pid and not db.execute("SELECT 1 FROM vendor_prices WHERE id = ? AND vendor_id = ?", (pid, vid)).fetchone():
        abort(404)
    f = request.form
    errors = []
    rows = form_lines(f, ["item_id"])
    it = check_item(db, rows[0]["item_id"] if rows else "", errors, 1)
    rate, disc = num(f.get("rate")), num(f.get("discount_pct"), 0)
    d = {"item_id": it["id"] if it else None, "rate": rate, "discount_pct": disc, "valid_from": f.get("valid_from", ""),
         "valid_to": f.get("valid_to") or None, "active": 1 if f.get("active") else 0}
    if rate is None or rate is False or rate < 0:
        errors.append("Enter the agreed rate.")
    if disc is False or not 0 <= disc <= 100:
        errors.append("Discount must be 0–100%.")
    if not d["valid_from"] or (d["valid_to"] and d["valid_to"] < d["valid_from"]):
        errors.append("Enter the validity (valid to on or after valid from).")
    if not errors and d["active"] and db.execute(
            """SELECT 1 FROM vendor_prices WHERE vendor_id = ? AND item_id = ? AND active = 1 AND id != ?
               AND valid_from <= COALESCE(?, '9999-12-31') AND COALESCE(valid_to, '9999-12-31') >= ?""",
            (vid, d["item_id"], pid or -1, d["valid_to"], d["valid_from"])).fetchone():
        errors.append("This item already has an active price agreement with this vendor for these dates: end it first.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("vendors.view", vid=vid, tab="prices", price=pid))
    if pid:
        db.execute(f"UPDATE vendor_prices SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), pid])
        audit("update", "vendor_price", pid)
    else:
        pid = db.execute(f"INSERT INTO vendor_prices (vendor_id, {', '.join(d)}) VALUES (?, {', '.join('?' * len(d))})",
                         [vid, *d.values()]).lastrowid
        audit("create", "vendor_price", pid)
    db.commit()
    flash(f"Price agreement for {it['brand_name']} saved.", "success")
    return redirect(url_for("vendors.view", vid=vid, tab="prices"))


# ---------------- evaluation (own menu) ----------------

@bp.route("/evaluation")
def evaluation():
    db = get_db()
    return render_template("inv/vendor_evaluation.html", rows=metrics(db))


@bp.route("/<int:vid>/evaluate", methods=("GET", "POST"))
def evaluate(vid):
    db = get_db()
    v = get_vendor(db, vid)
    require("vendor_eval", "create")
    today = date.today()
    cur = {"period_from": (today - timedelta(days=90)).isoformat(), "period_to": today.isoformat()}
    if request.method == "POST":
        f = request.form
        cur = {"period_from": f.get("period_from", ""), "period_to": f.get("period_to", ""),
               "remarks": f.get("remarks", "").strip()[:500] or None}
        scores, errors = {}, []
        for key, label in CRITERIA:
            s = f.get(key, type=int)
            if s not in (1, 2, 3, 4, 5):
                errors.append(f"Rate {label.lower()} from 1 to 5.")
            scores[key] = s
        if not cur["period_from"] or not cur["period_to"] or cur["period_to"] < cur["period_from"]:
            errors.append("Enter the period evaluated.")
        if errors:
            for m in errors:
                flash(m, "error")
            cur.update(scores)
        else:
            eid = db.execute("""INSERT INTO vendor_evaluations (vendor_id, period_from, period_to, quality, delivery, price,
                                service, remarks, evaluated_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (vid, cur["period_from"], cur["period_to"], *scores.values(), cur["remarks"], uid())).lastrowid
            audit("create", "vendor_evaluation", eid)
            db.commit()
            flash(f"Evaluation of {v['name']} saved.", "success")
            return redirect(url_for("vendors.evaluation"))
    return render_template("inv/vendor_evaluate.html", v=v, m=metrics(db, vid)[0], cur=cur, criteria=CRITERIA)
