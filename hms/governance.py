"""Privacy breach register (PDPL) and quality audits (hand hygiene, accreditation self-assessment).

PB – personal data breaches (PDPL Implementing Regulations, art. 24 and SDAIA breach guidance): any staff member
reports a suspected breach; the privacy officer assesses likelihood × severity (health data is at least Medium
severity); a breach that may harm the people concerned is notified to SDAIA within 72 hours of discovery (a late
notification needs the reason) with the required contents; the people affected are told under the same harm test;
the breach closes only with containment, root cause and corrective actions, and only after the notifications due.
HH – hand-hygiene observation audits (WHO "My 5 Moments"): opportunities by profession and moment, action hand rub /
hand wash / missed, compliance = actions ÷ opportunities, target (default 80 %).
AC – accreditation self-assessment (CBAHI-style standards, imported from the hospital's own list): each standard Met /
Partially met / Not met / Not applicable with evidence; a gap needs an owner and due date; essential safety
requirements (ESR) not met are flagged; score = (met + ½ partially met) ÷ applicable, per chapter.
"""
import csv
import io
import os
import secrets
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import next_no
from .modules import can, requires

bp = Blueprint("gov", __name__, url_prefix="/governance")

DATA_CATEGORIES = ("Health records", "Identity numbers", "Contact details", "Financial / payment", "Genetic or biometric",
                   "Staff records", "Other")
LEVELS = ("Low", "Medium", "High")
RISK = {("Low", "Low"): "Low", ("Low", "Medium"): "Low", ("Low", "High"): "Medium", ("Medium", "Low"): "Low",
        ("Medium", "Medium"): "Medium", ("Medium", "High"): "High", ("High", "Low"): "Medium", ("High", "Medium"): "High",
        ("High", "High"): "High"}
SDAIA_CONTENTS = ("Description of the breach", "Categories and approximate number of people and records",
                  "Likely consequences", "Measures taken or proposed", "Whether the people affected are told",
                  "Contact of the data protection officer")
NOTIFY_METHODS = ("SMS", "Letter", "Phone call", "Patient portal", "Email")
BREACH_STATUSES = ("Reported", "Assessed", "Closed")
HOURS_72 = 72
PROFESSIONS = ("Doctor", "Nurse", "Allied health", "Support staff", "Student")
MOMENTS = ("1 Before touching a patient", "2 Before a clean / aseptic procedure", "3 After body fluid exposure risk",
           "4 After touching a patient", "5 After touching patient surroundings")
HH_ACTIONS = ("Hand rub", "Hand wash", "Missed")
ACC_RESULTS = ("Met", "Partially met", "Not met", "Not applicable")
FILE_KINDS = {"pdf", "jpg", "jpeg", "png", "webp"}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _text(f, name, limit):
    return " ".join((f.get(name) or "").split())[:limit]


def _range(days):
    """The report period from ?start / ?end (defaults: the last `days` days); bad dates fall back to the defaults."""
    def parse(v):
        try:
            return date.fromisoformat(v or "")
        except ValueError:
            return None
    end = parse(request.args.get("end")) or date.today()
    start = parse(request.args.get("start")) or end - timedelta(days=days)
    return end.isoformat(), start.isoformat()


def settings(db):
    r = db.execute("SELECT * FROM gov_settings WHERE id = 1").fetchone()
    return r or {"hh_target_pct": 80}


# ---------------- PB breaches ----------------

def deadline(b):
    return datetime.fromisoformat(b["discovered_at"][:19]) + timedelta(hours=HOURS_72)


def breach_state(b, now=None):
    """What is outstanding: SDAIA due / overdue, patients to notify."""
    now = now or datetime.now()
    out = []
    if b["notifiable"] and not b["sdaia_at"]:
        out.append("SDAIA overdue" if now > deadline(b) else "SDAIA due")
    if b["notifiable"] and not b["subjects_notified_at"]:  # same harm test as SDAIA (IR art. 24, Law art. 20(2))
        out.append("Patients to notify")
    return out


@bp.route("/breach/report", methods=("GET", "POST"))
def breach_report():
    """Any signed-in staff member reports a suspected personal data breach."""
    db = get_db()
    if request.method == "POST":
        f = request.form
        try:
            found = datetime.strptime((f.get("discovered_at") or "").replace("T", " ")[:16], "%Y-%m-%d %H:%M")
        except ValueError:
            found = None
        cats = [c for c in f.getlist("category") if c in DATA_CATEGORIES]
        problems = []
        if found is None or found > datetime.now() + timedelta(minutes=5):
            problems.append("Enter when the breach was discovered (not in the future).")
        if not _text(f, "description", 2000):
            problems.append("Describe what happened.")
        if not cats:
            problems.append("Tick the kinds of personal data involved.")
        if problems:
            for m in problems:
                flash(m, "error")
            return redirect(url_for("gov.breach_report"))
        bid = db.execute("""INSERT INTO privacy_breaches (breach_no, discovered_at, description, how_found, categories, subjects_estimate,
                            reported_by) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                         (next_no(db, "privacy_breaches", "breach_no", "PB"), found.strftime("%Y-%m-%d %H:%M:%S"), _text(f, "description", 2000),
                          _text(f, "how_found", 300) or None, "; ".join(cats), f.get("subjects_estimate", type=int), g.user["id"])).lastrowid
        audit("report", "privacy_breach", bid)
        db.commit()
        flash("Thank you – the privacy officer has the report and the 72-hour clock has started.", "success")
        return redirect(url_for("dashboard.index"))
    return render_template("governance/breach_report.html", categories=DATA_CATEGORIES, now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


@bp.route("/breaches")
@requires("privacy_breaches", "view")
def breaches():
    db = get_db()
    rows = db.execute("""SELECT b.*, u.full_name AS reporter FROM privacy_breaches b LEFT JOIN users u ON u.id = b.reported_by
                         ORDER BY b.status = 'Closed', b.discovered_at DESC LIMIT 300""").fetchall()
    if request.args.get("format") == "csv":
        from .security import csv_writer
        buf = io.StringIO()
        w = csv_writer(buf)
        w.writerow(["Breach", "Discovered", "Categories", "People", "Risk", "Notifiable", "SDAIA notified", "SDAIA reference", "Patients notified", "Status"])
        for b in rows:
            w.writerow([b["breach_no"], b["discovered_at"], b["categories"], b["subjects_estimate"], b["risk"], "Yes" if b["notifiable"] else "No",
                        b["sdaia_at"] or "", b["sdaia_ref"] or "", b["subjects_notified_at"] or "", b["status"]])
        audit("export", "privacy_breach", None)
        db.commit()
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=breach-register.csv"})
    return render_template("governance/breaches.html", rows=[{"b": b, "state": breach_state(b), "deadline": deadline(b)} for b in rows])


def _breach(db, bid):
    b = db.execute("SELECT b.*, u.full_name AS reporter FROM privacy_breaches b LEFT JOIN users u ON u.id = b.reported_by WHERE b.id = ?", (bid,)).fetchone()
    if b is None:
        abort(404)
    return b


@bp.route("/breaches/<int:bid>")
@requires("privacy_breaches", "view")
def breach(bid):
    db = get_db()
    b = _breach(db, bid)
    return render_template("governance/breach.html", b=b, state=breach_state(b), deadline=deadline(b), levels=LEVELS,
                           contents=SDAIA_CONTENTS, methods=NOTIFY_METHODS, now=datetime.now())


@bp.route("/breaches/<int:bid>/<step>", methods=("POST",))
@requires("privacy_breaches", "edit")
def breach_step(bid, step):
    db = get_db()
    b = _breach(db, bid)
    f = request.form
    back = redirect(url_for("gov.breach", bid=bid))
    if b["status"] == "Closed":
        flash("This breach is closed.", "error")
        return back
    problem, sets, detail = None, {}, step
    if step == "assess":
        like, sev = f.get("likelihood"), f.get("severity")
        if like not in LEVELS or sev not in LEVELS or not _text(f, "assessment", 1000):
            problem = "Choose the likelihood and severity of harm and write the assessment."
        elif "Health records" in (b["categories"] or "") and sev == "Low":
            problem = "Health data is sensitive data: severity can't be Low."
        else:
            risk = RISK[(like, sev)]
            sets = {"likelihood": like, "severity": sev, "risk": risk, "notifiable": 0 if risk == "Low" else 1,
                    "assessment": _text(f, "assessment", 1000), "contained": 1 if f.get("contained") else 0,
                    "assessed_by": g.user["id"], "assessed_at": _now(), "status": "Assessed"}
            detail = f"{like} × {sev} = {risk}"
    elif step == "sdaia":
        ticked = [c for c in SDAIA_CONTENTS if f.get(f"c_{SDAIA_CONTENTS.index(c)}")]
        late = datetime.now() > deadline(b)
        if not b["notifiable"]:
            problem = "Only a notifiable breach (medium or high risk) is reported to SDAIA."
        elif b["sdaia_at"]:
            problem = "SDAIA is already notified."
        elif not _text(f, "sdaia_ref", 80):
            problem = "Enter the SDAIA notification reference."
        elif len(ticked) < len(SDAIA_CONTENTS):
            problem = "The notification must include every required item."
        elif late and not _text(f, "late_reason", 500):
            problem = "The 72 hours have passed: give the reason for the late notification."
        else:
            sets = {"sdaia_at": _now(), "sdaia_ref": _text(f, "sdaia_ref", 80), "sdaia_by": g.user["id"],
                    "late_reason": _text(f, "late_reason", 500) or None}
    elif step == "subjects":
        n = f.get("notified_count", type=int)
        if not b["notifiable"]:
            problem = "Only a breach that may harm the people affected (medium or high risk) needs this notification."
        elif f.get("method") not in NOTIFY_METHODS or not n or n < 1 or not _text(f, "message", 1000):
            problem = "Choose how the people were told, how many, and the message sent."
        else:
            sets = {"subjects_notified_at": _now(), "subjects_method": f.get("method"), "subjects_count": n,
                    "subjects_message": _text(f, "message", 1000)}
    elif step == "close":
        if b["status"] != "Assessed":
            problem = "Assess the breach before closing it."
        elif not b["contained"] and not f.get("contained"):
            problem = "Confirm the breach is contained."
        elif not _text(f, "root_cause", 1000) or not _text(f, "actions", 1000):
            problem = "Write the root cause and the corrective actions."
        elif breach_state(b):
            problem = "Record the notifications due (SDAIA, the people affected) before closing the breach."
        else:
            sets = {"contained": 1, "root_cause": _text(f, "root_cause", 1000), "actions": _text(f, "actions", 1000),
                    "status": "Closed", "closed_by": g.user["id"], "closed_at": _now()}
    else:
        abort(404)
    if problem:
        flash(problem, "error")
        return back
    db.execute(f"UPDATE privacy_breaches SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?", [*sets.values(), bid])
    audit(step, "privacy_breach", bid, detail)
    db.commit()
    flash("Breach record updated.", "success")
    return back


# ---------------- HH hand hygiene ----------------

@bp.route("/hand-hygiene", methods=("GET", "POST"))
@requires("hh_audits", "view")
def hand_hygiene():
    db = get_db()
    if request.method == "POST":
        from .modules import require
        require("hh_audits", "create")
        f = request.form
        area = f.get("area_id", type=int)
        obs = []
        for i in range(20):
            p, m, a = f.get(f"p_{i}"), f.get(f"m_{i}"), f.get(f"a_{i}")
            if not (p or m or a):
                continue
            if p not in PROFESSIONS or m not in MOMENTS or a not in HH_ACTIONS:
                obs = None
                break
            obs.append((p, m, a, 1 if f.get(f"g_{i}") else 0))
        minutes = f.get("minutes", type=int)
        if not area or not db.execute("SELECT 1 FROM hk_areas WHERE id = ?", (area,)).fetchone():
            flash("Choose the area observed.", "error")
        elif obs is None:
            flash("Each observation needs the profession, the moment and the action.", "error")
        elif not obs:
            flash("Record at least one opportunity.", "error")
        elif not minutes or not 5 <= minutes <= 60:
            flash("Enter the observation time (5 to 60 minutes; WHO sessions are about 20).", "error")
        else:
            aid = db.execute("INSERT INTO hh_audits (area_id, observed_on, minutes, auditor_id) VALUES (?, date('now', 'localtime'), ?, ?)",
                             (area, minutes, g.user["id"])).lastrowid
            for p, m, a, gl in obs:
                db.execute("INSERT INTO hh_observations (audit_id, profession, moment, action, gloves) VALUES (?, ?, ?, ?, ?)", (aid, p, m, a, gl))
            done = sum(1 for o in obs if o[2] != "Missed")
            audit("create", "hh_audit", aid, f"{done}/{len(obs)}")
            db.commit()
            flash(f"Audit saved: {done} of {len(obs)} opportunities taken.", "success")
        return redirect(url_for("gov.hand_hygiene"))
    end, start = _range(30)

    def table(col):
        return db.execute(f"""SELECT {col} AS k, COUNT(*) AS n, SUM(o.action != 'Missed') AS done FROM hh_observations o
                              JOIN hh_audits a ON a.id = o.audit_id JOIN hk_areas ar ON ar.id = a.area_id
                              WHERE a.observed_on BETWEEN ? AND ? GROUP BY {col} ORDER BY {col}""", (start, end)).fetchall()
    return render_template("governance/hand_hygiene.html", by_area=table("ar.name"), by_prof=table("o.profession"), by_moment=table("o.moment"),
                           start=start, end=end, target=settings(db)["hh_target_pct"], areas=db.execute("SELECT id, name FROM hk_areas WHERE active = 1 ORDER BY name").fetchall(),
                           professions=PROFESSIONS, moments=MOMENTS, actions=HH_ACTIONS)


# ---------------- AC accreditation self-assessment ----------------

@bp.route("/accreditation", methods=("GET", "POST"))
@requires("accreditation", "view")
def accreditation():
    db = get_db()
    if request.method == "POST":
        from .modules import require
        require("accreditation", "edit")
        up = request.files.get("standards")
        name = _text(request.form, "name", 120)
        if up and up.filename:
            text = up.read().decode("utf-8-sig", errors="replace")
            n = 0
            for row in csv.DictReader(io.StringIO(text)):
                code, chapter, std = (row.get("code") or "").strip(), (row.get("chapter") or "").strip(), (row.get("standard") or "").strip()
                if code and chapter and std:
                    db.execute("""INSERT INTO acc_standards (code, chapter, text, esr) VALUES (?, ?, ?, ?)
                                  ON CONFLICT (code) DO UPDATE SET chapter = excluded.chapter, text = excluded.text, esr = excluded.esr""",
                               (code[:30], chapter[:80], std[:1000], 1 if (row.get("esr") or "").strip().lower() in ("1", "yes", "y", "true") else 0))
                    n += 1
            audit("import", "acc_standards", None, f"{n} standards")
            db.commit()
            if not n:
                flash("No standards found: the CSV needs the columns code, chapter, standard, esr.", "error")
            else:
                flash("1 standard imported." if n == 1 else f"{n} standards imported.", "success")
        elif name:
            if not db.execute("SELECT 1 FROM acc_standards WHERE active = 1").fetchone():
                flash("Import the standards first.", "error")
            else:
                aid = db.execute("INSERT INTO acc_assessments (name, started_on, created_by) VALUES (?, date('now', 'localtime'), ?)",
                                 (name, g.user["id"])).lastrowid
                audit("create", "acc_assessment", aid, name)
                db.commit()
                flash("Self-assessment started.", "success")
                return redirect(url_for("gov.assessment", aid=aid))
        else:
            flash("Upload the standards CSV or name the self-assessment.", "error")
        return redirect(url_for("gov.accreditation"))
    rows = db.execute("SELECT * FROM acc_assessments ORDER BY id DESC").fetchall()
    n = db.execute("SELECT COUNT(*), SUM(esr) FROM acc_standards WHERE active = 1").fetchone()
    return render_template("governance/accreditation.html", rows=[{"a": a, "score": acc_score(db, a["id"])} for a in rows],
                           n_standards=n[0], n_esr=n[1] or 0)


def acc_score(db, aid):
    """Per chapter and overall: % = (met + ½ partially met) ÷ applicable; open gaps; ESR not met."""
    out, tot = {}, {"met": 0, "part": 0, "app": 0, "scored": 0}
    for r in db.execute("""SELECT s.chapter, s.esr, x.result FROM acc_standards s LEFT JOIN acc_scores x ON x.standard_id = s.id AND x.assessment_id = ?
                           WHERE s.active = 1""", (aid,)):
        c = out.setdefault(r["chapter"], {"met": 0, "part": 0, "app": 0, "scored": 0, "total": 0, "esr_gaps": 0})
        c["total"] += 1
        if r["result"]:
            c["scored"] += 1
            tot["scored"] += 1
        if r["result"] in ("Met", "Partially met", "Not met"):
            c["app"] += 1
            tot["app"] += 1
            c["met"] += r["result"] == "Met"
            tot["met"] += r["result"] == "Met"
            c["part"] += r["result"] == "Partially met"
            tot["part"] += r["result"] == "Partially met"
        if r["esr"] and r["result"] in ("Not met", "Partially met"):
            c["esr_gaps"] += 1
    for c in list(out.values()) + [tot]:
        c["pct"] = round((c["met"] + 0.5 * c["part"]) * 100 / c["app"], 1) if c["app"] else None
    return {"chapters": out, "total": tot}


@bp.route("/accreditation/<int:aid>", methods=("GET",))
@requires("accreditation", "view")
def assessment(aid):
    db = get_db()
    a = db.execute("SELECT * FROM acc_assessments WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    chapter = request.args.get("chapter") or ""
    rows = db.execute(f"""SELECT s.*, x.id AS score_id, x.result, x.note, x.owner_id, x.due_date, x.evidence_file, x.closed_at, u.full_name AS owner_name
                          FROM acc_standards s LEFT JOIN acc_scores x ON x.standard_id = s.id AND x.assessment_id = ?
                          LEFT JOIN users u ON u.id = x.owner_id WHERE s.active = 1 {'AND s.chapter = ?' if chapter else ''}
                          ORDER BY s.chapter, s.code""", (aid, chapter) if chapter else (aid,)).fetchall()
    chapters = [r[0] for r in db.execute("SELECT DISTINCT chapter FROM acc_standards WHERE active = 1 ORDER BY chapter")]
    gaps = db.execute("""SELECT x.*, s.code, s.chapter FROM acc_scores x JOIN acc_standards s ON s.id = x.standard_id
                         WHERE x.assessment_id = ? AND x.result IN ('Not met', 'Partially met') AND x.closed_at IS NULL
                         AND x.due_date < date('now', 'localtime')""", (aid,)).fetchall()
    users = db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall()
    return render_template("governance/assessment.html", a=a, rows=rows, chapters=chapters, chapter=chapter, score=acc_score(db, aid),
                           results=ACC_RESULTS, users=users, overdue=gaps, today=date.today().isoformat())


@bp.route("/accreditation/<int:aid>/score/<int:sid>", methods=("POST",))
@requires("accreditation", "edit")
def score(aid, sid):
    db = get_db()
    a = db.execute("SELECT * FROM acc_assessments WHERE id = ?", (aid,)).fetchone()
    s = db.execute("SELECT * FROM acc_standards WHERE id = ?", (sid,)).fetchone()
    if a is None or s is None:
        abort(404)
    f = request.form
    back = redirect(url_for("gov.assessment", aid=aid, chapter=request.form.get("chapter") or None) + f"#s{sid}")
    result = f.get("result")
    owner, due = f.get("owner_id", type=int), (f.get("due_date") or "").strip()
    up = request.files.get("evidence")
    problems = []
    if result not in ACC_RESULTS:
        problems.append("Choose the result.")
    if result in ("Not met", "Partially met") and (not owner or not due):
        problems.append("A gap needs an owner and a due date for the action plan.")
    if result == "Met" and not (up and up.filename) and not db.execute(
            "SELECT evidence_file FROM acc_scores WHERE assessment_id = ? AND standard_id = ? AND evidence_file IS NOT NULL", (aid, sid)).fetchone() \
            and not _text(f, "note", 1000):
        problems.append("A standard scored Met needs the evidence: upload it or describe where it is.")
    name = None
    if not problems and up and up.filename:
        from .uploads import check
        ext, why = check(up, FILE_KINDS)
        if why:
            problems.append(why)
        else:
            name = f"acc-{secrets.token_hex(8)}.{ext}"
            up.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
    if problems:
        for m in problems:
            flash(m, "error")
        return back
    db.execute("""INSERT INTO acc_scores (assessment_id, standard_id, result, note, owner_id, due_date, evidence_file, scored_by)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                  ON CONFLICT (assessment_id, standard_id) DO UPDATE SET result = excluded.result, note = excluded.note,
                  owner_id = excluded.owner_id, due_date = excluded.due_date,
                  evidence_file = COALESCE(excluded.evidence_file, acc_scores.evidence_file), scored_by = excluded.scored_by,
                  closed_at = CASE WHEN excluded.result IN ('Met', 'Not applicable') THEN datetime('now', 'localtime') ELSE NULL END""",
               (aid, sid, result, _text(f, "note", 1000) or None, owner if result in ("Not met", "Partially met") else None,
                due if result in ("Not met", "Partially met") else None, name, g.user["id"]))
    audit("score", "acc_assessment", aid, f"{s['code']} {result}")
    db.commit()
    if s["esr"] and result in ("Not met", "Partially met"):
        flash("Essential safety requirement not met: this blocks accreditation until it is fixed.", "warning")
    else:
        flash("Score saved.", "success")
    return back


@bp.route("/accreditation/evidence/<int:xid>")
@requires("accreditation", "view")
def evidence(xid):
    x = get_db().execute("SELECT evidence_file FROM acc_scores WHERE id = ?", (xid,)).fetchone()
    if not x or not x["evidence_file"]:
        abort(404)
    from .uploads import send
    return send(x["evidence_file"], FILE_KINDS)


@bp.app_context_processor
def helpers():
    def breach_header():
        """Open breaches waiting for the privacy officer: not yet assessed, or SDAIA / the people affected not yet told."""
        if not g.get("user") or not can("privacy_breaches", "view"):
            return 0
        return sum(1 for b in get_db().execute("SELECT * FROM privacy_breaches WHERE status != 'Closed'")
                   if b["status"] == "Reported" or breach_state(b))
    return {"breach_header": breach_header}
