"""ADT pages (blueprint `adt`, /adt): requests, admit, inpatients, admission slip and wristband, transfer,
change of doctor, discharge, cancel, bed board, dashboard and daily census."""
from datetime import date, datetime, timedelta

from flask import abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..hl7 import emit as hl7_emit
from ..master import departments_here
from ..modules import require, requires

from . import (ADM_TYPES, BED_ORDER, BED_SQL, CURRENT, DISCHARGE_TYPES, LOC_COLS, REQ_SQL, _flash_errors, adt,
               beds_for, gender_note, gender_problem,
               available_beds, bed_label, bed_state, categories, census, current_admission, departments, doctors,
               get_admission, inpatients, loc_join, money, now, open_account, open_cleaning, order_counts, TRANSFER_TYPES,
               extra_stays, new_stay,
               pending_request, request_orders_of, stations, stay_days, stays)
from .emr import _advise, _cancel_request, _withdraw
from .transfers import close_open as close_transfer_request, waiting_count  # noqa: E402
from .summary import get_summary, verified as summary_verified
from ..nursing_shift import end_assignments as end_nurse_assignments  # noqa: E402


# ---------------- ADT ----------------


@adt.route("/requests")
@requires("adt_requests", "view")
def requests():
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in ("waiting", "done") else "waiting"
    if tab == "waiting":
        rows = db.execute(f"""{REQ_SQL} WHERE r.status = 'Requested' AND p.deleted = 0
                              ORDER BY CASE r.priority WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                              r.expected_date, r.requested_at""").fetchall()
    else:
        rows = db.execute(f"""{REQ_SQL} WHERE r.status != 'Requested' AND p.deleted = 0
                              ORDER BY r.requested_at DESC LIMIT 100""").fetchall()
    free = {}
    for b in available_beds(db):
        free[b["category_id"]] = free.get(b["category_id"], 0) + 1
    return render_template("ip/requests.html", rows=rows, tab=tab, free=free, cats=categories(db),
                           counts=order_counts(db, [r["id"] for r in rows]),
                           waiting=db.execute("SELECT COUNT(*) FROM admission_requests WHERE status = 'Requested'").fetchone()[0])


@adt.route("/requests/<int:rid>/acknowledge", methods=("POST",))
@requires("adt_requests", "acknowledge")
def acknowledge_request(rid):
    from ..er import acknowledge
    db = get_db()
    r = db.execute("SELECT * FROM admission_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    acknowledge(db, rid)
    audit("acknowledge", "admission_request", rid)
    db.commit()
    flash("Request acknowledged: the ER sees that ADT is arranging the bed.", "success")
    return redirect(url_for("adt.requests"))


@adt.route("/requests/<int:rid>/cancel", methods=("POST",))
@requires("adt_requests", "cancel")
def cancel_request(rid):
    db = get_db()
    r = db.execute("SELECT * FROM admission_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    _cancel_request(db, r)
    return redirect(url_for("adt.requests"))


@adt.route("/admit", methods=("GET", "POST"))
@requires("adt_requests", "create")
def admit():
    from ..encounters import next_encounter_no, patient_insurance
    from ..billing import new_bill, recalc
    from ..fields import lookups
    db = get_db()
    rid = request.values.get("request_id", type=int)
    req = db.execute(f"{REQ_SQL} WHERE r.id = ?", (rid,)).fetchone() if rid else None
    if rid and (req is None or req["status"] != "Requested"):
        flash("This admission request is no longer waiting.", "error")
        return redirect(url_for("adt.requests"))
    pid = req["patient_id"] if req else request.values.get("pid", type=int)
    if req is None and pid:  # admitted directly: a waiting request of the patient is taken up with its orders
        waiting = pending_request(db, pid)
        if waiting:
            rid = waiting["id"]
            req = db.execute(f"{REQ_SQL} WHERE r.id = ?", (rid,)).fetchone()
    patient = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None
    if pid and patient is None:
        abort(404)
    lk = lookups()
    form = {"doctor_id": req["doctor_id"] if req else None, "department_id": req["department_id"] if req else None,
            "admission_type": "Emergency" if req and req["priority"] == "Emergency" else "Planned",
            "reason": req["reason"] if req else "", "payer_type": "Self pay", "category_id": req["category_id"] if req else None,
            "mode": "Cash"}
    ins = patient_insurance(db, pid) if patient else []
    if ins:
        form.update(payer_type="Insurance", insurance_id=ins[0]["id"])
    if patient is not None and current_admission(db, pid):
        a = current_admission(db, pid)
        flash(f"{patient['full_name']} is already admitted ({a['encounter_no']}, {a['ward']} {a['bed_no']}).", "error")
        return redirect(url_for("adt.view", aid=a["id"]))
    if request.method == "POST" and patient is not None:
        f = request.form
        form = f.to_dict()
        d = {"doctor_id": f.get("doctor_id", type=int), "department_id": f.get("department_id", type=int),
             "admission_type": f.get("admission_type"), "reason": f.get("reason", "").strip()[:300],
             "payer_type": f.get("payer_type"), "insurance_id": f.get("insurance_id", type=int),
             "bed_id": f.get("bed_id", type=int)}
        deposit = money(f.get("deposit")) or 0
        mode = f.get("mode")
        errors = []
        doc = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (d["doctor_id"],)).fetchone()
        if doc is None:
            errors.append("Choose the attending doctor.")
        if d["admission_type"] not in ADM_TYPES:
            errors.append("Choose the admission type.")
        if not d["reason"]:
            errors.append("Enter the reason for admission.")
        if d["payer_type"] not in lk["payer_type"]:
            errors.append("Choose the payer.")
        elif d["payer_type"] == "Insurance" and not any(i["id"] == d["insurance_id"] for i in ins):
            errors.append("Choose the patient's valid insurance.")
        if d["payer_type"] != "Insurance":
            d["insurance_id"] = None
        else:
            from ..contracts import admission_problem
            if admission_problem(db, pid, d["insurance_id"], d["admission_type"]):
                errors.append(admission_problem(db, pid, d["insurance_id"], d["admission_type"]))
        bed = db.execute(f"{BED_SQL} WHERE b.id = ?", (d["bed_id"],)).fetchone() if d["bed_id"] else None
        if bed is None or bed_state(bed) != "Available":
            errors.append("Choose an available bed (it may have been taken meanwhile).")
        elif gender_problem(db, bed, patient["gender"]):
            errors.append(gender_problem(db, bed, patient["gender"]))
        elif bed["deposit_required"] and d["payer_type"] == "Self pay" and deposit < bed["deposit_amount"] - 0.005:
            errors.append(f"{bed['category']} needs a deposit of at least {bed['deposit_amount']:.2f} for self-pay patients.")
        from ..identity import licence_problem
        if d.get("doctor_id") and licence_problem(db, d["doctor_id"]):
            errors.append(licence_problem(db, d["doctor_id"]))
        if deposit < 0:
            errors.append("The deposit can't be negative.")
        elif deposit and mode not in lk["payment_mode"]:
            errors.append("Choose the payment mode of the deposit.")
        if not _flash_errors(errors):
            at = now()
            eid = db.execute("""INSERT INTO encounters (encounter_no, encounter_type, patient_id, doctor_id, department_id,
                                    visit_type, payer_type, insurance_id, chief_complaint, encounter_at, created_by)
                                VALUES (?, 'IP', ?, ?, ?, 'New', ?, ?, ?, ?, ?)""",
                             (next_encounter_no(db, "IP"), pid, d["doctor_id"], d["department_id"] or doc["department_id"],
                              d["payer_type"], d["insurance_id"], d["reason"], at, g.user["id"])).lastrowid
            e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
            bill_id = new_bill(db, pid, e, "IP")
            aid = db.execute("""INSERT INTO admissions (encounter_id, patient_id, request_id, bill_id, admission_type, reason,
                                    admitted_at, admitted_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (eid, pid, rid, bill_id, d["admission_type"], d["reason"], at, g.user["id"])).lastrowid
            db.execute("""INSERT INTO bed_stays (admission_id, bed_id, category, charge_basis, rate, min_hours, from_at, reason,
                              created_by) VALUES (?, ?, ?, ?, ?, ?, ?, 'Admission', ?)""",
                       (aid, bed["id"], bed["category"], bed["charge_basis"], bed["rate"], bed["min_hours"], at, g.user["id"]))
            if deposit:
                db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)",
                           (bill_id, deposit, mode, ("Deposit " + f.get("reference", "").strip())[:100], g.user["id"]))
            recalc(db, bill_id)
            waiting = 0
            if rid:
                db.execute("UPDATE admission_requests SET status = 'Admitted', admission_id = ? WHERE id = ?", (aid, rid))
                waiting = len(request_orders_of(db, rid))
                from ..er import acknowledge, admitted_from_request, transfer_charges
                acknowledge(db, rid)  # admitting means ADT has seen it
                er = admitted_from_request(db, rid)
                if er is not None:
                    posted, moved, kept = transfer_charges(db, {"bill_id": bill_id}, er["id"])
                    if posted or moved or kept:
                        flash(f"ER charges brought to the IP account: {moved} bill{'s' if moved != 1 else ''} moved, "
                              f"{posted} unbilled service{'s' if posted != 1 else ''} posted"
                              + (f"; {kept} paid / discounted ER bill{'s' if kept != 1 else ''} kept as issued." if kept
                                 else "."), "success")
            if d["payer_type"] == "Insurance":
                from ..contracts import after_admission
                note = after_admission(db, aid, pid, d["insurance_id"], d["admission_type"], g.user["id"])
                if note:
                    flash(note, "info")
            from ..dietary import apply_request_diet
            diet_note = apply_request_diet(db, aid, rid, g.user["id"])  # the diet from the admission orders
            if diet_note:
                flash(diet_note, "info")
            audit("create", "admission", aid)
            hl7_emit(db, "A01", admission_id=aid)
            db.commit()
            note = gender_note(db, bed, patient["gender"])
            if note:
                flash(f"Note: {note} Move the patient when a bed in a same-gender room is free.", "warning")
            flash(f"{patient['full_name']} admitted: {e['encounter_no']}, {bed_label(bed)}" +
                  (f", deposit {deposit:.2f} received." if deposit else "."), "success")
            if waiting:
                flash(f"{waiting} admission order{'s' if waiting != 1 else ''} wait for the ward nurse: they are executed "
                      "when the patient arrives in the bed.", "success")
            return redirect(url_for("adt.view", aid=aid))
    patients = []
    q = request.args.get("q", "").strip()
    if patient is None and q:
        patients = db.execute("""SELECT * FROM patients WHERE deleted = 0 AND (mrn LIKE ? OR full_name LIKE ? OR phone LIKE ?)
                                 ORDER BY full_name LIMIT 30""", [f"%{q}%"] * 3).fetchall()
    return render_template("ip/admit.html", req=req, patient=patient, patients=patients, q=q, form=form, ins=ins,
                           adm_orders=request_orders_of(db, rid) if rid else [],
                           beds=beds_for(db, available_beds(db), patient["gender"] if patient else None),
                           doctors=doctors(db), departments=departments_here(db, form.get("department_id")),
                           adm_types=ADM_TYPES, payers=lk["payer_type"], modes=lk["payment_mode"], cats=categories(db))


@adt.route("/inpatients", endpoint="inpatients")
@requires("adt_inpatients", "view")
def inpatients_view():
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in ("current", "discharged") else "current"
    station_id = request.args.get("station_id", type=int)
    q = request.args.get("q", "").strip()
    where, params = [], []
    if station_id:
        where.append("AND sn.id = ?")
        params.append(station_id)
    if q:
        where.append("AND (p.full_name LIKE ? OR p.mrn LIKE ? OR e.encounter_no LIKE ?)")
        params += [f"%{q}%"] * 3
    if tab == "current":
        rows = inpatients(db, " ".join(where), params)
    else:
        rows = inpatients(db, " ".join(where) + " AND a.discharged_at >= datetime('now', 'localtime', '-30 days')", params,
                          statuses=("Discharged",))
    return render_template("ip/inpatients.html", rows=rows, tab=tab, station_id=station_id, q=q, stations=stations(db),
                           days=stay_days)


@adt.route("/admission/<int:aid>")
@requires("adt_inpatients", "view")
def view(aid):
    db = get_db()
    a = get_admission(aid)
    from .transfers import matching_first, open_request
    tr = open_request(db, aid)
    beds, matching = matching_first(available_beds(db) if a["status"] in CURRENT else [], tr)
    beds = beds_for(db, beds, a["gender"], a["id"])
    return render_template("ip/admission.html", a=a, stays=stays(db, aid), acct=open_account(db, a), days=stay_days(a),
                           beds=beds, matching=matching, treq=tr, open_transfer=request.args.get("tr", type=int),
                           extras=extra_stays(db, aid), transfer_types=TRANSFER_TYPES, dsummary=get_summary(db, aid),
                           doctors=doctors(db),
                           discharge_types=DISCHARGE_TYPES, req=db.execute(f"{REQ_SQL} WHERE r.id = ?",
                                                                            (a["request_id"],)).fetchone() if a["request_id"] else None)


def _print_context(db, aid):
    """What the admission slip and the patient band show."""
    from ..allergies import describe, patient_allergies
    a = get_admission(aid)
    p = db.execute("SELECT * FROM patients WHERE id = ?", (a["patient_id"],)).fetchone()
    ins = db.execute("SELECT * FROM patient_insurance WHERE id = ?", (a["insurance_id"],)).fetchone() if a["insurance_id"] else None
    deposit = db.execute("""SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ? AND reference LIKE 'Deposit%'""",
                         (a["bill_id"],)).fetchone()[0] if a["bill_id"] else 0
    first = db.execute(f"""SELECT st.*, b.bed_no, {LOC_COLS}, s.name AS station FROM bed_stays st
                           JOIN ip_beds b ON b.id = st.bed_id {loc_join()} WHERE st.admission_id = ? ORDER BY st.id""",
                       (aid,)).fetchone()
    by = db.execute("SELECT full_name FROM users WHERE id = ?", (a["admitted_by"],)).fetchone()
    al = patient_allergies(db, a["patient_id"])
    allergies = [describe(x) for x in al]
    return {"a": a, "p": p, "ins": ins, "deposit": deposit, "first": first, "admitted_by": by["full_name"] if by else "",
            "allergy_list": allergies, "allergy_names": [x["allergen"] for x in al], "nka": p["allergy_status"] == "NKA",
            "req": db.execute(f"{REQ_SQL} WHERE r.id = ?", (a["request_id"],)).fetchone() if a["request_id"] else None}


@adt.route("/admission/<int:aid>/slip")
@requires("adt_inpatients", "print")
def admission_slip(aid):
    db = get_db()
    ctx = _print_context(db, aid)
    audit("print_slip", "admission", aid)
    db.commit()
    return render_template("ip/slip_print.html", **ctx)


@adt.route("/admission/<int:aid>/band")
@requires("adt_inpatients", "print")
def patient_band(aid):
    """Patient identification wristband (adult or infant size), with the MRN as a barcode."""
    from ..barcode import code128_svg
    db = get_db()
    ctx = _print_context(db, aid)
    size = "infant" if request.args.get("size") == "infant" else "adult"
    copies = max(1, min(request.args.get("copies", 1, type=int), 4))
    audit("print_band", "admission", aid)
    db.commit()
    return render_template("ip/band_print.html", size=size, copies=copies,
                           barcode=code128_svg(ctx["p"]["mrn"], height=34 if size == "adult" else 26,
                                               module=1.0 if size == "adult" else 0.8), **ctx)


def _back(aid):
    return redirect(url_for("adt.view", aid=aid))


@adt.route("/admission/<int:aid>/transfer", methods=("POST",))
@requires("adt_inpatients", "edit")
def transfer(aid):
    db = get_db()
    a = get_admission(aid)
    bed = db.execute(f"{BED_SQL} WHERE b.id = ?", (request.form.get("bed_id", type=int),)).fetchone()
    reason = request.form.get("reason", "").strip()[:200]
    ttype = request.form.get("transfer_type") or "Permanent"
    extras = extra_stays(db, aid)
    temp = next((x for x in extras if x["transfer_type"] == "Temporary"), None)
    held = next((x for x in extras if x["transfer_type"] == "Held"), None)
    if a["status"] not in CURRENT:
        flash("The patient is not admitted.", "error")
    elif a["final_at"]:
        flash("The final bill is prepared: IP Billing must reopen it before a transfer.", "error")
    elif ttype not in TRANSFER_TYPES:
        flash("Choose the transfer type.", "error")
    elif temp:
        flash(f"The patient is on a temporary transfer to {temp['bed_no']}: return them first.", "error")
    elif held and ttype != "Permanent":
        flash(f"{held['bed_no']} is already held: return to it or release it first.", "error")
    elif bed is None or bed_state(bed) != "Available":
        flash("Choose an available bed.", "error")
    elif gender_problem(db, bed, a["gender"], aid):
        flash(gender_problem(db, bed, a["gender"], aid), "error")
    elif not reason:
        flash("Enter the reason for the transfer.", "error")
    else:
        at = now()
        if ttype == "Temporary":  # the patient keeps (and is charged for) their own bed
            sid = new_stay(db, aid, bed, at, "Temporary: " + reason, "Temporary")
            msg = (f"{a['patient_name']} temporarily in {bed_label(bed)}; {bed_label(a)} stays theirs (and is charged) "
                   "until they return.")
        else:
            cur = db.execute("SELECT * FROM bed_stays WHERE id = ?", (a["stay_id"],)).fetchone()
            db.execute("UPDATE bed_stays SET to_at = ? WHERE id = ?", (at, cur["id"]))
            if ttype == "Hold":  # the old bed is kept for the patient and charged beside the new one
                new_stay(db, aid, cur, at, "Held during transfer to " + bed["bed_no"], "Held")
                msg = f"{a['patient_name']} transferred from {bed_label(a)} to {bed_label(bed)}; {a['bed_no']} is held (charged)."
            else:
                open_cleaning(db, a["bed_id"], aid, "Transfer")
                msg = (f"{a['patient_name']} transferred from {bed_label(a)} to {bed_label(bed)}; {a['bed_no']} goes to "
                       "housekeeping for cleaning.")
            sid = new_stay(db, aid, bed, at, "Transfer: " + reason, ttype)
        note = gender_note(db, bed, a["gender"], aid)
        if note:
            flash(f"Note: {note} Move the patient when a bed in a same-gender room is free.", "warning")
        asked = close_transfer_request(db, aid, "Done", stay_id=sid)
        audit("transfer", "admission", aid)
        hl7_emit(db, "A02", admission_id=aid)
        db.commit()
        flash(msg + (" The transfer request from the ward is done." if asked else ""), "success")
    return _back(aid)


@adt.route("/admission/<int:aid>/return", methods=("POST",))
@requires("adt_inpatients", "edit")
def return_bed(aid):
    """End a Temporary transfer (back to the own bed), or a Hold (back to the held bed)."""
    db = get_db()
    a = get_admission(aid)
    extras = extra_stays(db, aid)
    temp = next((x for x in extras if x["transfer_type"] == "Temporary"), None)
    held = next((x for x in extras if x["transfer_type"] == "Held"), None)
    at = now()
    if a["status"] not in CURRENT or not (temp or held):
        flash("There is no temporary or held bed to return to.", "error")
        return _back(aid)
    if temp:
        db.execute("UPDATE bed_stays SET to_at = ? WHERE id = ?", (at, temp["id"]))
        open_cleaning(db, temp["bed_id"], aid, "Transfer")
        msg = f"{a['patient_name']} back in {bed_label(a)}; {temp['bed_no']} goes to housekeeping for cleaning."
    else:
        db.execute("UPDATE bed_stays SET to_at = ? WHERE id IN (?, ?)", (at, a["stay_id"], held["id"]))
        open_cleaning(db, a["bed_id"], aid, "Transfer")
        new_stay(db, aid, held, at, "Returned to the held bed", "Return")
        msg = f"{a['patient_name']} back in {bed_label(held)}; {a['bed_no']} goes to housekeeping for cleaning."
    audit("return_bed", "admission", aid)
    db.commit()
    flash(msg, "success")
    return _back(aid)


@adt.route("/admission/<int:aid>/release-hold", methods=("POST",))
@requires("adt_inpatients", "edit")
def release_hold(aid):
    """The patient won't go back: the held bed stops being charged and goes to housekeeping."""
    db = get_db()
    a = get_admission(aid)
    held = next((x for x in extra_stays(db, aid) if x["transfer_type"] == "Held"), None)
    if held is None:
        flash("No bed is held for this patient.", "error")
    else:
        db.execute("UPDATE bed_stays SET to_at = ? WHERE id = ?", (now(), held["id"]))
        open_cleaning(db, held["bed_id"], aid, "Transfer")
        audit("release_hold", "admission", aid)
        db.commit()
        flash(f"{held['bed_no']} released (no longer charged); it goes to housekeeping for cleaning.", "success")
    return _back(aid)


@adt.route("/admission/<int:aid>/doctor", methods=("POST",))
@requires("adt_inpatients", "edit")
def change_doctor(aid):
    db = get_db()
    a = get_admission(aid)
    did = request.form.get("doctor_id", type=int)
    if a["status"] not in CURRENT:
        flash("The patient is not admitted.", "error")
    elif not db.execute("SELECT 1 FROM doctors WHERE id = ? AND active = 1", (did,)).fetchone():
        flash("Choose the doctor.", "error")
    elif did != a["doctor_id"]:
        db.execute("UPDATE encounters SET doctor_id = ? WHERE id = ?", (did, a["encounter_id"]))
        audit("change_doctor", "admission", aid)
        db.commit()
        flash("Attending doctor changed.", "success")
    return _back(aid)


@adt.route("/admission/<int:aid>/advise", methods=("POST",))
@requires("adt_inpatients", "discharge")
def advise(aid):
    return _advise(get_db(), get_admission(aid), url_for("adt.view", aid=aid))


@adt.route("/admission/<int:aid>/withdraw", methods=("POST",))
@requires("adt_inpatients", "discharge")
def withdraw(aid):
    return _withdraw(get_db(), get_admission(aid), url_for("adt.view", aid=aid))


@adt.route("/admission/<int:aid>/discharge", methods=("POST",))
@requires("adt_inpatients", "discharge")
def discharge(aid):
    db = get_db()
    a = get_admission(aid)
    if a["status"] != "Discharge advised":
        flash("Discharge must be advised first.", "error")
    elif not a["cleared_at"]:
        flash("Billing clearance is pending: IP Billing must prepare the final bill and clear the account.", "error")
    elif not summary_verified(db, aid):
        flash("The discharge summary is not verified yet: the doctor completes and verifies it from the IP chart.", "error")
    else:
        at = now()
        for x in extra_stays(db, aid):  # a held or temporary bed is left too
            open_cleaning(db, x["bed_id"], aid, "Discharge")
        db.execute("UPDATE bed_stays SET to_at = ? WHERE admission_id = ? AND to_at IS NULL", (at, aid))
        open_cleaning(db, a["bed_id"], aid, "Discharge")
        close_transfer_request(db, aid, "Cancelled", "Patient discharged")
        end_nurse_assignments(db, aid, "Discharged")
        db.execute("UPDATE admissions SET status = 'Discharged', discharged_at = ?, discharged_by = ? WHERE id = ?",
                   (at, g.user["id"], aid))
        db.execute("UPDATE encounters SET status = 'Closed', closed_at = ? WHERE id = ?", (at, a["encounter_id"]))
        audit("discharge", "admission", aid)
        hl7_emit(db, "A03", admission_id=aid)
        amb_req_no = None
        dtype = a["discharge_type"] or ""
        if dtype == "Referred to another hospital":
            from ..ambulance import create_request_from_source
            _rid, amb_req_no = create_request_from_source(
                db, source="IP transfer", patient_id=a["patient_id"], encounter_id=a["encounter_id"],
                admission_id=aid, from_location=bed_label(a), to_location=a.get("discharge_note") or "Another hospital",
                urgency="Urgent", level_needed="BLS", note=f"IP transfer out: {a.get('discharge_note') or ''}")
        elif request.form.get("home_transport"):
            from ..ambulance import create_request_from_source
            _rid, amb_req_no = create_request_from_source(
                db, source="Inpatient discharge", patient_id=a["patient_id"], encounter_id=a["encounter_id"],
                admission_id=aid, from_location=bed_label(a), to_location=request.form.get("transport_to") or "Home",
                urgency="Routine", level_needed="BLS", note="Home transport after discharge")
        db.commit()
        msg = f"{a['patient_name']} discharged; {bed_label(a)} goes to housekeeping for cleaning."
        if amb_req_no:
            msg += f" Transport request {amb_req_no} created."
        flash(msg, "success")
    return _back(aid)


@adt.route("/admission/<int:aid>/cancel", methods=("POST",))
@requires("adt_inpatients", "cancel")
def cancel_admission(aid):
    from ..billing import recalc
    db = get_db()
    a = get_admission(aid)
    reason = request.form.get("reason", "").strip()[:200]
    acct = open_account(db, a)
    started = db.execute("""SELECT 1 FROM service_orders WHERE encounter_id = ? AND status != 'Cancelled'""",
                         (a["encounter_id"],)).fetchone()
    if a["status"] not in CURRENT:
        flash("Only a current admission can be cancelled.", "error")
    elif not reason:
        flash("Enter the reason (admitted in error).", "error")
    elif started or [i for i in acct["services"] if not i["er_encounter_id"]] or acct["others"]:
        flash("Services or other invoices are already charged: discharge the patient instead.", "error")
    elif acct["paid"] > 0.005:
        flash(f"Refund the deposit ({acct['paid']:.2f}) in IP Billing first.", "error")
    else:
        at = now()
        for x in extra_stays(db, aid):
            open_cleaning(db, x["bed_id"], aid, "Cancelled admission")
        db.execute("UPDATE bed_stays SET to_at = ? WHERE admission_id = ? AND to_at IS NULL", (at, aid))
        if a["arrived_at"]:  # the patient was in the bed: it is cleaned first; never arrived: free at once
            open_cleaning(db, a["bed_id"], aid, "Cancelled admission")
        close_transfer_request(db, aid, "Cancelled", "Admission cancelled")
        end_nurse_assignments(db, aid, "Cancelled")
        db.execute("UPDATE admissions SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, aid))
        db.execute("UPDATE encounters SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, a["encounter_id"]))
        db.execute("UPDATE bills SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, a["bill_id"]))
        recalc(db, a["bill_id"])
        from ..er import admission_cancelled
        admission_cancelled(db, a)
        if a["request_id"]:
            db.execute("UPDATE admission_requests SET status = 'Requested', admission_id = NULL WHERE id = ?", (a["request_id"],))
        audit("cancel", "admission", aid)
        hl7_emit(db, "A11", admission_id=aid)
        db.commit()
        flash(f"Admission {a['encounter_no']} cancelled; the bed " +
              ("goes to housekeeping for cleaning" if a["arrived_at"] else "is free") +
              (" and the request is back in the waiting list." if a["request_id"] else "."), "success")
    return _back(aid)


@adt.route("/beds", endpoint="beds")
@requires("adt_beds", "view")
def beds_board():
    db = get_db()
    station_id = request.args.get("station_id", type=int)
    where, params = "WHERE b.active = 1 AND COALESCE(w.active, rm.active) = 1 AND s.active = 1", []
    if station_id:
        where += " AND s.id = ?"
        params.append(station_id)
    rows = db.execute(f"{BED_SQL} {where} ORDER BY {BED_ORDER}", params).fetchall()
    wards_map = {}  # {(building, floor, station): {unit / room label: [beds]}}
    for b in rows:
        wards_map.setdefault((b["building"], b["floor"], b["station"]), {}).setdefault(
            (b["ward"], b["occupancy"]), []).append(b)
    summary = {}
    for b in rows:
        summary[bed_state(b)] = summary.get(bed_state(b), 0) + 1
    return render_template("ip/beds.html", wards=wards_map, state=bed_state, stations=stations(db), station_id=station_id,
                           summary=summary, total=len(rows))


@adt.route("/beds/<int:bid>/block", methods=("POST",))
@requires("adt_beds", "edit")
def block_bed(bid):
    db = get_db()
    b = db.execute(f"{BED_SQL} WHERE b.id = ?", (bid,)).fetchone()
    if b is None:
        abort(404)
    reason = request.form.get("reason", "").strip()[:100]
    if request.form.get("unblock"):
        db.execute("UPDATE ip_beds SET blocked_reason = NULL WHERE id = ?", (bid,))
        audit("unblock", "ip_bed", bid)
        db.commit()
        flash(f"Bed {b['bed_no']} is available again.", "success")
    elif b["admission_id"]:
        flash("The bed is occupied.", "error")
    elif not reason:
        flash("Enter why the bed is not available (e.g. Cleaning, Maintenance).", "error")
    else:
        db.execute("UPDATE ip_beds SET blocked_reason = ? WHERE id = ?", (reason, bid))
        audit("block", "ip_bed", bid)
        db.commit()
        flash(f"Bed {b['bed_no']} blocked: {reason}.", "success")
    return redirect(url_for("adt.beds", station_id=request.form.get("station_id") or None))


def _census_day():
    day = request.args.get("date") or date.today().isoformat()
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        day = date.today().isoformat()
    return min(day, date.today().isoformat())


@adt.route("/census")
@requires("adt_census", "view")
def census_view():
    db = get_db()
    day = _census_day()
    rows, events, totals = census(db, day)
    station_id = request.args.get("station_id", type=int)
    if station_id:
        keep = lambda r: r["station_id"] == station_id
        events = {"admissions": [r for r in events["admissions"] if keep(r)],
                  "discharges": [r for r in events["discharges"] if keep(r)],
                  "transfers": [t for t in events["transfers"] if keep(t["from"]) or keep(t["to"])]}
    printing = request.args.get("print") == "1"
    if printing:
        require("adt_census", "print")
        audit("print_census", "ip_census", None)
        db.commit()
    prev_day = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=1)).date().isoformat()
    next_day = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).date().isoformat()
    return render_template("ip/census_print.html" if printing else "ip/census.html", rows=rows, events=events, totals=totals,
                           day=day, is_today=day == date.today().isoformat(), station_id=station_id,
                           stations=stations(db, active_only=False), prev_day=prev_day,
                           next_day=next_day if next_day <= date.today().isoformat() else None, bed_label=bed_label)


@adt.route("/")
@adt.route("/dashboard")
@requires("adt_dashboard", "view")
def dashboard():
    """ADT landing page: beds, today's movement, and what is waiting for ADT."""
    db = get_db()
    today = date.today().isoformat()
    rows, events, totals = census(db, today)
    waiting = db.execute(f"""{REQ_SQL} WHERE r.status = 'Requested' AND p.deleted = 0
                             ORDER BY CASE r.priority WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                             r.expected_date, r.requested_at""").fetchall()
    current = inpatients(db)
    advised = [a for a in current if a["status"] == "Discharge advised"]
    return render_template("ip/dashboard.html", rows=rows, events=events, totals=totals, today=today, waiting=waiting,
                           advised=advised, arriving=[a for a in current if not a["arrived_at"]],
                           to_clear=[a for a in advised if a["final_at"] and not a["cleared_at"]],
                           ready=[a for a in advised if a["cleared_at"]], days=stay_days, bed_label=bed_label,
                           counts=order_counts(db, [r["id"] for r in waiting]), transfers_waiting=waiting_count(db))
