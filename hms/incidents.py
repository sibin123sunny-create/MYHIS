"""Incident reporting (plan phase 54a; CBAHI / JCI patient safety).

Any signed-in member of staff reports an incident, a near miss or an unsafe condition (user menu → *Report an
incident*), anonymously if they choose: an anonymous report keeps no reporter, and its audit row keeps no user and
no address. *My reports* shows the user's named reports with their status and closure summary only.

The quality team (Quality & Safety → Incidents, menu `incidents`) works each report:

    Reported → Under investigation (investigator; harm, category and the sentinel flag confirmed)
             → Closed (closure summary and lessons; every action Done or Cancelled; a sentinel or Moderate+ event
                       also needs the contributing factors and the root cause)
             → Rejected (not an incident / duplicate, with the reason)

Severe harm or death makes the report a *sentinel event*: its root cause analysis is due 45 days after the report
(`rca_due`) and the report is overdue while it is still open after that. Corrective / preventive actions have an
owner and a due date and are overdue while open past it."""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import safe_path
from .db import audit, get_db
from .diagnostics import next_no
from .modules import can, requires

bp = Blueprint("incidents", __name__, url_prefix="/quality/incidents")

KINDS = ["Incident", "Near miss", "Unsafe condition"]
HARMS = ["No harm", "Mild", "Moderate", "Severe", "Death"]
SENTINEL_HARMS = ("Severe", "Death")
RCA_DAYS = 45
STATUSES = ["Reported", "Under investigation", "Closed", "Rejected"]
ACTION_KINDS = ["Corrective", "Preventive"]

INC_SQL = """SELECT i.*, d.name AS department, p.full_name AS patient_name, p.mrn, e.encounter_no,
                    ru.full_name AS reporter_name, iu.full_name AS investigator_name, cu.full_name AS closed_by_name,
                    (SELECT COUNT(*) FROM incident_actions a WHERE a.incident_id = i.id AND a.status = 'Open') AS open_actions,
                    (SELECT COUNT(*) FROM incident_actions a WHERE a.incident_id = i.id AND a.status = 'Open'
                       AND a.due_date < date('now', 'localtime')) AS overdue_actions
             FROM incidents i LEFT JOIN departments d ON d.id = i.department_id
             LEFT JOIN patients p ON p.id = i.patient_id LEFT JOIN encounters e ON e.id = i.encounter_id
             LEFT JOIN users ru ON ru.id = i.reported_by LEFT JOIN users iu ON iu.id = i.investigator_id
             LEFT JOIN users cu ON cu.id = i.closed_by"""
OPEN = ("Reported", "Under investigation")


def categories(db):
    return [r[0] for r in db.execute("SELECT value FROM lookups WHERE category = 'incident_category' AND active = 1 "
                                     "ORDER BY sort, id")]


def departments(db):
    return db.execute("SELECT id, name FROM departments WHERE active = 1 ORDER BY name").fetchall()


def get_incident(db, iid):
    i = db.execute(f"{INC_SQL} WHERE i.id = ?", (iid,)).fetchone()
    if i is None:
        abort(404)
    return i


def rca_overdue(i):
    return bool(i["sentinel"] and i["rca_due"] and i["status"] in OPEN and i["rca_due"] < date.today().isoformat())


@bp.app_context_processor
def helpers():
    return {"incident_rca_overdue": rca_overdue}


# ---------------- reporting (any signed-in user) ----------------

def _read_report(db, f):
    """Validated report from the form: (values, errors)."""
    errors = []
    v = {"kind": f.get("kind", ""), "category": f.get("category", ""), "harm": f.get("harm", ""),
         "location": f.get("location", "").strip()[:150] or None,
         "description": f.get("description", "").strip()[:4000],
         "immediate_action": f.get("immediate_action", "").strip()[:2000] or None,
         "people_involved": f.get("people_involved", "").strip()[:500] or None,
         "anonymous": 1 if f.get("anonymous") else 0,
         "department_id": f.get("department_id", type=int), "patient_id": None, "encounter_id": None}
    if v["kind"] not in KINDS:
        errors.append("Choose what is reported: incident, near miss or unsafe condition.")
    if v["category"] not in categories(db):
        errors.append("Choose the category.")
    if v["harm"] not in HARMS:
        errors.append("Choose the harm to the patient or person (No harm if none).")
    raw = f.get("occurred_at", "").strip()
    try:
        occurred = datetime.fromisoformat(raw)
        if occurred > datetime.now() + timedelta(minutes=5):
            errors.append("The date and time it happened can't be in the future.")
        v["occurred_at"] = occurred.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        errors.append("Enter the date and time it happened.")
    if len(v["description"]) < 10:
        errors.append("Describe what happened (at least a sentence).")
    if v["department_id"] and not db.execute("SELECT 1 FROM departments WHERE id = ?", (v["department_id"],)).fetchone():
        v["department_id"] = None
    mrn = f.get("mrn", "").strip()
    if mrn:
        p = db.execute("SELECT id FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0", (mrn,)).fetchone()
        if p is None:
            errors.append(f"No patient with MRN {mrn}: check the number or leave it empty.")
        else:
            v["patient_id"] = p["id"]
            e = db.execute("""SELECT id FROM encounters WHERE patient_id = ? AND status = 'Open'
                              ORDER BY encounter_at DESC LIMIT 1""", (p["id"],)).fetchone()
            v["encounter_id"] = e["id"] if e else None
    return v, errors


@bp.route("/report", methods=("GET", "POST"))
def report():
    db = get_db()
    form = {"occurred_at": datetime.now().strftime("%Y-%m-%dT%H:%M"), "kind": "Incident", "harm": "No harm"}
    if request.method == "POST":
        v, errors = _read_report(db, request.form)
        if errors:
            for m in errors:
                flash(m, "error")
            form = request.form.to_dict()
        else:
            sentinel = 1 if v["harm"] in SENTINEL_HARMS else 0
            v.update(incident_no=next_no(db, "incidents", "incident_no", "INC"), sentinel=sentinel,
                     reported_by=None if v["anonymous"] else g.user["id"],
                     rca_due=(date.today() + timedelta(days=RCA_DAYS)).isoformat() if sentinel else None)
            iid = db.execute(f"INSERT INTO incidents ({', '.join(v)}) VALUES ({', '.join('?' * len(v))})",
                             list(v.values())).lastrowid
            audit("report", "incident", iid, f"{v['incident_no']} {v['kind']} – {v['category']} ({v['harm']})",
                  anonymous=bool(v["anonymous"]))
            db.commit()
            flash(f"Thank you. {v['kind']} {v['incident_no']} reported" +
                  (" anonymously – your name and computer address are not stored with it." if v["anonymous"] else
                   ". You can follow it in My incident reports."), "success")
            return redirect(url_for("incidents.report" if v["anonymous"] else "incidents.mine"))
    return render_template("incidents/report.html", form=form, kinds=KINDS, harms=HARMS,
                           cats=categories(db), departments=departments(db))


@bp.route("/mine")
def mine():
    rows = get_db().execute(f"{INC_SQL} WHERE i.reported_by = ? ORDER BY i.reported_at DESC LIMIT 200",
                            (g.user["id"],)).fetchall()
    return render_template("incidents/mine.html", rows=rows)


# ---------------- Quality & Safety → Incidents ----------------

@bp.route("/")
@requires("incidents", "view")
def index():
    db = get_db()
    a = request.args
    show = a.get("status") if a.get("status") in STATUSES + ["open", "all"] else "open"
    where, params = [], []
    if show == "open":
        where.append("i.status IN ('Reported', 'Under investigation')")
    elif show != "all":
        where.append("i.status = ?")
        params.append(show)
    for key, col, allowed in (("category", "i.category", None), ("harm", "i.harm", HARMS), ("kind", "i.kind", KINDS)):
        val = a.get(key, "")
        if val and (allowed is None or val in allowed):
            where.append(f"{col} = ?")
            params.append(val)
    if a.get("sentinel"):
        where.append("i.sentinel = 1")
    q = a.get("q", "").strip()
    if q:
        where.append("(i.incident_no LIKE ? OR i.description LIKE ? OR i.location LIKE ? OR p.mrn LIKE ? OR p.full_name LIKE ?)")
        params += [f"%{q}%"] * 5
    rows = db.execute(f"{INC_SQL} {'WHERE ' + ' AND '.join(where) if where else ''} "
                      "ORDER BY i.sentinel DESC, i.reported_at DESC LIMIT 500", params).fetchall()
    counts = {s: n for s, n in db.execute("SELECT status, COUNT(*) FROM incidents GROUP BY status")}
    today = date.today().isoformat()
    stats = {
        "open": counts.get("Reported", 0) + counts.get("Under investigation", 0),
        "new": counts.get("Reported", 0),
        "sentinel_open": db.execute("SELECT COUNT(*) FROM incidents WHERE sentinel = 1 AND status IN "
                                    "('Reported', 'Under investigation')").fetchone()[0],
        "rca_overdue": db.execute("SELECT COUNT(*) FROM incidents WHERE sentinel = 1 AND status IN "
                                  "('Reported', 'Under investigation') AND rca_due < ?", (today,)).fetchone()[0],
        "actions_overdue": db.execute("SELECT COUNT(*) FROM incident_actions WHERE status = 'Open' AND due_date < ?",
                                      (today,)).fetchone()[0],
    }
    return render_template("incidents/index.html", rows=rows, show=show, statuses=STATUSES, stats=stats,
                           cats=categories(db), harms=HARMS, kinds=KINDS, f=a)


def _investigators(db):
    return db.execute("""SELECT id, full_name FROM users WHERE username IS NOT NULL AND active = 1
                         AND (role = 'admin' OR id IN (SELECT user_id FROM user_privileges
                                                       WHERE menu = 'incidents' AND action = 'investigate'))
                         ORDER BY full_name""").fetchall()


@bp.route("/<int:iid>")
@requires("incidents", "view")
def view(iid):
    db = get_db()
    i = get_incident(db, iid)
    actions = db.execute("""SELECT a.*, u.full_name AS done_by_name FROM incident_actions a
                            LEFT JOIN users u ON u.id = a.done_by WHERE a.incident_id = ? ORDER BY a.id""",
                         (iid,)).fetchall()
    return render_template("incidents/view.html", i=i, actions=actions, harms=HARMS, cats=categories(db),
                           kinds=KINDS, action_kinds=ACTION_KINDS, investigators=_investigators(db),
                           today=date.today().isoformat())


def _back(iid):
    return redirect(url_for("incidents.view", iid=iid))


def _open_incident(db, iid):
    i = get_incident(db, iid)
    if i["status"] not in OPEN:
        flash(f"{i['incident_no']} is {i['status'].lower()}: it can no longer be changed.", "error")
        return None
    return i


@bp.route("/<int:iid>/investigate", methods=("POST",))
@requires("incidents", "investigate")
def investigate(iid):
    """Start (or update) the investigation: investigator, confirmed kind / category / harm, sentinel flag."""
    db = get_db()
    i = _open_incident(db, iid)
    if i is None:
        return _back(iid)
    f = request.form
    inv = f.get("investigator_id", type=int)
    if inv not in {u["id"] for u in _investigators(db)}:
        flash("Choose the investigator (a user who may investigate incidents).", "error")
        return _back(iid)
    harm, cat, kind = f.get("harm"), f.get("category"), f.get("kind")
    if harm not in HARMS or cat not in categories(db) + [i["category"]] or kind not in KINDS:
        flash("Choose the kind, category and harm.", "error")
        return _back(iid)
    sentinel = 1 if f.get("sentinel") or harm in SENTINEL_HARMS else 0
    rca_due = i["rca_due"] or ((datetime.fromisoformat(i["reported_at"]).date() + timedelta(days=RCA_DAYS)).isoformat()
                               if sentinel else None)
    db.execute("""UPDATE incidents SET status = 'Under investigation', investigator_id = ?, kind = ?, category = ?,
                      harm = ?, sentinel = ?, rca_due = ?,
                      investigation_at = COALESCE(investigation_at, datetime('now', 'localtime')) WHERE id = ?""",
               (inv, kind, cat, harm, sentinel, rca_due if sentinel else None, iid))
    audit("investigate", "incident", iid, f"harm {harm}{', sentinel' if sentinel else ''}")
    db.commit()
    flash(f"{i['incident_no']} is under investigation.", "success")
    return _back(iid)


@bp.route("/<int:iid>/analysis", methods=("POST",))
@requires("incidents", "investigate")
def analysis(iid):
    db = get_db()
    i = _open_incident(db, iid)
    if i is None:
        return _back(iid)
    if i["status"] != "Under investigation":
        flash("Start the investigation first.", "error")
        return _back(iid)
    f = request.form
    db.execute("UPDATE incidents SET contributing_factors = ?, root_cause = ? WHERE id = ?",
               (f.get("contributing_factors", "").strip()[:4000] or None, f.get("root_cause", "").strip()[:4000] or None, iid))
    audit("analysis", "incident", iid)
    db.commit()
    flash("Analysis saved.", "success")
    return _back(iid)


@bp.route("/<int:iid>/actions", methods=("POST",))
@requires("incidents", "investigate")
def add_action(iid):
    db = get_db()
    i = _open_incident(db, iid)
    if i is None:
        return _back(iid)
    f = request.form
    text, owner, kind, due = (f.get("action", "").strip()[:500], f.get("owner", "").strip()[:120], f.get("kind"),
                              f.get("due_date", ""))
    try:
        date.fromisoformat(due)
    except ValueError:
        due = ""
    if not text or not owner or kind not in ACTION_KINDS or not due:
        flash("An action needs what is to be done, its type, the owner and the due date.", "error")
        return _back(iid)
    aid = db.execute("""INSERT INTO incident_actions (incident_id, kind, action, owner, due_date, created_by)
                        VALUES (?, ?, ?, ?, ?, ?)""", (iid, kind, text, owner, due, g.user["id"])).lastrowid
    audit("add_action", "incident", iid, f"action {aid}")
    db.commit()
    flash("Action added.", "success")
    return _back(iid)


@bp.route("/action/<int:aid>/status", methods=("POST",))
@requires("incidents", "investigate")
def action_status(aid):
    db = get_db()
    a = db.execute("SELECT * FROM incident_actions WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    i = _open_incident(db, a["incident_id"])
    if i is None:
        return _back(a["incident_id"])
    status, note = request.form.get("status"), request.form.get("note", "").strip()[:500]
    if a["status"] != "Open" or status not in ("Done", "Cancelled"):
        flash("Only an open action can be marked done or cancelled.", "error")
        return _back(i["id"])
    if not note:
        flash("Add a note: what was done, or why the action is cancelled.", "error")
        return _back(i["id"])
    db.execute("""UPDATE incident_actions SET status = ?, note = ?, done_by = ?, done_at = datetime('now', 'localtime')
                  WHERE id = ?""", (status, note, g.user["id"], aid))
    audit("action_" + status.lower(), "incident", i["id"], f"action {aid}")
    db.commit()
    flash(f"Action marked {status.lower()}.", "success")
    return _back(i["id"])


@bp.route("/<int:iid>/close", methods=("POST",))
@requires("incidents", "close")
def close(iid):
    db = get_db()
    i = _open_incident(db, iid)
    if i is None:
        return _back(iid)
    f = request.form
    summary, lessons = f.get("closure_summary", "").strip()[:4000], f.get("lessons", "").strip()[:4000]
    problems = []
    if i["status"] != "Under investigation":
        problems.append("Investigate the report before closing it.")
    if i["sentinel"] or i["harm"] in ("Moderate", "Severe", "Death"):
        if not (i["contributing_factors"] and i["root_cause"]):
            problems.append("A sentinel or moderate-harm event needs its contributing factors and root cause recorded.")
    if i["open_actions"]:
        problems.append(f"{i['open_actions']} action{'s are' if i['open_actions'] > 1 else ' is'} still open: "
                        "mark each done or cancelled.")
    if not summary or not lessons:
        problems.append("Enter the closure summary and the lessons learned.")
    if problems:
        for m in problems:
            flash(m, "error")
        return _back(iid)
    db.execute("""UPDATE incidents SET status = 'Closed', closure_summary = ?, lessons = ?, closed_by = ?,
                  closed_at = datetime('now', 'localtime') WHERE id = ?""", (summary, lessons, g.user["id"], iid))
    audit("close", "incident", iid)
    db.commit()
    flash(f"{i['incident_no']} closed.", "success")
    return _back(iid)


@bp.route("/<int:iid>/reject", methods=("POST",))
@requires("incidents", "close")
def reject(iid):
    db = get_db()
    i = _open_incident(db, iid)
    if i is None:
        return _back(iid)
    reason = request.form.get("reason", "").strip()[:500]
    if not reason:
        flash("Enter why the report is rejected (e.g. duplicate of INC…, not an incident).", "error")
        return _back(iid)
    db.execute("""UPDATE incidents SET status = 'Rejected', reject_reason = ?, closed_by = ?,
                  closed_at = datetime('now', 'localtime') WHERE id = ?""", (reason, g.user["id"], iid))
    audit("reject", "incident", iid, reason)
    db.commit()
    flash(f"{i['incident_no']} rejected.", "success")
    return _back(iid)


@bp.route("/<int:iid>/print")
@requires("incidents", "print")
def print_view(iid):
    db = get_db()
    i = get_incident(db, iid)
    actions = db.execute("SELECT * FROM incident_actions WHERE incident_id = ? ORDER BY id", (iid,)).fetchall()
    audit("print", "incident", iid)
    db.commit()
    return render_template("incidents/print.html", i=i, actions=actions)
