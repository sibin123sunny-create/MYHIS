"""Oncology ONC2: radiotherapy courses, tumour boards (multidisciplinary meetings) and survival follow-up.

Radiotherapy (ASTRO / IAEA safety practice): consent before simulation; simulation before planning; the plan is
approved by the radiation oncologist and checked independently by physics (a third person, not the planner);
each fraction is delivered by two therapists, the first with image guidance; the total never exceeds the prescription;
one fraction a day unless twice-daily is prescribed; gaps of more than two working days (Friday / Saturday excluded)
are flagged; the course completes when every fraction is given, or stops with a reason.
Tumour board (MOH cancer care, CBAHI): a case gets a recommendation only at a held meeting with at least three
disciplines; the decision is copied onto the episode with the board number and date.
Survival follow-up: visits every 3 months for two years, every 6 months to five years, then yearly from diagnosis;
overdue list; deaths close the episode; Kaplan–Meier overall survival at 1, 3 and 5 years by primary site.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .diagnostics import next_no
from .modules import requires

bp = Blueprint("oncx", __name__, url_prefix="/oncology/x")

RT_INTENTS = ("Curative", "Adjuvant", "Neoadjuvant", "Palliative")
RT_TECHNIQUES = ("3D-CRT", "IMRT", "VMAT", "SBRT / SRS", "Electrons", "Brachytherapy")
RT_IMAGING = ("CBCT", "kV images", "MV portal", "None")
RT_STATUSES = ("Referred", "Simulated", "Planned", "Treating", "Completed", "Stopped")
BOARD_DECISIONS = ("Surgery", "Systemic therapy", "Radiotherapy", "Combined modality", "Surveillance", "Palliative care",
                   "More work-up needed")
DISCIPLINES = ("Medical oncology", "Radiation oncology", "Surgery", "Pathology", "Radiology", "Nursing", "Palliative care",
               "Nuclear medicine", "Clinical pharmacy")
FU_STATUSES = ("Alive – no evidence of disease", "Alive with disease", "Died of cancer", "Died of other cause", "Lost to follow-up")
RECURRENCE = ("None", "Local", "Regional", "Distant")
DIED = ("Died of cancer", "Died of other cause")


def _episode(db, eid):
    e = db.execute("""SELECT e.*, p.full_name AS patient_name, p.mrn FROM onc_episodes e JOIN patients p ON p.id = e.patient_id
                      WHERE e.id = ?""", (eid,)).fetchone()
    if e is None:
        abort(404)
    return e


def _text(f, name, limit):
    return " ".join((f.get(name) or "").split())[:limit]


# ---------------- radiotherapy ----------------

def _course(db, cid):
    c = db.execute("""SELECT c.*, e.patient_id, p.full_name AS patient_name, p.mrn FROM onc_rt_courses c
                      JOIN onc_episodes e ON e.id = c.episode_id JOIN patients p ON p.id = e.patient_id WHERE c.id = ?""", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


def working_gaps(dates):
    """Gaps between consecutive treatment days longer than two working days (Friday and Saturday are the weekend)."""
    out = []
    for a, b in zip(dates, dates[1:]):
        d, missed = a + timedelta(days=1), 0
        while d < b:
            if d.weekday() not in (4, 5):
                missed += 1
            d += timedelta(days=1)
        if missed > 2:
            out.append((a, b, missed))
    return out


@bp.route("/<int:eid>/rt", methods=("GET", "POST"))
@requires("oncology", "view")
def rt(eid):
    db = get_db()
    e = _episode(db, eid)
    if request.method == "POST":
        from .modules import require
        require("oncology", "create")
        f = request.form
        try:
            total = f.get("total_dose_gy", type=finite_float)
        except ValueError:
            total = None
        fx = f.get("fractions", type=int)
        problems = []
        if e["status"] not in ("Active", "Surveillance"):
            problems.append("Radiotherapy is planned only for an active episode.")
        if f.get("intent") not in RT_INTENTS or f.get("technique") not in RT_TECHNIQUES or not _text(f, "site", 120):
            problems.append("Choose the intent and technique and enter the treatment site.")
        if not total or not 0 < total <= 100 or not fx or not 1 <= fx <= 60:
            problems.append("Enter the prescribed dose (Gy, up to 100) and the number of fractions (1–60).")
        if problems:
            for m in problems:
                flash(m, "error")
        else:
            cid = db.execute("""INSERT INTO onc_rt_courses (course_no, episode_id, intent, site, technique, total_dose_gy, fractions,
                                dose_per_fraction, energy, twice_daily, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (next_no(db, "onc_rt_courses", "course_no", "RT"), eid, f.get("intent"), _text(f, "site", 120),
                              f.get("technique"), round(total, 2), fx, round(total / fx, 3), _text(f, "energy", 30) or None,
                              1 if f.get("twice_daily") else 0, g.user["id"])).lastrowid
            audit("create", "onc_rt_course", cid, f"{total} Gy / {fx}")
            db.commit()
            flash("Radiotherapy course prescribed: record the consent, then the simulation.", "success")
        return redirect(url_for("oncx.rt", eid=eid))
    courses = db.execute("""SELECT c.*, (SELECT COUNT(*) FROM onc_rt_fractions x WHERE x.course_id = c.id) AS given,
                                   (SELECT COALESCE(SUM(dose_gy), 0) FROM onc_rt_fractions x WHERE x.course_id = c.id) AS delivered
                            FROM onc_rt_courses c WHERE c.episode_id = ? ORDER BY c.id DESC""", (eid,)).fetchall()
    fractions = {c["id"]: db.execute("""SELECT f.*, a.full_name AS t1, b.full_name AS t2 FROM onc_rt_fractions f
                                        LEFT JOIN users a ON a.id = f.therapist1 LEFT JOIN users b ON b.id = f.therapist2
                                        WHERE f.course_id = ? ORDER BY f.number""", (c["id"],)).fetchall() for c in courses}
    gaps = {cid: working_gaps([date.fromisoformat(x["delivered_on"]) for x in rows]) for cid, rows in fractions.items()}
    users = db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall()
    return render_template("oncology/rt.html", e=e, courses=courses, fractions=fractions, gaps=gaps, users=users, intents=RT_INTENTS,
                           techniques=RT_TECHNIQUES, imaging=RT_IMAGING, today=date.today().isoformat())


@bp.route("/rt/<int:cid>/<step>", methods=("POST",))
@requires("oncology", "edit")
def rt_step(cid, step):
    """consent → simulate → plan → approve (radiation oncologist, oncology verify) → physics (a third person) → stop."""
    db = get_db()
    c = _course(db, cid)
    f = request.form
    back = redirect(url_for("oncx.rt", eid=c["episode_id"]))
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    problem, sets = None, {}
    if step == "consent":
        if c["consent_at"]:
            problem = "Consent is already recorded."
        elif not f.get("signed"):
            problem = "Tick that the patient signed the radiotherapy consent."
        else:
            sets = {"consent_at": now, "consent_by": g.user["id"]}
    elif step == "simulate":
        if not c["consent_at"]:
            problem = "Record the patient's consent before the simulation."
        elif c["status"] != "Referred":
            problem = "The simulation is already recorded."
        elif not _text(f, "sim_note", 300):
            problem = "Describe the position and immobilisation used at the CT simulation."
        else:
            sets = {"status": "Simulated", "sim_at": now, "sim_note": _text(f, "sim_note", 300), "sim_by": g.user["id"]}
    elif step == "plan":
        if c["status"] != "Simulated":
            problem = "The plan is made after the simulation."
        else:
            sets = {"planned_by": g.user["id"], "planned_at": now, "plan_note": _text(f, "plan_note", 300) or None}
    elif step == "approve":
        from .modules import require
        require("oncology", "verify")
        if not g.user["doctor_id"]:
            problem = "The plan is approved by the radiation oncologist (a doctor login)."
        elif c["status"] != "Simulated" or not c["planned_by"]:
            problem = "Only a finished plan can be approved."
        elif c["planned_by"] == g.user["id"]:
            problem = "The plan must be approved by a radiation oncologist other than the planner."
        else:
            sets = {"approved_by": g.user["id"], "approved_at": now}
    elif step == "physics":
        if not c["approved_by"] or c["status"] != "Simulated":
            problem = "Physics checks the plan after the radiation oncologist approves it."
        elif g.user["id"] in (c["planned_by"], c["approved_by"]):
            problem = "The independent physics check must be done by someone who didn't plan or approve it."
        elif not f.get("check_ok"):
            problem = "Tick that the monitor units, dose and plan parameters were checked independently."
        else:
            sets = {"physics_by": g.user["id"], "physics_at": now, "status": "Planned"}
    elif step == "stop":
        reason = _text(f, "reason", 300)
        if c["status"] in ("Completed", "Stopped"):
            problem = "The course has already ended."
        elif not reason:
            problem = "Give the reason for stopping the course."
        else:
            sets = {"status": "Stopped", "stop_reason": reason, "ended_at": now}
    else:
        abort(404)
    if problem:
        flash(problem, "error")
        return back
    db.execute(f"UPDATE onc_rt_courses SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?", [*sets.values(), cid])
    audit(step, "onc_rt_course", cid)
    db.commit()
    flash("Radiotherapy course updated.", "success")
    return back


@bp.route("/rt/<int:cid>/fraction", methods=("POST",))
@requires("oncology", "administer")
def fraction(cid):
    db = get_db()
    c = _course(db, cid)
    f = request.form
    back = redirect(url_for("oncx.rt", eid=c["episode_id"]))
    given = db.execute("SELECT COUNT(*), COALESCE(SUM(dose_gy), 0) FROM onc_rt_fractions WHERE course_id = ?", (cid,)).fetchone()
    today = date.today().isoformat()
    today_n = db.execute("SELECT COUNT(*) FROM onc_rt_fractions WHERE course_id = ? AND delivered_on = ?", (cid, today)).fetchone()[0]
    try:
        dose = f.get("dose_gy", type=finite_float) or c["dose_per_fraction"]
    except ValueError:
        dose = None
    t2 = f.get("therapist2", type=int)
    imaging = f.get("imaging")
    problem = None
    if c["status"] not in ("Planned", "Treating"):
        problem = "Fractions start after the plan is approved and physics-checked."
    elif given[0] >= c["fractions"]:
        problem = "Every prescribed fraction is already given."
    elif today_n >= (2 if c["twice_daily"] else 1):
        problem = "Today's fraction is already given (one a day unless twice-daily is prescribed)."
    elif dose is None or dose <= 0 or given[1] + dose > c["total_dose_gy"] + 0.0005 * c["fractions"] + 0.001:
        problem = "That dose would take the course above the prescribed total."
    elif not t2 or t2 == g.user["id"] or not db.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (t2,)).fetchone():
        problem = "A second therapist (another person) must check the set-up."
    elif imaging not in RT_IMAGING or (given[0] == 0 and imaging == "None"):
        problem = "Choose the image guidance used; the first fraction needs imaging verification."
    if problem:
        flash(problem, "error")
        return back
    n = given[0] + 1
    if n == c["fractions"] and not request.form.get("dose_gy"):
        dose = max(round(c["total_dose_gy"] - given[1], 3), 0)
    db.execute("""INSERT INTO onc_rt_fractions (course_id, number, delivered_on, dose_gy, imaging, machine, therapist1, therapist2, note)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", (cid, n, today, round(dose, 3), imaging, _text(f, "machine", 60) or None,
                                                         g.user["id"], t2, _text(f, "note", 200) or None))
    status = "Completed" if n >= c["fractions"] else "Treating"
    db.execute("UPDATE onc_rt_courses SET status = ?, started_at = COALESCE(started_at, ?), ended_at = ? WHERE id = ?",
               (status, today, today if status == "Completed" else None, cid))
    audit("fraction", "onc_rt_course", cid, f"#{n} {dose} Gy")
    db.commit()
    flash("Course completed: all fractions given." if status == "Completed" else f"Fraction {n} of {c['fractions']} recorded.", "success")
    return back


# ---------------- tumour board ----------------

@bp.route("/boards", methods=("GET", "POST"))
@requires("oncology", "view")
def boards():
    db = get_db()
    if request.method == "POST":
        from .modules import require
        require("oncology", "create")
        f = request.form
        try:
            day = date.fromisoformat(f.get("meeting_date") or "")
        except ValueError:
            day = None
        if day is None or not _text(f, "tumour_group", 80):
            flash("Enter the meeting date and the tumour group.", "error")
        else:
            bid = db.execute("INSERT INTO onc_boards (board_no, meeting_date, tumour_group, created_by) VALUES (?, ?, ?, ?)",
                             (next_no(db, "onc_boards", "board_no", "TB"), day.isoformat(), _text(f, "tumour_group", 80), g.user["id"])).lastrowid
            audit("create", "onc_board", bid)
            db.commit()
            flash("Tumour board meeting scheduled.", "success")
        return redirect(url_for("oncx.boards"))
    rows = db.execute("""SELECT b.*, (SELECT COUNT(*) FROM onc_board_cases c WHERE c.board_id = b.id) AS cases FROM onc_boards b
                         ORDER BY b.meeting_date DESC LIMIT 100""").fetchall()
    return render_template("oncology/boards.html", rows=rows, today=date.today().isoformat())


def _board(db, bid):
    b = db.execute("SELECT b.*, u.full_name AS chair_name FROM onc_boards b LEFT JOIN users u ON u.id = b.chair_id WHERE b.id = ?", (bid,)).fetchone()
    if b is None:
        abort(404)
    return b


@bp.route("/boards/<int:bid>", methods=("GET",))
@requires("oncology", "view")
def board(bid):
    db = get_db()
    b = _board(db, bid)
    cases = db.execute("""SELECT c.*, e.primary_site, p.full_name AS patient_name, p.mrn FROM onc_board_cases c
                          JOIN onc_episodes e ON e.id = c.episode_id JOIN patients p ON p.id = e.patient_id
                          WHERE c.board_id = ? ORDER BY c.id""", (bid,)).fetchall()
    episodes = db.execute("""SELECT e.id, e.primary_site, p.full_name, p.mrn FROM onc_episodes e JOIN patients p ON p.id = e.patient_id
                             WHERE e.status IN ('Active', 'Surveillance') ORDER BY p.full_name""").fetchall()
    users = db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall()
    return render_template("oncology/board.html", b=b, cases=cases, episodes=episodes, users=users, disciplines=DISCIPLINES,
                           decisions=BOARD_DECISIONS, present=(b["disciplines"] or "").split("; ") if b["disciplines"] else [])


@bp.route("/boards/<int:bid>/case", methods=("POST",))
@requires("oncology", "create")
def board_case(bid):
    db = get_db()
    b = _board(db, bid)
    eid = request.form.get("episode_id", type=int)
    q = _text(request.form, "question", 300)
    if b["status"] == "Cancelled" or b["status"] == "Closed":
        flash("Cases can't be added to this meeting.", "error")
    elif not eid or not db.execute("SELECT 1 FROM onc_episodes WHERE id = ? AND status IN ('Active', 'Surveillance')", (eid,)).fetchone():
        flash("Choose an active oncology episode.", "error")
    elif not q:
        flash("Write the question for the board.", "error")
    elif db.execute("SELECT 1 FROM onc_board_cases WHERE board_id = ? AND episode_id = ?", (bid, eid)).fetchone():
        flash("The case is already on this meeting.", "error")
    else:
        db.execute("INSERT INTO onc_board_cases (board_id, episode_id, question, presented_by) VALUES (?, ?, ?, ?)",
                   (bid, eid, q, g.user["id"]))
        audit("add_case", "onc_board", bid, f"episode {eid}")
        db.commit()
        flash("Case added to the meeting.", "success")
    return redirect(url_for("oncx.board", bid=bid))


@bp.route("/boards/<int:bid>/held", methods=("POST",))
@requires("oncology", "edit")
def board_held(bid):
    db = get_db()
    b = _board(db, bid)
    present = [d for d in request.form.getlist("discipline") if d in DISCIPLINES]
    chair = request.form.get("chair_id", type=int)
    if b["status"] != "Scheduled":
        flash("Only a scheduled meeting can be marked held.", "error")
    elif len(present) < 3:
        flash("A tumour board needs at least three disciplines present.", "error")
    elif not chair:
        flash("Choose the chair of the meeting.", "error")
    else:
        db.execute("UPDATE onc_boards SET status = 'Held', disciplines = ?, chair_id = ?, attendees = ? WHERE id = ?",
                   ("; ".join(present), chair, _text(request.form, "attendees", 500) or None, bid))
        audit("held", "onc_board", bid, "; ".join(present))
        db.commit()
        flash("Meeting marked held: record each case's recommendation.", "success")
    return redirect(url_for("oncx.board", bid=bid))


@bp.route("/boards/case/<int:cid>/decide", methods=("POST",))
@requires("oncology", "edit")
def board_decide(cid):
    db = get_db()
    c = db.execute("SELECT c.*, b.status AS board_status, b.board_no, b.meeting_date FROM onc_board_cases c JOIN onc_boards b ON b.id = c.board_id WHERE c.id = ?",
                   (cid,)).fetchone()
    if c is None:
        abort(404)
    decision, rec = request.form.get("decision"), _text(request.form, "recommendation", 1000)
    back = redirect(url_for("oncx.board", bid=c["board_id"]))
    if c["board_status"] != "Held":
        flash("Recommendations are recorded only at a held meeting.", "error")
    elif c["recommendation"]:
        flash("This case already has the board's recommendation.", "error")
    elif decision not in BOARD_DECISIONS or not rec:
        flash("Choose the decision and write the recommendation.", "error")
    else:
        db.execute("""UPDATE onc_board_cases SET decision = ?, recommendation = ?, patient_informed = ?, decided_by = ?,
                      decided_at = datetime('now', 'localtime') WHERE id = ?""", (decision, rec, 1 if request.form.get("patient_informed") else 0,
                                                                              g.user["id"], cid))
        db.execute("UPDATE onc_episodes SET mdt_decision = ? WHERE id = ?",
                   (f"{c['board_no']} {c['meeting_date']}: {decision} – {rec}"[:1000], c["episode_id"]))
        audit("decide", "onc_board_case", cid, decision)
        db.commit()
        flash("Recommendation recorded and copied to the episode.", "success")
    return back


# ---------------- survival follow-up ----------------

def next_due(diagnosed, last_seen):
    """Every 3 months to 2 years, 6 months to 5 years, then yearly – counted from diagnosis."""
    years = (last_seen - diagnosed).days / 365.25
    step = 91 if years < 2 else 182 if years < 5 else 365
    return last_seen + timedelta(days=step)


@bp.route("/<int:eid>/followup", methods=("GET", "POST"))
@requires("oncology", "view")
def followup(eid):
    db = get_db()
    e = _episode(db, eid)
    diagnosed = date.fromisoformat((e["diagnosed_on"] or e["created_at"])[:10])
    if request.method == "POST" and request.form.get("diagnosed_on") is not None:
        from .modules import require
        require("oncology", "edit")
        try:
            d = date.fromisoformat(request.form.get("diagnosed_on") or "")
        except ValueError:
            d = None
        if d is None or d > date.fromisoformat(e["created_at"][:10]) or d < date(1900, 1, 1):
            flash("Enter the date of diagnosis (not after the episode was opened).", "error")
        else:
            db.execute("UPDATE onc_episodes SET diagnosed_on = ? WHERE id = ?", (d.isoformat(), eid))
            audit("diagnosed_on", "onc_episode", eid, d.isoformat())
            db.commit()
            flash("Date of diagnosis saved.", "success")
        return redirect(url_for("oncx.followup", eid=eid))
    if request.method == "POST":
        from .modules import require
        require("oncology", "edit")
        f = request.form
        try:
            seen = date.fromisoformat(f.get("seen_on") or "")
        except ValueError:
            seen = None
        status, rec = f.get("status"), f.get("recurrence") or "None"
        problems = []
        if seen is None or seen > date.today() or seen < diagnosed:
            problems.append("Enter the follow-up date (not in the future, not before diagnosis).")
        if status not in FU_STATUSES or rec not in RECURRENCE:
            problems.append("Choose the status and the recurrence.")
        rec_date = (f.get("recurrence_date") or "").strip() or None
        if rec != "None" and not rec_date:
            problems.append("Enter the date the recurrence was found.")
        if e["status"] == "Deceased":
            problems.append("The patient is recorded as deceased.")
        if problems:
            for m in problems:
                flash(m, "error")
            return redirect(url_for("oncx.followup", eid=eid))
        nd = None if status in DIED or status == "Lost to follow-up" else next_due(diagnosed, seen).isoformat()
        db.execute("""INSERT INTO onc_followups (episode_id, seen_on, status, recurrence, recurrence_date, next_due, note, recorded_by)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (eid, seen.isoformat(), status, rec, rec_date if rec != "None" else None, nd,
                                                          _text(f, "note", 300) or None, g.user["id"]))
        if status in DIED:
            db.execute("UPDATE onc_episodes SET status = 'Deceased', closed_at = ? WHERE id = ?", (seen.isoformat(), eid))
        audit("followup", "onc_episode", eid, status)
        db.commit()
        flash("Follow-up recorded." + (f" Next visit due {nd}." if nd else ""), "success")
        return redirect(url_for("oncx.followup", eid=eid))
    rows = db.execute("SELECT * FROM onc_followups WHERE episode_id = ? ORDER BY seen_on DESC", (eid,)).fetchall()
    return render_template("oncology/followup.html", e=e, rows=rows, statuses=FU_STATUSES, recurrence=RECURRENCE,
                           diagnosed=diagnosed.isoformat(), today=date.today().isoformat())


def km_survival(db, site=None):
    """Kaplan–Meier overall survival at 1, 3 and 5 years from diagnosis (events = deaths; others censored at the last
    follow-up or today)."""
    q = """SELECT e.id, e.patient_id, COALESCE(e.diagnosed_on, e.created_at) AS start_at, e.status, e.closed_at, e.primary_site,
                  m.died_at FROM onc_episodes e LEFT JOIN mort_deaths m ON m.patient_id = e.patient_id"""
    args = []
    if site:
        q += " WHERE e.primary_site = ?"
        args.append(site)
    times = []
    for e in db.execute(q, args):
        start = date.fromisoformat(e["start_at"][:10])
        died = db.execute(f"""SELECT seen_on FROM onc_followups WHERE episode_id = ? AND status IN ({','.join('?' for _ in DIED)})
                              ORDER BY seen_on LIMIT 1""", (e["id"], *DIED)).fetchone()
        death = (died["seen_on"] if died else None) or e["died_at"] or (e["closed_at"] if e["status"] == "Deceased" else None)
        if death:
            times.append((max((date.fromisoformat(death[:10]) - start).days, 0), 1))
        else:  # censored at the last contact: the latest follow-up, else the episode itself
            last = db.execute("SELECT MAX(seen_on) FROM onc_followups WHERE episode_id = ?", (e["id"],)).fetchone()[0]
            times.append(((date.fromisoformat(last) - start).days if last else 0, 0))
    times.sort()
    out, surv = {}, 1.0
    marks = {1: 365, 3: 1096, 5: 1826}
    events = sorted({t for t, d in times if d})
    for t in events:
        n = sum(1 for x, _d in times if x >= t)
        d = sum(1 for x, dd in times if x == t and dd)
        for y, days in marks.items():
            if y not in out and t > days:
                out[y] = round(surv * 100, 1)
        surv *= (1 - d / n) if n else 1
    for y, days in marks.items():
        if y not in out:
            reached = any(x >= days for x, _d in times)
            out[y] = round(surv * 100, 1) if reached or (times and surv == 0) else None
    return {"n": len(times), "deaths": sum(d for _t, d in times), "os": out}


@bp.route("/survival")
@requires("oncology", "view")
def survival():
    db = get_db()
    overdue = db.execute("""SELECT f.*, e.primary_site, p.full_name AS patient_name, p.mrn FROM onc_followups f
                            JOIN onc_episodes e ON e.id = f.episode_id JOIN patients p ON p.id = e.patient_id
                            WHERE f.id = (SELECT MAX(x.id) FROM onc_followups x WHERE x.episode_id = f.episode_id)
                            AND f.next_due IS NOT NULL AND f.next_due < date('now', 'localtime') AND e.status != 'Deceased'
                            ORDER BY f.next_due""").fetchall()
    sites = [r[0] for r in db.execute("SELECT DISTINCT primary_site FROM onc_episodes ORDER BY primary_site")]
    table = [{"site": s, **km_survival(db, s)} for s in sites]
    return render_template("oncology/survival.html", overdue=overdue, table=table, overall=km_survival(db))
