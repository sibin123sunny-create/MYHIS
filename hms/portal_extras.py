"""Patient portal extras (P-7 … P-9): discharge summaries, satisfaction surveys and patient-reported outcomes (PROs).

P-7 the verified discharge summary of a discharged admission is shown in the portal (the patient's copy).
P-8 satisfaction survey: one per finished visit or discharge, within 30 days; five ratings (1–5), likelihood to
recommend (0–10, NPS) and a comment; low scores are listed for the patient-experience team; NPS = % promoters (9–10)
− % detractors (0–6).
P-9 PROs: a doctor sends a questionnaire (PHQ-9, GAD-7 – public domain – or pain 0–10) to the patient's portal; the
patient answers; the score and severity show on the EMR chart; PHQ-9 item 9 (thoughts of self-harm) answered above 0
raises an urgent alert for the doctor, and the patient is shown where to get help at once.
"""
import json
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires
from .portal import portal_required

bp = Blueprint("portalx", __name__, url_prefix="/portal/more")
staff_bp = Blueprint("prodoc", __name__, url_prefix="/emr/pro")

SURVEY_QUESTIONS = ("Booking the appointment was easy", "The waiting time was acceptable", "The doctor explained things clearly",
                    "Staff were courteous and respectful", "The place was clean")
SURVEY_DAYS = 30
CHOICES_0_3 = ("Not at all", "Several days", "More than half the days", "Nearly every day")
INSTRUMENTS = {
    "PHQ-9": {"label": "Depression (PHQ-9)", "choices": CHOICES_0_3,
              "items": ("Little interest or pleasure in doing things", "Feeling down, depressed, or hopeless",
                        "Trouble falling or staying asleep, or sleeping too much", "Feeling tired or having little energy",
                        "Poor appetite or overeating", "Feeling bad about yourself, or that you are a failure",
                        "Trouble concentrating on things", "Moving or speaking slowly, or being fidgety or restless",
                        "Thoughts that you would be better off dead, or of hurting yourself"),
              "bands": ((20, "Severe"), (15, "Moderately severe"), (10, "Moderate"), (5, "Mild"), (0, "Minimal"))},
    "GAD-7": {"label": "Anxiety (GAD-7)", "choices": CHOICES_0_3,
              "items": ("Feeling nervous, anxious, or on edge", "Not being able to stop or control worrying",
                        "Worrying too much about different things", "Trouble relaxing", "Being so restless that it is hard to sit still",
                        "Becoming easily annoyed or irritable", "Feeling afraid as if something awful might happen"),
              "bands": ((15, "Severe"), (10, "Moderate"), (5, "Mild"), (0, "Minimal"))},
    "PAIN": {"label": "Pain score (0–10)", "choices": tuple(str(i) for i in range(11)),
             "items": ("Your pain on average over the last 24 hours",),
             "bands": ((7, "Severe"), (4, "Moderate"), (1, "Mild"), (0, "None"))},
}
PRO_DAYS = 14


def severity(code, score):
    return next(label for cut, label in INSTRUMENTS[code]["bands"] if score >= cut)


def score_answers(code, answers):
    total = sum(answers)
    alert = 1 if code == "PHQ-9" and answers[8] > 0 else 0
    return total, severity(code, total), alert


# ---------------- P-7 discharge summaries ----------------

@bp.route("/discharge")
@portal_required
def discharge():
    db = get_db()
    rows = db.execute("""SELECT s.*, a.admitted_at, a.discharged_at FROM discharge_summaries s JOIN admissions a ON a.id = s.admission_id
                         WHERE a.patient_id = ? AND a.status = 'Discharged' AND s.status = 'Verified' ORDER BY a.discharged_at DESC""",
                      (g.portal_pid,)).fetchall()
    sid = request.args.get("sid", type=int)
    shown = next((r for r in rows if r["id"] == sid), None) if sid else None
    from .ipd.summary import SECTIONS
    audit("portal_view_discharge", "patient", g.portal_pid, f"portal account {g.portal_account['id']}")
    db.commit()
    return render_template("portal/discharge.html", rows=rows, shown=shown, sections=SECTIONS)


# ---------------- P-8 satisfaction surveys ----------------

def survey_due(db, pid):
    """Finished visits / discharges of the last 30 days without a survey."""
    since = (date.today() - timedelta(days=SURVEY_DAYS)).isoformat()
    return db.execute("""SELECT e.id, e.encounter_no, e.encounter_type, COALESCE(e.closed_at, e.encounter_at) AS at, d.full_name AS doctor_name
                         FROM encounters e LEFT JOIN doctors d ON d.id = e.doctor_id
                         WHERE e.patient_id = ? AND e.status = 'Closed' AND date(COALESCE(e.closed_at, e.encounter_at)) >= ?
                         AND NOT EXISTS (SELECT 1 FROM patient_surveys s WHERE s.encounter_id = e.id)
                         ORDER BY e.id DESC LIMIT 10""", (pid, since)).fetchall()


@bp.route("/survey", methods=("GET", "POST"))
@portal_required
def survey():
    db = get_db()
    due = survey_due(db, g.portal_pid)
    if request.method == "POST":
        eid = request.form.get("encounter_id", type=int)
        ratings = [request.form.get(f"q_{i}", type=int) for i in range(len(SURVEY_QUESTIONS))]
        nps = request.form.get("nps", type=int)
        if eid not in {e["id"] for e in due}:
            flash("This visit can't be rated (already rated, or more than 30 days ago).", "error")
        elif any(r is None or not 1 <= r <= 5 for r in ratings) or nps is None or not 0 <= nps <= 10:
            flash("Answer every question.", "error")
        else:
            comment = " ".join((request.form.get("comment") or "").split())[:1000] or None
            low = 1 if min(ratings) <= 2 or nps <= 6 else 0
            sid = db.execute("""INSERT INTO patient_surveys (encounter_id, patient_id, ratings_json, nps, comment, low_score, portal_account_id)
                                VALUES (?, ?, ?, ?, ?, ?, ?)""", (eid, g.portal_pid, json.dumps(ratings), nps, comment, low,
                                                                g.portal_account["id"])).lastrowid
            audit("portal_survey", "patient_survey", sid, f"portal account {g.portal_account['id']}")
            db.commit()
            flash("Thank you for your feedback.", "success")
            return redirect(url_for("portal.home"))
    return render_template("portal/survey.html", due=due, questions=SURVEY_QUESTIONS)


@staff_bp.route("/experience")
@requires("patient_experience", "view")
def experience():
    db = get_db()
    from .governance import _range
    end, start = _range(90)
    rows = db.execute("""SELECT s.*, e.encounter_no, e.encounter_type, d.full_name AS doctor_name, dep.name AS department FROM patient_surveys s
                         JOIN encounters e ON e.id = s.encounter_id LEFT JOIN doctors d ON d.id = e.doctor_id
                         LEFT JOIN departments dep ON dep.id = e.department_id
                         WHERE date(s.submitted_at) BETWEEN ? AND ? ORDER BY s.submitted_at DESC""", (start, end)).fetchall()
    n = len(rows)
    avgs = [round(sum(json.loads(r["ratings_json"])[i] for r in rows) / n, 2) if n else None for i in range(len(SURVEY_QUESTIONS))]
    prom = sum(1 for r in rows if r["nps"] >= 9)
    det = sum(1 for r in rows if r["nps"] <= 6)
    nps = round((prom - det) * 100 / n) if n else None
    return render_template("portal/experience.html", rows=rows, n=n, avgs=avgs, nps=nps, questions=SURVEY_QUESTIONS, start=start, end=end,
                           low=[r for r in rows if r["low_score"]])


# ---------------- P-9 PROs ----------------

@staff_bp.route("/<int:pid>/send", methods=("POST",))
@requires("emr_patients", "consult")
def send(pid):
    db = get_db()
    code = request.form.get("instrument")
    if not db.execute("SELECT 1 FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone():
        abort(404)
    db.execute("UPDATE pro_requests SET status = 'Expired' WHERE status = 'Pending' AND due_on < date('now', 'localtime')")
    if code not in INSTRUMENTS:
        flash("Choose the questionnaire.", "error")
    elif not db.execute("SELECT 1 FROM portal_accounts WHERE patient_id = ? AND status = 'Active'", (pid,)).fetchone():
        flash("The patient has no active portal account: the front desk issues an activation code first.", "error")
    elif db.execute("SELECT 1 FROM pro_requests WHERE patient_id = ? AND instrument = ? AND status = 'Pending'", (pid, code)).fetchone():
        flash("This questionnaire is already waiting for the patient.", "error")
    else:
        rid = db.execute("""INSERT INTO pro_requests (patient_id, instrument, requested_by, due_on) VALUES (?, ?, ?, date('now', 'localtime', ?))""",
                         (pid, code, g.user["id"], f"+{PRO_DAYS} days")).lastrowid
        audit("send", "pro_request", rid, code)
        db.commit()
        flash("Questionnaire sent to the patient's portal.", "success")
    return redirect(request.referrer and url_for("emr.chart", pid=pid) or url_for("emr.chart", pid=pid))


@staff_bp.route("/alerts")
@requires("emr_patients", "view")
def alerts():
    db = get_db()
    rows = db.execute("""SELECT r.*, p.full_name AS patient_name, p.mrn FROM pro_requests r JOIN patients p ON p.id = r.patient_id
                         WHERE r.alert = 1 AND r.alert_ack_at IS NULL ORDER BY r.completed_at""").fetchall()
    return render_template("portal/pro_alerts.html", rows=rows)


@staff_bp.route("/<int:rid>/ack", methods=("POST",))
@requires("emr_patients", "consult")
def ack(rid):
    db = get_db()
    action = " ".join((request.form.get("action") or "").split())[:300]
    r = db.execute("SELECT * FROM pro_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    if not r["alert"] or r["alert_ack_at"]:
        flash("Nothing to acknowledge.", "error")
    elif not action:
        flash("Record the action taken (e.g. patient called, crisis plan, referral).", "error")
    else:
        db.execute("UPDATE pro_requests SET alert_ack_by = ?, alert_ack_at = datetime('now', 'localtime'), alert_action = ? WHERE id = ?",
                   (g.user["id"], action, rid))
        audit("ack", "pro_request", rid, action)
        db.commit()
        flash("Alert acknowledged.", "success")
    return redirect(url_for("prodoc.alerts"))


def chart_pros(db, pid):
    """For the EMR chart: the patient's PRO results, newest first, and the instruments to send."""
    return db.execute("SELECT * FROM pro_requests WHERE patient_id = ? ORDER BY id DESC LIMIT 20", (pid,)).fetchall()


@bp.route("/questionnaires", methods=("GET", "POST"))
@portal_required
def questionnaires():
    db = get_db()
    db.execute("UPDATE pro_requests SET status = 'Expired' WHERE status = 'Pending' AND due_on < date('now', 'localtime')")
    db.commit()
    if request.method == "POST":
        rid = request.form.get("rid", type=int)
        r = db.execute("SELECT * FROM pro_requests WHERE id = ? AND patient_id = ? AND status = 'Pending'", (rid, g.portal_pid)).fetchone()
        if r is None:
            flash("This questionnaire is not waiting for you.", "error")
            return redirect(url_for("portalx.questionnaires"))
        spec = INSTRUMENTS[r["instrument"]]
        answers = [request.form.get(f"a_{i}", type=int) for i in range(len(spec["items"]))]
        top = len(spec["choices"]) - 1
        if any(a is None or not 0 <= a <= top for a in answers):
            flash("Answer every question.", "error")
            return redirect(url_for("portalx.questionnaires", rid=rid))
        total, sev, alert = score_answers(r["instrument"], answers)
        db.execute("""UPDATE pro_requests SET status = 'Completed', answers_json = ?, score = ?, severity = ?, alert = ?,
                      completed_at = datetime('now', 'localtime') WHERE id = ?""", (json.dumps(answers), total, sev, alert, rid))
        audit("portal_pro", "pro_request", rid, f"{r['instrument']} {total}{' ALERT' if alert else ''}")
        db.commit()
        if alert:
            flash("Thank you. If you have thoughts of harming yourself, please go to the nearest emergency department now or call 937. "
                  "Your doctor has been alerted.", "warning")
        else:
            flash("Thank you: your answers are with your doctor.", "success")
        return redirect(url_for("portalx.questionnaires"))
    rows = db.execute("SELECT * FROM pro_requests WHERE patient_id = ? ORDER BY id DESC LIMIT 30", (g.portal_pid,)).fetchall()
    rid = request.args.get("rid", type=int)
    current = next((r for r in rows if r["id"] == rid and r["status"] == "Pending"), None)
    return render_template("portal/questionnaires.html", rows=rows, current=current, instruments=INSTRUMENTS)


@bp.app_context_processor
def helpers():
    def pros_for(pid):
        return chart_pros(get_db(), pid)

    def portal_tasks():
        """Counts for the portal home: surveys and questionnaires waiting."""
        if not g.get("portal_pid"):
            return {}
        db = get_db()
        return {"surveys": len(survey_due(db, g.portal_pid)),
                "pros": db.execute("SELECT COUNT(*) FROM pro_requests WHERE patient_id = ? AND status = 'Pending' AND due_on >= date('now', 'localtime')",
                                   (g.portal_pid,)).fetchone()[0]}
    def pro_header():
        """PHQ-9 self-harm answers not yet acknowledged, for the doctor who sent the questionnaire."""
        u = g.get("user")
        if not u or not can("emr_patients", "consult"):
            return 0
        return get_db().execute("SELECT COUNT(*) FROM pro_requests WHERE alert = 1 AND alert_ack_at IS NULL AND requested_by = ?",
                                (u["id"],)).fetchone()[0]
    return {"pros_for": pros_for, "PRO_INSTRUMENTS": INSTRUMENTS, "portal_tasks": portal_tasks, "pro_header": pro_header}
