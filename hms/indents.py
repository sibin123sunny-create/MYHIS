"""Nursing → Patient Indent: consumables used on an inpatient, charged to the IP account and replaced from the main store.

Blueprint `indent` (/nursing/indent, menu `nursing_indent` view / create / print). Each nursing station keeps its
consumables in a sub-store (`ip_stations.store_id`, set in Bed Master; filled from its main store by a stock transfer
or store request). An indent issues items from that store to an admitted patient first expiry first
(`pharmacy.issue_line`) as lines on the running IP account, and at once raises a store request
(`store_requests`, Pending) from the station's store to its main store for the same items and quantities, so what
was used comes back. Medicines are not indented: they are prescribed and issued by the IP pharmacy.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .inventory import check_item, check_qty, doc_no, form_lines, uid, with_labels
from .modules import can, requires

bp = Blueprint("indent", __name__, url_prefix="/nursing/indent")

NOT_INDENTED = ("Medicine",)   # prescribed and issued by the pharmacy instead


def station_store(db, station_id):
    return db.execute("""SELECT s.*, m.name AS main_name, m.active AS main_active FROM ip_stations sn
                         JOIN inv_stores s ON s.id = sn.store_id LEFT JOIN inv_stores m ON m.id = s.main_store_id
                         WHERE sn.id = ? AND s.active = 1""", (station_id,)).fetchone()


def get_indent(db, iid):
    x = db.execute("""SELECT x.*, p.full_name AS patient_name, p.mrn, sn.name AS station, s.name AS store,
                             b.bill_no, r.req_no, r.status AS req_status, u.full_name AS created_name, a.encounter_id
                      FROM patient_indents x JOIN patients p ON p.id = x.patient_id JOIN ip_stations sn ON sn.id = x.station_id
                      JOIN inv_stores s ON s.id = x.store_id JOIN admissions a ON a.id = x.admission_id
                      LEFT JOIN bills b ON b.id = x.bill_id
                      LEFT JOIN store_requests r ON r.id = x.request_id LEFT JOIN users u ON u.id = x.created_by
                      WHERE x.id = ?""", (iid,)).fetchone()
    if x is None:
        abort(404)
    return x


def indent_lines(db, iid):
    return db.execute("""SELECT l.*, i.brand_name, i.code, i.uom, bi.rate, bi.amount FROM patient_indent_lines l
                         JOIN drug_items i ON i.id = l.item_id LEFT JOIN bill_items bi ON bi.id = l.bill_item_id
                         WHERE l.indent_id = ? ORDER BY l.id""", (iid,)).fetchall()


@bp.route("/")
@requires("nursing_indent", "view")
def index():
    from .ipd import inpatients, stations
    from .nursing_shift import _station
    db = get_db()
    st = _station(db)
    rows, recent, store = [], [], None
    if st:
        rows = inpatients(db, "AND sn.id = ?", [st["id"]])
        store = station_store(db, st["id"])
        recent = db.execute("""SELECT x.*, p.full_name AS patient_name, p.mrn, r.req_no, r.status AS req_status,
                                      (SELECT COUNT(*) FROM patient_indent_lines l WHERE l.indent_id = x.id) AS n,
                                      (SELECT COALESCE(SUM(bi.amount), 0) FROM patient_indent_lines l
                                       JOIN bill_items bi ON bi.id = l.bill_item_id WHERE l.indent_id = x.id) AS amount
                               FROM patient_indents x JOIN patients p ON p.id = x.patient_id
                               LEFT JOIN store_requests r ON r.id = x.request_id
                               WHERE x.station_id = ? ORDER BY x.id DESC LIMIT 50""", (st["id"],)).fetchall()
    return render_template("indent/index.html", rows=rows, recent=recent, station=st, store=store, stations=stations(db))


@bp.route("/new", methods=("GET", "POST"))
@requires("nursing_indent", "create")
def new():
    from .billing import recalc
    from .ipd import can_order, get_admission
    from .pharmacy import issue_line
    db = get_db()
    aid = request.values.get("aid", type=int)
    a = get_admission(aid) if aid else abort(404)
    back = url_for("indent.index")
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (a["encounter_id"],)).fetchone()
    ok, why = can_order(db, e)
    if not ok:
        raise RuleError(why, back=back)
    if not a["arrived_at"]:
        raise RuleError("Mark the patient arrived in bed before indenting for them.", back=back)
    station_id = a["station_id"]   # the station of the patient's current bed
    store = station_store(db, station_id) if station_id else None
    if store is None:
        raise RuleError(f"{a['ward'] or 'The ward'}'s nursing station has no sub-store: set it in Master → Bed Master "
                        "(nursing station) first.", back=back)
    rows = [{}]
    remarks = ""
    if request.method == "POST":
        f = request.form
        remarks = f.get("remarks", "").strip()[:300]
        rows = form_lines(f, ["item_id", "qty"])
        errors, lines, seen = [], [], set()
        for n, r in enumerate(rows, 1):
            it = check_item(db, r["item_id"], errors, n)
            qty = check_qty(r["qty"], errors, n)
            if it and it["item_type"] in NOT_INDENTED:
                errors.append(f"Line {n}: {it['brand_name']} is a medicine: it is prescribed and issued by the IP pharmacy.")
            elif it and it["id"] in seen:
                errors.append(f"Line {n}: {it['brand_name']} is listed twice.")
            if it:
                seen.add(it["id"])
            lines.append((it, qty))
        if not rows:
            errors.append("Add at least one item.")
        if not errors:
            for it, qty in lines:
                have = db.execute("""SELECT COALESCE(SUM(qty), 0) FROM stock_batches WHERE store_id = ? AND item_id = ?
                                     AND qty > 0 AND (expiry_date IS NULL OR expiry_date >= date('now', 'localtime'))""",
                                  (store["id"], it["id"])).fetchone()[0]
                if have < qty:
                    errors.append(f"{it['brand_name']}: only {have:g} usable in {store['name']}.")
        if errors:
            for m in errors:
                flash(m, "error")
            rows = with_labels(db, rows)
        else:
            bid = a["bill_id"]
            bill_no = db.execute("SELECT bill_no FROM bills WHERE id = ?", (bid,)).fetchone()[0]
            no = doc_no(db, "patient_indents", "indent_no", "IND")
            iid = db.execute("""INSERT INTO patient_indents (indent_no, admission_id, patient_id, station_id, store_id, bill_id,
                                remarks, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (no, aid, a["patient_id"], station_id, store["id"], bid, remarks or None, uid())).lastrowid
            for it, qty in lines:
                line_id = issue_line(db, bid, bill_no, store["id"], it, qty, f"{it['brand_name']} (indent {no})", a["mrn"])
                if not line_id:
                    db.rollback()
                    raise RuleError(f"{it['brand_name']}: not enough stock any more; check the quantities again.",
                                    back=url_for("indent.new", aid=aid))
                db.execute("INSERT INTO patient_indent_lines (indent_id, item_id, qty, bill_item_id) VALUES (?, ?, ?, ?)",
                           (iid, it["id"], qty, line_id))
            recalc(db, bid)
            # replacement: the same items back from the main store
            req_no = doc_no(db, "store_requests", "req_no", "SR")
            rid = db.execute("""INSERT INTO store_requests (req_no, from_store_id, to_store_id, priority, remarks, created_by)
                                VALUES (?, ?, ?, 'Normal', ?, ?)""",
                             (req_no, store["id"], store["main_store_id"],
                              f"Replacement for patient indent {no} ({a['patient_name']}, {a['mrn']})", uid())).lastrowid
            db.executemany("INSERT INTO store_request_lines (request_id, item_id, qty, remarks) VALUES (?, ?, ?, ?)",
                           [(rid, it["id"], qty, f"Indent {no}") for it, qty in lines])
            db.execute("UPDATE patient_indents SET request_id = ? WHERE id = ?", (rid, iid))
            audit("create", "patient_indent", iid)
            audit("create", "store_request", rid)
            db.commit()
            flash(f"{no}: {len(lines)} item{'s' if len(lines) != 1 else ''} issued from {store['name']} and charged to the "
                  f"IP account {bill_no}; replacement request {req_no} sent to {store['main_name']}.", "success")
            return redirect(url_for("indent.view", iid=iid))
    return render_template(
        "inv/doc_form.html", title="Patient indent", back=back,
        help=f"Consumables used on {a['patient_name']}: issued from {store['name']} and charged to the IP account. "
             f"A request for the same items goes to {store['main_name']} to replace them.",
        hidden=[("aid", aid)], store_value=store["id"],
        fields=[{"label": "Patient", "type": "static", "value": f"{a['patient_name']} · {a['mrn']} · bed {a['bed_no']}"},
                {"label": "Issued from", "type": "static", "value": store["name"]},
                {"name": "remarks", "label": "Remarks", "type": "textarea", "value": remarks, "max": 300}],
        cols=[{"name": "item_id", "label": "Item", "type": "item"}, {"name": "uom", "label": "Unit", "type": "static", "fill": "uom"},
              {"name": "stock", "label": "In the station store", "type": "static", "fill": "stock", "cls": "right"},
              {"name": "qty", "label": "Quantity", "type": "num"}],
        rows=rows or [{}], taxes=[], buttons=[("save", "Issue and charge", "primary")])


@bp.route("/<int:iid>")
@requires("nursing_indent", "view")
def view(iid):
    from .purchase import fmt, q3
    db = get_db()
    x = get_indent(db, iid)
    lines = [{**dict(r), "item": r["brand_name"] + (f" [{r['code']}]" if r["code"] else ""), "qty_s": f"{q3(r['qty'])} {r['uom'] or ''}",
              "rate_s": fmt(r["rate"] or 0), "amount_s": fmt(r["amount"] or 0)} for r in indent_lines(db, iid)]
    actions = []
    if can("nursing_indent", "print"):
        actions.append({"label": "🖨️ Print", "url": url_for("indent.print_slip", iid=iid), "blank": True})
    if x["request_id"] and can("inv_requests", "view"):
        actions.append({"label": f"Store request {x['req_no']}", "url": url_for("storereq.view", rid=x["request_id"]), "cls": "ghost"})
    return render_template(
        "inv/doc_view.html", title="Patient indent", number=x["indent_no"], status="Issued", back=url_for("indent.index"),
        facts=[("Patient", f"{x['patient_name']} ({x['mrn']})"), ("Nursing station", x["station"]), ("Issued from", x["store"]),
               ("IP account", x["bill_no"]), ("Replacement request", f"{x['req_no']} · {x['req_status']}" if x["req_no"] else None),
               ("By", x["created_name"]), ("At", x["created_at"][:16]), ("Remarks", x["remarks"])],
        cols=[("Item", "item", ""), ("Quantity", "qty_s", "right"), ("Rate", "rate_s", "right"), ("Amount", "amount_s", "right")],
        lines=lines, totals=[("Charged", sum(r["amount"] or 0 for r in lines))], taxes={}, actions=actions)


@bp.route("/<int:iid>/print")
@requires("nursing_indent", "print")
def print_slip(iid):
    db = get_db()
    x = get_indent(db, iid)
    audit("print", "patient_indent", iid)
    db.commit()
    return render_template("indent/print.html", x=x, lines=indent_lines(db, iid))
