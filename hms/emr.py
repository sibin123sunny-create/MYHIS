"""EMR → Patient List and the patient chart.

The patient list is the doctor's day: tiles that double as tabs for All, Appointment patients
(booked for the day), Checked-in patients (appointment patients whose encounter was created) and
Walk-in patients (encounter without an appointment). Each row shows the token, patient details,
a Call token button, and a quick view of active medications and clinical reports. Opening a
patient shows the chart: the EMR entry for the encounter (chief complaints from Master → Chief
Complaints at the top, notes, ICD-10 diagnoses from Master → ICD-10 Codes), service orders
(Lab, Radiology, … from Master → Service Master), medications (prescribe / stop),
template notes (Master → Templates),
clinical reports (results and scanned files), vital signs recorded by nursing, and previous visits.

Doctors see their own patients; other users with EMR access choose the doctor."""
import os
import secrets
from datetime import date, timedelta

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request, session,
                   send_from_directory, url_for)

from .errors import json_endpoint
from .auth import safe_path
from .db import audit, get_db
from .uploads import check as upload_check
from .diagnostics import emr_results
from .holds import saves_for
from .modules import can, requires
from .assessments import latest_assessments, patient_assessments
from .clinical_master import (CERTAINTY, DURATION_UNITS, DX_TYPES, complaint_options, encounter_complaints,
                              encounter_diagnoses, frequent_icd, save_entry, search_icd)
from .clinical_notes import can_fill, create_note, patient_notes, read_values
from .form_templates import TYPES as FORM_TYPES, available, structure_for
from .nursing import intake_for, latest_vitals, patient_vitals
from .orders import chart_context as order_context
from .drugs import from_master
from .encounters import EDIT_CLOSED, editable
from .critical import patient_alerts
from .ews import patient_alerts as ews_patient_alerts
from . import interactions as ix
from .ipd import chart_context as ipd_chart

from .allergies import REACTIONS, SEVERITIES, TYPES as ALLERGY_TYPES, allergy_check, class_options, describe, matches, overrides as allergy_overrides, \
    patient_allergies, record_overrides

bp = Blueprint("emr", __name__, url_prefix="/emr")

TABS = {"all": "All patients", "appointment": "Appointment patients", "checkedin": "Checked-in patients",
        "walkin": "Walk-in patients"}
REPORT_EXT = {"pdf", "jpg", "jpeg", "png", "webp"}
PATIENT_FIELDS = """p.id AS patient_id, p.full_name AS patient_name, p.mrn, p.phone, p.gender, p.date_of_birth,
                    p.blood_group, p.allergies, p.photo"""
FOLLOW_UP = ["Yes", "No"]  # the doctor's recommendation, read by the front office after the visit
FOLLOW_UP_INTERVALS = ["As needed", "3 days", "1 week", "2 weeks", "1 month", "3 months"]


def scoped_doctor():
    """The doctor whose list is shown: a doctor login sees only its own patients."""
    if g.user["role"] == "doctor":
        return g.user["doctor_id"] or -1
    return request.args.get("doctor_id", type=int)


def active_meds(db, patient_ids):
    out = {pid: [] for pid in patient_ids}
    if patient_ids:
        marks = ",".join("?" * len(patient_ids))
        for m in db.execute(f"""SELECT * FROM medications WHERE patient_id IN ({marks}) AND status = 'Active'
                                AND deleted = 0 ORDER BY start_date DESC, id DESC""", list(patient_ids)):
            out[m["patient_id"]].append(m)
    return out


def recent_reports(db, patient_ids, per_patient=5):
    out = {pid: [] for pid in patient_ids}
    if patient_ids:
        marks = ",".join("?" * len(patient_ids))
        for r in db.execute(f"""SELECT * FROM clinical_reports WHERE patient_id IN ({marks}) AND deleted = 0
                                ORDER BY report_date DESC, id DESC""", list(patient_ids)):
            if len(out[r["patient_id"]]) < per_patient:
                out[r["patient_id"]].append(r)
    return out


def worklist(db, day, doctor_id):
    """Rows for the patient list: encounters of the day and appointments not checked in yet."""
    enc_where, appt_where, params = "", "", [day]
    if doctor_id:
        enc_where = appt_where = " AND {}.doctor_id = ?"
        params.append(doctor_id)
    encs = db.execute(
        f"""SELECT e.*, {PATIENT_FIELDS}, d.full_name AS doctor_name, a.appt_time,
                   b.status AS bill_status, b.net AS bill_net
            FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
            LEFT JOIN appointments a ON a.id = e.appointment_id
            LEFT JOIN bills b ON b.encounter_id = e.id AND b.status != 'Cancelled' AND b.bill_type = 'Consultation'
            WHERE date(e.encounter_at) = ? AND e.status != 'Cancelled' AND p.deleted = 0 AND e.encounter_type != 'IP'
            {enc_where.format('e')}
            ORDER BY e.token_no, e.encounter_at""", params).fetchall()
    appts = db.execute(
        f"""SELECT a.*, a.id AS appointment_id, d.full_name AS doctor_name,
                   p.id AS patient_id, COALESCE(p.full_name, a.guest_name) AS patient_name, p.mrn,
                   COALESCE(p.phone, a.guest_phone) AS phone, COALESCE(p.gender, a.guest_gender) AS gender,
                   p.date_of_birth, a.guest_age, p.blood_group, p.allergies, p.photo,
                   e.id AS encounter_id, e.token_no, e.status AS enc_status, e.called_at, e.call_count, e.emr_completed_at,
                   e.encounter_at, e.visit_type, e.encounter_type, e.payer_type, e.chief_complaint, e.doctor_note,
                   b.status AS bill_status
            FROM appointments a JOIN doctors d ON d.id = a.doctor_id
            LEFT JOIN patients p ON p.id = a.patient_id
            LEFT JOIN encounters e ON e.appointment_id = a.id AND e.status != 'Cancelled'
            LEFT JOIN bills b ON b.encounter_id = e.id AND b.status != 'Cancelled' AND b.bill_type = 'Consultation'
            WHERE a.appt_date = ? AND a.status != 'Cancelled' AND (p.id IS NULL OR p.deleted = 0)
            {appt_where.format('a')}
            ORDER BY a.appt_time""", params).fetchall()
    rows = {"checkedin": [], "walkin": [], "appointment": [], "waiting": []}
    for e in encs:
        rows["checkedin" if e["appointment_id"] else "walkin"].append({**dict(e), "kind": (
            "checkedin" if e["appointment_id"] else "walkin"), "encounter_id": e["id"]})
    for a in appts:
        row = {**dict(a), "kind": "appointment", "id": None}
        rows["appointment"].append(row)
        if a["encounter_id"] is None:
            rows["waiting"].append(row)  # booked, not arrived (or no-show)
    open_first = sorted(rows["checkedin"] + rows["walkin"],
                        key=lambda r: (r["status"] != "Open", r["token_no"] or 0))
    rows["all"] = [r for r in open_first if r["status"] == "Open"] + rows["waiting"] + \
                  [r for r in open_first if r["status"] != "Open"]
    return rows


@bp.route("/")
@requires("emr_patients", "view")
def index():
    from .encounters import doctors_list
    if request.args.get("view") == "ip":
        from .ipd import emr_inpatients
        return emr_inpatients()
    db = get_db()
    day = request.args.get("date", date.today().isoformat())
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "all"
    doctor_id = scoped_doctor()
    rows = worklist(db, day, doctor_id)
    shown = rows[tab]
    pids = {r["patient_id"] for r in shown if r["patient_id"]}
    counts = {k: len(rows[k]) for k in TABS}
    counts["seen"] = sum(1 for r in rows["checkedin"] + rows["walkin"] if r["status"] == "Closed")
    counts["waiting_open"] = sum(1 for r in rows["checkedin"] + rows["walkin"] if r["status"] == "Open")
    return render_template(
        "emr/index.html", rows=shown, tab=tab, tabs=TABS, counts=counts, day=day, doctor_id=doctor_id,
        doctors=doctors_list(), meds=active_meds(db, pids), reports=recent_reports(db, pids),
        vit=latest_vitals(db, [r["encounter_id"] for r in shown]),
        assess=latest_assessments(db, [r["encounter_id"] for r in shown]), is_today=day == date.today().isoformat())


def back_to_list():
    return redirect(safe_path(request.form.get("back"), url_for("emr.index")))


@bp.route("/encounter/<int:eid>/call", methods=("POST",))
@saves_for("visit")
@requires("emr_patients", "consult")
def call_token(eid):
    from .encounters import call_token as record_call, get_encounter
    e = get_encounter(eid)  # a doctor can only call their own patients
    if e["status"] != "Open":
        flash("Only patients with an open encounter can be called.", "error")
    else:
        db = get_db()
        message = record_call(db, e)
        db.commit()
        flash(message, "success")
    return back_to_list()


# --- patient chart ----------------------------------------------------------------------

def chart_patient(pid):
    db = get_db()
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    if g.user["role"] == "doctor":  # their own patients: an encounter or appointment with them
        mine = db.execute("""SELECT 1 FROM encounters WHERE patient_id = ? AND doctor_id = ?
                             UNION SELECT 1 FROM appointments WHERE patient_id = ? AND doctor_id = ?""",
                          (pid, g.user["doctor_id"] or -1, pid, g.user["doctor_id"] or -1)).fetchone()
        if not mine:
            abort(403)
    return p


def chart_encounter(pid, eid):
    if not eid:
        return None
    from .encounters import get_encounter
    e = get_encounter(eid)
    if e["patient_id"] != pid:
        abort(404)
    return e


@bp.route("/patient/<int:pid>")
@requires("emr_patients", "view")
def chart(pid):
    from .encounters import TYPES
    from .fields import lookups
    db = get_db()
    p = chart_patient(pid)
    eid = request.args.get("eid", type=int)
    if not eid:  # default to today's open encounter with this doctor, if any
        doc = scoped_doctor()
        row = db.execute(
            f"""SELECT id FROM encounters WHERE patient_id = ? AND status = 'Open'
                {'AND doctor_id = ?' if doc else ''} ORDER BY encounter_at DESC LIMIT 1""",
            [pid] + ([doc] if doc else [])).fetchone()
        eid = row["id"] if row else None
    e = chart_encounter(pid, eid)
    tab = request.args.get("tab") or ("consultation" if e else "overview")
    # the visit's forms: while it is open, or while a closed visit is opened for editing (same day)
    visit_open = bool(e) and (e["status"] == "Open" or (editable(e) and e["id"] in session.get("editing_visits", [])))
    meds = db.execute("""SELECT m.*, en.encounter_no, u.full_name AS by_name FROM medications m
                         LEFT JOIN encounters en ON en.id = m.encounter_id LEFT JOIN users u ON u.id = m.created_by
                         WHERE m.patient_id = ? AND m.deleted = 0
                         ORDER BY m.status = 'Active' DESC, m.start_date DESC, m.id DESC""", (pid,)).fetchall()
    reports = db.execute("""SELECT r.*, u.full_name AS by_name FROM clinical_reports r
                            LEFT JOIN users u ON u.id = r.created_by
                            WHERE r.patient_id = ? AND r.deleted = 0
                            ORDER BY r.report_date DESC, r.id DESC""", (pid,)).fetchall()
    visits = db.execute("""SELECT e.*, d.full_name AS doctor_name, dep.name AS department_name
                           FROM encounters e JOIN doctors d ON d.id = e.doctor_id
                           LEFT JOIN departments dep ON dep.id = e.department_id
                           WHERE e.patient_id = ? AND e.status != 'Cancelled'
                           ORDER BY e.encounter_at DESC""", (pid,)).fetchall()
    lk = lookups()
    dx = encounter_diagnoses(db, [v["id"] for v in visits])
    vitals_history = patient_vitals(db, pid, limit=50)
    notes = patient_notes(db, pid)
    current_vitals = latest_vitals(db, [e["id"]]).get(e["id"]) if e else None
    diag_results = emr_results(db, pid)
    orders = order_context(db, pid, e)
    view = patient_view(db, visits, meds, reports, diag_results, vitals_history, dx, orders["orders"],
                        notes) if tab == "overview" else {}
    return render_template(
        "emr/chart.html", p=p, e=e, tab=tab, view=view, body=body_measures(vitals_history), meds=meds, reports=reports, visits=visits, types=TYPES,
        vitals_history=vitals_history, current_vitals=current_vitals,
        assessments=patient_assessments(db, pid), notes=notes, note_types=FORM_TYPES,
        note_templates=[t for t in available(db, "emr", e) if can_fill(t["template_type"])] if e else [],
        active_count=sum(1 for m in meds if m["status"] == "Active"),
        routes=lk["med_route"], frequencies=lk["med_frequency"], report_types=lk["report_type"],
        can_write=can("emr_patients", "consult"), dx=dx, complaints=encounter_complaints(db, e["id"]) if e else [],
        complaint_options=complaint_options(db, e), duration_units=DURATION_UNITS, dx_types=DX_TYPES,
        certainty=CERTAINTY, diag_results=diag_results, allergies=patient_allergies(db, pid, active=False),
        rx_overrides=ix.overrides(db, med_ids=[m["id"] for m in meds]), **ipd_chart(db, p, e),
        allergy_overrides=allergy_overrides(db, pid), allergy_types=ALLERGY_TYPES, severities=SEVERITIES,
        critical_alerts=patient_alerts(db, pid) if can("emr_critical") else [],
        ews_alerts=ews_patient_alerts(db, pid) if can("emr_ews") else [], allergy_nka=allergy_check(db, pid),
        allergy_reactions=REACTIONS,
        follow_up=FOLLOW_UP, follow_up_intervals=FOLLOW_UP_INTERVALS,
        allergy_classes=class_options(db), visit_open=visit_open, visit_editable=editable(e),
        intake=intake_for(db, e["id"]) if e else None,
        allergy_generics=[r[0] for r in db.execute("SELECT name FROM drug_generics WHERE active = 1 ORDER BY name")],
        **orders)


# --- patient view (the chart's overview) ---------------------------------------------------

def body_measures(sets):
    """Latest height, weight and BMI of the patient from the recorded vitals (newest first)."""
    out = {}
    for s in sets:
        for code, key in (("height_cm", "height"), ("weight_kg", "weight")):
            if key not in out and s["values"].get(code) is not None:
                out[key] = s["by_code"][code]["value"] if code in s["by_code"] else s["values"][code]
                out[key + "_at"] = s["recorded_at"]
        if "bmi" not in out and "bmi" in s["by_code"]:
            out["bmi"] = s["by_code"]["bmi"]["value"]
    return out


def view_range():
    """The patient view's date range (default: the last 30 days)."""
    today = date.today()
    try:
        d_to = date.fromisoformat(request.args.get("to") or today.isoformat())
    except ValueError:
        d_to = today
    try:
        d_from = date.fromisoformat(request.args.get("from") or (d_to - timedelta(days=30)).isoformat())
    except ValueError:
        d_from = d_to - timedelta(days=30)
    return (d_to, d_from) if d_from > d_to else (d_from, d_to)


def patient_view(db, visits, meds, reports, diag_results, vitals_history, dx, orders, notes):
    """Summary cards and the filtered visit list of the Patient view tab."""
    d_from, d_to = view_range()
    lo, hi = d_from.isoformat(), d_to.isoformat() + " 99"
    inside = lambda when: bool(when) and lo <= when <= hi
    rep = {"Critical": 0, "Abnormal": 0, "Normal": 0}
    for r in diag_results:
        if inside(r["authorised_at"]):
            rep["Critical" if r["criticals"] else "Abnormal" if r["flags"] else "Normal"] += 1
    for r in reports:
        if inside(r["report_date"]):
            rep["Abnormal" if r["abnormal"] else "Normal"] += 1
    vit = {"Critical": 0, "Abnormal": 0, "Normal": 0}
    for s in vitals_history:
        if inside(s["recorded_at"]):
            flags = [f for f, _n in s["abnormal"]]
            vit["Critical" if "critical" in flags else "Abnormal" if flags else "Normal"] += 1
    stat = lambda m: "STAT" in (m["frequency"] or "").upper()
    med = {"Stat": sum(1 for m in meds if m["status"] == "Active" and stat(m)),
           "Current": sum(1 for m in meds if m["status"] == "Active" and not stat(m)),
           "Past": sum(1 for m in meds if m["status"] != "Active")}
    vtype, q = request.args.get("vtype", ""), request.args.get("q", "").strip().lower()
    with_vitals = {s["encounter_id"] for s in vitals_history}
    per_visit = {}
    for o in orders:
        if o["status"] != "Cancelled":
            c = per_visit.setdefault(o["encounter_id"], {"orders": 0, "lab": 0, "rad": 0, "results": 0})
            c["orders"] += 1
            name = (o["category_name"] or "").lower()
            if "lab" in name:
                c["lab"] += 1
            elif name in ("radiology", "cardiology"):
                c["rad"] += 1
            c["results"] += 1 if o["result_id"] else 0
    note_count = {}
    for n in notes:
        note_count[n["encounter_id"]] = note_count.get(n["encounter_id"], 0) + 1
    rows = []
    for v in visits:
        if not inside(v["encounter_at"]) or (vtype and v["encounter_type"] != vtype):
            continue
        diag = "; ".join(d["description"] for d in dx.get(v["id"], []))
        if q and q not in " ".join(str(x or "") for x in (v["encounter_no"], v["doctor_name"], v["department_name"],
                                                         v["chief_complaint"], diag)).lower():
            continue
        rows.append({"v": v, "diag": diag, "vitals": v["id"] in with_vitals, "notes": note_count.get(v["id"], 0),
                     **per_visit.get(v["id"], {"orders": 0, "lab": 0, "rad": 0, "results": 0})})
    return {"from": d_from.isoformat(), "to": d_to.isoformat(), "vtype": vtype, "q": request.args.get("q", ""),
            "reports": rep, "vitals": vit, "meds": med, "visits": rows}


@bp.route("/encounter/<int:eid>/edit", methods=("POST",))
@requires("emr_patients", "consult")
def edit_visit(eid):
    """Open a closed visit for changes (until 23:59 of the day it was closed); 'done' ends the editing."""
    from .encounters import get_encounter
    e = get_encounter(eid)
    editing = [x for x in session.get("editing_visits", []) if x != eid]
    if request.form.get("done"):
        session["editing_visits"] = editing
    elif e["status"] != "Closed":
        flash("Only a closed visit needs to be opened for editing.", "error")
    elif not editable(e):
        flash(EDIT_CLOSED, "error")
    else:
        session["editing_visits"] = editing + [eid]
        audit("edit", "encounter", eid)
        get_db().commit()
        flash(f"Editing the closed visit {e['encounter_no']}: changes are allowed until 23:59 today.", "success")
    return chart_redirect(e["patient_id"], eid, request.form.get("tab") or "consultation")


def chart_redirect(pid, eid, tab):
    return redirect(url_for("emr.chart", pid=pid, eid=eid or None, tab=tab))


@bp.route("/encounter/<int:eid>/notes", methods=("POST",))
@saves_for("visit")
@requires("emr_patients", "consult")
def save_notes(eid):
    from .encounters import close, get_encounter
    e = get_encounter(eid)
    if e["status"] == "Cancelled":
        abort(400, "This encounter is cancelled.")
    if not editable(e):
        flash(EDIT_CLOSED, "error")
        return chart_redirect(e["patient_id"], eid, "consultation")
    db = get_db()
    # the follow-up recommendation is part of the consultation: validate it before any write
    entry = bool(request.form.get("entry"))
    fu = request.form.get("follow_up", "") if entry else ""
    interval = request.form.get("follow_up_interval", "") if entry else ""
    advice = request.form.get("follow_up_advice", "").strip()[:500] if entry else ""
    fu_errors = []
    if fu and fu not in FOLLOW_UP:
        fu_errors.append("Choose yes or no for the follow-up.")
    elif fu == "Yes" and interval not in FOLLOW_UP_INTERVALS:
        fu_errors.append("Choose when the patient should come back.")
    if fu_errors:
        for msg in fu_errors:
            flash(msg, "error")
        return chart_redirect(e["patient_id"], eid, "consultation")
    # a template note filled in on the EMR entry: checked first, so nothing is saved when it is incomplete
    tpl, structure, vals = None, [], {}
    tid = request.form.get("note_template_id", type=int)
    if tid:
        tpl = entry_template(db, e, tid)
        structure = structure_for(db, tpl, e["gender"], e["date_of_birth"])
        vals, missing = read_values(structure, request.form)
        if vals and missing:
            flash("The note is not saved – required: " + ", ".join(missing) + ". Nothing was saved.", "error")
            return chart_redirect(e["patient_id"], eid, "consultation")
    if "notes" in request.form:  # inpatients: round notes are template notes only
        db.execute("UPDATE encounters SET notes = ? WHERE id = ?", (request.form.get("notes", "").strip() or None, eid))
    if vals:
        create_note(db, e, tpl, structure, vals)
    if request.form.get("entry"):  # the EMR entry: complaints picked from the master, ICD-10 diagnoses
        save_entry(db, e, request.form)
        if fu:
            db.execute("""UPDATE encounters SET follow_up = ?, follow_up_interval = ?, follow_up_advice = ?,
                          follow_up_by = ?, follow_up_at = datetime('now', 'localtime') WHERE id = ?""",
                       (fu, interval if fu == "Yes" else None, advice or None, g.user["id"], eid))
    elif "chief_complaint" in request.form:
        db.execute("UPDATE encounters SET chief_complaint = ? WHERE id = ?",
                   (request.form["chief_complaint"].strip()[:500] or None, eid))
    audit("notes", "encounter", eid)
    closing = request.form.get("close") and e["status"] == "Open" and e["encounter_type"] != "IP"  # IP: closed at discharge
    completing = closing or bool(request.form.get("complete"))  # "Save & complete EMR": orders / medicines skipped
    if closing:
        close(db, e)
    if completing:
        complete_emr(db, e)
    db.commit()
    what = "Round" if e["encounter_type"] == "IP" else "Consultation"
    flash(f"{what} saved" + (f" with the {tpl['name']} note" if vals else "") +
          (" and the visit closed." if closing else
           " and today's round completed." if completing and what == "Round" else
           " and the EMR note completed." if completing else "."), "success")
    if closing:
        return redirect(url_for("emr.index"))
    if completing:
        return chart_redirect(e["patient_id"], eid, "overview")
    return chart_redirect(e["patient_id"], eid, "orders")  # next step: service orders (optional)


def complete_emr(db, e):
    """The doctor has been through consultation, orders and medicines: the EMR note is complete."""
    db.execute("UPDATE encounters SET emr_completed_at = datetime('now', 'localtime'), emr_completed_by = ? WHERE id = ?",
               (g.user["id"], e["id"]))
    audit("emr_complete", "encounter", e["id"])


@bp.route("/encounter/<int:eid>/complete", methods=("POST",))
@saves_for("visit")
@requires("emr_patients", "consult")
def complete(eid):
    """Last step of the EMR entry (after the optional medicines)."""
    from .encounters import get_encounter
    e = get_encounter(eid)
    chart_patient(e["patient_id"])
    if e["status"] == "Cancelled":
        abort(400, "This encounter is cancelled.")
    if not editable(e):
        flash(EDIT_CLOSED, "error")
        return chart_redirect(e["patient_id"], eid, "medications")
    db = get_db()
    complete_emr(db, e)
    db.commit()
    flash("Today's round completed." if e["encounter_type"] == "IP" else "EMR note completed.", "success")
    return chart_redirect(e["patient_id"], eid, "overview")


def entry_template(db, e, tid):
    """A note template the user may fill in on this visit (404 otherwise)."""
    t = next((x for x in available(db, "emr", e) if x["id"] == tid and can_fill(x["template_type"])), None)
    if t is None:
        abort(404)
    return t


@bp.route("/encounter/<int:eid>/note-form")
@requires("emr_patients", "consult")
@json_endpoint  # an HTML fragment for the entry script; errors come back as JSON like the other helpers
def note_form(eid):
    """The headings of a note template, to fill in inside the EMR entry."""
    from .encounters import get_encounter
    db = get_db()
    e = get_encounter(eid)
    chart_patient(e["patient_id"])
    t = entry_template(db, e, request.args.get("template_id", type=int))
    return render_template("emr/_note_fields.html", t=t, structure=structure_for(db, t, e["gender"], e["date_of_birth"]))


@bp.route("/icd10")
@requires("emr_patients", "view")
@json_endpoint
def icd_search():
    """ICD-10 codes for the diagnosis picker: matches for q, or the user's most used codes."""
    db = get_db()
    q = request.args.get("q", "")
    rows = search_icd(db, q) if q.strip() else frequent_icd(db, g.user["id"])
    return {"frequent": not q.strip(), "results": [dict(r) for r in rows]}


def check_prescription(db, pid, f):
    """A prescription from the form checked like the EMR does it: (data, allergy matches, interaction alerts,
    error or None). Alerts need the form's allergy_reason / interaction_reason."""
    from .fields import lookups
    data = {k: f.get(k, "").strip()[:200] or None
            for k in ("drug", "dose", "route", "frequency", "duration", "instructions")}
    data["start_date"] = f.get("start_date") or date.today().isoformat()
    lk = lookups()
    picked, pick_error = from_master(db, f)  # generic → recommended dose → brand
    if picked:
        data.update(picked)
    found, rx_alerts = [], []
    if pick_error:
        return data, found, rx_alerts, pick_error
    if not data["drug"]:
        return data, found, rx_alerts, "Choose the generic and recommended dose (or type the medicine name)."
    if data["route"] and data["route"] not in lk["med_route"]:
        return data, found, rx_alerts, "Choose a valid route."
    if data["frequency"] and data["frequency"] not in lk["med_frequency"]:
        return data, found, rx_alerts, "Choose a valid frequency."
    found = matches(db, pid, data.get("generic_id"), None if data.get("generic_id") else data["drug"])
    if found and not f.get("allergy_reason", "").strip():
        return data, found, rx_alerts, (f"Allergy alert – {data['drug']} matches: " + "; ".join(describe(a) for a in found)
                                        + ". Give the reason to prescribe it anyway.")
    rx_alerts = [a for a in ix.check(db, pid, data.get("generic_id"), None if data.get("generic_id") else data["drug"])
                 if a["reason"]]
    if rx_alerts and not f.get("interaction_reason", "").strip():
        return data, found, rx_alerts, (f"{data['drug']}: " + " ".join(a["text"] for a in rx_alerts) +
                                        " Give the reason to prescribe it anyway.")
    return data, found, rx_alerts, None


def insert_medication(db, pid, e, data, order_set_id=None):
    """Save a checked prescription (`check_prescription` data) on the visit e (None: home medication). A visit's
    prescription goes to the pharmacy (Pending). Returns the medication id; the caller audits and commits."""
    db.must_hold("patient", ("patients", pid))
    cols = {**data, "patient_id": pid, "encounter_id": e["id"] if e else None, "created_by": g.user["id"],
            "dispense_status": "Pending" if e else None, "order_set_id": order_set_id}
    mid = db.execute(f"INSERT INTO medications ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values())).lastrowid
    from .contracts import flag_medication
    flag_medication(db, e, mid)  # PC: an outpatient medicine the insurer's contract holds for approval (fail open)
    return mid


@bp.route("/patient/<int:pid>/medications", methods=("POST",))
@saves_for("patient")
@requires("emr_patients", "consult")
def add_medication(pid):
    chart_patient(pid)
    eid = request.form.get("eid", type=int)
    e = chart_encounter(pid, eid)
    f = request.form
    data, found, rx_alerts, error = check_prescription(get_db(), pid, f)
    if not error and e is not None and e["status"] == "Cancelled":
        error = "This encounter is cancelled."
    elif not error and e is not None and not editable(e):
        error = EDIT_CLOSED
    if error:
        flash(error, "error")
    else:
        db = get_db()
        mid = insert_medication(db, pid, e, data)
        if found:
            record_overrides(db, pid, found, "Prescribe", data["drug"], f["allergy_reason"].strip(), medication_id=mid)
        if rx_alerts:
            ix.record_overrides(db, pid, rx_alerts, data["drug"], f["interaction_reason"].strip()[:300], mid)
        audit("create", "medication", mid)
        done = f.get("complete") and e is not None  # "Save & complete EMR" with a medicine still in the form
        if done:
            complete_emr(db, e)
        db.commit()
        overridden = [w for w, hit in (("allergy", found), ("interaction / duplicate", rx_alerts)) if hit]
        flash(f"{data['drug']} added to active medications" +
              (f" ({' and '.join(overridden)} alert overridden)." if overridden else "."), "success")
        if done:
            flash("Today's round completed." if e["encounter_type"] == "IP" else "EMR note completed.", "success")
            return chart_redirect(pid, eid, "overview")
    return chart_redirect(pid, eid, "medications")


def get_med(mid):
    m = get_db().execute("SELECT * FROM medications WHERE id = ? AND deleted = 0", (mid,)).fetchone()
    if m is None:
        abort(404)
    chart_patient(m["patient_id"])
    return m


@bp.route("/medication/<int:mid>/stop", methods=("POST",))
@saves_for("medicine")
@requires("emr_patients", "consult")
def stop_medication(mid):
    m = get_med(mid)
    if m["status"] == "Active":
        db = get_db()
        db.execute("""UPDATE medications SET status = 'Stopped', stop_reason = ?, stopped_by = ?,
                      stopped_at = datetime('now', 'localtime') WHERE id = ?""",
                   (request.form.get("reason", "").strip()[:200] or None, g.user["id"], mid))
        audit("stop", "medication", mid)
        db.commit()
        flash(f"{m['drug']} stopped.", "success")
    return chart_redirect(m["patient_id"], request.form.get("eid", type=int), "medications")


@bp.route("/medication/<int:mid>/delete", methods=("POST",))
@saves_for("medicine")
@requires("emr_patients", "consult")
def delete_medication(mid):
    from .recycle import soft_delete
    m = get_med(mid)
    db = get_db()
    soft_delete(db, "medication", mid)
    db.commit()
    flash(f"{m['drug']} removed (entered in error). It can be restored from Master → Deleted Records.", "success")
    return chart_redirect(m["patient_id"], request.form.get("eid", type=int), "medications")


@bp.route("/patient/<int:pid>/reports", methods=("POST",))
@requires("emr_patients", "consult")
def add_report(pid):
    from .fields import lookups
    chart_patient(pid)
    eid = request.form.get("eid", type=int)
    e = chart_encounter(pid, eid)
    f = request.form
    data = {"report_type": f.get("report_type", ""), "title": f.get("title", "").strip()[:150],
            "report_date": f.get("report_date") or date.today().isoformat(),
            "result": f.get("result", "").strip()[:5000] or None, "abnormal": 1 if f.get("abnormal") else 0}
    upload = request.files.get("file")
    ext = upload.filename.rsplit(".", 1)[-1].lower() if upload and upload.filename and "." in upload.filename else ""
    if data["report_type"] not in lookups()["report_type"]:
        flash("Choose the report type.", "error")
    elif not data["title"]:
        flash("Enter the report name (e.g. CBC, Chest X-ray).", "error")
    elif upload and upload.filename and upload_check(upload, REPORT_EXT)[1]:
        flash("The file must be a PDF or an image (JPG, PNG, WEBP).", "error")
    elif not data["result"] and not (upload and upload.filename):
        flash("Enter the result or attach the report file.", "error")
    else:
        db = get_db()
        if upload and upload.filename:
            name = f"report-{pid}-{secrets.token_hex(6)}.{ext}"
            upload.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
            data["file"] = name
        cols = {**data, "patient_id": pid, "encounter_id": e["id"] if e else None, "created_by": g.user["id"]}
        rid = db.execute(f"INSERT INTO clinical_reports ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
        audit("create", "clinical_report", rid)
        db.commit()
        flash(f"Report {data['title']} added.", "success")
    return chart_redirect(pid, eid, "reports")


def get_report(rid):
    r = get_db().execute("SELECT * FROM clinical_reports WHERE id = ? AND deleted = 0", (rid,)).fetchone()
    if r is None:
        abort(404)
    chart_patient(r["patient_id"])
    return r


@bp.route("/patient/<int:pid>/photo")
@requires("emr_patients", "view")
def photo(pid):
    p = chart_patient(pid)
    if not p["photo"]:
        abort(404)
    from .uploads import IMAGES, send
    return send(p["photo"], IMAGES)


@bp.route("/report/<int:rid>/file")
@requires("emr_patients", "view")
def report_file(rid):
    r = get_report(rid)
    if not r["file"]:
        abort(404)
    from .uploads import send
    return send(r["file"], REPORT_EXT)


@bp.route("/report/<int:rid>/delete", methods=("POST",))
@requires("emr_patients", "consult")
def delete_report(rid):
    from .recycle import soft_delete
    r = get_report(rid)
    db = get_db()
    soft_delete(db, "clinical_report", rid)
    db.commit()
    flash(f"Report {r['title']} removed. It can be restored from Master → Deleted Records.", "success")
    return chart_redirect(r["patient_id"], request.form.get("eid", type=int), "reports")


@bp.route("/result/<int:rid>")
@requires("emr_patients", "view")
def diag_result(rid):
    """An authorised lab / radiology / cardiology result of the patient."""
    from .diagnostics import emr_result_page
    return emr_result_page(rid)


def prescription_context(db, eid):
    """The visit's medicines and diagnoses for a prescription print (shared with the front office)."""
    meds = db.execute("""SELECT * FROM medications WHERE encounter_id = ? AND deleted = 0
                         ORDER BY id""", (eid,)).fetchall()
    return meds, encounter_diagnoses(db, [eid])[eid]


@bp.route("/encounter/<int:eid>/prescription")
@requires("emr_patients", "print")
def prescription(eid):
    from .encounters import get_encounter
    e = get_encounter(eid)
    meds, diagnoses = prescription_context(get_db(), eid)
    audit("print_prescription", "encounter", eid)
    get_db().commit()
    return render_template("emr/prescription.html", e=e, meds=meds, diagnoses=diagnoses)
