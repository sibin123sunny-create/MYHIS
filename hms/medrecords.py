"""Medical records (MR): chart deficiencies, coding with coder queries, release of information.

Deficiencies are computed from the record itself (nothing stored): a closed OP / ER visit without a diagnosis, a note
pending verification, discharge advised without a verified summary, a discharged admission without a diagnosis, an
unverified verbal order, an uncertified death. A record incomplete more than 30 days is *delinquent*. Doctors see their
own list and the coders' queries (`mrdoc`, on the EMR menu). The coder keeps a coded abstract per visit (the clinician's
diagnoses are never changed) and may query the doctor. Release-of-information requests follow PDPL: due 30 days after
receipt, the patient's authorisation (or a court / police order) before anything is released to a third party.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires

bp = Blueprint("mr", __name__, url_prefix="/records")
doc = Blueprint("mrdoc", __name__, url_prefix="/emr/my-records")

DELINQUENT_DAYS = 30
CODING_DAYS = 90
ROI_DUE_DAYS = 30
KINDS = {"no_dx": "Visit closed without a diagnosis", "note": "Note pending verification",
         "summary": "Discharge summary not verified", "ip_no_dx": "Discharged without a diagnosis",
         "verbal": "Verbal order not verified", "death": "Death not certified"}
REQUESTERS = ["Patient", "Guardian / next of kin", "Insurer", "Court / police", "Another hospital", "Other"]
NO_AUTH_NEEDED = ("Patient", "Court / police")
ITEMS = ["Discharge summary", "Visit notes", "Laboratory results", "Radiology reports", "Medication list",
         "Full record copy"]
DELIVERY = ["Collected in person", "Email (encrypted)", "Post / courier", "Sent to the facility"]
ROI_STATUSES = ["Received", "Approved", "Rejected", "Released"]
QUERY_STATUSES = ["Open", "Answered", "Closed"]

DEFICIENCY_SQL = """
SELECT 'no_dx' AS kind, e.doctor_id, e.patient_id, e.id AS encounter_id, e.encounter_no AS ref, e.closed_at AS at, NULL AS link_id
  FROM encounters e WHERE e.status = 'Closed' AND e.encounter_type IN ('OP', 'ER') AND e.closed_at >= date('now', 'localtime', '-365 days')
   AND NOT EXISTS (SELECT 1 FROM encounter_diagnoses x WHERE x.encounter_id = e.id)
UNION ALL
SELECT 'note', e.doctor_id, n.patient_id, n.encounter_id, n.template_name, n.recorded_at, n.id
  FROM clinical_notes n JOIN encounters e ON e.id = n.encounter_id WHERE n.status = 'Pending verification'
UNION ALL
SELECT 'summary', e.doctor_id, a.patient_id, a.encounter_id, e.encounter_no, a.advised_at, a.id
  FROM admissions a JOIN encounters e ON e.id = a.encounter_id WHERE a.status = 'Discharge advised'
   AND NOT EXISTS (SELECT 1 FROM discharge_summaries s WHERE s.admission_id = a.id AND s.status = 'Verified')
UNION ALL
SELECT 'ip_no_dx', e.doctor_id, a.patient_id, a.encounter_id, e.encounter_no, a.discharged_at, a.id
  FROM admissions a JOIN encounters e ON e.id = a.encounter_id WHERE a.status = 'Discharged'
   AND a.discharged_at >= date('now', 'localtime', '-365 days')
   AND NOT EXISTS (SELECT 1 FROM encounter_diagnoses x WHERE x.encounter_id = a.encounter_id)
UNION ALL
SELECT 'verbal', v.doctor_id, v.patient_id, v.encounter_id, v.description, v.ordered_at, v.id
  FROM verbal_orders v WHERE v.status = 'Pending'
UNION ALL
SELECT 'death', COALESCE(e.doctor_id, ea.doctor_id), d.patient_id, COALESCE(d.encounter_id, a.encounter_id), d.death_no,
       d.registered_at, d.id
  FROM mort_deaths d LEFT JOIN encounters e ON e.id = d.encounter_id LEFT JOIN admissions a ON a.id = d.admission_id
  LEFT JOIN encounters ea ON ea.id = a.encounter_id WHERE d.status = 'Registered'"""


def _days(at, today=None):
    try:
        return ((today or date.today()) - date.fromisoformat(at[:10])).days
    except (TypeError, ValueError):
        return 0


def deficiencies(db, doctor_id=None):
    """Open deficiencies, oldest first, with the doctor, patient and age (delinquent after 30 days)."""
    rows = db.execute(f"""SELECT x.*, d.full_name AS doctor_name, p.full_name AS patient_name, p.mrn
                          FROM ({DEFICIENCY_SQL}) x LEFT JOIN doctors d ON d.id = x.doctor_id
                          JOIN patients p ON p.id = x.patient_id
                          WHERE p.deleted = 0{' AND x.doctor_id = ?' if doctor_id else ''} ORDER BY x.at""",
                      [doctor_id] if doctor_id else []).fetchall()
    return [{"r": r, "days": _days(r["at"]), "delinquent": _days(r["at"]) > DELINQUENT_DAYS} for r in rows]


def link_for(r):
    if r["kind"] == "death":
        return url_for("mortuary.view", did=r["link_id"])
    if r["kind"] == "verbal":
        return url_for("verbalverify.index")
    return url_for("emr.chart", pid=r["patient_id"], eid=r["encounter_id"])


@bp.app_context_processor
def mr_helpers():
    return {"mr_link": link_for, "MR_KINDS": KINDS}


@bp.route("/")
@requires("medical_records", "view")
def index():
    db = get_db()
    doctor = request.args.get("doctor_id", type=int)
    rows = deficiencies(db, doctor)
    by_doctor = {}
    for x in deficiencies(db):
        k = x["r"]["doctor_name"] or "—"
        s = by_doctor.setdefault(k, {"open": 0, "delinquent": 0, "doctor_id": x["r"]["doctor_id"]})
        s["open"] += 1
        s["delinquent"] += 1 if x["delinquent"] else 0
    return render_template("medrecords/index.html", rows=rows, by_doctor=sorted(by_doctor.items()), doctor=doctor,
                           delinquent_days=DELINQUENT_DAYS)


# ---------------- coding ----------------

CODING_SQL = """
SELECT * FROM (
  SELECT e.id AS encounter_id, e.encounter_no, e.encounter_type, e.patient_id, e.doctor_id, e.closed_at AS at
    FROM encounters e WHERE e.status = 'Closed' AND e.encounter_type IN ('OP', 'ER')
  UNION ALL
  SELECT e.id, e.encounter_no, 'IP', a.patient_id, e.doctor_id, a.discharged_at
    FROM admissions a JOIN encounters e ON e.id = a.encounter_id WHERE a.status = 'Discharged'
) x WHERE x.at >= date('now', 'localtime', ?)"""


def _codes(db, text):
    """Parse a comma / space separated list of ICD-10 codes; returns (codes, unknown)."""
    codes, unknown = [], []
    for c in [c.strip().upper() for c in (text or "").replace(";", ",").replace(" ", ",").split(",") if c.strip()]:
        if c in codes:
            continue
        (codes if db.execute("SELECT 1 FROM icd10_codes WHERE code = ? AND active = 1", (c,)).fetchone() else unknown).append(c)
    return codes, unknown


@bp.route("/coding")
@requires("medical_records", "view")
def coding():
    db = get_db()
    show = request.args.get("show") or "To code"
    base = f"""SELECT x.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name, c.status AS coding_status,
                      c.coded_at, (SELECT COUNT(*) FROM mr_queries q WHERE q.encounter_id = x.encounter_id AND q.status != 'Closed') AS open_queries
               FROM ({CODING_SQL}) x JOIN patients p ON p.id = x.patient_id LEFT JOIN doctors d ON d.id = x.doctor_id
               LEFT JOIN mr_coding c ON c.encounter_id = x.encounter_id WHERE p.deleted = 0"""
    cond = " AND c.status = 'Coded'" if show == "Coded" else " AND (c.status IS NULL OR c.status != 'Coded')"
    rows = db.execute(base + cond + " ORDER BY x.at LIMIT 300", (f"-{CODING_DAYS} days",)).fetchall()
    return render_template("medrecords/coding.html", rows=rows, show=show, days=CODING_DAYS)


@bp.route("/coding/<int:eid>", methods=("GET", "POST"))
@requires("medical_records", "view")
def code_visit(eid):
    db = get_db()
    e = db.execute("""SELECT e.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name FROM encounters e
                      JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id WHERE e.id = ?""", (eid,)).fetchone()
    if e is None:
        abort(404)
    c = db.execute("SELECT c.*, u.full_name AS coded_by_name FROM mr_coding c LEFT JOIN users u ON u.id = c.coded_by WHERE c.encounter_id = ?",
                   (eid,)).fetchone()
    if request.method == "POST":
        if not can("medical_records", "edit"):
            abort(403)
        f = request.form
        if f.get("action") == "query":
            question = (f.get("question") or "").strip()[:1000]
            if not question:
                flash("Enter the question for the doctor.", "error")
            else:
                qid = db.execute("""INSERT INTO mr_queries (encounter_id, patient_id, doctor_id, question, asked_by)
                                    VALUES (?, ?, ?, ?, ?)""", (eid, e["patient_id"], e["doctor_id"], question, g.user["id"])).lastrowid
                audit("create", "mr_query", qid)
                db.commit()
                flash("Query sent to the doctor.", "success")
            return redirect(url_for("mr.code_visit", eid=eid))
        if f.get("action") == "close_query":
            n = db.execute("""UPDATE mr_queries SET status = 'Closed', closed_at = datetime('now', 'localtime'), closed_by = ?
                              WHERE id = ? AND encounter_id = ? AND status = 'Answered'""",
                           (g.user["id"], f.get("query_id", type=int), eid)).rowcount
            if n:
                audit("close", "mr_query", f.get("query_id", type=int))
                db.commit()
                flash("Query closed.", "success")
            else:
                flash("Only an answered query can be closed.", "error")
            return redirect(url_for("mr.code_visit", eid=eid))
        principal, bad_p = _codes(db, f.get("principal"))
        secondary, bad_s = _codes(db, f.get("secondary"))
        errors = []
        if len(principal) != 1 or bad_p:
            errors.append("Enter one principal diagnosis code from the ICD-10 list.")
        if bad_s:
            errors.append(f"Not in the ICD-10 list: {', '.join(bad_s)}.")
        if db.execute("SELECT 1 FROM mr_queries WHERE encounter_id = ? AND status != 'Closed'", (eid,)).fetchone():
            errors.append("Close the open queries before coding the visit.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("mr.code_visit", eid=eid))
        secondary = [s for s in secondary if s != principal[0]]
        db.execute("""INSERT INTO mr_coding (encounter_id, patient_id, principal, secondary, procedures, note, status, coded_by, coded_at)
                      VALUES (?, ?, ?, ?, ?, ?, 'Coded', ?, datetime('now', 'localtime'))
                      ON CONFLICT (encounter_id) DO UPDATE SET principal = excluded.principal, secondary = excluded.secondary,
                          procedures = excluded.procedures, note = excluded.note, status = 'Coded',
                          coded_by = excluded.coded_by, coded_at = excluded.coded_at""",
                   (eid, e["patient_id"], principal[0], ", ".join(secondary) or None,
                    (f.get("procedures") or "").strip()[:300] or None, (f.get("note") or "").strip()[:500] or None, g.user["id"]))
        audit("code", "encounter", eid)
        db.commit()
        flash(f"{e['encounter_no']} coded.", "success")
        return redirect(url_for("mr.coding"))
    dx = db.execute("SELECT * FROM encounter_diagnoses WHERE encounter_id = ? ORDER BY dx_type = 'Primary' DESC, sort_order, id",
                    (eid,)).fetchall()
    queries = db.execute("""SELECT q.*, a.full_name AS asked_by_name, r.full_name AS answered_by_name FROM mr_queries q
                            LEFT JOIN users a ON a.id = q.asked_by LEFT JOIN users r ON r.id = q.answered_by
                            WHERE q.encounter_id = ? ORDER BY q.id""", (eid,)).fetchall()
    summary = db.execute("""SELECT s.diagnoses, s.procedures FROM discharge_summaries s JOIN admissions a ON a.id = s.admission_id
                            WHERE a.encounter_id = ?""", (eid,)).fetchone()
    return render_template("medrecords/code_visit.html", e=e, c=c, dx=dx, queries=queries, summary=summary)


# ---------------- release of information ----------------

@bp.route("/roi", methods=("GET", "POST"))
@requires("medical_records", "view")
def roi():
    db = get_db()
    if request.method == "POST":
        if not can("medical_records", "create"):
            abort(403)
        f = request.form
        p = db.execute("SELECT * FROM patients WHERE mrn = ? AND deleted = 0", ((f.get("mrn") or "").strip(),)).fetchone()
        kind = f.get("requester_type")
        name = (f.get("requester_name") or "").strip()[:150]
        items = [i for i in f.getlist("items") if i in ITEMS]
        purpose = (f.get("purpose") or "").strip()[:300]
        auth = (f.get("authorisation_ref") or "").strip()[:100]
        errors = []
        if p is None:
            errors.append("No patient with that MRN.")
        if kind not in REQUESTERS:
            errors.append("Choose who is asking.")
        if not name:
            errors.append("Enter the requester's name.")
        if not items:
            errors.append("Tick what is requested.")
        if not purpose:
            errors.append("Enter the purpose of the request.")
        if kind == "Court / police" and not auth:
            errors.append("Enter the court / police order reference.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("mr.roi"))
        from .diagnostics import next_no
        no = next_no(db, "mr_roi_requests", "request_no", "ROI")
        rid = db.execute("""INSERT INTO mr_roi_requests (request_no, patient_id, requester_type, requester_name, requester_id_no,
                                relation, purpose, items, authorisation_ref, due_date, received_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (no, p["id"], kind, name, (f.get("requester_id_no") or "").strip()[:40] or None,
                          (f.get("relation") or "").strip()[:60] or None, purpose, "|".join(items), auth or None,
                          (date.today() + timedelta(days=ROI_DUE_DAYS)).isoformat(), g.user["id"])).lastrowid
        audit("create", "mr_roi", rid)
        db.commit()
        flash(f"Request {no} received.", "success")
        return redirect(url_for("mr.roi_view", rid=rid))
    show = request.args.get("show") or "Open"
    cond = "r.status IN ('Received', 'Approved')" if show == "Open" else "r.status IN ('Released', 'Rejected')"
    rows = db.execute(f"""SELECT r.*, p.full_name AS patient_name, p.mrn FROM mr_roi_requests r JOIN patients p ON p.id = r.patient_id
                          WHERE {cond} ORDER BY r.due_date, r.id LIMIT 300""").fetchall()
    return render_template("medrecords/roi.html", rows=rows, show=show, requesters=REQUESTERS, items=ITEMS,
                           today_iso=date.today().isoformat())


def roi_problems(db, r, p):
    """What stops approval of a release-of-information request."""
    problems = []
    if r["requester_type"] not in NO_AUTH_NEEDED and not r["authorisation_ref"]:
        problems.append("A third party needs the patient's signed authorisation: enter its reference.")
    if r["requester_type"] == "Guardian / next of kin" and not r["relation"]:
        problems.append("Enter the relation to the patient and check the proof of it.")
    if r["requester_type"] == "Patient" and p["patient_status"] == "Deceased":
        problems.append("The patient is deceased: the request must come from the next of kin.")
    return problems


@bp.route("/roi/<int:rid>", methods=("GET", "POST"))
@requires("medical_records", "view")
def roi_view(rid):
    db = get_db()
    r = db.execute("""SELECT r.*, p.full_name AS patient_name, p.mrn, p.patient_status FROM mr_roi_requests r
                      JOIN patients p ON p.id = r.patient_id WHERE r.id = ?""", (rid,)).fetchone()
    if r is None:
        abort(404)
    p = db.execute("SELECT * FROM patients WHERE id = ?", (r["patient_id"],)).fetchone()
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "authorisation":
            if not can("medical_records", "create"):
                abort(403)
            db.execute("UPDATE mr_roi_requests SET authorisation_ref = ?, relation = COALESCE(?, relation) WHERE id = ? AND status = 'Received'",
                       ((f.get("authorisation_ref") or "").strip()[:100] or None, (f.get("relation") or "").strip()[:60] or None, rid))
            audit("update", "mr_roi", rid)
            db.commit()
            flash("Saved.", "success")
        elif what in ("approve", "reject"):
            if not can("medical_records", "approve"):
                abort(403)
            reason = (f.get("reason") or "").strip()[:300]
            if r["status"] != "Received":
                flash("This request is already decided.", "error")
            elif what == "reject" and not reason:
                flash("Enter the reason for rejecting the request.", "error")
            elif what == "approve" and roi_problems(db, r, p):
                for m in roi_problems(db, r, p):
                    flash(m, "error")
            else:
                db.execute("""UPDATE mr_roi_requests SET status = ?, decided_by = ?, decided_at = datetime('now', 'localtime'),
                              decision_note = ? WHERE id = ?""",
                           ("Approved" if what == "approve" else "Rejected", g.user["id"], reason or None, rid))
                audit(what, "mr_roi", rid)
                db.commit()
                flash("Request approved." if what == "approve" else "Request rejected.", "success")
        elif what == "release":
            if not can("medical_records", "release"):
                abort(403)
            how = f.get("delivery")
            if r["status"] != "Approved":
                flash("The request must be approved first.", "error")
            elif how not in DELIVERY:
                flash("Choose how the copies are delivered.", "error")
            else:
                db.execute("""UPDATE mr_roi_requests SET status = 'Released', delivery = ?, pages = ?, released_by = ?,
                              released_at = datetime('now', 'localtime') WHERE id = ?""",
                           (how, f.get("pages", type=int), g.user["id"], rid))
                audit("release", "mr_roi", rid)
                db.commit()
                flash("Release recorded.", "success")
        else:
            abort(400)
        return redirect(url_for("mr.roi_view", rid=rid))
    return render_template("medrecords/roi_view.html", r=r, problems=roi_problems(db, r, p) if r["status"] == "Received" else [],
                           delivery=DELIVERY, overdue=r["status"] in ("Received", "Approved") and r["due_date"] < date.today().isoformat())


# ---------------- doctor side ----------------

@doc.route("/", methods=("GET", "POST"))
@requires("emr_patients", "view")
def mine():
    """The signed-in doctor's incomplete records and the coders' queries to answer."""
    db = get_db()
    did = g.user["doctor_id"]
    if request.method == "POST":
        if not can("emr_patients", "consult"):
            abort(403)
        qid = request.form.get("query_id", type=int)
        answer = (request.form.get("answer") or "").strip()[:1000]
        q = db.execute("SELECT * FROM mr_queries WHERE id = ?", (qid,)).fetchone()
        if q is None or not did or q["doctor_id"] != did:
            abort(404)
        if q["status"] != "Open":
            flash("This query is already answered.", "error")
        elif not answer:
            flash("Enter your answer.", "error")
        else:
            db.execute("""UPDATE mr_queries SET status = 'Answered', answer = ?, answered_by = ?,
                          answered_at = datetime('now', 'localtime') WHERE id = ?""", (answer, g.user["id"], qid))
            audit("answer", "mr_query", qid)
            db.commit()
            flash("Answer sent to the coder.", "success")
        return redirect(url_for("mrdoc.mine"))
    rows = deficiencies(db, did) if did else []
    queries = db.execute("""SELECT q.*, e.encounter_no, p.full_name AS patient_name, p.mrn FROM mr_queries q
                            JOIN encounters e ON e.id = q.encounter_id JOIN patients p ON p.id = q.patient_id
                            WHERE q.doctor_id = ? AND q.status = 'Open' ORDER BY q.id""", (did,)).fetchall() if did else []
    return render_template("medrecords/mine.html", rows=rows, queries=queries, has_doctor=bool(did),
                           delinquent_days=DELINQUENT_DAYS)
