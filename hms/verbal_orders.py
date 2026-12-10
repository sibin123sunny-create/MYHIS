"""Verbal (telephone) orders: a nurse orders services and medicines for an inpatient (or a patient in the ER) on a
doctor's word. ER verbal orders (`/nursing/verbal/er/<eid>`) go on the open ER visit like the doctor's own OP orders
(billed by the front office, or carried to the IP account if the patient is admitted) with `admission_id` NULL.

Blueprints: `verbal` (/nursing/verbal, menu `nursing_verbal` view / create) for the nurse and `verbalverify`
(/emr/verbal-orders, menu `emr_verbal` view / verify) for the doctor.

The nurse names the doctor who gave the order and confirms she read it back. The order takes effect at once, as the
doctor's own would: services through `orders.place_services` (onto the IP account, to lab collection / imaging),
medicines into `medications` (Pending for the Inpatient Panel) after the same allergy / interaction checks as
prescribing. Each order also gets a `verbal_orders` row, Pending until the named doctor verifies (counter-signs) it;
past VERIFY_WITHIN it is shown overdue. Only that doctor (the login linked to the doctor) verifies.
"""
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("verbal", __name__, url_prefix="/nursing/verbal")
verify_bp = Blueprint("verbalverify", __name__, url_prefix="/emr/verbal-orders")

TS = "%Y-%m-%d %H:%M:%S"
VERIFY_WITHIN = timedelta(hours=24)

LIST_SQL = """SELECT v.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name, u.full_name AS nurse_name,
                     vu.full_name AS verified_name, so.status AS order_status, m.status AS med_status
              FROM verbal_orders v JOIN patients p ON p.id = v.patient_id JOIN doctors d ON d.id = v.doctor_id
              LEFT JOIN users u ON u.id = v.ordered_by LEFT JOIN users vu ON vu.id = v.verified_by
              LEFT JOIN service_orders so ON so.id = v.service_order_id LEFT JOIN medications m ON m.id = v.medication_id"""


def overdue(v, now_=None):
    return v["status"] == "Pending" and datetime.strptime(v["ordered_at"][:19], TS) + VERIFY_WITHIN < (now_ or datetime.now())


def of_admission(db, aid):
    return db.execute(f"{LIST_SQL} WHERE v.admission_id = ? ORDER BY v.id DESC", (aid,)).fetchall()


def pending_count(db, doctor_id):
    return db.execute("SELECT COUNT(*) FROM verbal_orders WHERE doctor_id = ? AND status = 'Pending'",
                      (doctor_id or -1,)).fetchone()[0]


def _doctors(db):
    return db.execute("SELECT id, full_name AS name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall()


def _admission(db, aid):
    """The admission and its encounter, open for orders (admitted, arrived, no final bill)."""
    from .ipd import can_order, get_admission
    a = get_admission(aid)
    e = db.execute("SELECT e.*, p.mrn FROM encounters e JOIN patients p ON p.id = e.patient_id WHERE e.id = ?",
                   (a["encounter_id"],)).fetchone()
    return a, e, can_order(db, e)


def _who(db, f, back):
    """The doctor who gave the order, and the read-back confirmation."""
    did = f.get("doctor_id", type=int)
    d = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (did,)).fetchone() if did else None
    if d is None:
        raise RuleError("Choose the doctor who gave the order.", back=back)
    if f.get("read_back") != "1":
        raise RuleError("Read the order back to the doctor and tick that it was confirmed.", back=back)
    return d


def _record(db, aid, e, d, kind, desc, service_order_id=None, medication_id=None):
    vid = db.execute("""INSERT INTO verbal_orders (admission_id, encounter_id, patient_id, doctor_id, kind, service_order_id,
                        medication_id, description, read_back, ordered_by, ordered_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)""",
                     (aid, e["id"], e["patient_id"], d["id"], kind, service_order_id, medication_id, desc,
                      g.user["id"], datetime.now().strftime(TS))).lastrowid
    audit("create", "verbal_order", vid)
    return vid


# ---------------- nurse ----------------
@bp.route("/")
@requires("nursing_verbal", "view")
def station():
    from .ipd import inpatients, stations
    from .nursing_shift import _station
    db = get_db()
    st = _station(db)
    rows = inpatients(db, "AND sn.id = ?", [st["id"]]) if st else []
    counts = {}
    if rows:
        marks = ",".join("?" * len(rows))
        counts = {r[0]: (r[1], r[2]) for r in db.execute(
            f"""SELECT admission_id, SUM(status = 'Pending'), MAX(ordered_at) FROM verbal_orders
                WHERE admission_id IN ({marks}) GROUP BY admission_id""", [r["id"] for r in rows])}
    return render_template("verbal/station.html", rows=rows, counts=counts, station=st, stations=stations(db))


@bp.route("/<int:aid>")
@requires("nursing_verbal", "view")
def patient(aid):
    from .allergies import allergy_check, patient_allergies
    from .fields import lookups
    from .ipd import stay_days
    from .orders import PRIORITIES, categories_list
    db = get_db()
    a, e, (ok, why) = _admission(db, aid)
    lk = lookups()
    rows = of_admission(db, aid)
    return render_template("verbal/patient.html", a=a, e=e, p=a, ok=ok and bool(a["arrived_at"]),
                           svc_url=url_for("verbal.services", aid=aid), med_url=url_for("verbal.medicine", aid=aid),
                           why=why or ("" if a["arrived_at"] else "The patient has not arrived in bed yet."),
                           rows=rows, overdue=overdue, doctors=_doctors(db), days=stay_days,
                           order_categories=categories_list(db, active_only=True), priorities=PRIORITIES,
                           routes=lk["med_route"], frequencies=lk["med_frequency"],
                           allergies=patient_allergies(db, a["patient_id"]), allergy_nka=allergy_check(db, a["patient_id"]),
                           doctor_id=request.args.get("doctor_id", type=int) or a["doctor_id"])


def _open(db, aid, back):
    a, e, (ok, why) = _admission(db, aid)
    if not ok:
        raise RuleError(why, back=back)
    if not a["arrived_at"]:
        raise RuleError("Mark the patient arrived in bed before taking orders.", back=back)
    return a, e


@bp.route("/<int:aid>/services", methods=("POST",))
@requires("nursing_verbal", "create")
def services(aid):
    from .ipd import post_orders
    db = get_db()
    f = request.form
    back = url_for("verbal.patient", aid=aid, doctor_id=f.get("doctor_id"))
    a, e = _open(db, aid, back)
    order_no, placed, d = _place_services(db, a["id"], e, f, back)
    post_orders(db, e, placed)
    db.commit()
    flash(f"Verbal order {order_no} of {d['full_name']} placed: {len(placed)} service{'s' if len(placed) != 1 else ''}, "
          "charged to the IP account; waiting for the doctor's verification.", "success")
    return redirect(back)


def _place_services(db, aid, e, f, back):
    from .orders import place_services
    d = _who(db, f, back)
    order_no, placed, errors = place_services(db, e, zip(f.getlist("svc_id"), f.getlist("svc_qty"),
                                                         f.getlist("svc_priority"), f.getlist("svc_note")))
    if errors or not placed:
        raise RuleError(" ".join(errors or ["Choose at least one service."]), back=back)
    for oid in placed:
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (oid,)).fetchone()
        _record(db, aid, e, d, "Service", f"{o['service_name']} ×{o['qty']:g} ({o['priority']})", service_order_id=oid)
    return order_no, placed, d


@bp.route("/<int:aid>/medicine", methods=("POST",))
@requires("nursing_verbal", "create")
def medicine(aid):
    db = get_db()
    f = request.form
    back = url_for("verbal.patient", aid=aid, doctor_id=f.get("doctor_id"))
    a, e = _open(db, aid, back)
    data, d = _add_medicine(db, a["id"], e, f, back)
    db.commit()
    flash(f"Verbal order of {d['full_name']}: {data['drug']} added (to the Inpatient Panel); waiting for the doctor's "
          "verification.", "success")
    return redirect(back)


def _add_medicine(db, aid, e, f, back):
    from . import interactions as ix
    from .allergies import record_overrides
    from .emr import check_prescription
    d = _who(db, f, back)
    pid = e["patient_id"]
    data, found, rx_alerts, error = check_prescription(db, pid, f)
    if error:
        raise RuleError(error, back=back)
    cols = {**data, "patient_id": pid, "encounter_id": e["id"], "created_by": g.user["id"], "dispense_status": "Pending"}
    mid = db.execute(f"INSERT INTO medications ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values())).lastrowid
    if found:
        record_overrides(db, pid, found, "Prescribe", data["drug"], f["allergy_reason"].strip(), medication_id=mid)
    if rx_alerts:
        ix.record_overrides(db, pid, rx_alerts, data["drug"], f["interaction_reason"].strip()[:300], mid)
    audit("create", "medication", mid)
    _record(db, aid, e, d, "Medicine", " ".join(x for x in (data["drug"], data["dose"], data["route"], data["frequency"],
                                                           data["duration"]) if x), medication_id=mid)
    return data, d


# ---------------- ER: verbal orders on an open ER visit ----------------
def _er_visit(db, eid, back=None):
    from .encounters import editable
    e = db.execute("""SELECT e.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.allergies,
                             d.full_name AS doctor_name FROM encounters e JOIN patients p ON p.id = e.patient_id
                      JOIN doctors d ON d.id = e.doctor_id WHERE e.id = ? AND e.encounter_type = 'ER'""", (eid,)).fetchone()
    if e is None:
        abort(404)
    why = None
    if e["status"] != "Open" or not editable(e):
        why = "The ER visit is closed" + (" (admitted: give orders on the IP chart)." if e["er_disposition"] == "Admitted"
                                          else ".")
    if back and why:
        raise RuleError(why, back=back)
    return e, why


@bp.route("/er/<int:eid>")
@requires("nursing_verbal", "view")
def er_patient(eid):
    from .allergies import allergy_check, patient_allergies
    from .fields import lookups
    from .orders import PRIORITIES, categories_list
    db = get_db()
    e, why = _er_visit(db, eid)
    lk = lookups()
    rows = db.execute(f"{LIST_SQL} WHERE v.encounter_id = ? ORDER BY v.id DESC", (eid,)).fetchall()
    return render_template("verbal/patient.html", a=None, e=e, p=e, ok=why is None, why=why, rows=rows, overdue=overdue,
                           svc_url=url_for("verbal.er_services", eid=eid), med_url=url_for("verbal.er_medicine", eid=eid),
                           doctors=_doctors(db), order_categories=categories_list(db, active_only=True),
                           priorities=PRIORITIES, routes=lk["med_route"], frequencies=lk["med_frequency"],
                           allergies=patient_allergies(db, e["patient_id"]), allergy_nka=allergy_check(db, e["patient_id"]),
                           doctor_id=request.args.get("doctor_id", type=int) or e["doctor_id"])


@bp.route("/er/<int:eid>/services", methods=("POST",))
@requires("nursing_verbal", "create")
def er_services(eid):
    db = get_db()
    f = request.form
    back = url_for("verbal.er_patient", eid=eid, doctor_id=f.get("doctor_id"))
    e, _ = _er_visit(db, eid, back)
    order_no, placed, d = _place_services(db, None, e, f, back)
    db.commit()
    flash(f"Verbal order {order_no} of {d['full_name']} placed: {len(placed)} service{'s' if len(placed) != 1 else ''} "
          "on the ER visit; waiting for the doctor's verification.", "success")
    return redirect(back)


@bp.route("/er/<int:eid>/medicine", methods=("POST",))
@requires("nursing_verbal", "create")
def er_medicine(eid):
    db = get_db()
    f = request.form
    back = url_for("verbal.er_patient", eid=eid, doctor_id=f.get("doctor_id"))
    e, _ = _er_visit(db, eid, back)
    data, d = _add_medicine(db, None, e, f, back)
    db.commit()
    flash(f"Verbal order of {d['full_name']}: {data['drug']} added (to the Outpatient Panel); waiting for the doctor's "
          "verification.", "success")
    return redirect(back)


# ---------------- doctor ----------------
@verify_bp.route("/")
@requires("emr_verbal", "view")
def index():
    db = get_db()
    doctor_id = g.user["doctor_id"]
    pending = db.execute(f"{LIST_SQL} WHERE v.doctor_id = ? AND v.status = 'Pending' ORDER BY v.ordered_at",
                         (doctor_id or -1,)).fetchall()
    since = (datetime.now() - timedelta(days=7)).strftime(TS)
    done = db.execute(f"""{LIST_SQL} WHERE v.doctor_id = ? AND v.status = 'Verified' AND v.verified_at >= ?
                          ORDER BY v.verified_at DESC""", (doctor_id or -1, since)).fetchall()
    return render_template("verbal/verify.html", pending=pending, done=done, overdue=overdue, linked=bool(doctor_id))


@verify_bp.route("/verify", methods=("POST",))
@requires("emr_verbal", "verify")
def verify():
    db = get_db()
    ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
    note = request.form.get("note", "").strip()[:300] or None
    back = url_for("verbalverify.index")
    if not g.user["doctor_id"]:
        raise RuleError("Your login is not linked to a doctor: only the doctor who gave an order verifies it.", back=back)
    if not ids:
        raise RuleError("Tick the orders to verify.", back=back)
    n = 0
    for vid in ids:
        v = db.execute("SELECT * FROM verbal_orders WHERE id = ?", (vid,)).fetchone()
        if v is None:
            abort(404)
        if v["doctor_id"] != g.user["doctor_id"]:
            raise RuleError("Only the doctor who gave an order verifies it.", back=back)
        if v["status"] != "Pending":
            continue
        db.execute("""UPDATE verbal_orders SET status = 'Verified', verified_by = ?, verified_at = ?, verify_note = ?
                      WHERE id = ?""", (g.user["id"], datetime.now().strftime(TS), note, vid))
        audit("verify", "verbal_order", vid)
        n += 1
    db.commit()
    flash(f"{n} verbal order{'s' if n != 1 else ''} verified." + (" Stop or cancel an order you did not give from the "
                                                                    "patient's chart." if n else ""), "success")
    return redirect(back)
