"""EMR → service ordering: Lab, Radiology, Cardiology, OP procedures, surgery, … from the Service Master.

The doctor picks services (search or category filter), sets quantity, priority (Routine, Urgent,
STAT) and a clinical note, and places the order on the open encounter. One placement is one
requisition (order number ORD<year><seq>) and can be printed, grouped by performing department.

Each ordered service becomes a line on the encounter's bill at the Service Master price, so the
front office collects it with the consultation fee. Cancelling an order (reason required) takes the
line off the bill; an order whose money has already been collected must be refunded in Billing
first (the bill is cancelled there)."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires
from .services import SERVICE_SQL, categories_list

bp = Blueprint("orders", __name__, url_prefix="/emr/orders")

PRIORITIES = ["Routine", "Urgent", "STAT"]
MAX_QTY = 99


def next_order_no(db):
    prefix = f"ORD{date.today().year}"
    row = db.execute("SELECT order_no FROM service_orders WHERE order_no LIKE ? ORDER BY order_no DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    return f"{prefix}{(int(row['order_no'][len(prefix):]) + 1 if row else 1):06d}"


def patient_orders(db, pid):
    return db.execute("""SELECT o.*, d.name AS department, u.full_name AS ordered_by_name, e.encounter_no,
                                b.bill_no, b.status AS bill_status
                         FROM service_orders o LEFT JOIN departments d ON d.id = o.department_id
                         LEFT JOIN users u ON u.id = o.ordered_by LEFT JOIN encounters e ON e.id = o.encounter_id
                         LEFT JOIN bills b ON b.id = o.bill_id
                         WHERE o.patient_id = ? ORDER BY o.ordered_at DESC, o.id DESC""", (pid,)).fetchall()


def search_services(db, q="", category_id=None, limit=30):
    where, params = ["v.active = 1", "c.active = 1", "(s.id IS NULL OR s.active = 1)"], []
    for w in q.split():
        where.append("(v.code LIKE ? OR v.name LIKE ? OR s.name LIKE ?)")
        params += [w + "%", f"%{w}%", f"{w}%"]
    if category_id:
        where.append("v.category_id = ?")
        params.append(category_id)
    return db.execute(f"""{SERVICE_SQL} WHERE {' AND '.join(where)}
                          ORDER BY c.sort_order, s.sort_order, v.name LIMIT ?""", params + [limit]).fetchall()


def bill_for_orders(db, e):
    """The encounter's bill to add order lines to; a new one (without consultation fee) if it was cancelled."""
    from .billing import encounter_bill, next_bill_no
    b = encounter_bill(db, e["id"])
    if b is not None and b["status"] != "Cancelled":
        return b["id"]
    bid = db.execute("""INSERT INTO bills (bill_no, patient_id, encounter_id, payer_type, insurance_id, created_by)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (next_bill_no(db), e["patient_id"], e["id"], e["payer_type"], e["insurance_id"],
                      g.user["id"])).lastrowid
    audit("create", "bill", bid)
    return bid


def get_open_encounter(eid):
    from .encounters import get_encounter
    e = get_encounter(eid)  # a doctor only gets their own patients
    if e["status"] != "Open":
        flash("Services can only be ordered while the encounter is open.", "error")
        return e, False
    return e, True


def back(e):
    return redirect(url_for("emr.chart", pid=e["patient_id"], eid=e["id"], tab="orders"))


@bp.route("/services")
@requires("emr_patients", "view")
def services_json():
    """Active services for the order picker."""
    rows = search_services(get_db(), request.args.get("q", ""), request.args.get("category_id", type=int))
    return {"results": [{"id": r["id"], "code": r["code"], "name": r["name"], "category": r["category"],
                         "subcategory": r["subcategory"], "department": r["department"], "price": r["price"],
                         "instructions": r["instructions"]} for r in rows]}


@bp.route("/encounter/<int:eid>", methods=("POST",))
@requires("emr_patients", "consult")
def place(eid):
    from .billing import recalc
    e, ok = get_open_encounter(eid)
    if not ok:
        return back(e)
    db = get_db()
    f = request.form
    lines, seen, errors = [], set(), []
    already = {r[0] for r in db.execute("SELECT service_id FROM service_orders WHERE encounter_id = ? "
                                        "AND status != 'Cancelled'", (eid,))}
    for sid, qty, prio, note in zip(f.getlist("svc_id"), f.getlist("svc_qty"), f.getlist("svc_priority"),
                                    f.getlist("svc_note")):
        if not sid.isdigit() or int(sid) in seen:
            continue
        s = db.execute(f"{SERVICE_SQL} WHERE v.id = ? AND v.active = 1", (int(sid),)).fetchone()
        if s is None:
            errors.append("A chosen service is no longer available.")
            continue
        seen.add(s["id"])
        if s["id"] in already:
            errors.append(f"{s['name']} is already ordered in this visit.")
            continue
        qty = int(qty) if qty.strip().isdigit() and 1 <= int(qty) <= MAX_QTY else 1
        lines.append((s, qty, prio if prio in PRIORITIES else "Routine", note.strip()[:300] or None))
    if errors:
        for m in errors:
            flash(m, "error")
        return back(e)
    if not lines:
        flash("Choose at least one service.", "error")
        return back(e)
    order_no = next_order_no(db)
    bid = bill_for_orders(db, e)
    for s, qty, prio, note in lines:
        amount = round(s["price"] * qty, 2)
        oid = db.execute("""INSERT INTO service_orders (order_no, encounter_id, patient_id, service_id, service_code,
                                service_name, category_name, subcategory_name, department_id, qty, rate, amount,
                                priority, note, bill_id, ordered_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (order_no, eid, e["patient_id"], s["id"], s["code"], s["name"], s["category"],
                          s["subcategory"], s["dept_id"], qty, s["price"], amount, prio, note, bid,
                          g.user["id"])).lastrowid
        db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id)
                      VALUES (?, 'order', ?, ?, ?, ?, ?)""",
                   (bid, f"{s['category']} – {s['name']} ({s['code']})", qty, s["price"], amount, oid))
        audit("create", "service_order", oid)
    recalc(db, bid)
    db.commit()
    flash(f"Order {order_no} placed: {len(lines)} service{'s' if len(lines) != 1 else ''} added to the bill.", "success")
    return back(e)


@bp.route("/<int:oid>/cancel", methods=("POST",))
@requires("emr_patients", "consult")
def cancel(oid):
    from .billing import recalc
    from .encounters import get_encounter
    db = get_db()
    o = db.execute("SELECT * FROM service_orders WHERE id = ?", (oid,)).fetchone()
    if o is None:
        abort(404)
    e = get_encounter(o["encounter_id"])
    reason = request.form.get("reason", "").strip()[:200]
    if o["status"] != "Ordered":
        flash("This order is already cancelled.", "error")
        return back(e)
    if not reason:
        flash("Enter the reason for cancelling.", "error")
        return back(e)
    b = db.execute("SELECT * FROM bills WHERE id = ?", (o["bill_id"],)).fetchone() if o["bill_id"] else None
    if b is not None and b["status"] != "Cancelled" and b["paid"] > b["net"] - o["amount"] + 0.005:
        flash(f"{o['service_name']} has been paid on bill {b['bill_no']}: it must be refunded in Billing first.", "error")
        return back(e)
    db.execute("""UPDATE service_orders SET status = 'Cancelled', cancelled_by = ?, cancelled_at = datetime('now', 'localtime'),
                  cancel_reason = ? WHERE id = ?""", (g.user["id"], reason, oid))
    if b is not None and b["status"] != "Cancelled":
        db.execute("DELETE FROM bill_items WHERE order_id = ? AND bill_id = ?", (oid, b["id"]))
        if b["discount"]:  # keep the discount within the new total
            gross = db.execute("SELECT COALESCE(SUM(amount), 0) FROM bill_items WHERE bill_id = ?", (b["id"],)).fetchone()[0]
            db.execute("UPDATE bills SET discount = MIN(discount, ?) WHERE id = ?", (gross, b["id"]))
        recalc(db, b["id"])
    audit("cancel", "service_order", oid)
    db.commit()
    flash(f"{o['service_name']} cancelled and taken off the bill.", "success")
    return back(e)


@bp.route("/requisition/<order_no>")
@requires("emr_patients", "print")
def requisition(order_no):
    """The requisition slip, grouped by the department that performs the services."""
    from .encounters import get_encounter
    db = get_db()
    rows = db.execute("""SELECT o.*, d.name AS department, u.full_name AS ordered_by_name FROM service_orders o
                         LEFT JOIN departments d ON d.id = o.department_id LEFT JOIN users u ON u.id = o.ordered_by
                         WHERE o.order_no = ? ORDER BY d.name, o.category_name, o.id""", (order_no,)).fetchall()
    if not rows:
        abort(404)
    e = get_encounter(rows[0]["encounter_id"])
    instr = {r["id"]: r["instructions"] for r in db.execute(
        f"SELECT id, instructions FROM services WHERE id IN ({','.join('?' * len(rows))})", [r["service_id"] for r in rows])}
    from .clinical_master import encounter_diagnoses
    audit("print_requisition", "encounter", e["id"])
    db.commit()
    return render_template("emr/requisition.html", e=e, rows=rows, order_no=order_no, instr=instr,
                           diagnoses=encounter_diagnoses(db, [e["id"]])[e["id"]])


def chart_context(db, pid, e):
    orders = patient_orders(db, pid)
    return {"orders": orders, "order_categories": categories_list(db, active_only=True), "priorities": PRIORITIES,
            "open_orders": sum(1 for o in orders if e and o["encounter_id"] == e["id"] and o["status"] == "Ordered")}
