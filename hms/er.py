"""Emergency department: quick registration of patients who can't wait (or can't be identified), the ER tracking
board (open ER visits by triage level and waiting time, bay, doctor) and identifying an unknown patient later.

ER visits are ordinary encounters with encounter_type 'ER' (types whose base is ER, Master → Encounter Types), so
nursing triage / vitals, the EMR chart, orders, pharmacy and admission requests work as for any visit. An unknown
patient gets a normal MRN with `patients.unidentified = 1` and a placeholder name ("Unknown Male ~30") until
*Identify* fills in the real details; merging two records is not built.
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db, next_mrn
from .errors import RuleError
from .modules import requires

bp = Blueprint("er", __name__, url_prefix="/er")

ARRIVAL_MODES = ["Walk-in", "Ambulance", "Police", "Referred", "Other"]
WAIT_WARN_MIN = {1: 0, 2: 10, 3: 30, 4: 60, 5: 120}  # minutes before a triaged patient counts as waiting too long


def er_doctors(db):
    """Active doctors with an ER-based encounter type: [(doctor row, type)]."""
    from .encounter_types import offered
    types = offered(db)
    out = []
    for d in db.execute("SELECT * FROM doctors WHERE active = 1 ORDER BY full_name"):
        t = next((t for t in types.get(d["id"], []) if t["base"] == "ER" and not t["couple"]), None)
        if t:
            out.append((d, t))
    return out


def bays():
    from .fields import lookups
    return lookups()["er_bay"]


def bay_problem(db, bay, eid=None):
    if not bay:
        return None
    if bay not in bays():
        return "Choose a bay from the list (Master → Settings → dropdown list ER bay)."
    taken = db.execute("""SELECT e.encounter_no, p.full_name FROM encounters e JOIN patients p ON p.id = e.patient_id
                          WHERE e.er_bay = ? AND e.status = 'Open' AND e.encounter_type = 'ER' AND e.id != ?""",
                       (bay, eid or -1)).fetchone()
    if taken:
        return f"{bay} is taken by {taken['full_name']} ({taken['encounter_no']}): free it first."
    held = bay_held_by_admitted(db, bay)
    if held:
        return (f"{bay} is held by {held['a']['patient_name']}, admitted to {held['bed']} and not yet in the ward: "
                "the ward nurse marks the arrival.")
    return None


def placeholder_name(gender, age):
    return f"Unknown {gender or 'patient'}" + (f" ~{age}" if age is not None else "")


@bp.route("/quick", methods=("GET", "POST"))
@requires("er_board", "register")
def quick():
    """Register and open an ER visit in one step: name optional (unknown patient), gender, estimated age."""
    from .encounters import create_encounter
    from .fields import lookups
    db = get_db()
    doctors = er_doctors(db)
    form = {"arrival_mode": "Walk-in"}
    if request.method == "POST":
        f = request.form
        form = f.to_dict()
        first, last = f.get("first_name", "").strip()[:60], f.get("last_name", "").strip()[:60]
        gender = f.get("gender") or None
        phone = f.get("phone", "").strip()[:20] or None
        errors = []
        if gender not in lookups()["gender"]:
            errors.append("Choose the gender (as seen, if the patient can't say).")
        age = None
        if (f.get("age") or "").strip():
            age = f.get("age", type=int)
            if age is None or not 0 <= age <= 120:
                errors.append("The estimated age is 0 to 120 years.")
        dob = (f.get("date_of_birth") or "").strip() or None
        if dob:
            try:
                if date.fromisoformat(dob) > date.today():
                    errors.append("The date of birth can't be in the future.")
            except ValueError:
                errors.append("Enter a valid date of birth.")
        if (first or last) and not last:
            errors.append("Enter the last name too, or leave both names empty for an unknown patient.")
        pair = next(((d, t) for d, t in doctors if d["id"] == f.get("doctor_id", type=int)), None)
        if pair is None:
            errors.append("Choose the ER doctor (doctors with an Emergency encounter type).")
        mode = f.get("arrival_mode")
        if mode not in ARRIVAL_MODES:
            errors.append("Choose how the patient arrived.")
        bay = f.get("er_bay") or None
        msg = bay_problem(db, bay)
        if msg:
            errors.append(msg)
        if phone and first and not errors and not f.get("confirm_duplicate"):
            dup = db.execute("""SELECT mrn, full_name FROM patients WHERE phone = ? AND lower(first_name) = lower(?)
                                AND deleted = 0""", (phone, first)).fetchone()
            if dup:
                errors.append(f"{dup['full_name']} ({dup['mrn']}) has this name and mobile: open the visit from the "
                              "registered patient, or tick 'Register anyway'.")
                form["_dup"] = True
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            unknown = not last
            names = {"first_name": first or None, "last_name": last or placeholder_name(gender, age)}
            full = " ".join(x for x in (names["first_name"], names["last_name"]) if x)
            if dob is None and age is not None:  # estimated: 1 July of the year of birth
                dob = date(date.today().year - age, 7, 1).isoformat()
            pid = db.execute("""INSERT INTO patients (mrn, first_name, last_name, full_name, gender, date_of_birth, phone,
                                                      unidentified, estimated_age, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (next_mrn(db), names["first_name"], names["last_name"], full, gender, dob, phone,
                              1 if unknown else 0, 1 if (age is not None and not f.get("date_of_birth")) else 0,
                              g.user["id"])).lastrowid
            audit("create", "patient", pid)
            from .hl7 import emit
            emit(db, "A28", pid)
            d, t = pair
            data = {"doctor_id": d["id"], "payer_type": "Self pay", "insurance_id": None, "referral_source": None,
                    "referred_by": f.get("brought_by", "").strip()[:100] or None,
                    "chief_complaint": f.get("chief_complaint", "").strip()[:500] or None,
                    "encounter_type": "ER", "encounter_type_id": t["id"], "encounter_type_name": t["name"],
                    "visit_type": "New", "department_id": d["department_id"], "clinic_id": d["clinic_id"],
                    "er_bay": bay, "er_arrival_mode": mode}
            eid = create_encounter(db, pid, data)
            db.commit()
            no = db.execute("SELECT encounter_no FROM encounters WHERE id = ?", (eid,)).fetchone()[0]
            flash(f"{full} registered" + (" as an unknown patient" if unknown else "") + f"; ER visit {no} opened."
                  + (" Identify the patient when the details are known." if unknown else ""), "success")
            return redirect(url_for("er.board"))
    return render_template("er/quick.html", form=form, doctors=doctors, genders=lookups()["gender"],
                           modes=ARRIVAL_MODES, bays=bays(), today=date.today().isoformat())


def board_rows(db):
    rows = db.execute("""SELECT e.*, p.full_name, p.mrn, p.gender, p.date_of_birth, p.unidentified, p.estimated_age,
                                d.full_name AS doctor_name,
                                (SELECT v.triage_level FROM vitals v WHERE v.encounter_id = e.id AND v.deleted = 0
                                   AND v.triage_level IS NOT NULL ORDER BY v.recorded_at DESC, v.id DESC LIMIT 1) AS triage,
                                (SELECT MAX(v.recorded_at) FROM vitals v WHERE v.encounter_id = e.id AND v.deleted = 0)
                                   AS last_vitals,
                                (SELECT r.priority FROM admission_requests r WHERE r.encounter_id = e.id
                                   AND r.status = 'Requested') AS adm_request,
                                (SELECT r.acknowledged_at || '|' || COALESCE(u.full_name, '') FROM admission_requests r
                                   LEFT JOIN users u ON u.id = r.acknowledged_by WHERE r.encounter_id = e.id
                                   AND r.status = 'Requested') AS adm_ack,
                                (SELECT r.requested_at FROM admission_requests r WHERE r.encounter_id = e.id
                                   AND r.status = 'Requested') AS adm_requested_at
                         FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
                         WHERE e.encounter_type = 'ER' AND e.status = 'Open' AND p.deleted = 0""").fetchall()
    now = datetime.now()
    out = []
    for r in rows:
        r = dict(r)
        r["waited"] = int((now - datetime.fromisoformat(r["encounter_at"])).total_seconds() // 60)
        if r["adm_requested_at"] and not r["adm_ack"]:
            r["adm_wait"] = int((now - datetime.fromisoformat(r["adm_requested_at"])).total_seconds() // 60)
        r["late"] = r["triage"] is not None and not r["emr_completed_at"] and r["waited"] > WAIT_WARN_MIN[r["triage"]]
        out.append(r)
    # not yet triaged first (they need a nurse now), then by level, then who came first
    out.sort(key=lambda r: (r["triage"] if r["triage"] is not None else 0, r["encounter_at"]))
    return out


@bp.route("/")
@requires("er_board", "view")
def board():
    from .ews import latest_by_encounter
    from .nursing import TRIAGE_LEVELS
    db = get_db()
    rows = board_rows(db)
    counts = {lvl: sum(1 for r in rows if r["triage"] == lvl) for lvl in TRIAGE_LEVELS}
    counts[0] = sum(1 for r in rows if r["triage"] is None)
    today = db.execute("""SELECT COUNT(*) FROM encounters WHERE encounter_type = 'ER' AND status != 'Cancelled'
                          AND date(encounter_at) = date('now', 'localtime')""").fetchone()[0]
    left = db.execute("""SELECT e.id, e.encounter_no, e.er_disposition, e.er_disposition_at, e.er_disposition_note,
                              p.full_name, p.id AS patient_id FROM encounters e JOIN patients p ON p.id = e.patient_id
                       WHERE e.encounter_type = 'ER' AND e.er_disposition IS NOT NULL
                       AND date(e.er_disposition_at) = date('now', 'localtime') ORDER BY e.er_disposition_at DESC""").fetchall()
    return render_template("er/board.html", rows=rows, levels=TRIAGE_LEVELS, counts=counts, today_count=today,
                           bays=bays(), now=datetime.now(), left=left, moving=waiting_to_move(db),
                           active_codes=code_blues(db, active=True), today_codes=code_blues(db, day=date.today().isoformat()),
                           ews=latest_by_encounter(db, [r["id"] for r in rows]))


def _er_encounter(db, eid):
    e = db.execute("SELECT * FROM encounters WHERE id = ? AND encounter_type = 'ER'", (eid,)).fetchone()
    if e is None:
        abort(404)
    return e


@bp.route("/<int:eid>/bay", methods=("POST",))
@requires("er_board", "edit")
def set_bay(eid):
    db = get_db()
    e = _er_encounter(db, eid)
    if e["status"] != "Open":
        raise RuleError("The ER visit is no longer open.", back=url_for("er.board"))
    bay = request.form.get("er_bay") or None
    msg = bay_problem(db, bay, eid)
    if msg:
        raise RuleError(msg, back=url_for("er.board"))
    db.execute("UPDATE encounters SET er_bay = ? WHERE id = ?", (bay, eid))
    audit("bay", "encounter", eid)
    db.commit()
    flash(f"{e['encounter_no']}: " + (f"moved to {bay}." if bay else "bay freed."), "success")
    return redirect(url_for("er.board"))


@bp.route("/patient/<int:pid>/identify", methods=("GET", "POST"))
@requires("er_board", "register")
def identify(pid):
    """Fill in the real details of a patient registered as unknown (the MRN, visits and records stay)."""
    from .fields import lookups
    db = get_db()
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    if not p["unidentified"]:
        flash(f"{p['full_name']} is already identified: edit the details on the patient record.", "error")
        return redirect(url_for("patients.view", pid=pid))
    if request.method == "POST":
        f = request.form
        first, last = f.get("first_name", "").strip()[:60], f.get("last_name", "").strip()[:60]
        gender, phone = f.get("gender"), f.get("phone", "").strip()[:20] or None
        dob = (f.get("date_of_birth") or "").strip() or None
        errors = []
        if not first or not last:
            errors.append("Enter the first and last name.")
        if gender not in lookups()["gender"]:
            errors.append("Choose the gender.")
        if dob:
            try:
                if date.fromisoformat(dob) > date.today():
                    errors.append("The date of birth can't be in the future.")
            except ValueError:
                errors.append("Enter a valid date of birth.")
        doc_type, doc_no = f.get("doc_type") or None, (f.get("doc_value") or "").strip()[:40] or None
        doc_row = id_holder = None
        if doc_type or doc_no:
            from .identity import RULES, check_documents, holder_of, normalise
            if doc_type not in lookups()["document_type"] or not doc_no:
                errors.append("Choose the document type and enter its number (or leave both empty).")
            else:
                doc_row = {"doc_type": doc_type, "doc_value": doc_no}
                errs, confirms, _w = check_documents(db, [doc_row], pid)
                id_holder = holder_of(db, doc_type, normalise(doc_no), pid)
                errors += errs
                if confirms and not f.get("confirm_duplicate"):
                    errors += [c + " Tick 'Same details anyway' if this is a different person." for c in confirms]
        dup = None
        if first and phone:
            dup = db.execute("""SELECT id, mrn, full_name FROM patients WHERE phone = ? AND lower(first_name) = lower(?)
                                AND deleted = 0 AND id != ?""", (phone, first, pid)).fetchone()
        if dup and not f.get("confirm_duplicate"):
            errors.append(f"{dup['full_name']} ({dup['mrn']}) is already registered with this name and mobile: merge "
                          "this record into it, or tick 'Same details anyway' to keep both.")
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("er/identify.html", p=p, form=f.to_dict(), genders=lookups()["gender"], dup=dup,
                                   doc_types=lookups()["document_type"], id_holder=id_holder,
                                   confirm=bool(dup) or (id_holder is not None and doc_type not in RULES))
        cols = {"first_name": first, "last_name": last, "full_name": f"{first} {last}", "gender": gender, "phone": phone,
                "unidentified": 0}
        if dob:
            cols.update(date_of_birth=dob, estimated_age=0)
        db.execute(f"UPDATE patients SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), pid])
        if doc_row:
            db.execute("INSERT INTO patient_documents (patient_id, doc_type, doc_value) VALUES (?, ?, ?)",
                       (pid, doc_row["doc_type"], doc_row["doc_value"]))
        audit("identify", "patient", pid)
        db.commit()
        flash(f"{p['full_name']} identified as {first} {last} (MRN {p['mrn']} kept). Complete the other details on "
              "the patient record.", "success")
        return redirect(request.form.get("back") and url_for("er.board") or url_for("patients.view", pid=pid))
    return render_template("er/identify.html", p=p, form={"gender": p["gender"]}, genders=lookups()["gender"], dup=False,
                           doc_types=lookups()["document_type"], id_holder=None, confirm=False)


# ---------------------------------------------------------------- disposition (how the patient left the ER)

DISPOSITIONS = {  # disposition: what must be given
    "Discharged": "Discharge advice / follow-up",
    "Transferred out": "Hospital transferred to, and why",
    "LAMA": "Risks explained; who signed the LAMA form",
    "Absconded": "When last seen; who was informed (security, police)",
    "Deceased": "Time and cause of death as recorded by the doctor",
}  # "Admitted" is set by ADT when the admission request from this visit is admitted


def pending_request(db, eid):
    return db.execute("SELECT * FROM admission_requests WHERE encounter_id = ? AND status = 'Requested'",
                      (eid,)).fetchone()


def set_disposition(db, e, disposition, note, user_id):
    """Record how the patient left the ER and close the visit (`encounters.close`: the reopen-until-23:59 rule applies)."""
    from .encounters import close
    db.execute("""UPDATE encounters SET er_disposition = ?, er_disposition_note = ?,
                  er_disposition_at = datetime('now', 'localtime'), er_disposition_by = ? WHERE id = ?""",
               (disposition, note, user_id, e["id"]))
    audit(f"disposition:{disposition}", "encounter", e["id"])
    if e["status"] == "Open":
        close(db, e)


def admitted_from_request(db, rid):
    """ADT admitted the request: an open ER visit it came from leaves the ER as Admitted (ADT calls this). Cancelling
    that admission later does not reopen the ER visit (the request goes back to ADT's waiting list)."""
    r = db.execute("""SELECT e.* FROM admission_requests r JOIN encounters e ON e.id = r.encounter_id
                      WHERE r.id = ? AND e.encounter_type = 'ER' AND e.status = 'Open'""", (rid,)).fetchone()
    if r is not None:
        set_disposition(db, r, "Admitted", None, g.user["id"])
    return r


@bp.route("/<int:eid>/disposition", methods=("GET", "POST"))
@requires("er_board", "edit")
def disposition(eid):
    db = get_db()
    e = _er_encounter(db, eid)
    p = db.execute("SELECT * FROM patients WHERE id = ?", (e["patient_id"],)).fetchone()
    req = pending_request(db, eid)
    if request.method == "POST":
        f = request.form
        back = url_for("er.disposition", eid=eid)
        if e["status"] != "Open":
            raise RuleError(f"{e['encounter_no']} is {e['status'].lower()}: its disposition is already recorded.", back=back)
        what = f.get("disposition")
        if what not in DISPOSITIONS:
            raise RuleError("Choose how the patient leaves the ER (admission is done by ADT from the request).", back=back)
        if req is not None:
            raise RuleError("An admission request from this visit is waiting for ADT: cancel it on the chart first, or let "
                            "ADT admit the patient.", back=back)
        note = f.get("note", "").strip()[:500]
        if not note:
            raise RuleError(f"{DISPOSITIONS[what]}: enter it in the note.", back=back)
        set_disposition(db, e, what, note, g.user["id"])
        amb_req_no = None
        if what == "Transferred out":
            from .ambulance import create_request_from_source
            _rid, amb_req_no = create_request_from_source(
                db, source="ER transfer out", patient_id=p["id"], encounter_id=e["id"],
                from_location=f.get("from_location") or (e["er_bay"] and f"ER {e['er_bay']}") or "Emergency",
                to_location=f.get("to_location") or note,
                urgency=f.get("amb_urgency") or "Urgent",
                level_needed=f.get("amb_level") or "BLS",
                mrc_ehala_ref=f.get("mrc_ehala_ref"), lifeline_1937=f.get("lifeline_1937"),
                receiving_physician=f.get("receiving_physician"), consent_by=f.get("consent_by"),
                unstable_reason=f.get("unstable_reason"),
                need_oxygen=bool(f.get("need_oxygen")), need_ventilator=bool(f.get("need_ventilator")),
                need_incubator=bool(f.get("need_incubator")), need_isolation=bool(f.get("need_isolation")),
                note=f"ER transfer out: {note}")
        if what == "Deceased":
            db.execute("UPDATE patients SET patient_status = 'Deceased' WHERE id = ?", (p["id"],))
            audit("deceased", "patient", p["id"])
        db.commit()
        msg = f"{p['full_name']}: {what.lower()}; {e['encounter_no']} closed" + (f", {e['er_bay']} is free." if e["er_bay"] else ".")
        if amb_req_no:
            msg += f" Transport request {amb_req_no} created."
        flash(msg, "success")
        return redirect(url_for("er.board"))
    return render_template("er/disposition.html", e=e, p=p, req=req, dispositions=DISPOSITIONS)


# ---------------------------------------------------------------- ER → IP: acknowledgement, bay hold, charges

def unacknowledged_count():
    """Jinja header badge for ADT: admission requests from ER visits nobody in ADT has acknowledged yet."""
    from .modules import can
    if not g.get("user") or not can("adt_requests"):
        return 0
    return get_db().execute("""SELECT COUNT(*) FROM admission_requests r JOIN encounters e ON e.id = r.encounter_id
                               WHERE r.status = 'Requested' AND r.acknowledged_at IS NULL
                               AND e.encounter_type = 'ER'""").fetchone()[0]


def acknowledge(db, rid):
    """ADT has seen the request (information only: admitting never waits for it)."""
    db.execute("""UPDATE admission_requests SET acknowledged_at = datetime('now', 'localtime'), acknowledged_by = ?
                  WHERE id = ? AND acknowledged_at IS NULL""", (g.user["id"], rid))


def waiting_to_move(db):
    """ER patients admitted whose ward nurse hasn't marked them arrived in the bed: still in their ER bay."""
    from .ipd import ADM_SQL, CURRENT, bed_label
    rows = db.execute(f"""{ADM_SQL} JOIN admission_requests rq ON rq.id = a.request_id
                          JOIN encounters er ON er.id = rq.encounter_id
                          WHERE a.status IN {CURRENT} AND a.arrived_at IS NULL AND er.encounter_type = 'ER'
                          AND er.er_disposition = 'Admitted' ORDER BY a.admitted_at""").fetchall()
    out = []
    for a in rows:
        er = db.execute("""SELECT er.* FROM admission_requests rq JOIN encounters er ON er.id = rq.encounter_id
                           WHERE rq.id = ?""", (a["request_id"],)).fetchone()
        out.append({"a": a, "er": er, "bed": bed_label(a)})
    return out


def bay_held_by_admitted(db, bay):
    return next((w for w in waiting_to_move(db) if w["er"]["er_bay"] == bay), None)


def transfer_charges(db, a, er_eid):
    """At admission from an ER visit: the visit's unbilled orders are posted to the IP account, and its untouched
    bills (not cancelled, nothing paid, no discount) move there line by line; the old bill is marked transferred.
    Bills already paid or discounted stay as issued (shown on the IP account, counted in clearance).
    Returns (orders posted, bills moved, bills kept)."""
    from .billing import recalc
    ip_bill = a["bill_id"]
    ip_no = db.execute("SELECT bill_no FROM bills WHERE id = ?", (ip_bill,)).fetchone()[0]
    posted = 0
    for o in db.execute("""SELECT o.*, s.sbs_code FROM service_orders o LEFT JOIN services s ON s.id = o.service_id
                           WHERE o.encounter_id = ? AND o.bill_id IS NULL AND o.status != 'Cancelled'""", (er_eid,)).fetchall():
        sbs = o["sbs_code"]
        db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id, er_encounter_id, code_system, item_code)
                      VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (ip_bill, f"{o['category_name']} – {o['service_name']} ({o['service_code']})", o["qty"], o["rate"],
                    o["amount"], o["id"], er_eid, "SBS" if sbs else None, sbs))
        db.execute("UPDATE service_orders SET bill_id = ? WHERE id = ?", (ip_bill, o["id"]))
        posted += 1
    moved = kept = 0
    for b in db.execute("""SELECT * FROM bills WHERE encounter_id = ? AND status != 'Cancelled'""", (er_eid,)).fetchall():
        has_pay = db.execute("SELECT 1 FROM payments WHERE bill_id = ?", (b["id"],)).fetchone()
        from .einvoice import live_invoice
        if has_pay or b["discount"] > 0.005 or live_invoice(db, b["id"]):  # tax-invoiced bills stay as issued
            kept += 1
            continue
        db.execute("""UPDATE bill_items SET bill_id = ?, from_bill_id = ?, er_encounter_id = ? WHERE bill_id = ?""",
                   (ip_bill, b["id"], er_eid, b["id"]))
        db.execute("UPDATE service_orders SET bill_id = ? WHERE bill_id = ?", (ip_bill, b["id"]))
        db.execute("UPDATE medications SET bill_id = ? WHERE bill_id = ?", (ip_bill, b["id"]))
        db.execute("""UPDATE bills SET status = 'Cancelled', cancel_reason = ?, transferred_to_bill_id = ? WHERE id = ?""",
                   (f"Transferred to IP account {ip_no}", ip_bill, b["id"]))
        recalc(db, b["id"])
        audit("transfer_to_ip", "bill", b["id"])
        moved += 1
    recalc(db, ip_bill)
    return posted, moved, kept


def reverse_charges(db, a):
    """The admission is cancelled: ER charges go back where they were (moved lines to their bills, posted orders
    unbilled again)."""
    from .billing import recalc
    ip_bill = a["bill_id"]
    back = set()
    for line in db.execute("SELECT * FROM bill_items WHERE bill_id = ? AND er_encounter_id IS NOT NULL",
                           (ip_bill,)).fetchall():
        if line["from_bill_id"]:
            db.execute("UPDATE bill_items SET bill_id = from_bill_id, from_bill_id = NULL, er_encounter_id = NULL "
                       "WHERE id = ?", (line["id"],))
            if line["order_id"]:
                db.execute("UPDATE service_orders SET bill_id = ? WHERE id = ?", (line["from_bill_id"], line["order_id"]))
            if line["medication_id"]:
                db.execute("UPDATE medications SET bill_id = ? WHERE id = ? AND bill_id = ?",
                           (line["from_bill_id"], line["medication_id"], ip_bill))
            back.add(line["from_bill_id"])
        else:
            db.execute("DELETE FROM bill_items WHERE id = ?", (line["id"],))
            if line["order_id"]:
                db.execute("UPDATE service_orders SET bill_id = NULL WHERE id = ?", (line["order_id"],))
    for bid in back:
        db.execute("""UPDATE bills SET status = 'Unpaid', cancel_reason = NULL, transferred_to_bill_id = NULL
                      WHERE id = ?""", (bid,))
        recalc(db, bid)
        audit("transfer_back", "bill", bid)
    recalc(db, ip_bill)


def er_source(db, a):
    """The ER visit an admission came from (through its request), or None."""
    if not a["request_id"]:
        return None
    return db.execute("""SELECT e.* FROM admission_requests r JOIN encounters e ON e.id = r.encounter_id
                         WHERE r.id = ? AND e.encounter_type = 'ER'""", (a["request_id"],)).fetchone()


def kept_bills(db, a):
    """ER bills that stayed as issued (paid / partly paid / discounted): listed on the IP account."""
    er = er_source(db, a)
    if er is None:
        return []
    return db.execute("""SELECT * FROM bills WHERE encounter_id = ? AND status != 'Cancelled' ORDER BY id""",
                      (er["id"],)).fetchall()


def admission_cancelled(db, a):
    """ADT cancelled an admission: ER charges go back; if the patient never reached the bed, the ER visit reopens
    (they are still in their bay)."""
    er = er_source(db, a)
    if er is None:
        return
    reverse_charges(db, a)
    if not a["arrived_at"] and er["er_disposition"] == "Admitted":
        db.execute("""UPDATE encounters SET status = 'Open', closed_at = NULL, er_disposition = NULL,
                      er_disposition_note = NULL, er_disposition_at = NULL, er_disposition_by = NULL WHERE id = ?""",
                   (er["id"],))
        audit("reopen", "encounter", er["id"])


# ---------------------------------------------------------------- flags (trauma, medico-legal) and Code Blue

CODE_OUTCOMES = ["ROSC / stabilised", "Death", "Transferred to ICU / OT", "False alarm"]


def code_blues(db, eid=None, day=None, active=False):
    where, params = [], []
    if eid:
        where.append("c.encounter_id = ?"); params.append(eid)
    if day:
        where.append("date(c.called_at) = ?"); params.append(day)
    if active:
        where.append("c.ended_at IS NULL")
    return db.execute(f"""SELECT c.*, p.full_name AS patient_name, e.encounter_no, u.full_name AS called_by_name
                          FROM er_code_blue c JOIN encounters e ON e.id = c.encounter_id JOIN patients p ON p.id = e.patient_id
                          LEFT JOIN users u ON u.id = c.created_by
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY c.called_at DESC""", params).fetchall()


@bp.route("/<int:eid>/details", methods=("GET", "POST"))
@requires("er_board", "view")
def details(eid):
    """Flags of the ER visit (trauma, medico-legal case with the police intimation) and its Code Blue log."""
    from .modules import require
    db = get_db()
    e = _er_encounter(db, eid)
    p = db.execute("SELECT * FROM patients WHERE id = ?", (e["patient_id"],)).fetchone()
    if request.method == "POST":
        require("er_board", "edit")
        f = request.form
        back = url_for("er.details", eid=eid)
        if e["status"] != "Open":
            raise RuleError("The ER visit is closed: its flags can no longer change.", back=back)
        mlc = 1 if f.get("er_mlc") else 0
        mlc_no = f.get("er_mlc_no", "").strip()[:60] or None
        mlc_note = f.get("er_mlc_note", "").strip()[:300] or None
        if mlc and not mlc_note:
            raise RuleError("Medico-legal case: enter the police station / officer informed and when.", back=back)
        if e["er_mlc"] and not mlc:
            raise RuleError("A medico-legal case can't be unmarked; correct the note instead.", back=back)
        db.execute("""UPDATE encounters SET er_trauma = ?, er_mlc = ?, er_mlc_no = ?, er_mlc_note = ? WHERE id = ?""",
                   (1 if f.get("er_trauma") else 0, mlc, mlc_no if mlc else None, mlc_note if mlc else None, eid))
        audit("er_flags", "encounter", eid)
        db.commit()
        flash("ER flags saved.", "success")
        return redirect(back)
    from .ambulance import EMS_SERVICES
    handovers = db.execute("""SELECT h.*, u.full_name AS received_by_name FROM er_ems_handovers h
                              LEFT JOIN users u ON u.id = h.received_by WHERE h.encounter_id = ? ORDER BY h.id""",
                           (eid,)).fetchall()
    return render_template("er/details.html", e=e, p=p, codes=code_blues(db, eid=eid), outcomes=CODE_OUTCOMES,
                           handovers=handovers, ems_services=EMS_SERVICES)


@bp.route("/<int:eid>/ems-handover", methods=("POST",))
@requires("er_board", "edit")
def ems_handover(eid):
    """The ER nurse records the handover of a patient brought in by an outside ambulance (SRCA 997, another
    hospital, private EMS) in the ATMIST structure (CBAHI PT.1.6)."""
    from .ambulance import EMS_SERVICES
    db = get_db()
    e = _er_encounter(db, eid)
    back = url_for("er.details", eid=eid) + "#ems"
    f = request.form
    service = f.get("service")
    crew = f.get("crew_lead", "").strip()[:120]
    injuries = f.get("injuries", "").strip()[:500]
    arrived = (f.get("arrived_at") or datetime.now().strftime("%Y-%m-%dT%H:%M"))[:16].replace("T", " ")
    if service not in EMS_SERVICES:
        raise RuleError("Choose the ambulance service that brought the patient.", back=back)
    if not crew or not injuries:
        raise RuleError("Enter the crew member handing over and the complaint / injuries found (ATMIST).", back=back)
    hid = db.execute("""INSERT INTO er_ems_handovers (encounter_id, patient_id, service, unit_ref, crew_lead, arrived_at,
                            age_time, mechanism, injuries, signs, treatment, received_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (eid, e["patient_id"], service, f.get("unit_ref", "").strip()[:60] or None, crew, arrived,
                      f.get("age_time", "").strip()[:120] or None, f.get("mechanism", "").strip()[:300] or None, injuries,
                      f.get("signs", "").strip()[:300] or None, f.get("treatment", "").strip()[:500] or None,
                      g.user["id"])).lastrowid
    audit("ems_handover", "encounter", eid, service)
    db.commit()
    flash("Ambulance handover recorded.", "success")
    return redirect(back)


@bp.route("/<int:eid>/code-blue", methods=("POST",))
@requires("er_board", "edit")
def code_blue(eid):
    """Call a Code Blue for this ER patient: the time is logged at once, the rest when it ends."""
    db = get_db()
    e = _er_encounter(db, eid)
    back = request.form.get("back") == "board" and url_for("er.board") or url_for("er.details", eid=eid)
    if e["status"] != "Open":
        raise RuleError("The ER visit is closed.", back=back)
    if code_blues(db, eid=eid, active=True):
        raise RuleError("A Code Blue is already running for this patient: end it first.", back=back)
    cid = db.execute("""INSERT INTO er_code_blue (encounter_id, location, created_by) VALUES (?, ?, ?)""",
                     (eid, e["er_bay"] or "ER", g.user["id"])).lastrowid
    audit("code_blue", "encounter", eid)
    db.commit()
    flash(f"Code Blue called at {datetime.now().strftime('%H:%M')} ({e['er_bay'] or 'ER'}). Record the team and outcome "
          "when it ends.", "success")
    return redirect(url_for("er.details", eid=eid))


@bp.route("/code-blue/<int:cid>/end", methods=("POST",))
@requires("er_board", "edit")
def end_code_blue(cid):
    db = get_db()
    c = db.execute("SELECT * FROM er_code_blue WHERE id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    back = url_for("er.details", eid=c["encounter_id"])
    if c["ended_at"]:
        raise RuleError("This Code Blue has already ended.", back=back)
    f = request.form
    outcome, leader = f.get("outcome"), f.get("team_leader", "").strip()[:100]
    if outcome not in CODE_OUTCOMES:
        raise RuleError("Choose the outcome.", back=back)
    if not leader:
        raise RuleError("Enter the team leader.", back=back)
    db.execute("""UPDATE er_code_blue SET ended_at = datetime('now', 'localtime'), outcome = ?, team_leader = ?, team = ?,
                  notes = ?, ended_by = ? WHERE id = ?""",
               (outcome, leader, f.get("team", "").strip()[:300] or None, f.get("notes", "").strip()[:500] or None,
                g.user["id"], cid))
    audit("code_blue_end", "encounter", c["encounter_id"])
    db.commit()
    flash(f"Code Blue ended: {outcome}." + (" Record the disposition (Deceased) when the doctor certifies the death."
                                            if outcome == "Death" else ""), "success")
    return redirect(back)
