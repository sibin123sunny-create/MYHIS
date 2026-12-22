"""Dental Lab (Service Management → Dental Lab) and the doctor's lab orders (dental chart). A lab order (lab
prescription, DLO2026000001) asks the lab for a crown, bridge, denture, … for given teeth, with material, shade, the
impression type and the items sent (impressions, bite registration, models, scan files). The case then runs

  Ordered → Received (the lab checks the items) → Acknowledged (promised date) → In progress (technicians assigned)
          ⇄ Try-in (sent to the doctor; the doctor approves, asks to adjust, or asks for a remake)
          → Dispatched (the finished work is sent to the doctor) → Fitted (the doctor fitted it; or it comes back)

and may be Returned to the doctor (impression unusable: the doctor resends it) or Cancelled by the doctor before work
starts. Several technicians can share a case, each with a task (model & die, design, framework, ceramic, finishing,
QC); the case can be dispatched only when every task is done and the last try-in was approved. Every step is a line in
the case timeline, which the doctor sees on the dental chart."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import can, require, requires

lab = Blueprint("dlab", __name__, url_prefix="/service/dental-lab")
doc = Blueprint("dlabdoc", __name__, url_prefix="/dental/lab")

LAB_STATUS = ["Ordered", "Received", "Acknowledged", "In progress", "Try-in", "Dispatched", "Fitted", "Returned",
              "Cancelled"]
OPEN = ("Ordered", "Received", "Acknowledged", "In progress", "Try-in", "Dispatched", "Returned")
IMPRESSIONS = ["Physical impression", "Digital scan", "Models"]
ITEMS = ["Upper impression", "Lower impression", "Bite registration", "Study models", "Shade photos", "Scan files",
         "Old prosthesis"]
PRIORITIES = ["Routine", "Urgent"]
TRYIN_RESULTS = {"Approved": "Approved – finish it", "Adjust": "Adjust and try again", "Remake": "Remake"}


def next_no(db):
    prefix = f"DLO{date.today().year}"
    row = db.execute("SELECT order_no FROM dental_lab_orders WHERE order_no LIKE ? ORDER BY order_no DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    return f"{prefix}{(int(row['order_no'][len(prefix):]) + 1 if row else 1):06d}"


def event(db, oid, what, note=None):
    db.execute("INSERT INTO dental_lab_events (order_id, event, note, by_user) VALUES (?, ?, ?, ?)",
               (oid, what, note, g.user["id"]))


def set_status(db, oid, status, **cols):
    cols["status"] = status
    db.execute(f"""UPDATE dental_lab_orders SET {', '.join(k + ' = ?' for k in cols)}, updated_at = datetime('now', 'localtime')
                   WHERE id = ?""", [*cols.values(), oid])


ORDER_SQL = """SELECT o.*, p.full_name AS patient_name, p.mrn, p.date_of_birth, p.gender, d.full_name AS doctor_name,
                      e.encounter_no
               FROM dental_lab_orders o JOIN patients p ON p.id = o.patient_id JOIN doctors d ON d.id = o.doctor_id
               LEFT JOIN encounters e ON e.id = o.encounter_id"""


def get_order(oid):
    o = get_db().execute(ORDER_SQL + " WHERE o.id = ?", (oid,)).fetchone()
    if o is None:
        abort(404)
    return o


def details(db, oid):
    """Assignments, try-ins and the timeline of an order."""
    return {
        "tasks": db.execute("""SELECT a.*, u.full_name AS technician FROM dental_lab_assignments a
                               JOIN users u ON u.id = a.technician_id WHERE a.order_id = ? ORDER BY a.id""", (oid,)).fetchall(),
        "tryins": db.execute("""SELECT t.*, su.full_name AS sent_by_name, ru.full_name AS result_by_name
                                FROM dental_lab_tryins t LEFT JOIN users su ON su.id = t.sent_by
                                LEFT JOIN users ru ON ru.id = t.result_by WHERE t.order_id = ? ORDER BY t.round""",
                             (oid,)).fetchall(),
        "events": db.execute("""SELECT x.*, u.full_name AS by_name FROM dental_lab_events x LEFT JOIN users u ON u.id = x.by_user
                                WHERE x.order_id = ? ORDER BY x.id""", (oid,)).fetchall()}


def doctor_orders(db, pid):
    """The patient's lab orders, with details, for the dental chart."""
    rows = db.execute(ORDER_SQL + " WHERE o.patient_id = ? ORDER BY o.id DESC", (pid,)).fetchall()
    return [{"o": r, **details(db, r["id"])} for r in rows]


def lookups_for_form():
    from .fields import lookups
    lk = lookups()
    return {"works": lk["dental_lab_work"], "materials": lk["dental_lab_material"], "impressions": IMPRESSIONS,
            "sent_items": ITEMS, "priorities": PRIORITIES}


# ---------------------------------------------------------------- doctor side (dental chart)

def _doc_order(db, oid):
    o = get_order(oid)
    from .emr import chart_patient
    chart_patient(o["patient_id"])
    return o


def _to_chart(o, anchor="#lab"):
    return redirect(url_for("dental.chart", pid=o["patient_id"], eid=o["encounter_id"]) + anchor)


@doc.route("/new/<int:pid>", methods=("POST",))
@requires("emr_patients", "consult")
def create(pid):
    """The doctor's lab prescription, from the dental chart (optionally for a lab-work treatment)."""
    from .dental import _open_visit, parse_teeth, teeth_label
    from .fields import lookups
    db = get_db()
    f = request.form
    e = _open_visit(db, pid, f.get("eid", type=int))
    if e["doctor_id"] is None:
        raise RuleError("The visit has no doctor.")
    lk = lookups()
    entry = None
    if f.get("entry_id", type=int):
        entry = db.execute("SELECT * FROM dental_entries WHERE id = ? AND patient_id = ? AND kind = 'Treatment'",
                           (f.get("entry_id", type=int), pid)).fetchone()
        if entry is None or not entry["lab_work"] or entry["status"] == "Cancelled":
            raise RuleError("Choose a lab-work treatment of this patient.")
    typed = [x for x in f.get("teeth", "").replace(" ", "").split(",") if x]
    teeth = parse_teeth(typed) if typed else ([int(x) for x in entry["teeth"].split(",")] if entry else [])
    work = f.get("work_type", "")
    if work not in lk["dental_lab_work"]:
        raise RuleError("Choose the work type (crown, bridge, denture, …).")
    material = f.get("material") or None
    if material and material not in lk["dental_lab_material"]:
        raise RuleError("Choose a valid material.")
    impression = f.get("impression", "")
    if impression not in IMPRESSIONS:
        raise RuleError("Choose how the case is sent: physical impression, digital scan or models.")
    items = [i for i in ITEMS if i in f.getlist("items")]
    if not items:
        raise RuleError("Tick what is sent to the lab (impressions, bite registration, models, scan files …).")
    due = f.get("due_date") or None
    if due:
        try:
            if date.fromisoformat(due) < date.today():
                raise ValueError
        except ValueError:
            raise RuleError("The due date must be today or later.")
    cols = {"order_no": next_no(db), "patient_id": pid, "encounter_id": e["id"], "doctor_id": e["doctor_id"],
            "entry_id": entry["id"] if entry else None, "work_type": work,
            "teeth": ",".join(map(str, teeth)) or None, "material": material,
            "shade": f.get("shade", "").strip()[:20] or None, "impression": impression, "items_sent": ", ".join(items),
            "instructions": f.get("instructions", "").strip()[:1000] or None,
            "priority": f.get("priority") if f.get("priority") in PRIORITIES else "Routine", "due_date": due,
            "created_by": g.user["id"]}
    oid = db.execute(f"INSERT INTO dental_lab_orders ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values())).lastrowid
    event(db, oid, "Ordered", f"{work}{' · teeth ' + ', '.join(map(str, teeth)) if teeth else ''} · sent: {', '.join(items)}")
    audit("create", "dental_lab_order", oid)
    db.commit()
    flash(f"Lab order {cols['order_no']} sent to the Dental Lab. Send the items with the printed prescription.", "success")
    return redirect(url_for("dental.chart", pid=pid, eid=e["id"]) + "#lab")


@doc.route("/<int:oid>/tryin/<int:tid>", methods=("POST",))
@requires("emr_patients", "consult")
def tryin_result(oid, tid):
    db = get_db()
    o = _doc_order(db, oid)
    t = db.execute("SELECT * FROM dental_lab_tryins WHERE id = ? AND order_id = ?", (tid, oid)).fetchone()
    if t is None:
        abort(404)
    if o["status"] != "Try-in" or t["result"]:
        raise RuleError("This try-in has already been recorded.", back=url_for("dental.chart", pid=o["patient_id"]) + "#lab")
    result = request.form.get("result", "")
    note = request.form.get("note", "").strip()[:500]
    if result not in TRYIN_RESULTS:
        raise RuleError("Choose the try-in result.")
    if result != "Approved" and not note:
        raise RuleError("Tell the lab what to change.")
    db.execute("""UPDATE dental_lab_tryins SET result = ?, doctor_note = ?, result_at = datetime('now', 'localtime'),
                  result_by = ? WHERE id = ?""", (result, note or None, g.user["id"], tid))
    extra = {"remakes": o["remakes"] + 1} if result == "Remake" else {}
    set_status(db, oid, "In progress", **extra)
    event(db, oid, f"Try-in {t['round']}: {result}", note or None)
    audit("tryin_result", "dental_lab_order", oid)
    db.commit()
    flash(f"Try-in result sent to the lab: {TRYIN_RESULTS[result].lower()}.", "success")
    return _to_chart(o)


@doc.route("/<int:oid>/fitted", methods=("POST",))
@requires("emr_patients", "consult")
def fitted(oid):
    """The finished work arrived: fitted to the patient, or sent back for a remake."""
    db = get_db()
    o = _doc_order(db, oid)
    if o["status"] != "Dispatched":
        raise RuleError("The lab has not sent the finished work yet.")
    ok = request.form.get("outcome") == "fitted"
    note = request.form.get("note", "").strip()[:500]
    if ok:
        set_status(db, oid, "Fitted", fitted_at=_now(), fitted_by=g.user["id"], fit_note=note or None)
        event(db, oid, "Fitted", note or None)
    else:
        if not note:
            raise RuleError("Tell the lab why the work is sent back.")
        set_status(db, oid, "In progress", remakes=o["remakes"] + 1)
        event(db, oid, "Sent back to the lab", note)
    audit("fitted" if ok else "sent_back", "dental_lab_order", oid)
    db.commit()
    flash("Recorded as fitted. The case is closed." if ok else "Sent back to the lab.", "success")
    return _to_chart(o)


@doc.route("/<int:oid>/resend", methods=("POST",))
@requires("emr_patients", "consult")
def resend(oid):
    db = get_db()
    o = _doc_order(db, oid)
    if o["status"] != "Returned":
        raise RuleError("Only a case the lab returned can be sent again.")
    note = request.form.get("note", "").strip()[:500]
    set_status(db, oid, "Ordered", returned_reason=None)
    event(db, oid, "Sent again", note or "New impression / items sent")
    audit("resend", "dental_lab_order", oid)
    db.commit()
    flash(f"{o['order_no']} sent to the lab again.", "success")
    return _to_chart(o)


@doc.route("/<int:oid>/cancel", methods=("POST",))
@requires("emr_patients", "consult")
def cancel(oid):
    db = get_db()
    o = _doc_order(db, oid)
    reason = request.form.get("reason", "").strip()[:300]
    if o["status"] not in ("Ordered", "Received", "Acknowledged", "Returned"):
        raise RuleError("Work has started: the lab order can no longer be cancelled.")
    if not reason:
        raise RuleError("Give the reason for cancelling the lab order.")
    set_status(db, oid, "Cancelled", cancel_reason=reason)
    event(db, oid, "Cancelled", reason)
    audit("cancel", "dental_lab_order", oid)
    db.commit()
    flash(f"{o['order_no']} cancelled.", "success")
    return _to_chart(o)


@lab.route("/<int:oid>/print")
def print_order(oid):
    """The lab prescription that travels with the impression: for the doctor or the lab."""
    if not (can("emr_patients", "print") or can("dlab_orders", "view")):
        abort(403)
    db = get_db()
    o = get_order(oid)
    audit("print", "dental_lab_order", oid)
    db.commit()
    return render_template("dental/lab_print.html", o=o, **details(db, oid))


# ---------------------------------------------------------------- lab side (Service Management → Dental Lab)

def _now():
    from datetime import datetime
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def technicians(db):
    return db.execute("""SELECT id, full_name, user_type FROM users WHERE active = 1 AND username IS NOT NULL
                         AND COALESCE(role, '') != 'admin' ORDER BY full_name""").fetchall()


@lab.route("/")
@requires("dlab_orders", "view")
def worklist():
    db = get_db()
    status = request.args.get("status", "open")
    q = request.args.get("q", "").strip()
    where, params = [], []
    if status == "open":
        where.append(f"o.status IN ({','.join('?' * len(OPEN))})")
        params += OPEN
    elif status in LAB_STATUS:
        where.append("o.status = ?")
        params.append(status)
    if q:
        where.append("(o.order_no LIKE ? OR p.full_name LIKE ? OR p.mrn LIKE ?)")
        params += [f"%{q}%"] * 3
    rows = db.execute(ORDER_SQL + (" WHERE " + " AND ".join(where) if where else "") + """
                      ORDER BY o.priority = 'Urgent' DESC, COALESCE(o.promised_date, o.due_date, '9999') , o.id""",
                      params).fetchall()
    counts = {r[0]: r[1] for r in db.execute("SELECT status, COUNT(*) FROM dental_lab_orders GROUP BY status")}
    techs = {r["order_id"]: r["names"] for r in db.execute(
        """SELECT a.order_id, group_concat(u.full_name, ', ') AS names FROM dental_lab_assignments a
           JOIN users u ON u.id = a.technician_id WHERE a.status = 'Assigned' GROUP BY a.order_id""")}
    return render_template("dental/lab_worklist.html", rows=rows, status=status, q=q, statuses=LAB_STATUS, counts=counts,
                           techs=techs, today=date.today().isoformat())


@lab.route("/<int:oid>")
@requires("dlab_orders", "view")
def case(oid):
    from .fields import lookups
    db = get_db()
    o = get_order(oid)
    vendors = db.execute("SELECT id, name FROM vendors WHERE active = 1 ORDER BY name").fetchall()
    vendor = db.execute("SELECT name FROM vendors WHERE id = ?", (o["vendor_id"],)).fetchone() if o["vendor_id"] else None
    return render_template("dental/lab_case.html", o=o, **details(db, oid), items=ITEMS, vendors=vendors,
                           vendor_name=vendor["name"] if vendor else None,
                           technicians=technicians(db), tasks_list=lookups()["dental_lab_task"],
                           today=date.today().isoformat())


def _lab_order(oid, *statuses, what):
    o = get_order(oid)
    if o["status"] not in statuses:
        raise RuleError(f"{o['order_no']} is {o['status'].lower()}: {what}.", back=url_for("dlab.case", oid=oid))
    return o


def _to_case(oid, msg):
    flash(msg, "success")
    return redirect(url_for("dlab.case", oid=oid))


@lab.route("/<int:oid>/receive", methods=("POST",))
@requires("dlab_orders", "edit")
def receive(oid):
    db = get_db()
    o = _lab_order(oid, "Ordered", what="it was already received")
    got = [i for i in ITEMS if i in request.form.getlist("items")]
    if not got:
        raise RuleError("Tick the items that arrived with the order.")
    sent = [i.strip() for i in (o["items_sent"] or "").split(",") if i.strip()]
    missing = [i for i in sent if i not in got]
    note = request.form.get("note", "").strip()[:500]
    set_status(db, oid, "Received", received_at=_now(), received_by=g.user["id"], items_received=", ".join(got),
               receipt_note=note or None)
    event(db, oid, "Received", "Items: " + ", ".join(got) + (f"; missing: {', '.join(missing)}" if missing else "") +
          (f"; {note}" if note else ""))
    audit("receive", "dental_lab_order", oid)
    db.commit()
    return _to_case(oid, "Order received." + (f" Missing: {', '.join(missing)} – return it if the case can't be made."
                                              if missing else ""))


@lab.route("/<int:oid>/return", methods=("POST",))
@requires("dlab_orders", "edit")
def return_case(oid):
    db = get_db()
    o = _lab_order(oid, "Ordered", "Received", "Acknowledged", what="it can no longer be returned")
    reason = request.form.get("reason", "").strip()[:300]
    if not reason:
        raise RuleError("Give the reason (e.g. distorted impression, no bite registration).")
    set_status(db, oid, "Returned", returned_reason=reason)
    event(db, oid, "Returned to the doctor", reason)
    audit("return", "dental_lab_order", oid)
    db.commit()
    return _to_case(oid, f"{o['order_no']} returned to the doctor.")


@lab.route("/<int:oid>/acknowledge", methods=("POST",))
@requires("dlab_orders", "edit")
def acknowledge(oid):
    db = get_db()
    _lab_order(oid, "Received", what="only a received order is acknowledged")
    try:
        promised = date.fromisoformat(request.form.get("promised_date", ""))
    except ValueError:
        raise RuleError("Enter the date the lab promises the work.")
    if promised < date.today():
        raise RuleError("The promised date must be today or later.")
    o = get_order(oid)
    vendor = None
    if request.form.get("lab") and request.form.get("lab") != "in-house":
        vendor = db.execute("SELECT * FROM vendors WHERE id = ? AND active = 1",
                            (request.form.get("lab", type=int),)).fetchone()
        if vendor is None:
            raise RuleError("Choose the external lab (Vendor Master) or In-house.")
    units, expected = expected_cost(db, o, vendor["id"] if vendor else None)
    set_status(db, oid, "Acknowledged", acknowledged_at=_now(), acknowledged_by=g.user["id"],
               promised_date=promised.isoformat(), lab_type="External" if vendor else "In-house",
               vendor_id=vendor["id"] if vendor else None, units=units, expected_cost=expected)
    lab_name = vendor["name"] if vendor else "in-house"
    event(db, oid, "Acknowledged", f"Promised for {promised.strftime('%d %b %Y')} · {lab_name}"
          + (f" · expected cost {expected:.2f}" if expected is not None else ""))
    audit("acknowledge", "dental_lab_order", oid)
    db.commit()
    return _to_case(oid, "Acknowledged. " + (f"Send the case out to {vendor['name']}." if vendor
                                             else "Assign the work to the technicians."))


@lab.route("/<int:oid>/assign", methods=("POST",))
@requires("dlab_orders", "edit")
def assign(oid):
    from .fields import lookups
    db = get_db()
    o = _lab_order(oid, "Acknowledged", "In progress", what="work is assigned once the order is acknowledged")
    if o["lab_type"] == "External":
        raise RuleError("This case is made by an external lab: it has no technician tasks.")
    ids = {int(x) for x in request.form.getlist("technician_id") if x.isdigit()}
    valid = {t["id"]: t for t in technicians(db)}
    if not ids or not ids <= set(valid):
        raise RuleError("Choose one or more technicians.")
    task = request.form.get("task", "")
    if task not in lookups()["dental_lab_task"]:
        raise RuleError("Choose the task (model & die, design, framework, ceramic, finishing …).")
    for tid in sorted(ids):
        db.execute("""INSERT INTO dental_lab_assignments (order_id, technician_id, task, note, assigned_by)
                      VALUES (?, ?, ?, ?, ?)""", (oid, tid, task, request.form.get("note", "").strip()[:300] or None,
                                                  g.user["id"]))
    if o["status"] == "Acknowledged":
        set_status(db, oid, "In progress")
    names = ", ".join(valid[t]["full_name"] for t in sorted(ids))
    event(db, oid, f"Assigned: {task}", names)
    audit("assign", "dental_lab_order", oid)
    db.commit()
    return _to_case(oid, f"{task} assigned to {names}.")


@lab.route("/task/<int:aid>/done", methods=("POST",))
@requires("dlab_work", "edit")
def task_done(aid):
    db = get_db()
    a = db.execute("SELECT * FROM dental_lab_assignments WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    if a["technician_id"] != g.user["id"] and not can("dlab_orders", "edit"):
        abort(403)
    if a["status"] != "Assigned":
        raise RuleError("This task is already done.")
    note = request.form.get("note", "").strip()[:300]
    db.execute("""UPDATE dental_lab_assignments SET status = 'Done', done_at = datetime('now', 'localtime'),
                  done_note = ? WHERE id = ?""", (note or None, aid))
    event(db, a["order_id"], f"Done: {a['task']}", note or None)
    audit("task_done", "dental_lab_order", a["order_id"])
    db.commit()
    flash(f"{a['task']} done.", "success")
    back = request.form.get("back")
    from .auth import safe_path
    return redirect(safe_path(back) or url_for("dlab.my_work"))


@lab.route("/<int:oid>/tryin", methods=("POST",))
@requires("dlab_orders", "edit")
def send_tryin(oid):
    db = get_db()
    _lab_order(oid, "In progress", what="a try-in is sent while the work is in progress")
    stage = request.form.get("stage", "").strip()[:80]
    if not stage:
        raise RuleError("Enter what is tried in (e.g. framework try-in, bisque try-in, wax try-in).")
    rnd = db.execute("SELECT COUNT(*) FROM dental_lab_tryins WHERE order_id = ?", (oid,)).fetchone()[0] + 1
    db.execute("INSERT INTO dental_lab_tryins (order_id, round, stage, note, sent_by) VALUES (?, ?, ?, ?, ?)",
               (oid, rnd, stage, request.form.get("note", "").strip()[:300] or None, g.user["id"]))
    set_status(db, oid, "Try-in")
    event(db, oid, f"Sent for try-in {rnd}: {stage}", request.form.get("note", "").strip()[:300] or None)
    audit("tryin", "dental_lab_order", oid)
    db.commit()
    return _to_case(oid, f"Try-in {rnd} sent to the doctor.")


@lab.route("/<int:oid>/dispatch", methods=("POST",))
@requires("dlab_orders", "edit")
def dispatch(oid):
    db = get_db()
    _lab_order(oid, "In progress", what="only work in progress can be dispatched")
    last = db.execute("SELECT result FROM dental_lab_tryins WHERE order_id = ? ORDER BY round DESC LIMIT 1", (oid,)).fetchone()
    if last and last["result"] != "Approved":
        raise RuleError("The last try-in asked for changes: send another try-in, or finish the changes first.")
    o = get_order(oid)
    if o["lab_type"] == "External":
        if not o["received_back_at"]:
            raise RuleError("Record the finished work received back from the external lab first.")
    else:
        tasks = db.execute("SELECT status FROM dental_lab_assignments WHERE order_id = ?", (oid,)).fetchall()
        if not tasks or any(t["status"] != "Done" for t in tasks):
            raise RuleError("Every assigned task must be done (and checked) before the work is sent.")
    note = request.form.get("note", "").strip()[:300]
    extra = {}
    if o["lab_type"] != "External" and (request.form.get("actual_cost") or "").strip():
        extra["actual_cost"] = _cost(request.form, "actual_cost")
    set_status(db, oid, "Dispatched", dispatched_at=_now(), dispatched_by=g.user["id"], dispatch_note=note or None, **extra)
    event(db, oid, "Dispatched to the doctor", note or None)
    audit("dispatch", "dental_lab_order", oid)
    db.commit()
    return _to_case(oid, "Finished work sent to the doctor.")


@lab.route("/my-work")
@requires("dlab_work", "view")
def my_work():
    db = get_db()
    rows = db.execute("""SELECT a.*, o.order_no, o.work_type, o.teeth, o.material, o.shade, o.priority, o.promised_date,
                                o.status AS order_status, p.full_name AS patient_name
                         FROM dental_lab_assignments a JOIN dental_lab_orders o ON o.id = a.order_id
                         JOIN patients p ON p.id = o.patient_id
                         WHERE a.technician_id = ? AND (a.status = 'Assigned' OR date(a.done_at) >= date('now', 'localtime', '-7 days'))
                         ORDER BY a.status = 'Assigned' DESC, o.priority = 'Urgent' DESC, o.promised_date, a.id""",
                      (g.user["id"],)).fetchall()
    return render_template("dental/lab_mywork.html", rows=rows, today=date.today().isoformat())



# ---------------------------------------------------------------- external labs and lab costs

def _cost(f, key):
    from .db import finite_float
    v = finite_float((f.get(key) or "").strip())
    if v is None or not 0 <= v < 1e8:
        raise RuleError("Enter the cost (0 or more).")
    return round(v, 2)


def rate_for(db, vendor_id, work_type, material):
    """The rate card line for a lab (None = in-house), work type and material (else any material)."""
    return db.execute("""SELECT * FROM dental_lab_rates WHERE active = 1 AND COALESCE(vendor_id, 0) = ? AND work_type = ?
                         AND (material = ? OR material IS NULL) ORDER BY material IS NULL LIMIT 1""",
                      (vendor_id or 0, work_type, material)).fetchone()


def expected_cost(db, o, vendor_id):
    """(units, expected cost) from the rate card: per unit = per tooth (teeth on the order, at least 1)."""
    r = rate_for(db, vendor_id, o["work_type"], o["material"])
    units = max(len([t for t in (o["teeth"] or "").split(",") if t]), 1)
    if r is None:
        return units, None
    return units, round(r["rate"] * (units if r["per_unit"] else 1), 2)


@lab.route("/<int:oid>/send-out", methods=("POST",))
@requires("dlab_orders", "edit")
def send_out(oid):
    """External case: the impression / models go to the external lab."""
    db = get_db()
    o = _lab_order(oid, "Acknowledged", what="a case is sent out once acknowledged")
    if o["lab_type"] != "External":
        raise RuleError("This case is made in-house: assign it to technicians.")
    note = request.form.get("note", "").strip()[:300]
    set_status(db, oid, "In progress", sent_out_at=_now(), sent_out_by=g.user["id"], sent_out_note=note or None)
    v = db.execute("SELECT name FROM vendors WHERE id = ?", (o["vendor_id"],)).fetchone()
    event(db, oid, f"Sent to {v['name'] if v else 'external lab'}", note or None)
    audit("send_out", "dental_lab_order", oid)
    db.commit()
    return _to_case(oid, f"Sent to {v['name'] if v else 'the external lab'}.")


@lab.route("/<int:oid>/receive-back", methods=("POST",))
@requires("dlab_orders", "edit")
def receive_back(oid):
    """External case: the finished work came back from the external lab, with its cost."""
    db = get_db()
    o = _lab_order(oid, "In progress", what="finished work comes back while the case is out")
    if o["lab_type"] != "External" or not o["sent_out_at"]:
        raise RuleError("Only a case sent to an external lab comes back from it.")
    last = db.execute("SELECT result FROM dental_lab_tryins WHERE order_id = ? ORDER BY round DESC LIMIT 1", (oid,)).fetchone()
    if last and last["result"] != "Approved":
        raise RuleError("The last try-in asked for changes: the external lab must send another try-in first.")
    cost = _cost(request.form, "actual_cost")
    note = request.form.get("note", "").strip()[:300]
    db.execute("""UPDATE dental_lab_orders SET received_back_at = ?, received_back_by = ?, actual_cost = ?, cost_note = ?,
                  updated_at = datetime('now', 'localtime') WHERE id = ?""",
               (_now(), g.user["id"], cost, note or None, oid))
    event(db, oid, "Received back from the external lab", f"Cost {cost:.2f}" + (f" · {note}" if note else ""))
    audit("receive_back", "dental_lab_order", oid)
    if o["vendor_id"] and not (o["supplier_invoice_id"] if "supplier_invoice_id" in o.keys() else None):
        # the external lab's charge becomes a payable invoice (approved and paid in Payables)
        from .payables import create_service_invoice
        try:
            iid = create_service_invoice(db, o["vendor_id"], f"DLAB-{o['order_no']}", date.today().isoformat(), cost,
                                         f"Dental laboratory case {o['order_no']}", g.user["id"])
        except RuleError as exc:
            flash(f"The lab cost was recorded but not booked in Payables: {exc}", "warning")
        else:
            db.execute("UPDATE dental_lab_orders SET supplier_invoice_id = ? WHERE id = ?", (iid, oid))
            flash("The external lab charge was booked as a supplier invoice in Payables.", "success")
    db.commit()
    return _to_case(oid, "Finished work received back. Check it, then send it to the doctor.")


@lab.route("/rates", methods=("GET", "POST"))
@requires("dlab_orders", "view")
def rates():
    """Rate card: what each lab (in-house or a vendor) charges per work type and material."""
    from .fields import lookups
    db = get_db()
    rid = request.values.get("id", type=int)
    current = db.execute("SELECT * FROM dental_lab_rates WHERE id = ?", (rid,)).fetchone() if rid else None
    lk = lookups()
    if request.method == "POST":
        require("dlab_orders", "edit")
        f = request.form
        vendor = f.get("vendor_id", type=int) or None
        if vendor and not db.execute("SELECT 1 FROM vendors WHERE id = ?", (vendor,)).fetchone():
            raise RuleError("Choose a vendor from the Vendor Master.")
        if f.get("work_type") not in lk["dental_lab_work"]:
            raise RuleError("Choose the work type.")
        material = f.get("material") or None
        if material and material not in lk["dental_lab_material"]:
            raise RuleError("Choose a valid material.")
        data = {"vendor_id": vendor, "work_type": f.get("work_type"), "material": material, "rate": _cost(f, "rate"),
                "per_unit": 1 if f.get("per_unit") else 0, "active": 1 if f.get("active") else 0}
        if db.execute("""SELECT 1 FROM dental_lab_rates WHERE COALESCE(vendor_id, 0) = ? AND work_type = ?
                         AND COALESCE(material, '') = ? AND id != ?""",
                      (vendor or 0, data["work_type"], material or "", rid or -1)).fetchone():
            raise RuleError("This lab already has a rate for that work type and material.")
        if rid:
            db.execute(f"UPDATE dental_lab_rates SET {', '.join(k + ' = ?' for k in data)} WHERE id = ?", [*data.values(), rid])
        else:
            rid = db.execute(f"INSERT INTO dental_lab_rates ({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                             list(data.values())).lastrowid
        audit("save", "dental_lab_rate", rid)
        db.commit()
        flash("Rate saved. Cases already acknowledged keep their expected cost.", "success")
        return redirect(url_for("dlab.rates"))
    rows = db.execute("""SELECT r.*, v.name AS vendor FROM dental_lab_rates r LEFT JOIN vendors v ON v.id = r.vendor_id
                         ORDER BY r.active DESC, COALESCE(v.name, ''), r.work_type, r.material""").fetchall()
    vendors = db.execute("SELECT id, name FROM vendors WHERE active = 1 ORDER BY name").fetchall()
    return render_template("dental/lab_rates.html", rows=rows, current=current or {"active": 1, "per_unit": 1}, rid=rid,
                           vendors=vendors, works=lk["dental_lab_work"], materials=lk["dental_lab_material"])


@lab.route("/costs")
@requires("dlab_orders", "view")
def costs():
    """Lab cost per lab for cases sent to the doctor in a period: expected (rate card) and actual."""
    db = get_db()
    today = date.today()
    frm = request.args.get("from") or today.replace(day=1).isoformat()
    to = request.args.get("to") or today.isoformat()
    try:
        date.fromisoformat(frm), date.fromisoformat(to)
    except ValueError:
        frm, to = today.replace(day=1).isoformat(), today.isoformat()
    rows = db.execute(ORDER_SQL.replace("SELECT o.*,", "SELECT o.*, v.name AS vendor,").replace(
        "LEFT JOIN encounters e ON e.id = o.encounter_id",
        "LEFT JOIN encounters e ON e.id = o.encounter_id LEFT JOIN vendors v ON v.id = o.vendor_id")
        + " WHERE o.dispatched_at IS NOT NULL AND date(o.dispatched_at) BETWEEN ? AND ? ORDER BY o.dispatched_at",
        (frm, to)).fetchall()
    groups = {}
    for r in rows:
        k = r["vendor"] or "In-house"
        g_ = groups.setdefault(k, {"lab": k, "cases": 0, "expected": 0.0, "actual": 0.0, "unpriced": 0})
        g_["cases"] += 1
        g_["expected"] += r["expected_cost"] or 0
        g_["actual"] += r["actual_cost"] or 0
        g_["unpriced"] += r["actual_cost"] is None
    return render_template("dental/lab_costs.html", rows=rows, groups=sorted(groups.values(), key=lambda x: x["lab"]),
                           frm=frm, to=to)
