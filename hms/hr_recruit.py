"""Recruitment (HR3): requisition → candidates → interviews and scorecards → offer → onboarding → employee.

A requisition (REQ…) asks for headcount on a position: a replacement or a vacant post, or a new post above the budgeted
headcount (Finance sees it on the budget check). Approvals: the requester's line manager, HR, Finance. Candidates are
added to an approved requisition and move Applied → Shortlisted → Interview → Offer → Hired (or Rejected / Withdrawn).
Interviews have a panel; each panel member scores the criteria 1–5 with a recommendation on *My interviews*. An offer
(salary within the position's range unless justified, start date, probation ≤ 180 days – Labour Law Art. 53 –, contract
type) goes HR → Finance, then is accepted or declined. Onboarding checklist (Qiwa contract, GOSI, medical insurance,
SCFHS licence for clinicians, Iqama / visa for non-Saudis, IT access, orientation); completing it creates the employee
(Personnel user without login + HR file + salary) and fills the requisition.
"""
import json
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .hr import CONTRACT_TYPES, approvals_trail, current_step, decide_step, may_decide, start_approvals
from .modules import CLINICIAN_TYPES, USER_TYPES, can, requires

bp = Blueprint("hrrec", __name__, url_prefix="/hr/recruitment")

REQ_STATUSES = ["Pending", "Approved", "Rejected", "Filled", "Closed"]
REASONS = ["Replacement", "Vacant post", "New post"]
STAGES = ["Applied", "Shortlisted", "Interview", "Offer", "Hired", "Rejected", "Withdrawn"]
SOURCES = ["Job portal", "Referral", "Agency", "Hospital website", "Direct application", "Internal"]
CRITERIA = ["Clinical / technical knowledge", "Experience", "Communication", "Attitude and teamwork"]
RECOMMENDATIONS = ["Hire", "Hold", "Reject"]
OFFER_STATUSES = ["Pending", "Approved", "Rejected", "Accepted", "Declined"]
ONBOARDING = ["Contract documented on Qiwa", "Registered with GOSI", "Medical insurance activated",
              "SCFHS licence verified", "Iqama / work visa", "IT access and badge", "Orientation done"]


def _next(db, prefix, table, col):
    year = date.today().year
    last = db.execute(f"SELECT {col} FROM {table} WHERE {col} LIKE ? ORDER BY id DESC LIMIT 1", (f"{prefix}{year}-%",)).fetchone()
    n = int(last[col].rsplit("-", 1)[1]) + 1 if last else 1
    return f"{prefix}{year}-{n:04d}"


def vacancy(db, position_id, ignore_req=0):
    """Budgeted headcount − employees on the position − headcount of other open requisitions."""
    p = db.execute("SELECT fte FROM hr_positions WHERE id = ?", (position_id,)).fetchone()
    if p is None:
        return 0
    filled = db.execute("SELECT COUNT(*) FROM hr_profiles WHERE position_id = ? AND status = 'Active'", (position_id,)).fetchone()[0]
    asked = db.execute("""SELECT COALESCE(SUM(headcount - hired), 0) FROM hr_requisitions WHERE position_id = ? AND id != ?
                          AND status IN ('Pending', 'Approved')""", (position_id, ignore_req)).fetchone()[0]
    return p["fte"] - filled - asked


def needed_items(c):
    """Onboarding items that apply to the candidate (licence for clinicians, Iqama for non-Saudis)."""
    items = []
    for it in ONBOARDING:
        if it == "SCFHS licence verified" and c["user_type"] not in CLINICIAN_TYPES and c["user_type"] != "Nurse":
            continue
        if it == "Iqama / work visa" and c["is_saudi"]:
            continue
        items.append(it)
    return items


@bp.route("/", methods=("GET", "POST"))
@requires("hr_recruit", "view")
def index():
    db = get_db()
    back = url_for("hrrec.index")
    if request.method == "POST":
        if not can("hr_recruit", "create"):
            abort(403)
        f = request.form
        pos = db.execute("SELECT * FROM hr_positions WHERE id = ? AND active = 1", (f.get("position_id", type=int),)).fetchone()
        n = f.get("headcount", type=int) or 1
        reason = f.get("reason")
        just = (f.get("justification") or "").strip()[:500]
        if pos is None or n < 1 or reason not in REASONS:
            raise RuleError("Choose the position, the headcount and the reason.", back=back)
        if not just:
            raise RuleError("Enter the justification for the request.", back=back)
        if reason != "New post" and n > vacancy(db, pos["id"]) + 0.0001:
            raise RuleError("The position has no vacancy for this headcount: ask for a new post (Finance approves it against the budget).", back=back)
        rid = db.execute("""INSERT INTO hr_requisitions (req_no, position_id, department_id, headcount, reason, replacing, justification,
                                needed_by, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (_next(db, "REQ", "hr_requisitions", "req_no"), pos["id"], pos["department_id"], n, reason,
                          (f.get("replacing") or "").strip()[:100] or None, just, (f.get("needed_by") or "")[:10] or None, g.user["id"])).lastrowid
        start_approvals(db, "requisition", rid, g.user["id"])
        audit("create", "hr_requisition", rid)
        db.commit()
        flash("Requisition sent for approval.", "success")
        return redirect(url_for("hrrec.requisition", rid=rid))
    status = request.args.get("status") or ""
    where, params = ("WHERE r.status = ?", [status]) if status in REQ_STATUSES else ("", [])
    rows = db.execute(f"""SELECT r.*, p.title, d.name AS department, u.full_name AS by_name,
                                 (SELECT COUNT(*) FROM hr_candidates c WHERE c.requisition_id = r.id) AS candidates
                          FROM hr_requisitions r JOIN hr_positions p ON p.id = r.position_id JOIN departments d ON d.id = r.department_id
                          LEFT JOIN users u ON u.id = r.created_by {where} ORDER BY r.id DESC LIMIT 200""", params).fetchall()
    return render_template("hr/recruitment.html", rows=rows, status=status, statuses=REQ_STATUSES, reasons=REASONS,
                           positions=db.execute("""SELECT p.*, d.name AS department FROM hr_positions p JOIN departments d ON d.id = p.department_id
                                                   WHERE p.active = 1 ORDER BY d.name, p.title""").fetchall(),
                           vacancies={p["id"]: vacancy(db, p["id"]) for p in db.execute("SELECT id FROM hr_positions WHERE active = 1")})


def _req(db, rid):
    r = db.execute("""SELECT r.*, p.title, p.grade, p.min_salary, p.max_salary, p.fte, d.name AS department FROM hr_requisitions r
                      JOIN hr_positions p ON p.id = r.position_id JOIN departments d ON d.id = r.department_id WHERE r.id = ?""", (rid,)).fetchone()
    if r is None:
        abort(404)
    return r


@bp.route("/req/<int:rid>", methods=("GET", "POST"))
@requires("hr_recruit", "view")
def requisition(rid):
    db = get_db()
    r = _req(db, rid)
    back = url_for("hrrec.requisition", rid=rid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what in ("approve", "reject"):
            step = current_step(db, "requisition", rid)
            if r["status"] != "Pending" or not may_decide(step, g.user, r["created_by"]):
                raise RuleError("This requisition is waiting for another approver.", back=back)
            note = (f.get("note") or "").strip()[:300]
            if what == "reject" and not note:
                raise RuleError("Enter the reason for rejecting.", back=back)
            result = decide_step(db, step, what == "approve", note)
            if result:
                db.execute("UPDATE hr_requisitions SET status = ? WHERE id = ?", (result, rid))
            audit(what, "hr_requisition", rid, step["role"])
            flash("Requisition approved: add candidates." if result == "Approved" else "Requisition rejected." if result == "Rejected"
                  else "Approved at this level: the requisition goes to the next approver.", "success")
        elif what == "candidate":
            if not can("hr_recruit", "create"):
                abort(403)
            if r["status"] != "Approved":
                raise RuleError("Candidates are added once the requisition is approved.", back=back)
            name = (f.get("full_name") or "").strip()[:100]
            if not name or f.get("source") not in SOURCES:
                raise RuleError("Enter the candidate's name and source.", back=back)
            cid = db.execute("""INSERT INTO hr_candidates (requisition_id, full_name, phone, email, nationality, is_saudi, user_type, source, cv_note, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (rid, name, (f.get("phone") or "").strip()[:20] or None, (f.get("email") or "").strip()[:120] or None,
                              (f.get("nationality") or "").strip()[:60] or None, 1 if f.get("is_saudi") else 0,
                              f.get("user_type") if f.get("user_type") in USER_TYPES else "Normal User", f.get("source"),
                              (f.get("cv_note") or "").strip()[:1000] or None, g.user["id"])).lastrowid
            audit("create", "hr_candidate", cid)
            flash("Candidate added.", "success")
        elif what == "close":
            if not can("hr_recruit", "create"):
                abort(403)
            db.execute("UPDATE hr_requisitions SET status = 'Closed' WHERE id = ? AND status IN ('Pending', 'Approved')", (rid,))
            db.execute("UPDATE hr_approvals SET status = 'Cancelled' WHERE kind = 'requisition' AND ref_id = ? AND status IN ('Pending', 'Waiting')", (rid,))
            audit("close", "hr_requisition", rid)
            flash("Requisition closed.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    step = current_step(db, "requisition", rid)
    budget = db.execute("SELECT * FROM hr_budgets WHERE department_id = ? AND year = ?", (r["department_id"], date.today().year)).fetchone()
    return render_template("hr/requisition.html", r=r, trail=approvals_trail(db, "requisition", rid),
                           can_decide=r["status"] == "Pending" and may_decide(step, g.user, r["created_by"]), vacancy=vacancy(db, r["position_id"], rid),
                           budget=budget, sources=SOURCES, user_types=USER_TYPES,
                           candidates=db.execute("SELECT * FROM hr_candidates WHERE requisition_id = ? ORDER BY id", (rid,)).fetchall())


def _candidate(db, cid):
    c = db.execute("SELECT * FROM hr_candidates WHERE id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


def interview_summary(db, iid):
    rows = db.execute("""SELECT s.*, u.full_name FROM hr_interview_scores s JOIN users u ON u.id = s.interviewer_id WHERE s.interview_id = ?""",
                      (iid,)).fetchall()
    out_ = [{"s": s, "scores": json.loads(s["scores"])} for s in rows]
    for x in out_:
        x["avg"] = round(sum(x["scores"].values()) / len(x["scores"]), 2) if x["scores"] else 0
    avg = round(sum(x["avg"] for x in out_) / len(out_), 2) if out_ else None
    return {"rows": out_, "avg": avg}


@bp.route("/candidate/<int:cid>", methods=("GET", "POST"))
@requires("hr_recruit", "view")
def candidate(cid):
    db = get_db()
    c = _candidate(db, cid)
    r = _req(db, c["requisition_id"])
    back = url_for("hrrec.candidate", cid=cid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "stage":
            if not can("hr_recruit", "create"):
                abort(403)
            st = f.get("stage")
            if st not in ("Shortlisted", "Rejected", "Withdrawn") or c["stage"] in ("Hired", "Rejected", "Withdrawn"):
                raise RuleError("This step isn't possible for the candidate now.", back=back)
            db.execute("UPDATE hr_candidates SET stage = ? WHERE id = ?", (st, cid))
            flash("Candidate updated.", "success")
        elif what == "interview":
            if not can("hr_recruit", "create"):
                abort(403)
            when = (f.get("scheduled_at") or "").replace("T", " ")[:16]
            panel = sorted({int(x) for x in f.getlist("panel") if x.isdigit()})
            if c["stage"] not in ("Shortlisted", "Interview"):
                raise RuleError("Shortlist the candidate before an interview.", back=back)
            if len(when) < 16 or not panel:
                raise RuleError("Enter the interview time and at least one panel member.", back=back)
            iid = db.execute("INSERT INTO hr_interviews (candidate_id, scheduled_at, mode, panel, created_by) VALUES (?, ?, ?, ?, ?)",
                             (cid, when, f.get("mode") or "In person", ",".join(map(str, panel)), g.user["id"])).lastrowid
            db.execute("UPDATE hr_candidates SET stage = 'Interview' WHERE id = ?", (cid,))
            audit("create", "hr_interview", iid)
            flash("Interview scheduled: the panel scores it on My interviews.", "success")
        elif what == "offer":
            if not can("hr_recruit", "create"):
                abort(403)
            if c["stage"] != "Interview" or not db.execute("""SELECT 1 FROM hr_interview_scores s JOIN hr_interviews i ON i.id = s.interview_id
                                                                WHERE i.candidate_id = ?""", (cid,)).fetchone():
                raise RuleError("Make an offer after a scored interview.", back=back)
            if db.execute("SELECT 1 FROM hr_offers WHERE candidate_id = ? AND status IN ('Pending', 'Approved', 'Accepted')", (cid,)).fetchone():
                raise RuleError("The candidate already has an open offer.", back=back)
            v = {k: f.get(k, type=finite_float) or 0 for k in ("basic", "housing", "transport", "other")}
            start = (f.get("start_date") or "")[:10]
            prob = f.get("probation_days", type=int) or 0
            ctype = f.get("contract_type")
            note = (f.get("note") or "").strip()[:300]
            try:
                date.fromisoformat(start)
            except ValueError:
                raise RuleError("Enter the start date.", back=back)
            if v["basic"] <= 0 or ctype not in CONTRACT_TYPES:
                raise RuleError("Enter the basic salary and the contract type.", back=back)
            if prob > 180 or prob < 0:
                raise RuleError("Probation can't be longer than 180 days (Labour Law Art. 53).", back=back)
            total = sum(v.values())
            if ((r["min_salary"] is not None and total < r["min_salary"]) or (r["max_salary"] is not None and total > r["max_salary"])) and not note:
                raise RuleError("The salary is outside the position's range: enter the justification.", back=back)
            oid = db.execute("""INSERT INTO hr_offers (candidate_id, basic, housing, transport, other, start_date, probation_days, contract_type, note, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (cid, *[round(x, 2) for x in v.values()], start, prob, ctype, note or None,
                                                                          g.user["id"])).lastrowid
            start_approvals(db, "offer", oid, g.user["id"])
            db.execute("UPDATE hr_candidates SET stage = 'Offer' WHERE id = ?", (cid,))
            audit("create", "hr_offer", oid)
            flash("Offer sent for approval (HR, then Finance).", "success")
        elif what in ("offer_approve", "offer_reject"):
            o = db.execute("SELECT * FROM hr_offers WHERE candidate_id = ? AND status = 'Pending'", (cid,)).fetchone()
            step = current_step(db, "offer", o["id"]) if o else None
            if o is None or not may_decide(step, g.user, o["created_by"]):
                raise RuleError("This offer is waiting for another approver.", back=back)
            note = (f.get("note") or "").strip()[:300]
            if what == "offer_reject" and not note:
                raise RuleError("Enter the reason for rejecting.", back=back)
            result = decide_step(db, step, what == "offer_approve", note)
            if result:
                db.execute("UPDATE hr_offers SET status = ? WHERE id = ?", (result, o["id"]))
                if result == "Rejected":
                    db.execute("UPDATE hr_candidates SET stage = 'Interview' WHERE id = ?", (cid,))
            audit(what, "hr_offer", o["id"], step["role"])
            flash("Offer approved: send it to the candidate." if result == "Approved" else "Offer rejected." if result == "Rejected"
                  else "Approved at this level: the offer goes to the next approver.", "success")
        elif what in ("accepted", "declined"):
            if not can("hr_recruit", "create"):
                abort(403)
            o = db.execute("SELECT * FROM hr_offers WHERE candidate_id = ? AND status = 'Approved'", (cid,)).fetchone()
            if o is None:
                raise RuleError("Only an approved offer can be accepted or declined.", back=back)
            db.execute("UPDATE hr_offers SET status = ?, answered_at = datetime('now', 'localtime') WHERE id = ?",
                       ("Accepted" if what == "accepted" else "Declined", o["id"]))
            if what == "declined":
                db.execute("UPDATE hr_candidates SET stage = 'Withdrawn' WHERE id = ?", (cid,))
            audit(what, "hr_offer", o["id"])
            flash("Offer accepted: complete the onboarding checklist." if what == "accepted" else "Offer declined.", "success")
        elif what == "onboard_item":
            if not can("hr_recruit", "create"):
                abort(403)
            item = f.get("item")
            if item not in ONBOARDING:
                abort(400)
            db.execute("""INSERT OR IGNORE INTO hr_onboarding (candidate_id, item, reference, done_by) VALUES (?, ?, ?, ?)""",
                       (cid, item, (f.get("reference") or "").strip()[:100] or None, g.user["id"]))
            flash("Saved.", "success")
        elif what == "hire":
            if not can("hr_recruit", "create"):
                abort(403)
            o = db.execute("SELECT * FROM hr_offers WHERE candidate_id = ? AND status = 'Accepted'", (cid,)).fetchone()
            if o is None or c["stage"] == "Hired":
                raise RuleError("Hire a candidate who accepted the offer.", back=back)
            done = {x["item"] for x in db.execute("SELECT item FROM hr_onboarding WHERE candidate_id = ?", (cid,))}
            missing = [i for i in needed_items(c) if i not in done]
            if missing:
                raise RuleError(f"Complete the onboarding checklist first: {', '.join(missing)}.", back=back)
            uid = db.execute("""INSERT INTO users (full_name, role, active, user_type, designation, phone, email, can_login)
                                VALUES (?, 'receptionist', 1, ?, ?, ?, ?, 0)""",
                             (c["full_name"], c["user_type"], r["title"], c["phone"], c["email"])).lastrowid
            prob_end = (date.fromisoformat(o["start_date"]) + timedelta(days=o["probation_days"])).isoformat() if o["probation_days"] else None
            db.execute("""INSERT INTO hr_profiles (user_id, nationality, is_saudi, join_date, probation_end, department_id, position_id, contract_type, status)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'Active')""",
                       (uid, c["nationality"], c["is_saudi"], o["start_date"], prob_end, r["department_id"], r["position_id"], o["contract_type"]))
            db.execute("""INSERT INTO hr_salaries (user_id, effective_from, basic, housing, transport, other, note, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (uid, o["start_date"], o["basic"], o["housing"], o["transport"], o["other"],
                                                               "Offer", g.user["id"]))
            db.execute("UPDATE hr_candidates SET stage = 'Hired', employee_id = ? WHERE id = ?", (uid, cid))
            db.execute("UPDATE hr_requisitions SET hired = hired + 1 WHERE id = ?", (r["id"],))
            db.execute("UPDATE hr_requisitions SET status = 'Filled' WHERE id = ? AND hired >= headcount", (r["id"],))
            audit("hire", "hr_candidate", cid, f"user {uid}")
            db.commit()
            flash("Employee created: complete the HR file (ID, IBAN, line manager); a login can be made in User Management.", "success")
            return redirect(url_for("hr.staff", uid=uid))
        else:
            abort(400)
        db.commit()
        return redirect(back)
    interviews = db.execute("SELECT * FROM hr_interviews WHERE candidate_id = ? ORDER BY scheduled_at", (cid,)).fetchall()
    offer = db.execute("SELECT * FROM hr_offers WHERE candidate_id = ? ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    ostep = current_step(db, "offer", offer["id"]) if offer and offer["status"] == "Pending" else None
    names = {u["id"]: u["full_name"] for u in db.execute("SELECT id, full_name FROM users")}
    return render_template("hr/candidate.html", c=c, r=r, interviews=[{"i": i, "sum": interview_summary(db, i["id"]),
                                                                        "panel": [names.get(int(x), "") for x in i["panel"].split(",") if x]} for i in interviews],
                           offer=offer, offer_trail=approvals_trail(db, "offer", offer["id"]) if offer else [],
                           can_decide_offer=bool(ostep) and may_decide(ostep, g.user, offer["created_by"]),
                           onboarding={x["item"]: x for x in db.execute("SELECT * FROM hr_onboarding WHERE candidate_id = ?", (cid,))},
                           items=needed_items(c), contract_types=CONTRACT_TYPES, criteria=CRITERIA,
                           staff=db.execute("SELECT id, full_name FROM users WHERE active = 1 AND user_type IS NOT NULL ORDER BY full_name").fetchall())


@bp.route("/my-interviews", methods=("GET", "POST"))
def my_interviews():
    """Panel members (any signed-in employee): interviews they sit on, with the scorecard."""
    db = get_db()
    uid = g.user["id"]
    back = url_for("hrrec.my_interviews")
    mine = lambda i: str(uid) in (i["panel"] or "").split(",")
    if request.method == "POST":
        i = db.execute("SELECT * FROM hr_interviews WHERE id = ?", (request.form.get("id", type=int),)).fetchone()
        if i is None or not mine(i):
            abort(403)
        scores = {}
        for n, crit in enumerate(CRITERIA):
            v = request.form.get(f"c{n}", type=int)
            if v is None or not 1 <= v <= 5:
                raise RuleError("Score every criterion from 1 to 5.", back=back)
            scores[crit] = v
        rec = request.form.get("recommendation")
        if rec not in RECOMMENDATIONS:
            raise RuleError("Choose your recommendation.", back=back)
        db.execute("""INSERT INTO hr_interview_scores (interview_id, interviewer_id, scores, recommendation, comment) VALUES (?, ?, ?, ?, ?)
                      ON CONFLICT (interview_id, interviewer_id) DO UPDATE SET scores = excluded.scores,
                      recommendation = excluded.recommendation, comment = excluded.comment, scored_at = datetime('now', 'localtime')""",
                   (i["id"], uid, json.dumps(scores), rec, (request.form.get("comment") or "").strip()[:500] or None))
        db.execute("UPDATE hr_interviews SET status = 'Done' WHERE id = ?", (i["id"],))
        audit("score", "hr_interview", i["id"])
        db.commit()
        flash("Scorecard saved.", "success")
        return redirect(back)
    rows = [i for i in db.execute("""SELECT i.*, c.full_name AS candidate, p.title FROM hr_interviews i JOIN hr_candidates c ON c.id = i.candidate_id
                                     JOIN hr_requisitions r ON r.id = c.requisition_id JOIN hr_positions p ON p.id = r.position_id
                                     WHERE c.stage IN ('Interview', 'Offer') ORDER BY i.scheduled_at""").fetchall() if mine(i)]
    done = {s["interview_id"] for s in db.execute("SELECT interview_id FROM hr_interview_scores WHERE interviewer_id = ?", (uid,))}
    return render_template("hr/my_interviews.html", rows=rows, done=done, criteria=CRITERIA, recs=RECOMMENDATIONS)
