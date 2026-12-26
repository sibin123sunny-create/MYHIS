"""Front Office → Encounter: a patient's visit. An encounter is created when the patient arrives:
by checking in an appointment (the appointment becomes Checked-in) or as a walk-in without one.
It records the visit number, OP / Emergency, doctor and clinic, New or Follow-up visit, payer
(and insurance), referral and chief complaint. The doctor writes consultation notes on it and
closes it in the EMR; closing also completes its appointment. Front office can leave the doctor
a note (patient is violent, needs a translator, ...), shown on the EMR patient list.

Each encounter gets a token number (the patient's place in that doctor's queue for the day,
called from the EMR patient list) and a bill for the consultation fee (Front Office → Billing)."""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .errors import json_endpoint
from .db import audit, get_db, parallel_save
from .diagnostics import started_message, started_services
from .modules import can, require, requires

bp = Blueprint("encounters", __name__, url_prefix="/encounters")

TYPES = {"OP": "Outpatient (OP)", "ER": "Emergency (ER)"}  # IP encounters are made by ADT (admissions)
STATUSES = ["Open", "Closed", "Cancelled"]
VISIT_TYPES = ["New", "Follow-up"]
FOLLOW_UP_DAYS = 14  # a visit to the same doctor within this many days is a follow-up


def next_encounter_no(db, etype):
    from .numbering import take
    return take(db, f"visit_{etype.lower()}")


def next_token(db, doctor_id):
    """Next queue number for the doctor today (cancelled encounters keep their numbers). Not unique in the database: both
    partners of a couple visit carry one token."""
    db.lock("place", f"doctor {doctor_id} {date.today().isoformat()}")
    row = db.execute("""SELECT MAX(token_no) FROM encounters WHERE doctor_id = ?
                        AND date(encounter_at) = date('now', 'localtime')""", (doctor_id,)).fetchone()
    return (row[0] or 0) + 1


def paid_bill(db, eid):
    """The encounter's bill if money has been collected on it (it must be refunded before cancelling)."""
    return db.execute("SELECT * FROM bills WHERE encounter_id = ? AND status != 'Cancelled' AND paid > 0",
                      (eid,)).fetchone()


def suggested_visit_types(db, patient_id):
    """{doctor_id: 'Follow-up'} for doctors this patient saw in the last FOLLOW_UP_DAYS days."""
    since = (datetime.now() - timedelta(days=FOLLOW_UP_DAYS)).strftime("%Y-%m-%d %H:%M")
    return {r["doctor_id"]: "Follow-up" for r in db.execute(
        """SELECT DISTINCT doctor_id FROM encounters WHERE patient_id = ? AND status != 'Cancelled'
           AND encounter_at >= ?""", (patient_id, since))}


def patient_insurance(db, patient_id):
    return db.execute(
        """SELECT * FROM patient_insurance WHERE patient_id = ? AND deleted = 0
           AND (ins_valid_to IS NULL OR ins_valid_to >= date('now', 'localtime')) ORDER BY sort, id""",
        (patient_id,)).fetchall()


def editable(e):
    """Whether the doctor can still change the visit: while it is open, and after it is closed until 23:59
    of the day it was closed (a forgotten order, prescription or note)."""
    if e is None:
        return False
    if "er_disposition" in e.keys() and e["er_disposition"] == "Admitted":
        return False  # the patient is admitted: orders and medicines go on the IP chart and account
    if e["status"] == "Open":
        return True
    return e["status"] == "Closed" and (e["closed_at"] or e["encounter_at"] or "")[:10] == date.today().isoformat()


EDIT_CLOSED = "This visit is closed: it can only be changed until 23:59 on the day it was closed."


def open_visit(db, patient_id):
    """The patient's open outpatient / ER visit of today (walk-in and ambulance patients are checked in there)."""
    return db.execute("""SELECT * FROM encounters WHERE patient_id = ? AND status = 'Open'
                         AND encounter_type IN ('OP', 'ER')
                         AND date(encounter_at) = date('now', 'localtime') ORDER BY id DESC LIMIT 1""",
                      (patient_id,)).fetchone()


def get_encounter(eid):
    e = get_db().execute(
        """SELECT e.*, p.full_name AS patient_name, p.mrn, p.phone, p.date_of_birth, p.gender, p.allergies,
                  p.blood_group, d.full_name AS doctor_name, d.consultation_fee, c.name AS clinic,
                  dep.name AS department, u.full_name AS created_by_name,
                  i.ins_company, i.ins_policy_number, i.ins_plan, a.appt_date, a.appt_time,
                  nu.full_name AS doctor_note_by_name
           FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
           LEFT JOIN clinics c ON c.id = e.clinic_id LEFT JOIN departments dep ON dep.id = e.department_id
           LEFT JOIN users u ON u.id = e.created_by LEFT JOIN patient_insurance i ON i.id = e.insurance_id
           LEFT JOIN appointments a ON a.id = e.appointment_id LEFT JOIN users nu ON nu.id = e.doctor_note_by
           WHERE e.id = ? AND p.deleted = 0""", (eid,)).fetchone()
    if e is None:
        abort(404)
    if g.user["role"] == "doctor" and e["doctor_id"] != g.user["doctor_id"]:
        abort(403)
    return e


def doctors_list():
    from .appointments import active_doctors
    return active_doctors()


FOLLOW_UP_INTERVAL_DAYS = {"3 days": 3, "1 week": 7, "2 weeks": 14, "1 month": 30, "3 months": 90}


def follow_up_date(e):
    """The date the doctor's follow-up interval points to (from the visit's date), or None ("As needed")."""
    days = FOLLOW_UP_INTERVAL_DAYS.get(e["follow_up_interval"] or "")
    if e["follow_up"] != "Yes" or not days:
        return None
    return (date.fromisoformat(e["encounter_at"][:10]) + timedelta(days=days)).isoformat()


def call_token(db, e):
    """Record that this visit's token was called; shared by the EMR and nursing call buttons."""
    db.execute("""UPDATE encounters SET called_at = datetime('now', 'localtime'), call_count = call_count + 1
                  WHERE id = ?""", (e["id"],))
    audit("call_token", "encounter", e["id"])
    return f"Token {e['token_no']} called – {e['patient_name']}."


@bp.route("/")
@requires("encounters", "view")
def index():
    day = request.args.get("date", date.today().isoformat())
    f = {k: request.args.get(k, "") for k in ("status", "type")}
    doctor_id = request.args.get("doctor_id", type=int)
    # "Doctor completed" is a stage, not a status: the doctor finished the EMR note (orders / medicines
    # included) and the front office can now bill, book the follow-up or admit the patient.
    stage = "completed" if request.args.get("stage") == "completed" else ""
    where, params = ["date(e.encounter_at) = ?", "p.deleted = 0", "e.encounter_type != 'IP'"], [day]
    if g.user["role"] == "doctor":
        doctor_id = g.user["doctor_id"] or -1
    if doctor_id:
        where.append("e.doctor_id = ?")
        params.append(doctor_id)
    if f["status"] in STATUSES:
        where.append("e.status = ?")
        params.append(f["status"])
    if f["type"] in TYPES:
        where.append("e.encounter_type = ?")
        params.append(f["type"])
    if stage:
        where.append("e.emr_completed_at IS NOT NULL")
    rows = get_db().execute(
        f"""SELECT e.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name, c.name AS clinic
            FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
            LEFT JOIN clinics c ON c.id = e.clinic_id
            WHERE {' AND '.join(where)} ORDER BY e.encounter_at DESC""", params).fetchall()
    return render_template("encounters/index.html", rows=rows, day=day, f=f, doctor_id=doctor_id,
                           doctors=doctors_list(), types=TYPES, statuses=STATUSES, stage=stage)


@bp.route("/patient-search")
@requires("encounters", "create")
@json_endpoint
def patient_search():
    from .appointments import patient_search as search
    return search()


def read_form(f, db, patient_id, fixed_doctor=None, keep_corporate=None):
    """Encounter fields from the form. The encounter type (`encounter_type_id`) must be one the doctor sees; it sets
    OP / ER (`encounter_type`) and New / Follow-up (`visit_type`). Older clients may send encounter_type OP / ER and
    visit_type New / Follow-up instead: the doctor's first matching type is used."""
    from .fields import lookups
    from .encounter_types import pick
    lk = lookups()
    data = {
        "doctor_id": fixed_doctor or f.get("doctor_id", type=int),
        "payer_type": f.get("payer_type") or None,
        "insurance_id": f.get("insurance_id", type=int),
        "referral_source": f.get("referral_source") or None,
        "referred_by": f.get("referred_by", "").strip()[:100] or None,
        "chief_complaint": f.get("chief_complaint", "").strip()[:500] or None,
    }
    note = f.get("doctor_note", "").strip()[:500] or None
    if "doctor_note" in f:
        data["doctor_note"] = note
        data["doctor_note_by"] = g.user["id"] if note else None
        data["doctor_note_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S") if note else None
    errors = []
    doc = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (data["doctor_id"],)).fetchone() \
        if data["doctor_id"] else None
    if doc is None and not fixed_doctor:
        errors.append("Choose the doctor.")
    else:
        legacy = f.get("encounter_type")
        t = pick(db, data["doctor_id"], f.get("encounter_type_id", type=int),
                 base=legacy if legacy in TYPES else None, follow_up=f.get("visit_type") == "Follow-up")
        if t is None:
            errors.append("Choose an encounter type this doctor sees (the doctor's types and fees are set in "
                          "Personnel → Doctors).")
        else:
            data.update(encounter_type=t["base"], encounter_type_id=t["id"], encounter_type_name=t["name"],
                        visit_type="Follow-up" if t["follow_up"] else "New")
            data["_couple"] = bool(t.get("couple"))
    if not data["payer_type"]:
        errors.append("Choose the payer.")
    elif data["payer_type"] not in lk["payer_type"]:
        errors.append("Choose a valid payer.")
    if data["payer_type"] == "Insurance":
        from .contracts import VISIT_CATEGORIES, DEFAULT_CATEGORY
        data["_share_category"] = f.get("share_category") if f.get("share_category") in VISIT_CATEGORIES else DEFAULT_CATEGORY
        pol = next((i for i in patient_insurance(db, patient_id) if i["id"] == data["insurance_id"]), None)
        if pol is None:
            errors.append("Choose the patient's insurance (add it on the patient record if it's missing).")
        elif pol["eligibility_status"] == "Ineligible":
            data["_elig_reason"] = (f.get("eligibility_override") or "").strip()[:200]
            if not data["_elig_reason"]:
                errors.append("The insurance was found not eligible: choose Self pay, or enter the reason to bill the insurer anyway.")
    else:
        data["insurance_id"] = None
    data["corporate_id"] = None
    if data["payer_type"] == "Corporate":  # FA3: the company paying, within its credit limit
        from .corporate import credit_problem
        data["corporate_id"] = f.get("corporate_id", type=int)
        if not data["corporate_id"]:
            errors.append("Choose the company paying for the visit.")
        elif data["corporate_id"] != keep_corporate and credit_problem(db, data["corporate_id"]):
            errors.append(credit_problem(db, data["corporate_id"]))
    if data["referral_source"] and data["referral_source"] not in lk["referral_source"]:
        errors.append("Choose a valid referral source.")
    if fixed_doctor or doc is not None:
        d = doc or db.execute("SELECT * FROM doctors WHERE id = ?", (fixed_doctor,)).fetchone()
        data["department_id"], data["clinic_id"] = d["department_id"], d["clinic_id"]
    return data, errors


def form_page(form, patient, appt, editing=False, e=None):
    from .fields import lookups
    from .encounter_types import offered
    db = get_db()
    return render_template(
        "encounters/form.html", form=form, patient=patient, appt=appt, editing=editing, e=e,
        doctors=doctors_list(), types=TYPES, doctor_types=offered(db), lookups=lookups(),
        insurances=patient_insurance(db, patient["id"]) if patient else [],
        suggestions=suggested_visit_types(db, patient["id"]) if patient else {},
        follow_up_days=FOLLOW_UP_DAYS, share_categories=_share_cats()[0], default_share=_share_cats()[1],
        corporates=db.execute("SELECT id, code, name FROM corporate_accounts WHERE active = 1 ORDER BY name").fetchall())


def _share_cats():
    from .contracts import VISIT_CATEGORIES, DEFAULT_CATEGORY
    return VISIT_CATEGORIES, DEFAULT_CATEGORY


def hold_for_visit(db, aid, pid, corporate_id):
    """Check-in: hold the patient (both partners of a couple), the appointment, the company and the doctor's queue before anything is
    checked (57d-4 rules 5, 6, 14, 16). The caller reads the appointment again."""
    doctor_id = request.form.get("doctor_id", type=int)
    if aid:
        a = db.execute("SELECT patient_id, doctor_id FROM appointments WHERE id = ?", (aid,)).fetchone()
        pid, doctor_id = (a["patient_id"], a["doctor_id"]) if a else (None, doctor_id)
    from .ivf import active_couple
    couple = active_couple(db, pid)
    for p in sorted({couple["female_id"], couple["male_id"]} if couple else {pid} if pid else ()):
        db.lock_row("patients", p)
    if aid:
        db.lock_row("appointments", aid)
    if corporate_id:
        db.lock_row("corporate_accounts", corporate_id)
    if doctor_id:
        db.lock("place", f"doctor {doctor_id} {date.today().isoformat()}")


@bp.route("/new", methods=("GET", "POST"))
@parallel_save
@requires("encounters", "create")
def create():
    """New encounter: from an appointment (?appointment_id=, checks it in) or a walk-in (?patient_id=)."""
    db = get_db()
    appt = None
    aid = request.values.get("appointment_id", type=int)
    if request.method == "POST":
        hold_for_visit(db, aid, request.values.get("patient_id", type=int),
                       request.form.get("corporate_id", type=int) if request.form.get("payer_type") == "Corporate" else None)
    if aid:
        from .appointments import get_appt
        appt = get_appt(aid)
        if appt["patient_id"] is None:  # register first, then come back here
            return redirect(url_for("patients.create", appt_id=aid, checkin=1))
        if appt["status"] != "Scheduled":
            flash(f"This appointment is {appt['status'].lower()}; only scheduled appointments can be checked in.",
                  "error")
            return redirect(url_for("appointments.view", aid=aid))
        require("appointments", "edit")  # checking in
        pid = appt["patient_id"]
    else:
        pid = request.values.get("patient_id", type=int)
    patient = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None
    if patient is None:  # walk-in: choose the patient first
        return render_template("encounters/pick_patient.html")
    form = {"encounter_type": "OP", "payer_type": "Self pay", "referral_source": "Self",
            "doctor_id": appt["doctor_id"] if appt else request.args.get("doctor_id", type=int),
            "chief_complaint": appt["reason"] if appt else ""}
    from .encounter_types import offered, suggest
    follow_up = form["doctor_id"] in suggested_visit_types(db, pid)
    form["encounter_type_id"] = suggest(offered(db, form["doctor_id"]).get(form["doctor_id"], []), follow_up) \
        if form["doctor_id"] else None
    ins = patient_insurance(db, pid)
    if ins:  # PC: an ineligible policy defaults the visit to Self pay
        form.update(payer_type="Self pay" if ins[0]["eligibility_status"] == "Ineligible" else "Insurance", insurance_id=ins[0]["id"])
    if request.method == "POST":
        data, errors = read_form(request.form, db, pid, fixed_doctor=appt["doctor_id"] if appt else None)
        couple = data.pop("_couple", False)
        elig_reason = data.pop("_elig_reason", None)
        share_cat = data.pop("_share_category", None)
        if couple and not errors:
            from .ivf import couple_visit_error
            msg = couple_visit_error(db, pid)
            if msg:
                errors.append(msg)
        open_one = db.execute("""SELECT encounter_no FROM encounters WHERE patient_id = ? AND doctor_id = ?
                                 AND status = 'Open' AND date(encounter_at) = date('now', 'localtime')""",
                              (pid, data["doctor_id"])).fetchone()
        if open_one and not request.form.get("confirm_open"):
            errors.append(f"{patient['full_name']} already has an open encounter with this doctor today "
                          f"({open_one['encounter_no']}). Tick 'Create another encounter' to continue.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            form = {**form, **request.form.to_dict()}
            form["_open"] = bool(open_one)
        else:
            partner = None
            if couple:
                from .ivf import open_couple_visit
                eid, partner = open_couple_visit(db, pid, data, appt, create_encounter)
            else:
                eid = create_encounter(db, pid, data, appt)
            if elig_reason:
                db.execute("UPDATE encounters SET eligibility_override = ? WHERE id = ?", (elig_reason, eid))
                audit("eligibility_override", "encounter", eid, elig_reason)
            if share_cat:  # PS: type of care for the patient share
                from .billing import recalc
                db.execute("UPDATE encounters SET share_category = ? WHERE id = ?", (share_cat, eid))
                for r in db.execute("SELECT id FROM bills WHERE encounter_id = ? AND status != 'Cancelled'", (eid,)).fetchall():
                    recalc(db, r["id"])
            db.commit()
            q = """SELECT e.encounter_no, e.token_no, p.full_name, b.bill_no, b.net FROM encounters e
                   JOIN patients p ON p.id = e.patient_id
                   LEFT JOIN bills b ON b.encounter_id = e.id AND b.bill_type = 'Consultation' WHERE e.id = ?"""
            e = db.execute(q, (eid,)).fetchone()
            msg = f"Encounter {e['encounter_no']} created" + (", patient checked in" if appt else "") + \
                f". Token {e['token_no']}"
            if partner:
                pe = db.execute(q, (partner,)).fetchone()
                msg += f"; couple visit: {pe['encounter_no']} opened for {pe['full_name']}"
                b = e if e["bill_no"] else pe
                msg += f"; bill {b['bill_no']} for {b['net']:.2f} on {b['full_name']}."
            else:
                msg += f"; bill {e['bill_no']} for {e['net']:.2f}."
            flash(msg, "success")
            return redirect(url_for("encounters.view", eid=eid, created=1))
    return form_page(form, patient, appt)


def create_encounter(db, pid, data, appt=None, bill=True):
    """Insert the encounter (token = data's, else the doctor's next) and its consultation bill (unless bill=False:
    the male partner of a couple visit, billed on the female partner's encounter). Refused when the doctor's licence
    isn't valid on the visit day (`identity.require_licence`)."""
    from .identity import require_licence
    require_licence(db, data["doctor_id"], (data.get("encounter_at") or "")[:10] or None)
    token = data.get("token_no") or next_token(db, data["doctor_id"])  # locks the queue: before the number
    cols = {**data, "patient_id": pid, "appointment_id": appt["id"] if appt else None,
            "encounter_no": next_encounter_no(db, data["encounter_type"]), "created_by": g.user["id"], "token_no": token}
    eid = db.execute(f"INSERT INTO encounters ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values())).lastrowid
    audit("create", "encounter", eid)
    if data["encounter_type"] != "IP":
        from .hl7 import emit
        emit(db, "A04", pid, eid)
    if bill:
        from .billing import create_for_encounter
        create_for_encounter(db, eid)
    if appt:
        db.execute("UPDATE appointments SET status = 'Checked-in' WHERE id = ?", (appt["id"],))
        audit("status:Checked-in", "appointment", appt["id"])
    return eid


@bp.route("/<int:eid>")
@requires("encounters", "view")
def view(eid):
    from .billing import encounter_bill
    from .nphies import eligibilities_for
    from .nursing import intake_for
    e = get_encounter(eid)
    db = get_db()
    has_orders = bool(db.execute("SELECT 1 FROM service_orders WHERE encounter_id = ? AND status != 'Cancelled' LIMIT 1",
                                 (eid,)).fetchone())
    has_meds = bool(db.execute("SELECT 1 FROM medications WHERE encounter_id = ? AND deleted = 0 LIMIT 1", (eid,)).fetchone())
    adm_request = db.execute("""SELECT id FROM admission_requests WHERE encounter_id = ? AND status = 'Requested'
                                ORDER BY id DESC LIMIT 1""", (eid,)).fetchone()
    return render_template("encounters/view.html", e=e, types=TYPES, bill=encounter_bill(db, eid),
                           has_orders=has_orders, has_meds=has_meds, adm_request=adm_request,
                           follow_up_date=follow_up_date(e), intake=intake_for(db, eid),
                           eligibilities=eligibilities_for(db, e["patient_id"], limit=5))


@bp.route("/<int:eid>/edit", methods=("GET", "POST"))
@requires("encounters", "edit")
def edit(eid):
    e = get_encounter(eid)
    if e["encounter_type"] == "IP":
        flash("This is an admission: it is managed in ADT (transfer, discharge or cancel the admission there).", "error")
        return redirect(url_for("encounters.view", eid=eid))
    if e["status"] != "Open":
        flash("Only open encounters can be edited.", "error")
        return redirect(url_for("encounters.view", eid=eid))
    db = get_db()
    patient = db.execute("SELECT * FROM patients WHERE id = ?", (e["patient_id"],)).fetchone()
    form = dict(e)
    if request.method == "POST":
        # The doctor of an appointment's encounter is the appointment's doctor.
        data, errors = read_form(request.form, db, e["patient_id"],
                                 fixed_doctor=e["doctor_id"] if e["appointment_id"] else None, keep_corporate=e["corporate_id"])
        if not errors and data["encounter_type"] != e["encounter_type"]:  # the number carries OP / ER
            errors.append(f"{e['encounter_no']} is an {TYPES[e['encounter_type']]} visit: choose a type that runs as "
                          f"{e['encounter_type']}, or cancel it and open a new encounter.")
        data.pop("encounter_type", None)
        if not errors and data.pop("_couple", False) != bool(e["couple_id"]):
            errors.append(f"{e['encounter_no']} is " + ("a couple visit: choose another couple-visit type, or cancel "
                          "it (both partners) and open a new encounter." if e["couple_id"] else
                          "not a couple visit: cancel it and open a new couple-visit encounter."))
        data.pop("_couple", None)
        share_cat = data.pop("_share_category", None)
        if share_cat:
            data["share_category"] = share_cat
        if errors:
            for msg in errors:
                flash(msg, "error")
            form = {**form, **request.form.to_dict()}
        else:
            if data.get("doctor_note") == e["doctor_note"]:  # unchanged: keep who wrote it and when
                for k in ("doctor_note", "doctor_note_by", "doctor_note_at"):
                    data.pop(k, None)
            if data["doctor_id"] != e["doctor_id"]:  # joins the new doctor's queue
                data["token_no"] = next_token(db, data["doctor_id"])
            db.execute(f"UPDATE encounters SET {', '.join(k + ' = ?' for k in data)} WHERE id = ?",
                       list(data.values()) + [eid])
            audit("update", "encounter", eid)
            from .billing import encounter_changed
            encounter_changed(db, eid)
            if e["partner_encounter_id"]:  # a couple visit: same doctor, type and token for both
                shared = {k: data[k] for k in ("doctor_id", "department_id", "clinic_id", "encounter_type_id",
                                               "encounter_type_name", "visit_type", "token_no") if k in data}
                db.execute(f"""UPDATE encounters SET {', '.join(k + ' = ?' for k in shared)}
                               WHERE id = ? AND status = 'Open'""", [*shared.values(), e["partner_encounter_id"]])
                audit("update", "encounter", e["partner_encounter_id"])
                encounter_changed(db, e["partner_encounter_id"])
            db.commit()
            flash("Encounter saved.", "success")
            return redirect(url_for("encounters.view", eid=eid))
    appt = db.execute("SELECT * FROM appointments WHERE id = ?", (e["appointment_id"],)).fetchone() \
        if e["appointment_id"] else None
    return form_page(form, patient, appt, editing=True, e=e)


@bp.route("/<int:eid>/doctor-note", methods=("POST",))
@requires("encounters", "edit")
def save_doctor_note(eid):
    """Front office's note to the doctor (optional); shown on the EMR patient list and chart."""
    e = get_encounter(eid)
    if e["status"] != "Open":
        flash("The note to the doctor can only be changed while the encounter is open.", "error")
        return redirect(url_for("encounters.view", eid=eid))
    note = request.form.get("doctor_note", "").strip()[:500] or None
    db = get_db()
    db.execute("""UPDATE encounters SET doctor_note = ?, doctor_note_by = ?,
                  doctor_note_at = CASE WHEN ? IS NULL THEN NULL ELSE datetime('now', 'localtime') END
                  WHERE id = ?""", (note, g.user["id"] if note else None, note, eid))
    audit("doctor_note", "encounter", eid)
    db.commit()
    flash("Note to doctor saved." if note else "Note to doctor removed.", "success")
    return redirect(url_for("encounters.view", eid=eid))


def close(db, e):
    db.execute("UPDATE encounters SET status = 'Closed', closed_at = datetime('now', 'localtime') WHERE id = ?",
               (e["id"],))
    audit("close", "encounter", e["id"])
    if e["appointment_id"]:
        db.execute("UPDATE appointments SET status = 'Completed' WHERE id = ? AND status = 'Checked-in'",
                   (e["appointment_id"],))


@bp.route("/<int:eid>/close", methods=("POST",))
@requires("encounters", "consult")
def close_view(eid):
    e = get_encounter(eid)
    if e["encounter_type"] == "IP":
        flash("This is an admission: it is managed in ADT (transfer, discharge or cancel the admission there).", "error")
        return redirect(url_for("encounters.view", eid=eid))
    if e["status"] != "Open":
        flash("Only open encounters can be closed.", "error")
    else:
        db = get_db()
        close(db, e)
        db.commit()
        flash(f"Encounter {e['encounter_no']} closed.", "success")
    return redirect(url_for("encounters.view", eid=eid))


def cancel(db, e, reason, appointment_back=True):
    """Cancel an encounter created in error (its unpaid bill too); its appointment goes back to
    Scheduled. Callers check paid_bill() first."""
    db.execute("UPDATE encounters SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, e["id"]))
    audit("cancel", "encounter", e["id"])
    from .billing import cancel as cancel_bill, cancel_orders
    for bill in db.execute("SELECT * FROM bills WHERE encounter_id = ? AND status != 'Cancelled'", (e["id"],)).fetchall():
        cancel_bill(db, bill, f"Encounter cancelled: {reason}")  # consultation, services and pharmacy bills
    cancel_orders(db, "encounter_id = ?", e["id"], f"Encounter cancelled: {reason}")
    db.execute("""UPDATE medications SET dispense_status = 'Not dispensed', dispense_note = 'Encounter cancelled'
                  WHERE encounter_id = ? AND dispense_status = 'Pending'""", (e["id"],))
    if e["appointment_id"] and appointment_back:
        db.execute("UPDATE appointments SET status = 'Scheduled' WHERE id = ? AND status = 'Checked-in'",
                   (e["appointment_id"],))


@bp.route("/<int:eid>/cancel", methods=("POST",))
@requires("encounters", "cancel")
def cancel_view(eid):
    e = get_encounter(eid)
    if e["encounter_type"] == "IP":
        flash("This is an admission: it is managed in ADT (transfer, discharge or cancel the admission there).", "error")
        return redirect(url_for("encounters.view", eid=eid))
    reason = request.form.get("reason", "").strip()[:200]
    db = get_db()
    # a couple visit is cancelled for both partners
    partner = db.execute("SELECT * FROM encounters WHERE id = ? AND status = 'Open'",
                         (e["partner_encounter_id"],)).fetchone() if e["partner_encounter_id"] else None
    ids = [eid] + ([partner["id"]] if partner else [])
    started = [s for i in ids for s in started_services(db, "o.encounter_id = ?", i)]
    paid = next((b for b in (paid_bill(db, i) for i in ids) if b), None)
    if e["status"] != "Open":
        flash("Only open encounters can be cancelled.", "error")
    elif not reason:
        flash("Give a reason for cancelling the encounter.", "error")
    elif started:
        flash(started_message(started), "error")
    elif paid:
        flash(f"{paid['paid']:.2f} was collected on bill {paid['bill_no']}. Cancel the bill (refund) first.", "error")
    else:
        cancel(db, e, reason)
        if partner:
            cancel(db, partner, f"Couple visit {e['encounter_no']} cancelled: {reason}")
        db.commit()
        flash(f"Encounter {e['encounter_no']} cancelled." +
              (f" The partner's encounter {partner['encounter_no']} was cancelled too." if partner else "") +
              (" The appointment is back to Scheduled." if e["appointment_id"] else ""), "success")
    return redirect(url_for("encounters.view", eid=eid))


@bp.route("/<int:eid>/print")
@requires("encounters", "print")
def print_slip(eid):
    from .billing import encounter_bill
    e = get_encounter(eid)
    audit("print", "encounter", eid)
    get_db().commit()
    return render_template("encounters/print.html", e=e, types=TYPES, bill=encounter_bill(get_db(), eid))


@bp.route("/<int:eid>/orders-print")
@requires("encounters", "print")
def print_orders(eid):
    """The doctor's service orders for this visit, printed by the front office like an EMR requisition."""
    from . import orders
    from .clinical_master import encounter_diagnoses
    e = get_encounter(eid)
    db = get_db()
    rows, instr = orders.encounter_orders(db, eid)
    if not rows:
        flash("No services were ordered on this visit.", "error")
        return redirect(url_for("encounters.view", eid=eid))
    audit("print_requisition", "encounter", eid)
    db.commit()
    return render_template("encounters/orders_print.html", e=e, rows=rows, instr=instr,
                           diagnoses=encounter_diagnoses(db, [eid])[eid])


@bp.route("/<int:eid>/prescription-print")
@requires("encounters", "print")
def print_prescription(eid):
    """The visit's prescription, printed by the front office (the pharmacy keeps its own copy)."""
    from . import emr
    e = get_encounter(eid)
    meds, diagnoses = emr.prescription_context(get_db(), eid)
    audit("print_prescription", "encounter", eid)
    get_db().commit()
    return render_template("emr/prescription.html", e=e, meds=meds, diagnoses=diagnoses)


@bp.route("/token-display")
@requires("encounters", "view")
def token_display():
    """Waiting-area screen: the token each doctor called last, refreshed every few seconds."""
    rows = get_db().execute(
        """SELECT e.token_no, e.called_at, d.full_name AS doctor_name, c.name AS clinic
           FROM encounters e JOIN doctors d ON d.id = e.doctor_id LEFT JOIN clinics c ON c.id = e.clinic_id
           WHERE e.called_at IS NOT NULL AND date(e.called_at) = date('now', 'localtime') AND e.status = 'Open'
           AND e.called_at = (SELECT MAX(x.called_at) FROM encounters x WHERE x.doctor_id = e.doctor_id
                              AND x.status = 'Open' AND date(x.called_at) = date('now', 'localtime'))
           ORDER BY e.called_at DESC""").fetchall()
    return render_template("encounters/token_display.html", rows=rows)


def backfill(db):
    """Encounters for visits recorded before encounters existed: every checked-in or completed
    appointment of a registered patient gets one (its notes move along)."""
    rows = db.execute(
        """SELECT a.*, d.department_id, d.clinic_id FROM appointments a JOIN doctors d ON d.id = a.doctor_id
           WHERE a.status IN ('Checked-in', 'Completed') AND a.patient_id IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM encounters e WHERE e.appointment_id = a.id)
           ORDER BY a.appt_date, a.appt_time""").fetchall()
    for a in rows:
        at = f"{a['appt_date']} {a['appt_time']}:00"
        still_open = a["status"] == "Checked-in"
        db.execute(
            """INSERT INTO encounters (encounter_no, encounter_type, patient_id, appointment_id, doctor_id,
                   department_id, clinic_id, visit_type, chief_complaint, notes, status, encounter_at, closed_at,
                   created_by)
               VALUES (?, 'OP', ?, ?, ?, ?, ?, 'New', ?, ?, ?, ?, ?, ?)""",
            (next_encounter_no(db, "OP"), a["patient_id"], a["id"], a["doctor_id"],
             a["department_id"], a["clinic_id"], a["reason"], a["notes"], "Open" if still_open else "Closed",
             at, None if still_open else at, a["created_by"]))
