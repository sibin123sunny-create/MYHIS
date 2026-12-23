"""Service desk (BIT-4): any staff member raises a ticket to Biomedical or IT.

Ticket → team queue (Biomedical: menu `helpdesk_biomed`, IT: `helpdesk_it`) → assigned → in progress / on hold →
resolved → closed by the requester (or automatically 3 days after resolution) / cancelled. SLA response and
resolution hours per priority (`helpdesk_sla`), the clock pauses while *On hold – Vendor / Parts*. A Biomedical
ticket on an asset opens a corrective work order (BIT-3). The patient-safety flag opens a Quality incident, puts the
device out of service (quarantine until the investigation releases it) and needs the SFDA NCMDR reference before
the ticket closes (SFDA MDS-REQ 11).
"""
import os
import secrets
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import next_no
from .modules import can, requires

bp = Blueprint("helpdesk", __name__, url_prefix="/helpdesk")

TEAMS = ("Biomedical", "IT", "Facilities")
TEAM_MENU = {"Biomedical": "helpdesk_biomed", "IT": "helpdesk_it", "Facilities": "helpdesk_facilities"}
TEAM_LIST = {"Biomedical": "helpdesk_category_biomed", "IT": "helpdesk_category_it",
             "Facilities": "helpdesk_category_facilities"}
PRIORITIES = ("Critical", "High", "Medium", "Low")
STATUSES = ("New", "Assigned", "In progress", "On hold", "Resolved", "Closed", "Cancelled")
OPEN = ("New", "Assigned", "In progress", "On hold")
HOLD_REASONS = ("Vendor", "Parts", "User")
PAUSING = ("Vendor", "Parts")              # these holds stop the SLA clock
ROOT_CAUSES = ("Wear / age", "User error", "Damage / misuse", "Software / configuration", "Power / network",
               "Accessory / consumable", "No fault found", "Other")
DEFAULT_SLA = {"Critical": (0.5, 4.0), "High": (2.0, 8.0), "Medium": (8.0, 24.0), "Low": (24.0, 72.0)}
QUEUE_ENDPOINT = {"Biomedical": "helpdesk.biomed", "IT": "helpdesk.it", "Facilities": "helpdesk.facilities"}
AUTO_CLOSE_DAYS = 3
REOPEN_DAYS = 7
FILE_KINDS = {"pdf", "jpg", "jpeg", "png", "webp"}


def seed_helpdesk(db):
    for priority, (response, resolution) in DEFAULT_SLA.items():
        db.execute("INSERT OR IGNORE INTO helpdesk_sla (priority, response_hours, resolution_hours) VALUES (?, ?, ?)",
                   (priority, response, resolution))


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse(s):
    return datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S") if s else None


def _text(form, name, limit):
    return " ".join((form.get(name) or "").split())[:limit]


def sla_hours(db, priority):
    r = db.execute("SELECT response_hours, resolution_hours FROM helpdesk_sla WHERE priority = ?", (priority,)).fetchone()
    return (float(r["response_hours"]), float(r["resolution_hours"])) if r else DEFAULT_SLA[priority]


def _paused_seconds(t, now=None):
    paused = t["paused_seconds"] or 0
    if t["status"] == "On hold" and t["hold_reason"] in PAUSING and t["last_hold_at"]:
        paused += int(((now or datetime.now()) - _parse(t["last_hold_at"])).total_seconds())
    return paused


def sla_state(db, t, now=None):
    """Computed, never stored: response / resolution due (resolution moved by paused time) and breaches."""
    now = now or datetime.now()
    created = _parse(t["created_at"])
    response_h, resolution_h = sla_hours(db, t["priority"])
    response_due = created + timedelta(hours=response_h)
    resolution_due = created + timedelta(hours=resolution_h) + timedelta(seconds=_paused_seconds(t, now))
    responded = _parse(t["responded_at"])
    resolved = _parse(t["resolved_at"])
    return {
        "response_due": response_due.strftime("%Y-%m-%d %H:%M"),
        "resolution_due": resolution_due.strftime("%Y-%m-%d %H:%M"),
        "response_breached": (responded or now) > response_due and t["status"] != "Cancelled",
        "resolution_breached": (resolved or now) > resolution_due and t["status"] != "Cancelled",
    }


def may_see(t):
    return t["requester_id"] == g.user["id"] or can(TEAM_MENU[t["team"]], "view")


def may_work(t):
    return can(TEAM_MENU[t["team"]], "edit")


def _ticket(db, tid):
    t = db.execute("""SELECT t.*, a.asset_tag, a.name AS asset_name, a.asset_class, a.life_support, a.status AS asset_status,
                             p.full_name AS patient_name, p.mrn, u.full_name AS requester_name, asg.full_name AS assigned_name,
                             i.incident_no, w.wo_no, w.status AS wo_status
                      FROM helpdesk_tickets t
                      LEFT JOIN assets a ON a.id = t.asset_id
                      LEFT JOIN patients p ON p.id = t.patient_id
                      LEFT JOIN users u ON u.id = t.requester_id
                      LEFT JOIN users asg ON asg.id = t.assigned_to
                      LEFT JOIN incidents i ON i.id = t.incident_id
                      LEFT JOIN asset_work_orders w ON w.id = t.work_order_id
                      WHERE t.id = ?""", (tid,)).fetchone()
    if t is None:
        abort(404)
    if not may_see(t):
        abort(403)
    return t


def auto_close(db):
    """Resolved tickets the requester didn't confirm close themselves after 3 days (run when a list loads)."""
    limit = (datetime.now() - timedelta(days=AUTO_CLOSE_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    rows = db.execute("SELECT id FROM helpdesk_tickets WHERE status = 'Resolved' AND resolved_at <= ? "
                      "AND (patient_safety = 0 OR COALESCE(ncmdr_ref, '') != '')", (limit,)).fetchall()
    for r in rows:
        db.execute("UPDATE helpdesk_tickets SET status = 'Closed', closed_at = ?, updated_at = ? WHERE id = ?",
                   (_now(), _now(), r["id"]))
        audit("auto_close", "helpdesk_ticket", r["id"], f"{AUTO_CLOSE_DAYS} days after resolution")
    if rows:
        db.commit()


def header_count():
    """(n, url) – unassigned Critical / High tickets of the teams the user works for (header badge)."""
    if not getattr(g, "user", None):
        return 0, None
    teams = [t for t in TEAMS if can(TEAM_MENU[t], "edit")]
    if not teams:
        return 0, None
    cache = g.__dict__.setdefault("_helpdesk_badge", {})
    if "n" not in cache:
        marks = ",".join("?" for _ in teams)
        cache["n"] = get_db().execute(f"""SELECT COUNT(*) FROM helpdesk_tickets WHERE status = 'New' AND assigned_to IS NULL
                                           AND priority IN ('Critical', 'High') AND team IN ({marks})""", teams).fetchone()[0]
    return cache["n"], url_for(QUEUE_ENDPOINT[teams[0]], status="New")


@bp.app_context_processor
def helpers():
    return {"helpdesk_header": header_count}


def _categories(db, team):
    return [r["value"] for r in db.execute("SELECT value FROM lookups WHERE category = ? AND active = 1 ORDER BY sort, value",
                                           (TEAM_LIST[team],))]


def _assets_for_user(db):
    """Assets a requester can report on (not disposed), by tag."""
    return db.execute("""SELECT id, asset_tag, name, asset_class, life_support FROM assets
                         WHERE status NOT IN ('Disposed') ORDER BY asset_tag""").fetchall()


def _save_file(f, ext):
    name = f"hd-{secrets.token_hex(8)}.{ext}"
    f.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
    return name


def open_corrective(db, asset_id, note, ticket_no):
    """A Biomedical ticket on an asset opens a corrective work order (BIT-3)."""
    wo_no = next_no(db, "asset_work_orders", "wo_no", "WO")
    wid = db.execute("""INSERT INTO asset_work_orders (wo_no, asset_id, kind, status, opened_by, note)
                        VALUES (?, ?, 'Corrective', 'Open', ?, ?)""", (wo_no, asset_id, g.user["id"], f"{ticket_no}: {note}"[:1000])).lastrowid
    audit("create", "asset_work_order", wid, f"{wo_no} from {ticket_no}")
    return wid


@bp.route("/new", methods=("GET", "POST"))
def new():
    db = get_db()
    team = request.values.get("team") if request.values.get("team") in TEAMS else "Biomedical"
    if request.method == "POST":
        f = request.form
        asset_id = f.get("asset_id", type=int)
        asset = db.execute("SELECT * FROM assets WHERE id = ? AND status != 'Disposed'", (asset_id,)).fetchone() if asset_id else None
        category = (f.get("category") or "").strip()
        description = _text(f, "description", 2000)
        location = _text(f, "location", 160) or None
        phone = _text(f, "contact_phone", 20) or None
        priority = f.get("priority") or "Medium"
        patient_safety = 1 if f.get("patient_safety") else 0
        harm = f.get("harm") or "No harm"
        mrn = _text(f, "mrn", 20)
        errors = []
        if f.get("team") not in TEAMS:
            errors.append("Choose Biomedical, IT or Facilities.")
        if asset_id and not asset:
            errors.append("Choose a valid asset.")
        if category not in _categories(db, team):
            errors.append("Choose a category.")
        if not description:
            errors.append("Describe the problem.")
        if phone and not phone.isdigit():
            errors.append("Enter the contact phone in digits.")
        if priority not in PRIORITIES:
            errors.append("Choose a priority.")
        if harm not in ("No harm", "Mild", "Moderate", "Severe", "Death"):
            errors.append("Choose the harm.")
        patient = None
        if mrn:
            patient = db.execute("SELECT id FROM patients WHERE mrn = ? AND deleted = 0", (mrn,)).fetchone()
            if not patient:
                errors.append("No patient has that MRN.")
        if patient_safety and not asset:
            errors.append("A patient-safety report needs the device (asset).")
        upload = request.files.get("attachment")
        ext = None
        if upload and upload.filename:
            from .uploads import check
            ext, why = check(upload, FILE_KINDS)
            if why:
                errors.append(why)
        if errors:
            for m in errors:
                flash(m, "error")
            return render_template("helpdesk/form.html", current=f, team=team, teams=TEAMS, priorities=PRIORITIES,
                                   categories=_categories(db, team), assets=_assets_for_user(db))
        not_working = bool(f.get("not_working"))
        if asset and asset["life_support"] and not_working:
            priority = "Critical"           # a life-support device that doesn't work is always Critical
        if patient_safety:
            priority = "Critical"
        now = _now()
        ticket_no = next_no(db, "helpdesk_tickets", "ticket_no", "HD")
        incident_id = None
        if patient_safety:
            incident_no = next_no(db, "incidents", "incident_no", "INC")
            incident_id = db.execute("""INSERT INTO incidents (incident_no, kind, category, occurred_at, department_id, location,
                                        patient_id, harm, description, immediate_action, reported_by, sentinel)
                                        VALUES (?, ?, 'Equipment / device', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                     (incident_no, "Near miss" if harm == "No harm" else "Incident", now[:16],
                                      asset["department_id"], location or asset["location"], patient["id"] if patient else None,
                                      harm, f"{asset['asset_tag']} {asset['name']}: {description} (service desk {ticket_no})",
                                      "Device taken out of service and quarantined for investigation.", g.user["id"],
                                      1 if harm in ("Severe", "Death") else 0)).lastrowid
            if harm in ("Severe", "Death"):
                db.execute("UPDATE incidents SET rca_due = date(?, '+45 days') WHERE id = ?", (now[:10], incident_id))
            db.execute("UPDATE assets SET status = 'Out of service', updated_at = ?, updated_by = ? WHERE id = ?",
                       (now, g.user["id"], asset["id"]))
            audit("create", "incident", incident_id, f"{incident_no} from service desk {ticket_no}")
        work_order_id = None
        if team in ("Biomedical", "Facilities") and asset:  # HK-4: a facility ticket on an asset opens a work order too
            work_order_id = open_corrective(db, asset["id"], description, ticket_no)
        attachment = _save_file(upload, ext) if ext else None
        tid = db.execute("""INSERT INTO helpdesk_tickets (ticket_no, team, asset_id, category, description, location, contact_phone,
                            attachment, priority, requester_id, patient_id, patient_safety, incident_id, work_order_id, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (ticket_no, team, asset["id"] if asset else None, category, description, location, phone, attachment,
                          priority, g.user["id"], patient["id"] if patient else None, patient_safety, incident_id, work_order_id,
                          now)).lastrowid
        audit("create", "helpdesk_ticket", tid, f"{ticket_no} {team} {priority}")
        db.commit()
        flash(f"Ticket {ticket_no} sent to {team}.", "success")
        return redirect(url_for("helpdesk.view", tid=tid))
    return render_template("helpdesk/form.html", current={"team": team, "priority": "Medium"}, team=team, teams=TEAMS,
                           priorities=PRIORITIES, categories=_categories(db, team), assets=_assets_for_user(db))


def _list(db, where, args):
    rows = db.execute(f"""SELECT t.*, a.asset_tag, u.full_name AS requester_name, asg.full_name AS assigned_name
                          FROM helpdesk_tickets t
                          LEFT JOIN assets a ON a.id = t.asset_id
                          LEFT JOIN users u ON u.id = t.requester_id
                          LEFT JOIN users asg ON asg.id = t.assigned_to
                          WHERE {where}
                          ORDER BY CASE WHEN t.status IN ('Closed', 'Cancelled') THEN 1 ELSE 0 END,
                                   CASE t.priority WHEN 'Critical' THEN 0 WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END,
                                   t.id DESC LIMIT 500""", args).fetchall()
    return [{"t": r, "sla": sla_state(db, r)} for r in rows]


@bp.route("/mine")
def mine():
    db = get_db()
    auto_close(db)
    return render_template("helpdesk/index.html", rows=_list(db, "t.requester_id = ?", [g.user["id"]]), team=None,
                           status="", statuses=STATUSES, title="My tickets")


def _queue(team):
    db = get_db()
    auto_close(db)
    status = request.args.get("status") or ""
    where, args = ["t.team = ?"], [team]
    if status in STATUSES:
        where.append("t.status = ?")
        args.append(status)
    elif status == "open":
        where.append(f"t.status IN ({','.join('?' for _ in OPEN)})")
        args += list(OPEN)
    return render_template("helpdesk/index.html", rows=_list(db, " AND ".join(where), args), team=team, status=status,
                           statuses=STATUSES, title=f"{team} tickets")


@bp.route("/biomedical")
@requires("helpdesk_biomed", "view")
def biomed():
    return _queue("Biomedical")


@bp.route("/it")
@requires("helpdesk_it", "view")
def it():
    return _queue("IT")


@bp.route("/facilities")
@requires("helpdesk_facilities", "view")
def facilities():
    return _queue("Facilities")


@bp.route("/<int:tid>")
def view(tid):
    db = get_db()
    t = _ticket(db, tid)
    worker = may_work(t)
    comments = db.execute("""SELECT c.*, u.full_name AS author_name FROM helpdesk_comments c LEFT JOIN users u ON u.id = c.author_id
                             WHERE c.ticket_id = ? {} ORDER BY c.id""".format("" if worker else "AND c.internal = 0"),
                          (tid,)).fetchall()
    staff = db.execute(f"""SELECT DISTINCT u.id, u.full_name FROM users u JOIN user_privileges p ON p.user_id = u.id
                           WHERE u.active = 1 AND p.menu = ? AND p.action = 'edit' ORDER BY u.full_name""",
                       (TEAM_MENU[t["team"]],)).fetchall() if worker else []
    reopen_ok = t["status"] == "Resolved" and t["resolved_at"] and \
        _parse(t["resolved_at"]) >= datetime.now() - timedelta(days=REOPEN_DAYS)
    return render_template("helpdesk/view.html", t=t, sla=sla_state(db, t), comments=comments, staff=staff, worker=worker,
                           requester=t["requester_id"] == g.user["id"], reopen_ok=reopen_ok, hold_reasons=HOLD_REASONS,
                           root_causes=ROOT_CAUSES)


@bp.route("/<int:tid>/attachment")
def attachment(tid):
    t = _ticket(get_db(), tid)
    if not t["attachment"]:
        abort(404)
    from .uploads import send
    return send(t["attachment"], FILE_KINDS)


@bp.route("/<int:tid>/comment", methods=("POST",))
def comment(tid):
    db = get_db()
    t = _ticket(db, tid)
    body = _text(request.form, "body", 2000)
    if not body:
        flash("Write the comment.", "error")
        return redirect(url_for("helpdesk.view", tid=tid))
    internal = 1 if request.form.get("internal") and may_work(t) else 0
    db.execute("INSERT INTO helpdesk_comments (ticket_id, author_id, body, internal) VALUES (?, ?, ?, ?)",
               (tid, g.user["id"], body, internal))
    audit("comment", "helpdesk_ticket", tid, "internal" if internal else "")
    db.commit()
    flash("Comment added.", "success")
    return redirect(url_for("helpdesk.view", tid=tid))


@bp.route("/<int:tid>/assign", methods=("POST",))
def assign(tid):
    db = get_db()
    t = _ticket(db, tid)
    if not may_work(t):
        abort(403)
    if t["status"] not in OPEN:
        flash("Only an open ticket can be assigned.", "error")
        return redirect(url_for("helpdesk.view", tid=tid))
    uid = request.form.get("assigned_to", type=int)
    if not uid or not db.execute("""SELECT 1 FROM users u JOIN user_privileges p ON p.user_id = u.id
                                    WHERE u.id = ? AND u.active = 1 AND p.menu = ? AND p.action = 'edit'""",
                                 (uid, TEAM_MENU[t["team"]])).fetchone():
        flash("Choose an engineer of the team.", "error")
        return redirect(url_for("helpdesk.view", tid=tid))
    now = _now()
    db.execute("""UPDATE helpdesk_tickets SET assigned_to = ?, status = CASE WHEN status = 'New' THEN 'Assigned' ELSE status END,
                  responded_at = COALESCE(responded_at, ?), updated_at = ?, updated_by = ? WHERE id = ?""",
               (uid, now, now, g.user["id"], tid))
    if t["work_order_id"]:
        db.execute("UPDATE asset_work_orders SET assigned_to = COALESCE(assigned_to, ?) WHERE id = ?", (uid, t["work_order_id"]))
    audit("assign", "helpdesk_ticket", tid, str(uid))
    db.commit()
    flash("Ticket assigned.", "success")
    return redirect(url_for("helpdesk.view", tid=tid))


@bp.route("/<int:tid>/status", methods=("POST",))
def status_change(tid):
    db = get_db()
    t = _ticket(db, tid)
    if not may_work(t):
        abort(403)
    action = request.form.get("action")
    now = _now()
    back = redirect(url_for("helpdesk.view", tid=tid))
    if action == "start":
        if t["status"] not in ("Assigned", "On hold"):
            flash("Assign the ticket before work starts.", "error")
            return back
        db.execute("""UPDATE helpdesk_tickets SET status = 'In progress', paused_seconds = ?, last_hold_at = NULL, hold_reason = NULL,
                      responded_at = COALESCE(responded_at, ?), updated_at = ?, updated_by = ? WHERE id = ?""",
                   (_paused_seconds(t), now, now, g.user["id"], tid))
    elif action == "hold":
        reason = request.form.get("hold_reason")
        if t["status"] not in ("Assigned", "In progress"):
            flash("Only a ticket being worked on can be put on hold.", "error")
            return back
        if reason not in HOLD_REASONS:
            flash("Choose why the ticket is on hold.", "error")
            return back
        db.execute("UPDATE helpdesk_tickets SET status = 'On hold', hold_reason = ?, last_hold_at = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                   (reason, now, now, g.user["id"], tid))
    elif action == "resolve":
        resolution = _text(request.form, "resolution", 2000)
        root = request.form.get("root_cause")
        if t["status"] not in ("Assigned", "In progress", "On hold"):
            flash("Only an open ticket can be resolved.", "error")
            return back
        if not resolution or root not in ROOT_CAUSES:
            flash("Write the resolution and choose the root cause.", "error")
            return back
        if t["work_order_id"] and t["wo_status"] not in ("Completed", "Closed"):
            flash("Complete the work order first.", "error")
            return back
        db.execute("""UPDATE helpdesk_tickets SET status = 'Resolved', resolution = ?, root_cause = ?, resolved_at = ?, resolved_by = ?,
                      paused_seconds = ?, last_hold_at = NULL, responded_at = COALESCE(responded_at, ?), updated_at = ?, updated_by = ?
                      WHERE id = ?""", (resolution, root, now, g.user["id"], _paused_seconds(t), now, now, g.user["id"], tid))
    elif action == "ncmdr":
        ref = _text(request.form, "ncmdr_ref", 60)
        if not t["patient_safety"] or not ref:
            flash("Enter the SFDA NCMDR report reference.", "error")
            return back
        db.execute("UPDATE helpdesk_tickets SET ncmdr_ref = ?, updated_at = ?, updated_by = ? WHERE id = ?", (ref, now, g.user["id"], tid))
    else:
        abort(400)
    audit(action, "helpdesk_ticket", tid)
    db.commit()
    flash("Ticket updated.", "success")
    return back


@bp.route("/<int:tid>/confirm", methods=("POST",))
def confirm(tid):
    """The requester confirms the fix (closes) or reopens within 7 days of the resolution."""
    db = get_db()
    t = _ticket(db, tid)
    if t["requester_id"] != g.user["id"] and not may_work(t):
        abort(403)
    now = _now()
    back = redirect(url_for("helpdesk.view", tid=tid))
    if t["status"] != "Resolved":
        flash("Only a resolved ticket can be confirmed or reopened.", "error")
        return back
    if request.form.get("action") == "reopen":
        if _parse(t["resolved_at"]) < datetime.now() - timedelta(days=REOPEN_DAYS):
            flash("A ticket can be reopened only within 7 days of its resolution: raise a new ticket.", "error")
            return back
        note = _text(request.form, "note", 500)
        if not note:
            flash("Say what is still wrong.", "error")
            return back
        db.execute("""UPDATE helpdesk_tickets SET status = 'In progress', resolved_at = NULL, resolved_by = NULL, updated_at = ?, updated_by = ?
                      WHERE id = ?""", (now, g.user["id"], tid))
        db.execute("INSERT INTO helpdesk_comments (ticket_id, author_id, body) VALUES (?, ?, ?)", (tid, g.user["id"], f"Reopened: {note}"))
        audit("reopen", "helpdesk_ticket", tid, note)
    else:
        if t["patient_safety"] and not (t["ncmdr_ref"] or "").strip():
            flash("A patient-safety ticket closes only after the SFDA NCMDR report reference is recorded.", "error")
            return back
        db.execute("UPDATE helpdesk_tickets SET status = 'Closed', closed_at = ?, closed_by = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                   (now, g.user["id"], now, g.user["id"], tid))
        audit("close", "helpdesk_ticket", tid)
    db.commit()
    flash("Ticket updated.", "success")
    return back


@bp.route("/<int:tid>/cancel", methods=("POST",))
def cancel(tid):
    db = get_db()
    t = _ticket(db, tid)
    if t["requester_id"] != g.user["id"] and not may_work(t):
        abort(403)
    if t["status"] not in ("New", "Assigned"):
        flash("A ticket can be cancelled only before work starts.", "error")
        return redirect(url_for("helpdesk.view", tid=tid))
    now = _now()
    db.execute("UPDATE helpdesk_tickets SET status = 'Cancelled', cancelled_at = ?, cancelled_by = ?, updated_at = ?, updated_by = ? WHERE id = ?",
               (now, g.user["id"], now, g.user["id"], tid))
    if t["work_order_id"] and t["wo_status"] == "Open":
        db.execute("UPDATE asset_work_orders SET status = 'Cancelled', note = COALESCE(note, '') || ' (ticket cancelled)' WHERE id = ?",
                   (t["work_order_id"],))
    audit("cancel", "helpdesk_ticket", tid)
    db.commit()
    flash("Ticket cancelled.", "success")
    return redirect(url_for("helpdesk.view", tid=tid))
