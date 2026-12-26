"""EMR → service ordering: Lab, Radiology, Cardiology, OP procedures, surgery, … from the Service Master.

The doctor picks services (search or category filter), sets quantity, priority (Routine, Urgent,
STAT) and a clinical note, and places the order on the open encounter. One placement is one
requisition (order number ORD<year><seq>) and can be printed, grouped by performing department.

Ordered services are *unbilled* until the front office bills them (Billing → New invoice: pick the
patient and tick the services) at the Service Master price. The doctor can cancel an order (reason
required) while it is unbilled; a billed order needs its invoice cancelled in Billing first, which
puts the order back to unbilled."""

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .errors import json_endpoint
from .db import audit, get_db
from . import price_lists, site_masters
from .holds import saves_for
from .modules import PICKER_MENUS, requires
from .services import SERVICE_SQL, categories_list

bp = Blueprint("orders", __name__, url_prefix="/emr/orders")

PRIORITIES = ["Routine", "Urgent", "STAT"]
MAX_QTY = 99


def next_order_no(db):
    from .numbering import take
    return take(db, "order")


def patient_orders(db, pid):
    return db.execute("""SELECT o.*, d.name AS department, u.full_name AS ordered_by_name, e.encounter_no,
                                b.bill_no, b.status AS bill_status, r.id AS result_id
                         FROM service_orders o LEFT JOIN departments d ON d.id = o.department_id
                         LEFT JOIN diag_results r ON r.order_id = o.id AND r.status = 'Authorised'
                         LEFT JOIN users u ON u.id = o.ordered_by LEFT JOIN encounters e ON e.id = o.encounter_id
                         LEFT JOIN bills b ON b.id = o.bill_id
                         WHERE o.patient_id = ? ORDER BY o.ordered_at DESC, o.id DESC""", (pid,)).fetchall()


def search_services(db, q="", category_id=None, limit=30, facility=None):
    where, params = ["v.active = 1", "c.active = 1", "(s.id IS NULL OR s.active = 1)", "c.name != 'Surgery'"], []
    where.append(site_masters.applies("services", "v", facility or site_masters.place(db)))
    for w in q.split():
        where.append("(v.code LIKE ? OR v.name LIKE ? OR s.name LIKE ?)")
        params += [w + "%", f"%{w}%", f"{w}%"]
    if category_id:
        where.append("v.category_id = ?")
        params.append(category_id)
    return db.execute(f"""{SERVICE_SQL} WHERE {' AND '.join(where)}
                          ORDER BY c.sort_order, s.sort_order, v.name LIMIT ?""", params + [limit]).fetchall()


def get_open_encounter(eid):
    from .encounters import get_encounter
    from .encounters import EDIT_CLOSED, editable
    e = get_encounter(eid)  # a doctor only gets their own patients
    if not editable(e):
        flash("Services can only be ordered while the visit is open. " + EDIT_CLOSED, "error")
        return e, False
    return e, True


def back(e):
    return redirect(url_for("emr.chart", pid=e["patient_id"], eid=e["id"], tab="orders"))


@bp.route("/services")
@requires(PICKER_MENUS, "view")
@json_endpoint
def services_json():
    """Active services for the order picker, priced for the visit's payer when `eid` is given."""
    db = get_db()
    rows = search_services(db, request.args.get("q", ""), request.args.get("category_id", type=int))
    eid = request.args.get("eid", type=int)
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone() if eid else None
    own = site_masters.values(db, "services", site_masters.place(db, e), "price")
    special = price_lists.service_prices(db, price_lists.for_encounter(db, e), [r["id"] for r in rows])
    return {"results": [{"id": r["id"], "code": r["code"], "name": r["name"], "category": r["category"],
                         "subcategory": r["subcategory"], "department": r["department"],
                         "price": special.get(r["id"], own.get((r["id"], "price"), r["price"])), "instructions": r["instructions"]} for r in rows]}


def service_lines(db, rows, already=(), facility=None):
    """Validated services from (service id, qty, priority, note) rows: ([(service, qty, priority, note)], errors)."""
    lines, seen, errors = [], set(), []
    here = site_masters.applies("services", "v", facility or site_masters.place(db))
    for sid, qty, prio, note in rows:
        sid = str(sid or "")
        if not sid.isdigit() or int(sid) in seen:
            continue
        s = db.execute(f"{SERVICE_SQL} WHERE v.id = ? AND v.active = 1 AND {here}", (int(sid),)).fetchone()
        if s is None:
            elsewhere = db.execute("SELECT name FROM services WHERE id = ? AND active = 1", (int(sid),)).fetchone()
            errors.append(f"{elsewhere['name']} isn't offered at this location." if elsewhere else "A chosen service is no longer available.")
            continue
        seen.add(s["id"])
        if s["category"] == "Surgery":
            errors.append(f"{s['name']} is a surgery: use Request surgery on the chart – it is planned there and charged "
                          "from the operation record.")
            continue
        if s["id"] in already:
            errors.append(f"{s['name']} is already ordered in this visit.")
            continue
        qty = str(qty or "")
        qty = int(qty) if qty.strip().isdigit() and 1 <= int(qty) <= MAX_QTY else 1
        lines.append((s, qty, prio if prio in PRIORITIES else "Routine", (note or "").strip()[:300] or None))
    return lines, errors


def place_services(db, e, rows, repeat=False):
    """Order services on the encounter (one order number): (order_no, [order ids], errors). Nothing is
    written when there are errors. The caller commits (and posts inpatient orders to the IP account).
    `repeat`: the same service may be ordered again in the visit (dental treatments on other teeth)."""
    db.must_hold("patient", ("patients", e["patient_id"]))
    already = set() if repeat else {r[0] for r in db.execute("SELECT service_id FROM service_orders WHERE encounter_id = ? "
                                                             "AND status != 'Cancelled'", (e["id"],))}
    lines, errors = service_lines(db, rows, already, site_masters.place(db, e))
    if errors or not lines:
        return None, [], errors
    order_no = next_order_no(db)
    placed = []
    pl = price_lists.for_encounter(db, e)
    for s, qty, prio, note in lines:
        rate, list_id = price_lists.service_price(db, pl, s, site_masters.place(db, e))
        amount = round(rate * qty, 2)
        oid = db.execute("""INSERT INTO service_orders (order_no, encounter_id, patient_id, service_id, service_code,
                                service_name, category_name, subcategory_name, department_id, qty, rate, amount,
                                priority, note, ordered_by, price_list_id)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (order_no, e["id"], e["patient_id"], s["id"], s["code"], s["name"], s["category"],
                          s["subcategory"], s["dept_id"], qty, rate, amount, prio, note,
                          g.user["id"], list_id)).lastrowid
        audit("create", "service_order", oid)
        placed.append(oid)
    from .hl7 import emit
    emit(db, "O01", e["patient_id"], e["id"], order_ids=placed)
    from .contracts import flag_orders
    flag_orders(db, e, placed)  # PC: services the insurer's contract holds for approval (fail open)
    return order_no, placed, []


@bp.route("/encounter/<int:eid>", methods=("POST",))
@saves_for("visit")
@requires("emr_patients", "consult")
def place(eid):
    e, ok = get_open_encounter(eid)
    if not ok:
        return back(e)
    db = get_db()
    from .ipd import can_order, post_orders
    ok, msg = can_order(db, e)
    if not ok:
        flash(msg, "error")
        return back(e)
    f = request.form
    order_no, placed, errors = place_services(db, e, zip(f.getlist("svc_id"), f.getlist("svc_qty"),
                                                         f.getlist("svc_priority"), f.getlist("svc_note")))
    if errors or not placed:
        db.rollback()
        for m in errors or ["Choose at least one service."]:
            flash(m, "error")
        return back(e)
    lines = placed
    from .newborn_billing import route_orders
    nb = route_orders(db, e, placed)  # newborn referral: the baby's insurance / deposit accounts
    if e["encounter_type"] == "IP":
        post_orders(db, e, placed)  # inpatients: straight onto the IP account
    db.commit()
    if nb["insurance"] or nb["front_office"]:  # newborn referral: tell the doctor / nurse where each service goes
        flash(f"Order {order_no} placed.", "success")
        if nb["insurance"]:
            flash(f"Charged to the mother's insurance (newborn): {', '.join(nb['insurance'])}.", "success")
        if nb["front_office"]:
            flash(f"Not covered – pay at the front office before it can start: {', '.join(nb['front_office'])}.", "warning")
    else:
        flash(f"Order {order_no} placed: {len(lines)} service{'s' if len(lines) != 1 else ''}, " +
              ("charged to the IP account." if e["encounter_type"] == "IP" else "to be billed at the front office."), "success")
    if f.get("then") == "medications":  # "Save & next" of the EMR entry: on to the medicines
        return redirect(url_for("emr.chart", pid=e["patient_id"], eid=e["id"], tab="medications"))
    return back(e)


def _nb_account(db, bill_id):
    from .newborn_billing import is_account
    return is_account(db, bill_id)


@bp.route("/<int:oid>/cancel", methods=("POST",))
@saves_for("order")
@requires("emr_patients", "consult")
def cancel(oid):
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
    if b is not None and b["status"] != "Cancelled" and b["bill_type"] == "IP":
        from .ipd import unpost_order
        if o["work_status"]:
            flash(f"{o['service_name']} is already in progress ({o['work_status']}): it can't be cancelled.", "error")
            return back(e)
        ok, msg = unpost_order(db, o)
        if not ok:
            flash(msg, "error")
            return back(e)
    elif b is not None and b["status"] != "Cancelled" and _nb_account(db, b["id"]):
        if o["work_status"]:
            flash(f"{o['service_name']} is already in progress ({o['work_status']}): it can't be cancelled.", "error")
            return back(e)
        from .newborn_billing import unpost
        unpost(db, o)
    elif b is not None and b["status"] != "Cancelled":
        flash(f"{o['service_name']} is billed on {b['bill_no']}: the invoice must be cancelled in Billing first.", "error")
        return back(e)
    db.execute("""UPDATE service_orders SET status = 'Cancelled', cancelled_by = ?, cancelled_at = datetime('now', 'localtime'),
                  cancel_reason = ? WHERE id = ?""", (g.user["id"], reason, oid))
    audit("cancel", "service_order", oid)
    db.commit()
    flash(f"{o['service_name']} cancelled.", "success")
    return back(e)


def encounter_orders(db, eid, order_no=None):
    """A visit's service orders with department and instructions (one order, or all its orders not cancelled)."""
    where, params = ["o.encounter_id = ?"], [eid]
    if order_no:
        where.append("o.order_no = ?")
        params.append(order_no)
    else:
        where.append("o.status != 'Cancelled'")
    rows = db.execute(f"""SELECT o.*, d.name AS department, u.full_name AS ordered_by_name FROM service_orders o
                          LEFT JOIN departments d ON d.id = o.department_id LEFT JOIN users u ON u.id = o.ordered_by
                          WHERE {' AND '.join(where)} ORDER BY o.order_no, d.name, o.category_name, o.id""",
                      params).fetchall()
    instr = {}
    if rows:
        instr = {r["id"]: r["instructions"] for r in db.execute(
            f"SELECT id, instructions FROM services WHERE id IN ({','.join('?' * len(rows))})",
            [r["service_id"] for r in rows])}
    return rows, instr


@bp.route("/requisition/<order_no>")
@requires("emr_patients", "print")
def requisition(order_no):
    """The requisition slip, grouped by the department that performs the services."""
    from .encounters import get_encounter
    db = get_db()
    first = db.execute("SELECT encounter_id FROM service_orders WHERE order_no = ? LIMIT 1", (order_no,)).fetchone()
    if first is None:
        abort(404)
    rows, instr = encounter_orders(db, first["encounter_id"], order_no)
    e = get_encounter(rows[0]["encounter_id"])
    from .clinical_master import encounter_diagnoses
    audit("print_requisition", "encounter", e["id"])
    db.commit()
    return render_template("emr/requisition.html", e=e, rows=rows, order_no=order_no, instr=instr,
                           diagnoses=encounter_diagnoses(db, [e["id"]])[e["id"]])


def chart_context(db, pid, e):
    orders = patient_orders(db, pid)
    return {"orders": orders, "order_categories": categories_list(db, active_only=True), "priorities": PRIORITIES,
            "open_orders": sum(1 for o in orders if e and o["encounter_id"] == e["id"] and o["status"] == "Ordered")}
