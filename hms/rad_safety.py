"""Radiology RAD-1 … RAD-4: scheduling by machine, safety screening, dose tracking, critical-finding calls.

RAD-1 bookings per machine (diag_resources of Radiology) – no overlap, not in downtime, default length by modality.
RAD-2 safety screening before the scan starts (ACR / SFDA radiation protection, MOH): pregnancy for women 12–50 years
on an ionising modality, contrast (previous reaction, eGFR, metformin), MRI safety (implants must be confirmed MR
conditional). Pregnant / unknown, previous contrast reaction or eGFR below 30 need a radiologist's approval (another
person); an implant not confirmed MR conditional blocks the MRI. `imaging.step('start')` refuses until it is cleared.
RAD-3 dose: CT, fluoroscopy and nuclear medicine need the dose before the exam is completed; a dose above the
service's diagnostic reference level (DRL) needs a justification; the patient's cumulative record.
RAD-4 findings: Critical / Urgent (ACR actionable finding levels 1–2) can't be authorised before the call to the
treating clinician is recorded (who, how, read-back); authorisation then opens a Notified critical alert that the
doctor acknowledges in the EMR (critical.py).
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .diagnostics import get_order
from .modules import can, requires

bp = Blueprint("radx", __name__, url_prefix="/radiology/x")

SECTION = "Radiology"
MODALITY_WORDS = (("MRI", ("mri", "magnetic resonance", "mr")), ("CT", ("ct", "computed tomography")),
                  ("Mammography", ("mammography", "mammogram")), ("Fluoroscopy", ("fluoroscopy", "barium")),
                  ("Nuclear medicine", ("nuclear", "scintigraphy", "pet", "spect")),
                  ("Ultrasound", ("ultrasound", "usg", "doppler", "sonography")), ("X-ray", ("x-ray", "xray", "radiograph", "x ray")))
IONISING = ("CT", "X-ray", "Fluoroscopy", "Nuclear medicine", "Mammography")
DOSE_REQUIRED = ("CT", "Fluoroscopy", "Nuclear medicine")
DEFAULT_MINUTES = {"MRI": 30, "CT": 15, "Ultrasound": 20, "X-ray": 10, "Mammography": 15, "Fluoroscopy": 30, "Nuclear medicine": 45,
                   "Other": 20}
PREGNANCY = ("Not pregnant", "Pregnant", "Unknown", "Not applicable")
DOSE_MEASURES = {"CT": ("DLP", "mGy·cm"), "Fluoroscopy": ("DAP", "Gy·cm²"), "Nuclear medicine": ("Activity", "MBq"),
                 "X-ray": ("DAP", "Gy·cm²"), "Mammography": ("AGD", "mGy")}
FINDING_LEVELS = ("Critical", "Urgent", "Incidental")
CALL_METHODS = ("Phone", "In person", "Secure message")
DOWN_REASONS = ("Maintenance", "Breakdown", "Quality control", "Other")


def _modality_in(text):
    import re
    words = " " + re.sub(r"[^a-z0-9]+", " ", (text or "").lower().replace("x-ray", "xray").replace("x ray", "xray")) + " "
    for m, keys in MODALITY_WORDS:
        for k in keys:
            k = " " + re.sub(r"[^a-z0-9]+", " ", k.replace("x-ray", "xray").replace("x ray", "xray")) + " "
            if k in words:
                return m
    return None


def modality_of(o):
    """The exam's modality: from the service sub-category first, then whole words of the service name."""
    return _modality_in(o["subcategory_name"]) or _modality_in(o["service_name"]) or "Other"


def machine_modality(res):
    return _modality_in(res["modality"]) or _modality_in(res["name"])


def _age(dob, on=None):
    try:
        b = date.fromisoformat(dob[:10])
    except (TypeError, ValueError):
        return None
    t = on or date.today()
    return t.year - b.year - ((t.month, t.day) < (b.month, b.day))


def screening_needs(o):
    """What screening the exam needs: pregnancy / MRI questions apply or not."""
    m = modality_of(o)
    age = _age(o["date_of_birth"])
    return {"modality": m, "pregnancy": m in IONISING + ("Other",) and o["gender"] == "Female" and age is not None and 12 <= age <= 50,
            "mri": m == "MRI"}


def approval_reasons(s, needs):
    out = []
    if needs["pregnancy"] and s["pregnancy"] in ("Pregnant", "Unknown"):
        out.append("Pregnancy is possible or confirmed for an ionising exam")
    if s["contrast"] and s["contrast_reaction"]:
        out.append("Previous reaction to contrast")
    if s["contrast"] and s["egfr"] is not None and s["egfr"] < 30:
        out.append("eGFR below 30 with contrast")
    if s["contrast"] and s["egfr"] is None:
        out.append("Contrast without an eGFR result")
    return out


def screening(db, oid):
    return db.execute("SELECT * FROM rad_screenings WHERE order_id = ?", (oid,)).fetchone()


def start_problem(db, o):
    """Called by imaging.step('start') for Radiology: the scan starts only after a complete, cleared screening."""
    s = screening(db, o["id"])
    if s is None:
        return "Complete the safety screening (pregnancy, contrast, MRI) before starting the exam."
    needs = screening_needs(o)
    if needs["mri"] and s["mri_implant"] and not s["mri_conditional"]:
        return "MRI blocked: the implant is not confirmed MR conditional."
    if approval_reasons(s, needs) and not s["approved_by"]:
        return "A radiologist must approve the exam first (see the safety screening)."
    return None


def complete_problem(db, o):
    """Called by imaging.step('complete'): CT, fluoroscopy and nuclear medicine need the dose."""
    m = modality_of(o)
    if m in DOSE_REQUIRED and not db.execute("SELECT 1 FROM rad_doses WHERE order_id = ?", (o["id"],)).fetchone():
        return f"Record the radiation dose ({DOSE_MEASURES[m][0]}) before completing the exam."
    return None


def authorise_problem(db, r):
    """Called before a Radiology report is signed: a Critical / Urgent finding needs the call recorded."""
    if r["section"] != SECTION:
        return None
    f = db.execute("SELECT * FROM rad_findings WHERE order_id = ?", (r["order_id"],)).fetchone()
    if f and f["level"] in ("Critical", "Urgent") and not f["called_at"]:
        return f"This report has a {f['level'].lower()} finding: record the call to the treating clinician before authorising."
    return None


def after_authorise(db, r):
    """A Critical / Urgent finding becomes a Notified critical alert for the doctor to acknowledge (critical.py)."""
    f = db.execute("SELECT * FROM rad_findings WHERE order_id = ?", (r["order_id"],)).fetchone()
    if not f or f["level"] not in ("Critical", "Urgent"):
        return
    o = db.execute("""SELECT o.id, o.patient_id, o.encounter_id, e.doctor_id FROM service_orders o
                      LEFT JOIN encounters e ON e.id = o.encounter_id WHERE o.id = ?""", (r["order_id"],)).fetchone()
    cur = db.execute("""INSERT OR IGNORE INTO critical_alerts (result_id, order_id, patient_id, encounter_id, doctor_id, summary, status,
                        notified_by, notified_at, notified_to, notify_method, read_back, notify_note)
                        VALUES (?, ?, ?, ?, ?, ?, 'Notified', ?, ?, ?, ?, 1, ?)""",
                     (r["id"], o["id"], o["patient_id"], o["encounter_id"], o["doctor_id"], f"{f['level']} imaging finding: {f['text']}"[:500],
                      f["called_by"], f["called_at"], f["called_to"], f["call_method"], "Radiology actionable finding"))
    if cur.rowcount:  # 0: the result already has its alert
        aid = db.execute("SELECT id FROM critical_alerts WHERE result_id = ?", (r["id"],)).fetchone()[0]
        audit("raise", "critical_alert", aid, "radiology finding")


# ---------------- RAD-1 machine schedule ----------------

def _machines(db):
    return db.execute("SELECT * FROM diag_resources WHERE section = ? AND active = 1 ORDER BY sort_order, name", (SECTION,)).fetchall()


def booking_problem(db, resource_id, start, minutes, ignore_id=0):
    end = start + timedelta(minutes=minutes)
    s, e = start.strftime("%Y-%m-%d %H:%M"), end.strftime("%Y-%m-%d %H:%M")
    clash = db.execute("""SELECT b.starts_at FROM rad_bookings b WHERE b.resource_id = ? AND b.id != ? AND b.status = 'Booked'
                          AND b.starts_at < ? AND b.ends_at > ?""", (resource_id, ignore_id, e, s)).fetchone()
    if clash:
        return f"The machine is booked at {clash['starts_at'][11:16]}: choose another time."
    down = db.execute("""SELECT reason FROM rad_downtime WHERE resource_id = ? AND starts_at < ? AND ends_at > ?""",
                      (resource_id, e, s)).fetchone()
    if down:
        return f"The machine is out of service then ({down['reason']})."
    return None


@bp.route("/schedule")
@requires("rad_worklist", "view")
def schedule():
    db = get_db()
    day = request.args.get("day") or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    bookings = db.execute("""SELECT b.*, o.service_name, o.order_no, p.full_name AS patient_name, p.mrn, r.name AS machine
                             FROM rad_bookings b JOIN service_orders o ON o.id = b.order_id JOIN patients p ON p.id = o.patient_id
                             JOIN diag_resources r ON r.id = b.resource_id
                             WHERE date(b.starts_at) = ? AND b.status = 'Booked' ORDER BY r.sort_order, r.name, b.starts_at""", (day,)).fetchall()
    down = db.execute("""SELECT d.*, r.name AS machine FROM rad_downtime d JOIN diag_resources r ON r.id = d.resource_id
                         WHERE date(d.starts_at) <= ? AND date(d.ends_at) >= ? ORDER BY d.starts_at""", (day, day)).fetchall()
    from .diagnostics import billed_orders
    waiting = billed_orders(db, SECTION, " AND (o.work_status IS NULL OR o.work_status = 'Acknowledged') AND NOT EXISTS "
                                         "(SELECT 1 FROM rad_bookings b WHERE b.order_id = o.id AND b.status = 'Booked')", [])
    return render_template("radiology/schedule.html", day=day, bookings=bookings, down=down, machines=_machines(db),
                           waiting=[{"o": o, "modality": modality_of(o)} for o in waiting], reasons=DOWN_REASONS)


@bp.route("/book", methods=("POST",))
@requires("rad_worklist", "edit")
def book():
    db = get_db()
    f = request.form
    o = get_order(db, f.get("order_id", type=int) or 0, SECTION)
    res = db.execute("SELECT * FROM diag_resources WHERE id = ? AND section = ? AND active = 1", (f.get("resource_id", type=int), SECTION)).fetchone()
    try:
        start = datetime.strptime((f.get("starts_at") or "").replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        start = None
    minutes = f.get("minutes", type=int) or DEFAULT_MINUTES[modality_of(o)]
    back = redirect(url_for("radx.schedule", day=start.date().isoformat() if start else None))
    problem = None
    if res is None or start is None:
        problem = "Choose the machine and the start time."
    elif start < datetime.now():
        problem = "The booking can't start in the past."
    elif machine_modality(res) and modality_of(o) != "Other" and machine_modality(res) != modality_of(o):
        problem = "This machine is for another modality: choose a machine for this exam."
    elif not 5 <= minutes <= 240:
        problem = "The exam length must be 5 to 240 minutes."
    elif db.execute("SELECT 1 FROM rad_bookings WHERE order_id = ? AND status = 'Booked'", (o["id"],)).fetchone():
        problem = "This exam is already booked: cancel that booking first."
    else:
        problem = booking_problem(db, res["id"], start, minutes)
    if problem:
        flash(problem, "error")
        return back
    bid = db.execute("""INSERT INTO rad_bookings (order_id, resource_id, starts_at, ends_at, minutes, booked_by) VALUES (?, ?, ?, ?, ?, ?)""",
                     (o["id"], res["id"], start.strftime("%Y-%m-%d %H:%M"), (start + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M"),
                      minutes, g.user["id"])).lastrowid
    db.execute("UPDATE service_orders SET resource_id = ? WHERE id = ?", (res["id"], o["id"]))
    audit("book", "rad_booking", bid, f"{o['order_no']} {res['name']} {start:%Y-%m-%d %H:%M}")
    db.commit()
    flash("Exam booked on the machine.", "success")
    return back


@bp.route("/book/<int:bid>/cancel", methods=("POST",))
@requires("rad_worklist", "edit")
def unbook(bid):
    db = get_db()
    b = db.execute("SELECT * FROM rad_bookings WHERE id = ?", (bid,)).fetchone()
    reason = " ".join((request.form.get("reason") or "").split())[:200]
    if b is None:
        abort(404)
    if b["status"] != "Booked" or not reason:
        flash("Give the reason for cancelling the booking.", "error")
    else:
        db.execute("UPDATE rad_bookings SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, bid))
        audit("cancel", "rad_booking", bid, reason)
        db.commit()
        flash("Booking cancelled.", "success")
    return redirect(url_for("radx.schedule", day=b["starts_at"][:10]))


@bp.route("/downtime", methods=("POST",))
@requires("rad_worklist", "edit")
def downtime():
    db = get_db()
    f = request.form
    res = db.execute("SELECT * FROM diag_resources WHERE id = ? AND section = ?", (f.get("resource_id", type=int), SECTION)).fetchone()
    try:
        s = datetime.strptime((f.get("starts_at") or "").replace("T", " ")[:16], "%Y-%m-%d %H:%M")
        e = datetime.strptime((f.get("ends_at") or "").replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        s = e = None
    if res is None or s is None or e <= s or f.get("reason") not in DOWN_REASONS:
        flash("Choose the machine, the reason and a downtime that ends after it starts.", "error")
        return redirect(url_for("radx.schedule"))
    did = db.execute("INSERT INTO rad_downtime (resource_id, starts_at, ends_at, reason, created_by) VALUES (?, ?, ?, ?, ?)",
                     (res["id"], s.strftime("%Y-%m-%d %H:%M"), e.strftime("%Y-%m-%d %H:%M"), f.get("reason"), g.user["id"])).lastrowid
    hit = db.execute("""SELECT COUNT(*) FROM rad_bookings WHERE resource_id = ? AND status = 'Booked' AND starts_at < ? AND ends_at > ?""",
                     (res["id"], e.strftime("%Y-%m-%d %H:%M"), s.strftime("%Y-%m-%d %H:%M"))).fetchone()[0]
    audit("downtime", "diag_resource", res["id"], f"{s:%Y-%m-%d %H:%M}–{e:%Y-%m-%d %H:%M}")
    db.commit()
    if not hit:
        flash("Downtime saved.", "success")
    elif hit == 1:
        flash("Downtime saved. One booking on the machine falls in it: move it.", "warning")
    else:
        flash(f"Downtime saved. {hit} bookings on the machine fall in it: move them.", "warning")
    return redirect(url_for("radx.schedule", day=s.date().isoformat()))


# ---------------- RAD-2 safety screening ----------------

@bp.route("/order/<int:oid>/screening", methods=("GET", "POST"))
@requires("rad_worklist", "view")
def screen(oid):
    db = get_db()
    o = get_order(db, oid, SECTION)
    needs = screening_needs(o)
    s = screening(db, oid)
    if request.method == "POST":
        from .modules import require
        require("rad_worklist", "edit")
        f = request.form
        redo = " ".join((f.get("redo_reason") or "").split())[:300]
        if s is not None:
            if o["work_status"] not in (None, "Acknowledged", "Arrived"):
                flash("The exam has started: the screening can't be changed.", "error")
                return redirect(request.url)
            if not redo:
                flash("Give the reason for changing the screening.", "error")
                return redirect(request.url)
        problems = []
        preg = f.get("pregnancy") if needs["pregnancy"] else "Not applicable"
        if needs["pregnancy"] and preg not in PREGNANCY[:3]:
            problems.append("Record the pregnancy status (woman 12–50 years, ionising exam).")
        contrast = 1 if f.get("contrast") == "1" else 0
        try:
            egfr = f.get("egfr", type=finite_float)
        except ValueError:
            egfr = None
        no_egfr = contrast and f.get("egfr_unavailable") == "1"
        if contrast and not no_egfr and (egfr is None or not 1 <= egfr <= 200):
            problems.append("Contrast exam: enter the patient's eGFR (mL/min/1.73 m²), or tick that no result is available.")
        if no_egfr:
            egfr = None
        if needs["mri"] and f.get("mri_implant") not in ("0", "1"):
            problems.append("MRI: answer whether the patient has an implant, pacemaker or metal fragment.")
        if problems:
            for m in problems:
                flash(m, "error")
            return redirect(request.url)
        if s is not None:
            db.execute("DELETE FROM rad_screenings WHERE id = ?", (s["id"],))
            audit("rescreen", "service_order", oid, redo)
        db.execute("""INSERT INTO rad_screenings (order_id, pregnancy, lmp, contrast, contrast_reaction, egfr, metformin, mri_implant,
                      mri_conditional, note, screened_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (oid, preg, (f.get("lmp") or "").strip() or None, contrast, 1 if contrast and f.get("contrast_reaction") else 0,
                    egfr if contrast else None, 1 if contrast and f.get("metformin") else 0,
                    1 if needs["mri"] and f.get("mri_implant") == "1" else 0, 1 if f.get("mri_conditional") else 0,
                    " ".join((f.get("note") or "").split())[:300] or None, g.user["id"]))
        if s is None:
            audit("screen", "service_order", oid)
        db.commit()
        s = screening(db, oid)
        reasons = approval_reasons(s, needs)
        if needs["mri"] and s["mri_implant"] and not s["mri_conditional"]:
            flash("MRI blocked: the implant is not confirmed MR conditional.", "error")
        elif reasons:
            flash("Radiologist approval needed.", "warning")
            for r in reasons:
                flash(r, "warning")
        else:
            flash("Screening complete: the exam can start.", "success")
        if s["metformin"] and egfr is not None and egfr < 30:
            flash("Metformin with eGFR below 30: tell the doctor to hold metformin after iodinated contrast.", "warning")
        return redirect(request.url)
    reasons = approval_reasons(s, needs) if s else []
    return render_template("radiology/screening.html", o=o, needs=needs, s=s, reasons=reasons, pregnancy=PREGNANCY, redo=bool(request.args.get("redo")),
                           may_approve=can("rad_authorise", "level1"))


@bp.route("/order/<int:oid>/approve", methods=("POST",))
@requires("rad_authorise", "level1")
def approve(oid):
    db = get_db()
    o = get_order(db, oid, SECTION)
    s = screening(db, oid)
    just = " ".join((request.form.get("justification") or "").split())[:500]
    back = redirect(url_for("radx.screen", oid=oid))
    if s is None or not approval_reasons(s, screening_needs(o)):
        flash("Nothing on this screening needs approval.", "error")
    elif s["approved_by"]:
        flash("Already approved.", "error")
    elif s["screened_by"] == g.user["id"]:
        flash("The approval must come from a radiologist other than the person who screened the patient.", "error")
    elif not just:
        flash("Write the justification (benefit outweighs the risk, precautions taken).", "error")
    else:
        db.execute("UPDATE rad_screenings SET approved_by = ?, approved_at = datetime('now', 'localtime'), justification = ? WHERE id = ?",
                   (g.user["id"], just, s["id"]))
        audit("approve", "rad_screening", s["id"], just)
        db.commit()
        flash("Exam approved by the radiologist.", "success")
    return back


# ---------------- RAD-3 dose ----------------

@bp.route("/order/<int:oid>/dose", methods=("POST",))
@requires("rad_worklist", "edit")
def dose(oid):
    db = get_db()
    o = get_order(db, oid, SECTION)
    m = modality_of(o)
    back = redirect(url_for("radx.screen", oid=oid))
    try:
        value = request.form.get("value", type=finite_float)
        ctdi = request.form.get("ctdivol", type=finite_float)
    except ValueError:
        value = ctdi = None
    if m not in DOSE_MEASURES:
        flash("This exam doesn't use ionising radiation.", "error")
        return back
    if value is None or value <= 0:
        flash(f"Enter the {DOSE_MEASURES[m][0]} ({DOSE_MEASURES[m][1]}).", "error")
        return back
    drl = db.execute("SELECT value FROM rad_drl WHERE service_id = ? AND measure = ?", (o["service_id"], DOSE_MEASURES[m][0])).fetchone()
    above = 1 if drl and value > drl["value"] else 0
    just = " ".join((request.form.get("justification") or "").split())[:300]
    if above and not just:
        flash(f"The dose is above the reference level ({drl['value']} {DOSE_MEASURES[m][1]}): give the justification.", "error")
        return back
    db.execute("""INSERT INTO rad_doses (order_id, patient_id, modality, measure, value, unit, ctdivol, above_drl, justification, recorded_by)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT (order_id) DO UPDATE SET value = excluded.value, ctdivol = excluded.ctdivol, above_drl = excluded.above_drl,
                  justification = excluded.justification, recorded_by = excluded.recorded_by""",
               (oid, o["patient_id"], m, DOSE_MEASURES[m][0], value, DOSE_MEASURES[m][1], ctdi if m == "CT" else None, above, just or None,
                g.user["id"]))
    audit("dose", "service_order", oid, f"{DOSE_MEASURES[m][0]} {value}{' above DRL' if above else ''}")
    db.commit()
    flash("Dose recorded.", "success")
    return back


@bp.route("/drl", methods=("POST",))
@requires("rad_authorise", "level1")
def drl_save():
    db = get_db()
    sid = request.form.get("service_id", type=int)
    measure = request.form.get("measure")
    try:
        value = request.form.get("value", type=finite_float)
    except ValueError:
        value = None
    if not sid or measure not in {m for m, _u in DOSE_MEASURES.values()} or not value or value <= 0:
        flash("Choose the service, the measure and the reference level.", "error")
    else:
        db.execute("""INSERT INTO rad_drl (service_id, measure, value) VALUES (?, ?, ?)
                      ON CONFLICT (service_id, measure) DO UPDATE SET value = excluded.value""", (sid, measure, value))
        audit("drl", "service", sid, f"{measure} {value}")
        db.commit()
        flash("Reference level saved.", "success")
    return redirect(url_for("radx.doses"))


@bp.route("/doses")
@requires("rad_worklist", "view")
def doses():
    db = get_db()
    mrn = (request.args.get("mrn") or "").strip()
    where, args = "", []
    if mrn:
        where, args = " AND p.mrn = ?", [mrn]
    rows = db.execute(f"""SELECT d.*, o.service_name, o.order_no, p.full_name AS patient_name, p.mrn FROM rad_doses d
                          JOIN service_orders o ON o.id = d.order_id JOIN patients p ON p.id = d.patient_id
                          WHERE 1 = 1 {where} ORDER BY d.recorded_at DESC LIMIT 300""", args).fetchall()
    totals = db.execute(f"""SELECT d.measure, d.unit, ROUND(SUM(d.value), 2) AS total, COUNT(*) AS n FROM rad_doses d
                            JOIN patients p ON p.id = d.patient_id WHERE 1 = 1 {where} GROUP BY d.measure, d.unit""", args).fetchall() if mrn else []
    drls = db.execute("""SELECT r.*, s.name AS service_name FROM rad_drl r JOIN services s ON s.id = r.service_id ORDER BY s.name""").fetchall()
    services = db.execute("""SELECT s.id, s.name FROM services s JOIN service_categories c ON c.id = s.category_id
                             WHERE c.section = ? AND s.active = 1 ORDER BY s.name""", (SECTION,)).fetchall()
    return render_template("radiology/doses.html", rows=rows, totals=totals, mrn=mrn, drls=drls, services=services,
                           measures=sorted({m for m, _u in DOSE_MEASURES.values()}))


# ---------------- RAD-4 actionable findings ----------------

@bp.route("/order/<int:oid>/finding", methods=("POST",))
@requires("rad_worklist", "create")
def finding(oid):
    db = get_db()
    o = get_order(db, oid, SECTION)
    level = request.form.get("level")
    text = " ".join((request.form.get("text") or "").split())[:500]
    back = redirect(url_for("radiology.report", oid=oid))
    if o["work_status"] not in ("Completed", "Resulted"):
        flash("Flag the finding while the report is open (before authorisation).", "error")
    elif level not in FINDING_LEVELS or not text:
        flash("Choose the finding level and describe the finding.", "error")
    else:
        db.execute("""INSERT INTO rad_findings (order_id, level, text, flagged_by) VALUES (?, ?, ?, ?)
                      ON CONFLICT (order_id) DO UPDATE SET level = excluded.level, text = excluded.text, flagged_by = excluded.flagged_by,
                      called_to = CASE WHEN rad_findings.level = excluded.level AND rad_findings.text = excluded.text THEN rad_findings.called_to END,
                      call_method = CASE WHEN rad_findings.level = excluded.level AND rad_findings.text = excluded.text THEN rad_findings.call_method END,
                      called_by = CASE WHEN rad_findings.level = excluded.level AND rad_findings.text = excluded.text THEN rad_findings.called_by END,
                      called_at = CASE WHEN rad_findings.level = excluded.level AND rad_findings.text = excluded.text THEN rad_findings.called_at END""",
                   (oid, level, text, g.user["id"]))
        audit("finding", "service_order", oid, level)
        db.commit()
        flash("Finding flagged. Critical and urgent findings must be phoned to the treating clinician before authorisation."
              if level != "Incidental" else "Incidental finding flagged for follow-up.", "warning" if level != "Incidental" else "success")
    return back


@bp.route("/order/<int:oid>/call", methods=("POST",))
@requires("rad_worklist", "create")
def call(oid):
    db = get_db()
    get_order(db, oid, SECTION)
    f = db.execute("SELECT * FROM rad_findings WHERE order_id = ?", (oid,)).fetchone()
    to = " ".join((request.form.get("called_to") or "").split())[:120]
    method = request.form.get("method")
    back = redirect(url_for("radiology.report", oid=oid))
    if f is None or f["level"] == "Incidental":
        flash("Only a critical or urgent finding needs a call.", "error")
    elif f["called_at"]:
        flash("The call is already recorded.", "error")
    elif not to or method not in CALL_METHODS or not request.form.get("read_back"):
        flash("Record who was told, how, and that they read the finding back.", "error")
    else:
        db.execute("""UPDATE rad_findings SET called_to = ?, call_method = ?, called_by = ?, called_at = datetime('now', 'localtime')
                      WHERE id = ?""", (to, method, g.user["id"], f["id"]))
        audit("call", "service_order", oid, f"{f['level']} to {to} by {method}")
        db.commit()
        flash("Call recorded.", "success")
    return back


@bp.app_context_processor
def helpers():
    def rad_finding(oid):
        return get_db().execute("SELECT * FROM rad_findings WHERE order_id = ?", (oid,)).fetchone()
    return {"rad_finding": rad_finding, "RAD_FINDING_LEVELS": FINDING_LEVELS, "RAD_CALL_METHODS": CALL_METHODS}
