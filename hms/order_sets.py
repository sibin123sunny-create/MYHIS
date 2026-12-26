"""Order sets for CPOE (plan phase 53b).

Master → Order Sets: a named bundle of services (Service Master) and medicines (drug masters, or typed) – e.g.
*Community-acquired pneumonia*, *Chest pain workup* – optionally tied to a department and to ICD-10 code prefixes
that suggest it for a visit.

On the chart (Orders / Medications steps) the doctor picks a set, unticks what isn't wanted and applies it. Every
line goes through the same code as ordering it by hand:

* services → `orders.service_lines` / `orders.place_services`, one requisition; already ordered or unavailable ones
  are skipped and named; inpatients post to the IP account (`ipd.post_orders`);
* medicines → `emr.check_prescription`; one that raises an allergy or interaction alert is *not* prescribed from the
  set (it needs a reason: the doctor prescribes it from the Medications form); the others are added as
  `emr.add_medication` does.

Orders and prescriptions placed from a set carry `order_set_id`. A set is never deleted: deactivate it."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.datastructures import MultiDict

from . import site_masters
from .db import audit, get_db
from .modules import requires

bp = Blueprint("ordersets", __name__, url_prefix="/master/order-sets")
use = Blueprint("ordersetuse", __name__, url_prefix="/emr/order-sets")


def _codes(text):
    """'J18, j15.9 ;I21' → 'J18, J15.9, I21' (ICD-10 prefixes, upper case, unique)."""
    out = []
    for c in (text or "").replace(";", ",").split(","):
        c = c.strip().upper()[:10]
        if c and c not in out:
            out.append(c)
    return ", ".join(out)


def get_set(db, sid):
    s = db.execute("""SELECT o.*, d.name AS department FROM order_sets o LEFT JOIN departments d ON d.id = o.department_id
                      WHERE o.id = ?""", (sid,)).fetchone()
    if s is None:
        abort(404)
    return s


def set_lines(db, sid):
    """Lines of a set; services joined to the Service Master (their current name / category / active flag)."""
    return db.execute("""SELECT l.*, v.code AS service_code, v.name AS service_name, v.active AS service_active,
                                c.name AS category
                         FROM order_set_lines l LEFT JOIN services v ON v.id = l.service_id
                         LEFT JOIN service_categories c ON c.id = v.category_id
                         WHERE l.set_id = ? ORDER BY l.kind DESC, l.sort_order, l.id""", (sid,)).fetchall()


def used_count(db, sid):
    return (db.execute("SELECT COUNT(*) FROM service_orders WHERE order_set_id = ?", (sid,)).fetchone()[0] +
            db.execute("SELECT COUNT(*) FROM medications WHERE order_set_id = ?", (sid,)).fetchone()[0])


# ---------------- Master → Order Sets ----------------

@bp.route("/")
@requires("order_sets", "view")
def index():
    db = get_db()
    q = request.args.get("q", "").strip()
    where, params = [], []
    if q:
        where.append("(o.name LIKE ? OR o.diagnosis_codes LIKE ? OR d.name LIKE ?)")
        params += [f"%{q}%"] * 3
    cond, at = site_masters.at_filter(db, "order_sets", "o")
    if cond:
        where.append(cond)
    rows = db.execute(f"""SELECT o.*, d.name AS department,
                                 (SELECT COUNT(*) FROM order_set_lines l WHERE l.set_id = o.id AND l.kind = 'service') AS n_svc,
                                 (SELECT COUNT(*) FROM order_set_lines l WHERE l.set_id = o.id AND l.kind = 'medicine') AS n_med
                          FROM order_sets o LEFT JOIN departments d ON d.id = o.department_id
                          {'WHERE ' + ' AND '.join(where) if where else ''}
                          ORDER BY o.active DESC, o.name""", params).fetchall()
    return render_template("order_sets/index.html", rows=rows, q=q, at=at)


@bp.route("/<int:sid>/version", methods=("GET", "POST"))
@requires("order_sets", "view")
def version(sid):
    """The set again for some locations: there it is offered instead of the common one (stage SM-2)."""
    db = get_db()
    s = get_set(db, sid)

    def copy(name):
        new = site_masters.copy_row(db, "order_sets", sid, name=name, updated_at=None)
        for ln in db.execute("SELECT id FROM order_set_lines WHERE set_id = ? ORDER BY sort_order, id", (sid,)).fetchall():
            site_masters.copy_row(db, "order_set_lines", ln["id"], set_id=new)
        return new
    return site_masters.version_page(db, "order_sets", "order_sets", s, url_for("ordersets.view", sid=sid), copy, "order_set",
                                     lambda new: url_for("ordersets.view", sid=new))


def _departments(db):
    return db.execute("SELECT id, name FROM departments WHERE active = 1 ORDER BY name").fetchall()


@bp.route("/new", methods=("GET", "POST"))
@requires("order_sets", "view")
def new():
    db = get_db()
    if not site_masters.may_add(db, "order_sets"):
        abort(403)
    if request.method == "POST":
        sid = _save(db, None)
        if sid:
            return redirect(url_for("ordersets.view", sid=sid))
    return render_template("order_sets/form.html", s=request.form if request.method == "POST" else {"active": 1},
                           departments=_departments(db))


@bp.route("/<int:sid>/edit", methods=("GET", "POST"))
@requires("order_sets", "view")
def edit(sid):
    db = get_db()
    site_masters.require_change(db, "order_sets", sid, "order_sets")
    s = get_set(db, sid)
    if request.method == "POST":
        if _save(db, sid):
            return redirect(url_for("ordersets.view", sid=sid))
        s = request.form
    return render_template("order_sets/form.html", s=s, sid=sid, departments=_departments(db))


def _save(db, sid):
    f = request.form
    name = f.get("name", "").strip()[:120]
    dept = f.get("department_id", type=int)
    if not name:
        flash("Enter the order set's name.", "error")
        return None
    dup = db.execute("SELECT id FROM order_sets WHERE name = ? COLLATE NOCASE AND id != ?", (name, sid or -1)).fetchone()
    if dup:
        flash(f"An order set named {name} already exists.", "error")
        return None
    if dept and not db.execute("SELECT 1 FROM departments WHERE id = ?", (dept,)).fetchone():
        dept = None
    ids, errors = site_masters.read_sites(db, "order_sets", sid, "order_sets", "edit" if sid else "create")
    if f.get("active") and not errors:
        errors += site_masters.clashes(db, "order_sets", sid, ids)
    if errors:
        for m in errors:
            flash(m, "error")
        return None
    vals = (name, f.get("description", "").strip()[:500] or None, dept, _codes(f.get("diagnosis_codes")) or None,
            1 if f.get("active") else 0)
    if sid:
        db.execute("""UPDATE order_sets SET name = ?, description = ?, department_id = ?, diagnosis_codes = ?, active = ?,
                      updated_at = datetime('now', 'localtime') WHERE id = ?""", (*vals, sid))
        audit("edit", "order_set", sid, name)
    else:
        sid = db.execute("""INSERT INTO order_sets (name, description, department_id, diagnosis_codes, active, created_by)
                            VALUES (?, ?, ?, ?, ?, ?)""", (*vals, g.user["id"])).lastrowid
        audit("create", "order_set", sid, name)
    site_masters.save_sites(db, "order_sets", sid, ids, "order_set")
    db.commit()
    flash(f"Order set {name} saved.", "success")
    return sid


@bp.route("/<int:sid>")
@requires("order_sets", "view")
def view(sid):
    from .fields import lookups
    from .orders import PRIORITIES, categories_list
    db = get_db()
    s = get_set(db, sid)
    lk = lookups()
    return render_template("order_sets/view.html", s=s, lines=set_lines(db, sid), used=used_count(db, sid),
                           order_categories=categories_list(db, active_only=True), priorities=PRIORITIES,
                           routes=lk["med_route"], frequencies=lk["med_frequency"],
                           editable=site_masters.may_change(db, "order_sets", sid, "order_sets"))


def _next_sort(db, sid):
    return (db.execute("SELECT MAX(sort_order) FROM order_set_lines WHERE set_id = ?", (sid,)).fetchone()[0] or 0) + 10


@bp.route("/<int:sid>/services", methods=("POST",))
@requires("order_sets", "view")
def add_services(sid):
    from .orders import service_lines
    db = get_db()
    site_masters.require_change(db, "order_sets", sid, "order_sets")
    get_set(db, sid)
    f = request.form
    already = {r[0] for r in db.execute("SELECT service_id FROM order_set_lines WHERE set_id = ? AND kind = 'service'",
                                        (sid,))}
    lines, errors = service_lines(db, zip(f.getlist("svc_id"), f.getlist("svc_qty"), f.getlist("svc_priority"),
                                          f.getlist("svc_note")), already)
    errors = [m.replace("is already ordered in this visit", "is already in this order set") for m in errors]
    if errors or not lines:
        for m in errors or ["Choose at least one service."]:
            flash(m, "error")
        return redirect(url_for("ordersets.view", sid=sid))
    for sv, qty, prio, note in lines:
        db.execute("""INSERT INTO order_set_lines (set_id, kind, service_id, qty, priority, note, sort_order)
                      VALUES (?, 'service', ?, ?, ?, ?, ?)""", (sid, sv["id"], qty, prio, note, _next_sort(db, sid)))
    audit("edit", "order_set", sid, f"{len(lines)} services added")
    db.commit()
    flash(f"{len(lines)} service{'s' if len(lines) != 1 else ''} added to the order set.", "success")
    return redirect(url_for("ordersets.view", sid=sid))


@bp.route("/<int:sid>/medicine", methods=("POST",))
@requires("order_sets", "view")
def add_medicine(sid):
    from .drugs import from_master
    from .fields import lookups
    db = get_db()
    site_masters.require_change(db, "order_sets", sid, "order_sets")
    get_set(db, sid)
    f = request.form
    data = {k: f.get(k, "").strip()[:200] or None for k in ("drug", "dose", "route", "frequency", "duration", "instructions")}
    picked, error = from_master(db, f)
    data.update(picked)
    lk = lookups()
    if not error and not data["drug"]:
        error = "Choose the generic and recommended dose (or type the medicine name)."
    if not error and data["route"] and data["route"] not in lk["med_route"]:
        error = "Choose a valid route."
    if not error and data["frequency"] and data["frequency"] not in lk["med_frequency"]:
        error = "Choose a valid frequency."
    if error:
        flash(error, "error")
        return redirect(url_for("ordersets.view", sid=sid))
    db.execute("""INSERT INTO order_set_lines (set_id, kind, generic_id, dose_id, item_id, drug, dose, route, frequency,
                      duration, instructions, sort_order) VALUES (?, 'medicine', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (sid, data.get("generic_id"), data.get("dose_id"), data.get("item_id"), data["drug"], data["dose"],
                data["route"], data["frequency"], data["duration"], data["instructions"], _next_sort(db, sid)))
    audit("edit", "order_set", sid, f"medicine added: {data['drug']}")
    db.commit()
    flash(f"{data['drug']} added to the order set.", "success")
    return redirect(url_for("ordersets.view", sid=sid))


@bp.route("/line/<int:lid>/remove", methods=("POST",))
@requires("order_sets", "view")
def remove_line(lid):
    db = get_db()
    line = db.execute("SELECT * FROM order_set_lines WHERE id = ?", (lid,)).fetchone()
    if line is None:
        abort(404)
    site_masters.require_change(db, "order_sets", line["set_id"], "order_sets")
    db.execute("DELETE FROM order_set_lines WHERE id = ?", (lid,))  # a definition line, not a clinical record
    audit("edit", "order_set", line["set_id"], f"line removed: {line['drug'] or line['service_id']}")
    db.commit()
    flash("Line removed from the order set.", "success")
    return redirect(url_for("ordersets.view", sid=line["set_id"]))


# ---------------- EMR: using a set on a visit ----------------

def suggested(db, e):
    """Active sets for the visit: [(set, reason)], those matching its diagnoses first, then its department."""
    dx = [r[0].upper() for r in db.execute("SELECT code FROM encounter_diagnoses WHERE encounter_id = ?", (e["id"],))]
    out = []
    here = site_masters.current("order_sets", "o", site_masters.place(db, e))
    for s in db.execute(f"""SELECT o.*, d.name AS department FROM order_sets o LEFT JOIN departments d ON d.id = o.department_id
                            WHERE o.active = 1 AND {here} ORDER BY o.name"""):
        prefixes = [c.strip() for c in (s["diagnosis_codes"] or "").split(",") if c.strip()]
        hits = sorted({c for c in dx for p_ in prefixes if c.startswith(p_)})
        if hits:
            out.append((0, s, "Matches diagnosis " + ", ".join(hits)))
        elif s["department_id"] and s["department_id"] == e["department_id"]:
            out.append((1, s, "Your department"))
        else:
            out.append((2, s, ""))
    return [(s, why) for _rank, s, why in sorted(out, key=lambda x: (x[0], x[1]["name"]))]


def _visit(eid):
    from .emr import chart_patient
    from .encounters import EDIT_CLOSED, editable, get_encounter
    e = get_encounter(eid)
    chart_patient(e["patient_id"])
    if e["status"] == "Cancelled" or not editable(e):
        flash("Order sets can only be used while the visit is open. " + EDIT_CLOSED, "error")
        return e, False
    return e, True


def _chart(e, tab="orders"):
    return redirect(url_for("emr.chart", pid=e["patient_id"], eid=e["id"], tab=tab))


@use.route("/encounter/<int:eid>")
@requires("emr_patients", "consult")
def pick(eid):
    from .orders import PRIORITIES
    db = get_db()
    e, ok = _visit(eid)
    if not ok:
        return _chart(e)
    sets = suggested(db, e)
    chosen = None
    sid = request.args.get("set_id", type=int)
    if sid:
        chosen = next((s for s, _w in sets if s["id"] == sid), None)
        if chosen is None:
            abort(404)
    already = {r[0] for r in db.execute("SELECT service_id FROM service_orders WHERE encounter_id = ? "
                                        "AND status != 'Cancelled'", (e["id"],))}
    return render_template("order_sets/pick.html", e=e, sets=sets, chosen=chosen,
                           lines=set_lines(db, chosen["id"]) if chosen else [], already=already, priorities=PRIORITIES,
                           back_tab=request.args.get("tab", "orders"))


@use.route("/encounter/<int:eid>/apply", methods=("POST",))
@requires("emr_patients", "consult")
def apply(eid):
    db = get_db()
    e, ok = _visit(eid)
    if not ok:
        return _chart(e)
    s = get_set(db, request.form.get("set_id", type=int) or -1)
    if not s["active"]:
        flash(f"Order set {s['name']} is inactive.", "error")
        return _chart(e)
    if s["id"] not in {x["id"] for x, _why in suggested(db, e)}:
        flash(f"Order set {s['name']} is not used at this location.", "error")
        return _chart(e)
    ticked = set(request.form.getlist("line_id", type=int))
    lines = [ln for ln in set_lines(db, s["id"]) if ln["id"] in ticked]
    if not lines:
        flash("Tick at least one line of the order set.", "error")
        return redirect(url_for("ordersetuse.pick", eid=eid, set_id=s["id"]))
    skipped, order_no, placed = [], None, []
    svc = [ln for ln in lines if ln["kind"] == "service"]
    if svc:
        from .ipd import can_order, post_orders
        from .orders import place_services, service_lines
        ok, msg = can_order(db, e)
        if not ok:
            skipped += [f"{ln['service_name']} – {msg}" for ln in svc]
        else:
            already = {r[0] for r in db.execute("SELECT service_id FROM service_orders WHERE encounter_id = ? "
                                                "AND status != 'Cancelled'", (e["id"],))}
            rows = []
            for ln in svc:  # check one by one so one bad line doesn't hold up the others
                prio = request.form.get(f"priority_{ln['id']}") or ln["priority"]
                row = (ln["service_id"], ln["qty"], prio, ln["note"])
                _ok, errors = service_lines(db, [row], already, facility=site_masters.place(db, e))
                if errors:
                    skipped += [m if (ln["service_name"] or "") in m else f"{ln['service_name']}: {m}" for m in errors]
                else:
                    rows.append(row)
            if rows:
                order_no, placed, errors = place_services(db, e, rows)
                skipped += errors
                if placed:
                    db.execute(f"UPDATE service_orders SET order_set_id = ? WHERE id IN ({','.join('?' * len(placed))})",
                               (s["id"], *placed))
                    from .newborn_billing import route_orders
                    nb = route_orders(db, e, placed)  # newborn referral: insurance account / front office
                    if nb["front_office"]:
                        flash(f"Not covered – pay at the front office before it can start: "
                              f"{', '.join(nb['front_office'])}.", "warning")
                    if e["encounter_type"] == "IP":
                        post_orders(db, e, placed)
    from .emr import check_prescription, insert_medication
    meds = []
    for ln in (x for x in lines if x["kind"] == "medicine"):
        f = MultiDict({k: str(ln[k]) for k in ("generic_id", "dose_id", "item_id", "drug", "dose", "route", "frequency",
                                               "duration", "instructions") if ln[k] is not None})
        data, found, rx_alerts, error = check_prescription(db, e["patient_id"], f)
        if error:
            if found or rx_alerts:
                error = (f"{ln['drug']} not prescribed – it raises an {'allergy' if found else 'interaction'} alert. "
                         "Prescribe it from the Medications form if it is still wanted, with the reason.")
            else:
                error = f"{ln['drug']}: {error}"
            skipped.append(error)
            continue
        mid = insert_medication(db, e["patient_id"], e, data, order_set_id=s["id"])
        meds.append(data["drug"])
        audit("create", "medication", mid)
    if not placed and not meds:
        db.rollback()
        for m in skipped:
            flash(m, "error")
        return redirect(url_for("ordersetuse.pick", eid=eid, set_id=s["id"]))
    audit("apply_order_set", "encounter", e["id"], f"{s['name']}: {len(placed)} services, {len(meds)} medicines")
    db.commit()
    parts = []
    if placed:
        parts.append(f"order {order_no} with {len(placed)} service{'s' if len(placed) != 1 else ''}" +
                     (" charged to the IP account" if e["encounter_type"] == "IP" else ""))
    if meds:
        parts.append(f"{len(meds)} medicine{'s' if len(meds) != 1 else ''} prescribed")
    flash(f"Order set {s['name']} applied: " + "; ".join(parts) + ".", "success")
    for m in skipped:
        flash("Not ordered: " + m, "error")
    return _chart(e, "medications" if meds and not placed else request.form.get("back_tab") or "orders")
