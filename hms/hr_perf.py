"""Performance and development (HR5): appraisals, probation review, training / CME, disciplinary actions, letters.

- Appraisal cycles (HR opens one per year); the line manager rates each team member on the competencies (1–5) with
  goals and comments on *My HR* → the employee acknowledges (with a comment) → HR closes it.
- Probation review: before probation ends (≤ 180 days, Labour Law Art. 53) the line manager recommends Confirm /
  Extend / End; HR decides – an extension may not pass 180 days from joining; ending it goes to separation (HR6).
- Training / CME records (course, provider, date, hours, CME points, expiry of certificates such as BLS / ACLS) with
  expiring certificates listed; CME points per year (SCFHS renewal needs them).
- Disciplinary actions (verbal warning … final warning, suspension, deduction – per the hospital's approved work
  regulations) issued by HR, acknowledged by the employee.
- Letters: employees ask on *My HR* (salary certificate, employment / experience letter, addressee); HR issues and
  prints a bilingual letter (audited).
"""
import json
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("hrperf", __name__, url_prefix="/hr/performance")

COMPETENCIES = ["Job knowledge and skills", "Quality and patient safety", "Productivity", "Teamwork and communication",
                "Attendance and punctuality", "Professional conduct"]
APPRAISAL_STATUSES = ["Draft", "Submitted", "Acknowledged", "Closed"]
PROBATION_RECS = ["Confirm", "Extend", "End employment"]
DISCIPLINE_LEVELS = ["Verbal warning", "First written warning", "Final written warning", "Suspension", "Salary deduction"]
LETTER_KINDS = ["Salary certificate", "Employment letter", "Experience letter"]
LETTER_STATUSES = ["Requested", "Issued", "Rejected"]
OVERALL = [(4.5, "Outstanding"), (3.5, "Exceeds expectations"), (2.5, "Meets expectations"), (1.5, "Needs improvement"), (0, "Unsatisfactory")]


def overall_label(avg):
    return next(label for floor, label in OVERALL if avg >= floor)


def _team(db, uid):
    return {r["user_id"] for r in db.execute("SELECT user_id FROM hr_profiles WHERE manager_id = ? AND status = 'Active'", (uid,))}


@bp.route("/", methods=("GET", "POST"))
@requires("hr_perf", "view")
def index():
    """HR: appraisal cycles and progress, probation reviews due / waiting, expiring certificates, disciplinary, letters."""
    db = get_db()
    back = url_for("hrperf.index")
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "cycle":
            if not can("hr_perf", "create"):
                abort(403)
            name = (f.get("name") or "").strip()[:100]
            if not name:
                raise RuleError("Enter the name of the appraisal cycle.", back=back)
            cid = db.execute("INSERT INTO hr_appraisal_cycles (name, year, created_by) VALUES (?, ?, ?)",
                             (name, f.get("year", type=int) or date.today().year, g.user["id"])).lastrowid
            n = db.execute("""INSERT INTO hr_appraisals (cycle_id, user_id, manager_id)
                              SELECT ?, user_id, manager_id FROM hr_profiles WHERE status = 'Active' AND manager_id IS NOT NULL""", (cid,)).rowcount
            audit("create", "hr_appraisal_cycle", cid)
            flash(f"Appraisal cycle opened for {n} employees with a line manager.", "success")
        elif what == "close_appraisal":
            if not can("hr_perf", "approve"):
                abort(403)
            if not db.execute("UPDATE hr_appraisals SET status = 'Closed', closed_by = ? WHERE id = ? AND status = 'Acknowledged'",
                              (g.user["id"], f.get("id", type=int))).rowcount:
                raise RuleError("Only an acknowledged appraisal can be closed.", back=back)
            flash("Appraisal closed.", "success")
        elif what == "probation":
            if not can("hr_perf", "approve"):
                abort(403)
            rv = db.execute("SELECT * FROM hr_probation_reviews WHERE id = ? AND status = 'Recommended'", (f.get("id", type=int),)).fetchone()
            if rv is None:
                raise RuleError("This review is not waiting for HR.", back=back)
            if rv["user_id"] == g.user["id"]:
                raise RuleError("Another person must decide your own probation.", back=back)
            p = db.execute("SELECT * FROM hr_profiles WHERE user_id = ?", (rv["user_id"],)).fetchone()
            if rv["recommendation"] == "Extend":
                new_end = (f.get("new_end") or "")[:10]
                limit = (date.fromisoformat(p["join_date"]) + timedelta(days=180)).isoformat()
                if not new_end or new_end > limit or new_end <= (p["probation_end"] or ""):
                    raise RuleError(f"Choose a new end after the current one and not after {limit} (180 days from joining).", back=back)
                db.execute("UPDATE hr_profiles SET probation_end = ? WHERE user_id = ?", (new_end, rv["user_id"]))
            elif rv["recommendation"] == "Confirm":
                db.execute("UPDATE hr_profiles SET probation_confirmed = 1 WHERE user_id = ?", (rv["user_id"],))
            db.execute("UPDATE hr_probation_reviews SET status = 'Decided', decided_by = ?, decided_at = datetime('now', 'localtime') WHERE id = ?",
                       (g.user["id"], rv["id"]))
            audit("probation_" + rv["recommendation"].lower().replace(" ", "_"), "hr_profile", rv["user_id"])
            flash("Probation decision recorded." if rv["recommendation"] != "End employment"
                  else "Probation decision recorded: start the separation (no end-of-service award during probation).", "success")
        elif what == "training":
            if not can("hr_perf", "create"):
                abort(403)
            uid = f.get("user_id", type=int)
            title = (f.get("title") or "").strip()[:150]
            day = (f.get("held_on") or "")[:10]
            if not db.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() or not title or len(day) != 10:
                raise RuleError("Enter the employee, the course and its date.", back=back)
            db.execute("""INSERT INTO hr_training (user_id, title, provider, held_on, hours, cme_points, expires_on, certificate, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (uid, title, (f.get("provider") or "").strip()[:100] or None, day, f.get("hours", type=finite_float),
                        f.get("cme_points", type=finite_float), (f.get("expires_on") or "")[:10] or None,
                        (f.get("certificate") or "").strip()[:60] or None, g.user["id"]))
            audit("create", "hr_training", uid, title)
            flash("Training recorded.", "success")
        elif what == "discipline":
            if not can("hr_perf", "approve"):
                abort(403)
            uid = f.get("user_id", type=int)
            level, details = f.get("level"), (f.get("details") or "").strip()[:1000]
            if uid == g.user["id"]:
                raise RuleError("You can't issue a disciplinary action to yourself.", back=back)
            if not db.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone() or level not in DISCIPLINE_LEVELS or not details:
                raise RuleError("Choose the employee and the level, and describe the incident.", back=back)
            did = db.execute("""INSERT INTO hr_disciplinary (user_id, level, incident_date, details, action, issued_by) VALUES (?, ?, ?, ?, ?, ?)""",
                             (uid, level, (f.get("incident_date") or date.today().isoformat())[:10], details,
                              (f.get("action") or "").strip()[:300] or None, g.user["id"])).lastrowid
            audit("create", "hr_disciplinary", did)
            flash("Disciplinary action issued: the employee acknowledges it on My HR.", "success")
        elif what in ("issue_letter", "reject_letter"):
            if not can("hr_perf", "create"):
                abort(403)
            lt = db.execute("SELECT * FROM hr_letters WHERE id = ? AND status = 'Requested'", (f.get("id", type=int),)).fetchone()
            if lt is None:
                raise RuleError("This letter is not waiting.", back=back)
            note = (f.get("note") or "").strip()[:300]
            if what == "reject_letter" and not note:
                raise RuleError("Enter the reason for rejecting.", back=back)
            db.execute("UPDATE hr_letters SET status = ?, issued_by = ?, issued_at = datetime('now', 'localtime'), note = ? WHERE id = ?",
                       ("Issued" if what == "issue_letter" else "Rejected", g.user["id"], note or None, lt["id"]))
            audit(what, "hr_letter", lt["id"])
            flash("Letter issued: print it." if what == "issue_letter" else "Letter request rejected.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    soon = (date.today() + timedelta(days=30)).isoformat()
    return render_template("hr/performance.html",
                           cycles=db.execute("""SELECT c.*, (SELECT COUNT(*) FROM hr_appraisals a WHERE a.cycle_id = c.id) AS total,
                                                       (SELECT COUNT(*) FROM hr_appraisals a WHERE a.cycle_id = c.id AND a.status IN ('Acknowledged', 'Closed')) AS done
                                                FROM hr_appraisal_cycles c ORDER BY c.id DESC LIMIT 10""").fetchall(),
                           to_close=db.execute("""SELECT a.*, u.full_name, a.overall FROM hr_appraisals a JOIN users u ON u.id = a.user_id
                                                  WHERE a.status = 'Acknowledged' ORDER BY u.full_name""").fetchall(),
                           probation_due=db.execute("""SELECT p.*, u.full_name, m.full_name AS manager FROM hr_profiles p JOIN users u ON u.id = p.user_id
                                                       LEFT JOIN users m ON m.id = p.manager_id WHERE p.status = 'Active' AND p.probation_end IS NOT NULL
                                                       AND p.probation_confirmed = 0 AND p.probation_end <= ? ORDER BY p.probation_end""", (soon,)).fetchall(),
                           reviews=db.execute("""SELECT r.*, u.full_name, p.probation_end, p.join_date FROM hr_probation_reviews r JOIN users u ON u.id = r.user_id
                                                 JOIN hr_profiles p ON p.user_id = r.user_id WHERE r.status = 'Recommended'""").fetchall(),
                           expiring=db.execute("""SELECT t.*, u.full_name FROM hr_training t JOIN users u ON u.id = t.user_id
                                                  WHERE t.expires_on IS NOT NULL AND t.expires_on <= ? ORDER BY t.expires_on""",
                                               ((date.today() + timedelta(days=60)).isoformat(),)).fetchall(),
                           letters=db.execute("""SELECT l.*, u.full_name FROM hr_letters l JOIN users u ON u.id = l.user_id
                                                 WHERE l.status = 'Requested' ORDER BY l.id""").fetchall(),
                           issued=db.execute("""SELECT l.*, u.full_name FROM hr_letters l JOIN users u ON u.id = l.user_id
                                                WHERE l.status = 'Issued' ORDER BY l.id DESC LIMIT 20""").fetchall(),
                           discipline=db.execute("""SELECT d.*, u.full_name FROM hr_disciplinary d JOIN users u ON u.id = d.user_id
                                                    ORDER BY d.id DESC LIMIT 30""").fetchall(),
                           staff=db.execute("SELECT id, full_name FROM users WHERE active = 1 AND user_type IS NOT NULL ORDER BY full_name").fetchall(),
                           levels=DISCIPLINE_LEVELS, year=date.today().year)


@bp.route("/my-hr", methods=("GET", "POST"))
def my_hr():
    """Every employee: appraisals to acknowledge, warnings to acknowledge, training, letters; line managers also rate
    their team and recommend on probation."""
    db = get_db()
    uid = g.user["id"]
    back = url_for("hrperf.my_hr")
    team = _team(db, uid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "rate":
            a = db.execute("SELECT * FROM hr_appraisals WHERE id = ? AND manager_id = ? AND status IN ('Draft', 'Submitted')",
                           (f.get("id", type=int), uid)).fetchone()
            if a is None or a["user_id"] == uid:
                abort(403)
            ratings = {}
            for n, comp in enumerate(COMPETENCIES):
                v = f.get(f"c{n}", type=int)
                if v is None or not 1 <= v <= 5:
                    raise RuleError("Rate every competency from 1 to 5.", back=back)
                ratings[comp] = v
            avg = round(sum(ratings.values()) / len(ratings), 2)
            db.execute("""UPDATE hr_appraisals SET ratings = ?, average = ?, overall = ?, goals = ?, manager_comment = ?, status = 'Submitted',
                          submitted_at = datetime('now', 'localtime') WHERE id = ?""",
                       (json.dumps(ratings), avg, overall_label(avg), (f.get("goals") or "").strip()[:1000] or None,
                        (f.get("comment") or "").strip()[:1000] or None, a["id"]))
            audit("rate", "hr_appraisal", a["id"])
            flash("Appraisal sent to the employee.", "success")
        elif what == "ack_appraisal":
            if not db.execute("""UPDATE hr_appraisals SET status = 'Acknowledged', employee_comment = ?, acknowledged_at = datetime('now', 'localtime')
                                 WHERE id = ? AND user_id = ? AND status = 'Submitted'""",
                              ((f.get("comment") or "").strip()[:1000] or None, f.get("id", type=int), uid)).rowcount:
                raise RuleError("This appraisal is not waiting for you.", back=back)
            flash("Appraisal acknowledged.", "success")
        elif what == "probation":
            target = f.get("user_id", type=int)
            rec = f.get("recommendation")
            if target not in team or rec not in PROBATION_RECS:
                abort(403)
            comment = (f.get("comment") or "").strip()[:1000]
            if not comment:
                raise RuleError("Enter the reason for your recommendation.", back=back)
            db.execute("UPDATE hr_probation_reviews SET status = 'Replaced' WHERE user_id = ? AND status = 'Recommended'", (target,))
            db.execute("""INSERT INTO hr_probation_reviews (user_id, recommendation, comment, recommended_by) VALUES (?, ?, ?, ?)""",
                       (target, rec, comment, uid))
            audit("probation_review", "hr_profile", target, rec)
            flash("Recommendation sent to HR.", "success")
        elif what == "ack_discipline":
            if not db.execute("""UPDATE hr_disciplinary SET acknowledged_at = datetime('now', 'localtime'), employee_comment = ?
                                 WHERE id = ? AND user_id = ? AND acknowledged_at IS NULL""",
                              ((f.get("comment") or "").strip()[:500] or None, f.get("id", type=int), uid)).rowcount:
                raise RuleError("This action is not waiting for you.", back=back)
            flash("Acknowledged.", "success")
        elif what == "letter":
            kind = f.get("kind")
            if kind not in LETTER_KINDS:
                raise RuleError("Choose the letter.", back=back)
            db.execute("INSERT INTO hr_letters (user_id, kind, addressee) VALUES (?, ?, ?)",
                       (uid, kind, (f.get("addressee") or "").strip()[:150] or "To whom it may concern"))
            audit("create", "hr_letter", uid, kind)
            flash("Letter requested from HR.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    marks = ",".join("?" * len(team)) or "NULL"
    soon = (date.today() + timedelta(days=30)).isoformat()
    return render_template("hr/my_hr.html", competencies=COMPETENCIES, recs=PROBATION_RECS, kinds=LETTER_KINDS, today_iso=date.today().isoformat(),
                           to_rate=[{"a": a, "ratings": json.loads(a["ratings"] or "{}")} for a in db.execute(
                               """SELECT a.*, u.full_name, c.name AS cycle FROM hr_appraisals a JOIN users u ON u.id = a.user_id
                                  JOIN hr_appraisal_cycles c ON c.id = a.cycle_id WHERE a.manager_id = ? AND a.status IN ('Draft', 'Submitted')""", (uid,))],
                           mine=[{"a": a, "ratings": json.loads(a["ratings"] or "{}")} for a in db.execute(
                               """SELECT a.*, c.name AS cycle FROM hr_appraisals a JOIN hr_appraisal_cycles c ON c.id = a.cycle_id
                                  WHERE a.user_id = ? AND a.status != 'Draft' ORDER BY a.id DESC""", (uid,))],
                           probation=db.execute(f"""SELECT p.*, u.full_name FROM hr_profiles p JOIN users u ON u.id = p.user_id
                                                    WHERE p.user_id IN ({marks}) AND p.probation_end IS NOT NULL AND p.probation_confirmed = 0
                                                    AND p.probation_end <= ?""", (*team, soon)).fetchall() if team else [],
                           discipline=db.execute("SELECT * FROM hr_disciplinary WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall(),
                           training=db.execute("SELECT * FROM hr_training WHERE user_id = ? ORDER BY held_on DESC", (uid,)).fetchall(),
                           cme=db.execute("SELECT COALESCE(SUM(cme_points), 0) FROM hr_training WHERE user_id = ? AND substr(held_on, 1, 4) = ?",
                                          (uid, str(date.today().year))).fetchone()[0],
                           letters=db.execute("SELECT * FROM hr_letters WHERE user_id = ? ORDER BY id DESC", (uid,)).fetchall())


@bp.route("/letter/<int:lid>")
def letter(lid):
    """Print an issued letter: HR (hr_perf view) or the employee it belongs to."""
    db = get_db()
    lt = db.execute("""SELECT l.*, u.full_name, u.employee_no, u.designation, p.join_date, p.nationality, p.id_number, d.name AS department
                       FROM hr_letters l JOIN users u ON u.id = l.user_id LEFT JOIN hr_profiles p ON p.user_id = l.user_id
                       LEFT JOIN departments d ON d.id = p.department_id WHERE l.id = ?""", (lid,)).fetchone()
    if lt is None or lt["status"] != "Issued" or (lt["user_id"] != g.user["id"] and not can("hr_perf", "view")):
        abort(404)
    from .hr import salary_on
    audit("print", "hr_letter", lid, lt["kind"])
    db.commit()
    return render_template("hr/letter.html", lt=lt, sal=salary_on(db, lt["user_id"]) if lt["kind"] == "Salary certificate" else None)
