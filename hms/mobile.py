"""Staff mobile pages (phone-sized): nurses and doctors.

Thin views over the existing data and forms – no new rules:
- Nurse: my assigned patients (else the selected station's), each with the doses due / overdue in the MAR window
  (12 hours back, 4 hours ahead) and the latest early-warning score; a dose is recorded through `mar.record` (allergy,
  double-check, verification and scan rules apply as on the desktop) and returns to the phone page; vitals open the
  existing vitals form.
- Doctor: today's outpatient list and my inpatients; a patient page with allergies, active medicines, the latest
  authorised results (flagged values first) and recent notes, with a link to the full chart.
Privileges are the existing ones: `nursing_mar:view` for the nurse pages, `emr_patients:view` for the doctor pages.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, g, redirect, render_template, url_for

from .db import get_db
from .modules import can, requires

bp = Blueprint("m", __name__, url_prefix="/m")


@bp.route("/")
def home():
    if g.user is None:
        return redirect(url_for("auth.login", next="/m/"))
    return render_template("mobile/home.html", nurse=can("nursing_mar"), doctor=can("emr_patients"))


@bp.route("/nurse")
@requires("nursing_mar", "view")
def nurse():
    from .ipd import inpatients
    from .mar import chart
    from .nursing_shift import _station, my_patients_of
    db = get_db()
    rows = my_patients_of(db, g.user["id"])
    mine = bool(rows)
    if not rows:
        st = _station(db)
        rows = inpatients(db, "AND sn.id = ?", [st["id"]]) if st else []
    now_ = datetime.now()
    out = []
    for a in rows:
        doses = [d for r in chart(db, a, now_ - timedelta(hours=12), now_ + timedelta(hours=4)) for d in r["doses"]
                 if d["state"] in ("Overdue", "Due")]
        ews = db.execute("""SELECT ews_score, ews_risk FROM vitals WHERE encounter_id = ? AND ews_score IS NOT NULL
                            ORDER BY recorded_at DESC LIMIT 1""", (a["encounter_id"],)).fetchone()
        out.append({"a": a, "due": sum(1 for d in doses if d["state"] == "Due"), "overdue": sum(1 for d in doses if d["state"] == "Overdue"),
                    "ews": ews})
    return render_template("mobile/nurse.html", rows=out, mine=mine)


@bp.route("/nurse/<int:aid>")
@requires("nursing_mar", "view")
def nurse_patient(aid):
    from .ipd import get_admission
    from .mar import STATUSES, chart
    db = get_db()
    a = get_admission(aid)
    now_ = datetime.now()
    rows = chart(db, a, now_ - timedelta(hours=12), now_ + timedelta(hours=4))
    doses = [{"med": r["med"], "d": d} for r in rows for d in r["doses"] if d["state"] in ("Overdue", "Due")]
    from .allergies import patient_allergies
    return render_template("mobile/nurse_patient.html", a=a, doses=doses, statuses=STATUSES,
                           allergies=patient_allergies(db, a["patient_id"]), day=now_.date().isoformat())


@bp.route("/doctor")
@requires("emr_patients", "view")
def doctor():
    from .emr import worklist
    from .ipd import inpatients
    db = get_db()
    doc = g.user["doctor_id"]
    op = worklist(db, date.today().isoformat(), doc)["all"] if doc else []
    ip = inpatients(db, "AND e.doctor_id = ?", [doc]) if doc else []
    return render_template("mobile/doctor.html", op=op, ip=ip, has_doctor=bool(doc))


@bp.route("/doctor/patient/<int:pid>")
@requires("emr_patients", "view")
def doctor_patient(pid):
    from .allergies import patient_allergies
    db = get_db()
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    results = db.execute("""SELECT o.service_name, r.authorised_at, r.impression,
                                   (SELECT group_concat(v.name || ' ' || COALESCE(v.value, '') || COALESCE(' ' || v.unit, '') || COALESCE(' ' || v.flag, ''), '; ')
                                    FROM diag_result_values v WHERE v.result_id = r.id AND v.flag IS NOT NULL AND v.flag != '') AS flagged
                            FROM diag_results r JOIN service_orders o ON o.id = r.order_id
                            WHERE o.patient_id = ? AND r.status = 'Authorised' ORDER BY r.authorised_at DESC LIMIT 10""", (pid,)).fetchall()
    meds = db.execute("""SELECT m.* FROM medications m JOIN encounters e ON e.id = m.encounter_id
                         WHERE e.patient_id = ? AND m.status = 'Active' AND m.deleted = 0 ORDER BY m.id DESC LIMIT 20""", (pid,)).fetchall()
    notes = db.execute("""SELECT n.template_name, n.recorded_at, u.full_name AS by_name FROM clinical_notes n LEFT JOIN users u ON u.id = n.recorded_by
                          WHERE n.patient_id = ? AND n.deleted = 0 ORDER BY n.recorded_at DESC LIMIT 5""", (pid,)).fetchall()
    return render_template("mobile/doctor_patient.html", p=p, results=results, meds=meds, notes=notes,
                           allergies=patient_allergies(db, pid))
