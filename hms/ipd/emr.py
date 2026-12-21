"""IPD in the EMR (blueprint `ipemr`, /emr/ip): admission requests and their admission orders, discharge advice
from the chart, and the IP lists of the EMR and nursing (arrival, executing admission orders)."""
from datetime import date

from flask import abort, flash, g, redirect, render_template, request, session, url_for

from ..db import audit, get_db
from ..modules import can, requires

from . import (CURRENT, DISCHARGE_TYPES, PRIORITIES, REQ_SQL, _flash_errors, can_order, current_admission, doctors,
               get_admission, inpatients, ipemr, now, pending_request, post_orders, request_orders_of, stations,
               stay_days)


# ---------------- EMR: admission request, discharge advice ----------------

def _chart_back(pid, eid):
    return redirect(url_for("emr.chart", pid=pid, eid=eid))


@ipemr.route("/encounter/<int:eid>/request", methods=("POST",))
@requires("emr_patients", "consult")
def request_admission(eid):
    from ..encounters import get_encounter
    e = get_encounter(eid)
    db = get_db()
    f = request.form
    d = {"doctor_id": f.get("doctor_id", type=int), "department_id": f.get("department_id", type=int),
         "category_id": f.get("category_id", type=int), "priority": f.get("priority"),
         "expected_date": f.get("expected_date") or date.today().isoformat(),
         "reason": f.get("reason", "").strip()[:300], "notes": f.get("notes", "").strip()[:500] or None}
    errors = []
    if e["encounter_type"] == "IP" or e["status"] == "Cancelled":
        errors.append("Admission is requested from an outpatient or emergency visit.")
    if current_admission(db, e["patient_id"]):
        errors.append("The patient is already admitted.")
    if pending_request(db, e["patient_id"]):
        errors.append("An admission request is already waiting for ADT.")
    if not db.execute("SELECT 1 FROM doctors WHERE id = ? AND active = 1", (d["doctor_id"],)).fetchone():
        errors.append("Choose the admitting doctor.")
    if d["category_id"] and not db.execute("SELECT 1 FROM ip_bed_categories WHERE id = ? AND active = 1",
                                           (d["category_id"],)).fetchone():
        errors.append("Choose a valid bed category.")
    if d["priority"] not in PRIORITIES:
        errors.append("Choose the priority.")
    if d["expected_date"] < date.today().isoformat():
        errors.append("The expected admission date can't be in the past.")
    if not d["reason"]:
        errors.append("Enter the reason for admission / provisional diagnosis.")
    if not _flash_errors(errors):
        rid = db.execute("""INSERT INTO admission_requests (patient_id, encounter_id, doctor_id, department_id, category_id,
                            priority, expected_date, reason, notes, requested_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (e["patient_id"], eid, *d.values(), g.user["id"])).lastrowid
        audit("create", "admission_request", rid)
        db.commit()
        flash("Admission requested: ADT will allocate the bed. Add the admission orders now (optional).", "success")
        return redirect(url_for("ipemr.request_orders", rid=rid))
    return _chart_back(e["patient_id"], eid)


# ---------------- admission orders (written with the request, placed on admission) ----------------


def _open_request(rid):
    """The waiting request, for writing its admission orders (the doctor's patients only)."""
    from ..emr import chart_patient
    db = get_db()
    r = db.execute(f"{REQ_SQL} WHERE r.id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    chart_patient(r["patient_id"])
    return db, r


@ipemr.route("/request/<int:rid>/orders")
@requires("emr_patients", "view")
def request_orders(rid):
    from ..fields import lookups
    from ..orders import PRIORITIES as ORDER_PRIORITIES, categories_list
    db, r = _open_request(rid)
    lk = lookups()
    p = db.execute("SELECT * FROM patients WHERE id = ?", (r["patient_id"],)).fetchone()
    placed = request_orders_of(db, rid, "Placed") + request_orders_of(db, rid, "Not placed")
    from ..dietary import ALLERGEN_GROUPS, CONSISTENCIES, _food_allergies, allergen_groups
    diet = {"types": db.execute("SELECT * FROM diet_types WHERE active = 1 ORDER BY category, name").fetchall(),
            "consistencies": CONSISTENCIES, "group_names": list(ALLERGEN_GROUPS),
            "groups": allergen_groups(_food_allergies(db, r["patient_id"]))[0],
            "current": db.execute("SELECT * FROM diet_types WHERE id = ?", (r["diet_type_id"],)).fetchone() if r["diet_type_id"] else None}
    return render_template("ip/request_orders.html", r=r, p=p, orders=request_orders_of(db, rid), placed=placed, diet=diet,
                           editable=r["status"] == "Requested" and can("emr_patients", "consult"),
                           order_categories=categories_list(db, active_only=True), priorities=ORDER_PRIORITIES,
                           routes=lk["med_route"], frequencies=lk["med_frequency"])


def _editable_request(rid):
    db, r = _open_request(rid)
    if r["status"] != "Requested":
        flash("The request is no longer waiting: admission orders can't be changed.", "error")
        return db, None
    return db, r


@ipemr.route("/request/<int:rid>/services", methods=("POST",))
@requires("emr_patients", "consult")
def request_services(rid):
    from ..orders import service_lines
    db, r = _editable_request(rid)
    if r:
        f = request.form
        already = {x["service_id"] for x in request_orders_of(db, rid) if x["kind"] == "service"}
        lines, errors = service_lines(db, zip(f.getlist("svc_id"), f.getlist("svc_qty"), f.getlist("svc_priority"),
                                              f.getlist("svc_note")), already)
        errors = [m.replace("in this visit", "for admission") for m in errors]
        if not _flash_errors(errors or ([] if lines else ["Choose at least one service."])):
            for sv, qty, prio, note in lines:
                db.execute("""INSERT INTO admission_request_orders (request_id, kind, service_id, service_code, service_name,
                                  category_name, qty, priority, note, created_by) VALUES (?, 'service', ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (rid, sv["id"], sv["code"], sv["name"], sv["category"], qty, prio, note, g.user["id"]))
            audit("admission_orders", "admission_request", rid)
            db.commit()
            flash(f"{len(lines)} service{'s' if len(lines) != 1 else ''} added to the admission orders.", "success")
    return redirect(url_for("ipemr.request_orders", rid=rid))


@ipemr.route("/request/<int:rid>/medicine", methods=("POST",))
@requires("emr_patients", "consult")
def request_medicine(rid):
    from ..emr import check_prescription
    db, r = _editable_request(rid)
    if r:
        f = request.form
        data, found, rx_alerts, error = check_prescription(db, r["patient_id"], f)
        if error:
            flash(error, "error")
        else:
            db.execute("""INSERT INTO admission_request_orders (request_id, kind, generic_id, dose_id, item_id, drug, dose,
                              route, frequency, duration, instructions, allergy_reason, interaction_reason, created_by)
                          VALUES (?, 'medicine', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (rid, data.get("generic_id"), data.get("dose_id"), data.get("item_id"), data["drug"], data["dose"],
                        data["route"], data["frequency"], data["duration"], data["instructions"],
                        f.get("allergy_reason", "").strip()[:300] if found else None,
                        f.get("interaction_reason", "").strip()[:300] if rx_alerts else None, g.user["id"]))
            audit("admission_orders", "admission_request", rid)
            db.commit()
            flash(f"{data['drug']} added to the admission orders.", "success")
    return redirect(url_for("ipemr.request_orders", rid=rid))


@ipemr.route("/request/order/<int:oid>/remove", methods=("POST",))
@requires("emr_patients", "consult")
def remove_request_order(oid):
    db = get_db()
    o = db.execute("SELECT * FROM admission_request_orders WHERE id = ?", (oid,)).fetchone()
    if o is None:
        abort(404)
    db, r = _editable_request(o["request_id"])
    if r and o["status"] == "Pending":
        db.execute("UPDATE admission_request_orders SET status = 'Removed' WHERE id = ?", (oid,))
        audit("admission_orders", "admission_request", r["id"])
        db.commit()
        flash(f"{o['service_name'] or o['drug']} removed from the admission orders.", "success")
    return redirect(url_for("ipemr.request_orders", rid=o["request_id"]))


def apply_request_orders(db, rid, e, ids):
    """The ward nurse executes admission orders (ids) after the patient arrived in the bed: services are placed on
    the IP visit and its account (so the lab collects the sample and imaging acknowledges them), medicines go to the
    Inpatient Panel. Returns (services placed, medicines placed, [names not placed])."""
    from ..allergies import matches, record_overrides
    from .. import interactions as ix
    from ..orders import place_services
    rows = [o for o in request_orders_of(db, rid) if o["id"] in set(ids)]
    by, at = g.user["id"], now()
    skipped = []
    svc = [o for o in rows if o["kind"] == "service"]
    placed_ids = []
    for o in svc:  # one at a time, so a service that is no longer available doesn't hold up the others
        _no, placed, errors = place_services(db, e, [(o["service_id"], o["qty"], o["priority"], o["note"])])
        if placed:
            db.execute("""UPDATE admission_request_orders SET status = 'Placed', order_id = ?, executed_at = ?, executed_by = ?
                          WHERE id = ?""", (placed[0], at, by, o["id"]))
            placed_ids += placed
        else:
            db.execute("""UPDATE admission_request_orders SET status = 'Not placed', status_note = ?, executed_at = ?,
                          executed_by = ? WHERE id = ?""", ("; ".join(errors)[:200] or "Not available", at, by, o["id"]))
            skipped.append(o["service_name"])
    if placed_ids:
        post_orders(db, e, placed_ids)
    meds = 0
    for o in (x for x in rows if x["kind"] == "medicine"):
        cols = {"patient_id": e["patient_id"], "encounter_id": e["id"], "drug": o["drug"], "dose": o["dose"],
                "route": o["route"], "frequency": o["frequency"], "duration": o["duration"],
                "instructions": o["instructions"], "generic_id": o["generic_id"], "dose_id": o["dose_id"],
                "item_id": o["item_id"], "start_date": date.today().isoformat(), "created_by": o["created_by"],
                "dispense_status": "Pending"}
        mid = db.execute(f"INSERT INTO medications ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
        found = matches(db, e["patient_id"], o["generic_id"], None if o["generic_id"] else o["drug"])
        if found:
            record_overrides(db, e["patient_id"], found, "Prescribe", o["drug"],
                             o["allergy_reason"] or "Admission order (written before admission)", medication_id=mid)
        alerts = [a for a in ix.check(db, e["patient_id"], o["generic_id"], None if o["generic_id"] else o["drug"],
                                      exclude_id=mid) if a["reason"]] if o["interaction_reason"] else []
        if alerts:
            ix.record_overrides(db, e["patient_id"], alerts, o["drug"], o["interaction_reason"], mid)
        audit("create", "medication", mid)
        db.execute("""UPDATE admission_request_orders SET status = 'Placed', medication_id = ?, executed_at = ?, executed_by = ?
                      WHERE id = ?""", (mid, at, by, o["id"]))
        meds += 1
    return len(placed_ids), meds, skipped


def admission_orders_pending(db, aids):
    """{admission id: [admission orders still to be executed by the nurse]}."""
    out = {}
    if aids:
        for o in db.execute(f"""SELECT o.*, a.id AS admission_id, u.full_name AS by_name FROM admissions a
                                JOIN admission_request_orders o ON o.request_id = a.request_id AND o.status = 'Pending'
                                LEFT JOIN users u ON u.id = o.created_by
                                WHERE a.id IN ({','.join('?' * len(aids))}) ORDER BY o.kind DESC, o.id""", list(aids)):
            out.setdefault(o["admission_id"], []).append(o)
    return out


def mark_arrived(aid):
    """Nursing: the patient arrived in the bed. Returns where to go next (the admission orders pop up)."""
    db = get_db()
    a = get_admission(aid)
    if a["status"] not in CURRENT:
        flash("The patient is not admitted.", "error")
    elif a["arrived_at"]:
        flash(f"{a['patient_name']} already arrived in the bed.", "error")
    else:
        db.execute("UPDATE admissions SET arrived_at = ?, arrived_by = ? WHERE id = ?", (now(), g.user["id"], aid))
        audit("arrived", "admission", aid)
        db.commit()
        flash(f"{a['patient_name']} arrived in bed {a['bed_no']}.", "success")
        if admission_orders_pending(db, [aid]):
            return url_for("nursing.index", view="ip", orders=aid)
    return url_for("nursing.index", view="ip")


def execute_admission_orders(aid, ids):
    """Nursing: execute the chosen admission orders of an arrived patient."""
    from ..encounters import get_encounter
    db = get_db()
    a = get_admission(aid)
    e = get_encounter(a["encounter_id"])
    ok, msg = can_order(db, e)
    pending = {o["id"] for o in admission_orders_pending(db, [aid]).get(aid, [])}
    ids = [i for i in ids if i in pending]
    if not a["arrived_at"]:
        flash("Mark the patient arrived in the bed first.", "error")
    elif not ok:
        flash(msg, "error")
    elif not ids:
        flash("Choose the admission orders to mark executed.", "error")
        return url_for("nursing.index", view="ip", orders=aid) if pending else url_for("nursing.index", view="ip")
    else:
        n_svc, n_med, skipped = apply_request_orders(db, a["request_id"], e, ids)
        audit("execute_orders", "admission", aid)
        db.commit()
        parts = ([f"{n_svc} service{'s' if n_svc != 1 else ''} placed (lab samples to collection, imaging to "
                  "acknowledge)"] if n_svc else []) +                 ([f"{n_med} medicine{'s' if n_med != 1 else ''} to the Inpatient Pharmacy panel"] if n_med else [])
        if parts:
            flash("Admission orders executed: " + ", ".join(parts) + ".", "success")
        if skipped:
            flash("Not placed (no longer available): " + ", ".join(skipped) + ".", "error")
    return url_for("nursing.index", view="ip")


@ipemr.route("/request/<int:rid>/cancel", methods=("POST",))
@requires("emr_patients", "consult")
def cancel_request_emr(rid):
    db = get_db()
    r = db.execute("SELECT * FROM admission_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    _cancel_request(db, r)
    return _chart_back(r["patient_id"], request.form.get("eid", type=int) or r["encounter_id"])


def _cancel_request(db, r):
    reason = request.form.get("reason", "").strip()[:200]
    if r["status"] != "Requested":
        flash("This request is no longer waiting.", "error")
    elif not reason:
        flash("Enter the reason for cancelling the request.", "error")
    else:
        db.execute("UPDATE admission_requests SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, r["id"]))
        audit("cancel", "admission_request", r["id"])
        db.commit()
        flash("Admission request cancelled.", "success")


def _advise(db, a, back):
    dtype = request.form.get("discharge_type")
    note = request.form.get("discharge_note", "").strip()[:500] or None
    if a["status"] != "Admitted":
        flash("Discharge is already advised." if a["status"] == "Discharge advised" else "The patient is not admitted.", "error")
    elif dtype not in DISCHARGE_TYPES:
        flash("Choose the discharge type.", "error")
    else:
        db.execute("""UPDATE admissions SET status = 'Discharge advised', advised_at = ?, advised_by = ?, discharge_type = ?,
                      discharge_note = ? WHERE id = ?""", (now(), g.user["id"], dtype, note, a["id"]))
        audit("advise_discharge", "admission", a["id"])
        from .summary import ensure_draft
        ensure_draft(db, a)  # the doctor's discharge summary, pre-filled from the chart
        db.commit()
        flash(f"Discharge advised for {a['patient_name']}: IP Billing can prepare the final bill; "
              "the discharge summary draft is ready to complete.", "success")
    return redirect(back)


def _withdraw(db, a, back):
    if a["status"] != "Discharge advised":
        flash("Discharge is not advised.", "error")
    elif a["final_at"]:
        flash("The final bill is prepared: IP Billing must reopen it before discharge advice is withdrawn.", "error")
    else:
        db.execute("""UPDATE admissions SET status = 'Admitted', advised_at = NULL, advised_by = NULL, discharge_type = NULL,
                      discharge_note = NULL WHERE id = ?""", (a["id"],))
        audit("withdraw_discharge", "admission", a["id"])
        db.commit()
        flash("Discharge advice withdrawn: the patient stays admitted.", "success")
    return redirect(back)


@ipemr.route("/admission/<int:aid>/advise", methods=("POST",))
@requires("emr_patients", "consult")
def advise_emr(aid):
    from ..encounters import get_encounter
    a = get_admission(aid)
    get_encounter(a["encounter_id"])  # a doctor only for their own patients
    return _advise(get_db(), a, url_for("emr.chart", pid=a["patient_id"], eid=a["encounter_id"]))


@ipemr.route("/admission/<int:aid>/withdraw", methods=("POST",))
@requires("emr_patients", "consult")
def withdraw_emr(aid):
    from ..encounters import get_encounter
    a = get_admission(aid)
    get_encounter(a["encounter_id"])
    return _withdraw(get_db(), a, url_for("emr.chart", pid=a["patient_id"], eid=a["encounter_id"]))


def emr_inpatients():
    """EMR → Patient List → IP patients: the doctor's admitted patients."""
    from ..emr import scoped_doctor
    from ..nursing import latest_vitals
    db = get_db()
    doctor_id = scoped_doctor()
    where, params = "", []
    if doctor_id:
        where, params = "AND e.doctor_id = ?", [doctor_id]
    rows = inpatients(db, where, params)
    return render_template("ip/emr_list.html", rows=rows, doctor_id=doctor_id, doctors=doctors(db), days=stay_days,
                           vit=latest_vitals(db, [r["encounter_id"] for r in rows]), op_count=None)


def nursing_inpatients(endpoint, title):
    """Nursing → IP patients of the chosen nursing station (kept for the session)."""
    from ..nursing import latest_vitals
    from ..clinical_notes import encounter_note_counts
    from .transfers import open_requests, ward_context
    db = get_db()
    if request.args.get("station_id"):
        sid = request.args.get("station_id", type=int)
        if db.execute("SELECT 1 FROM ip_stations WHERE id = ? AND active = 1", (sid,)).fetchone():
            session["nursing_station"] = sid
        else:
            session.pop("nursing_station", None)
    sid = session.get("nursing_station")
    station = db.execute("SELECT * FROM ip_stations WHERE id = ? AND active = 1", (sid,)).fetchone() if sid else None
    rows = inpatients(db, "AND sn.id = ?", [station["id"]]) if station else []
    from ..nursing_shift import assignments
    assigned = assignments(db, [r["id"] for r in rows])
    rows = sorted(rows, key=lambda r: assigned.get(r["id"]) is None or assigned[r["id"]]["nurse_id"] != g.user["id"])
    counts = {s["id"]: n for s, n in ((s, len(inpatients(db, "AND sn.id = ?", [s["id"]]))) for s in stations(db))}
    return render_template("ip/nursing_list.html", rows=rows, station=station, stations=stations(db), counts=counts,
                           endpoint=endpoint, title=title, days=stay_days,
                           vit=latest_vitals(db, [r["encounter_id"] for r in rows]),
                           adm_orders=admission_orders_pending(db, [r["id"] for r in rows]),
                           open_orders=request.args.get("orders", type=int),
                           transfer_reqs=open_requests(db, [r["id"] for r in rows]), **ward_context(db),
                           assigned=assigned,
                           notes=encounter_note_counts(db, [r["encounter_id"] for r in rows]))
