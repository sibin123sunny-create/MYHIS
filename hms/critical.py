"""Critical (panic) lab results.

A lab parameter can have critical limits (Master → Diagnostics Setup → Lab tests): a numeric value
below the critical low / above the critical high is flagged LL / HH, an Option value listed as
critical is flagged C. When a result with critical values is authorised, an alert is raised for the
doctor of the visit:

    Open → Notified (the laboratory records whom it told, how, and whether the values were read back)
         → Acknowledged (the doctor records the action taken; also straight from Open)

Doctors see the alerts in the header, as a banner on the patient's chart and in EMR → Critical Results
(their own patients only); the laboratory works from Laboratory → Critical Results.

An alert not acknowledged within the escalation time (Diagnostics Setup → Workflow, Laboratory; 30 minutes
by default) is overdue: users with the "supervise" action (lab supervisor, head of department) see the
overdue alerts of every doctor in the header and record whom they escalated to."""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import safe_path
from .db import audit, get_db
from .diagnostics import CRITICAL_FLAGS, FLAG_LABEL, settings
from .modules import can, requires

bp = Blueprint("critical", __name__, url_prefix="/critical")
METHODS = ["Phone", "In person", "Message"]

ALERT_SQL = """SELECT a.*, CAST((julianday('now', 'localtime') - julianday(a.created_at)) * 1440 AS INTEGER) AS age_min,
                      eu.full_name AS escalated_by_name, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, e.encounter_no,
                      d.full_name AS doctor_name, o.service_name, o.order_no, r.authorised_at,
                      nu.full_name AS notified_by_name, au.full_name AS acknowledged_by_name
               FROM critical_alerts a JOIN patients p ON p.id = a.patient_id
               JOIN service_orders o ON o.id = a.order_id JOIN diag_results r ON r.id = a.result_id
               LEFT JOIN encounters e ON e.id = a.encounter_id LEFT JOIN doctors d ON d.id = a.doctor_id
               LEFT JOIN users nu ON nu.id = a.notified_by LEFT JOIN users au ON au.id = a.acknowledged_by
               LEFT JOIN users eu ON eu.id = a.escalated_by
               WHERE p.deleted = 0"""


def critical_values(db, rid):
    return db.execute(f"""SELECT name, value, unit, flag FROM diag_result_values
                          WHERE result_id = ? AND flag IN ({','.join('?' * len(CRITICAL_FLAGS))})
                          ORDER BY sort_order, id""", (rid, *CRITICAL_FLAGS)).fetchall()


def raise_alert(db, rid):
    """Called when a result is authorised: an alert if it has critical values."""
    vals = critical_values(db, rid)
    if not vals:
        return None
    o = db.execute("""SELECT o.id, o.patient_id, o.encounter_id, e.doctor_id FROM diag_results r
                      JOIN service_orders o ON o.id = r.order_id LEFT JOIN encounters e ON e.id = o.encounter_id
                      WHERE r.id = ?""", (rid,)).fetchone()
    summary = "; ".join(f"{v['name']} {v['value']}{' ' + v['unit'] if v['unit'] else ''} ({FLAG_LABEL[v['flag']].lower()})"
                        for v in vals)
    cur = db.execute("""INSERT OR IGNORE INTO critical_alerts (result_id, order_id, patient_id, encounter_id, doctor_id, summary)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (rid, o["id"], o["patient_id"], o["encounter_id"], o["doctor_id"], summary[:500]))
    aid = db.execute("SELECT id FROM critical_alerts WHERE result_id = ?", (rid,)).fetchone()[0]
    if cur.rowcount:  # 0: the result already has its alert
        audit("raise", "critical_alert", aid)
    return aid


def escalate_min(db):
    return settings(db, "Laboratory")["crit_escalate_min"] or 30


def overdue_clause(db):
    """SQL condition: not acknowledged within the escalation time."""
    return (f"a.status != 'Acknowledged' AND a.created_at <= "
            f"datetime('now', 'localtime', '-{int(escalate_min(db))} minutes')")


def supervisor():
    return can("lab_critical", "supervise") or can("emr_critical", "supervise")


def doctor_scope(sql, params):
    """A doctor sees the alerts of their own visits (a supervising doctor sees every doctor's)."""
    if g.user["role"] == "doctor" and not can("emr_critical", "supervise"):
        sql += " AND a.doctor_id = ?"
        params.append(g.user["doctor_id"] or -1)
    return sql, params


def patient_alerts(db, pid):
    """Unacknowledged alerts of a patient, for the chart banner."""
    sql, params = doctor_scope(f"{ALERT_SQL} AND a.patient_id = ? AND a.status != 'Acknowledged'", [pid])
    return db.execute(sql + " ORDER BY a.created_at", params).fetchall()


def header_count():
    """(count, url, overdue, overdue url) of critical results waiting for this user, for the header."""
    user = g.get("user")
    if user is None:
        return 0, None, 0, None
    db = get_db()
    overdue, overdue_url = 0, None
    if supervisor():
        overdue = db.execute(f"""SELECT COUNT(*) FROM critical_alerts a JOIN patients p ON p.id = a.patient_id
                                 WHERE p.deleted = 0 AND {overdue_clause(db)}""").fetchone()[0]
        overdue_url = url_for("critical.lab_list" if can("lab_critical", "supervise") else "critical.doctor_list",
                              show="overdue")
    n, url = waiting(db)
    return n, url, overdue, overdue_url


def waiting(db):
    if can("emr_critical", "acknowledge"):
        sql, params = doctor_scope("""SELECT COUNT(*) FROM critical_alerts a JOIN patients p ON p.id = a.patient_id
                                      WHERE p.deleted = 0 AND a.status != 'Acknowledged'""", [])
        n = db.execute(sql, params).fetchone()[0]
        return n, url_for("critical.doctor_list")
    if can("lab_critical", "edit"):
        n = db.execute("""SELECT COUNT(*) FROM critical_alerts a JOIN patients p ON p.id = a.patient_id
                          WHERE p.deleted = 0 AND a.status = 'Open'""").fetchone()[0]
        return n, url_for("critical.lab_list")
    return 0, None


def alert_list(mode):
    db = get_db()
    show = request.args.get("show", "todo")
    q = request.args.get("q", "").strip()
    sql, params = ALERT_SQL, []
    if mode == "emr":
        sql, params = doctor_scope(sql, params)
    if q:
        sql += " AND (p.mrn LIKE ? OR p.full_name LIKE ? OR e.encounter_no LIKE ? OR o.service_name LIKE ?)"
        params += [f"%{q}%"] * 4
    todo = "a.status = 'Open'" if mode == "lab" else "a.status != 'Acknowledged'"
    if show == "overdue" and supervisor():
        sql += f" AND {overdue_clause(db)}"
        order = "a.created_at"
    elif show == "todo":
        sql += f" AND {todo}"
        order = "a.created_at"
    else:
        sql += " AND date(a.created_at) >= ?"
        params.append((date.today() - timedelta(days=30)).isoformat())
        order = "a.created_at DESC"
    rows = db.execute(f"{sql} ORDER BY {order} LIMIT 300", params).fetchall()
    count_sql, count_params = ("SELECT COUNT(*) FROM critical_alerts a JOIN patients p ON p.id = a.patient_id "
                               f"WHERE p.deleted = 0 AND {todo}", [])
    if mode == "emr":
        count_sql, count_params = doctor_scope(count_sql, count_params)
    overdue_count = db.execute(f"""SELECT COUNT(*) FROM critical_alerts a JOIN patients p ON p.id = a.patient_id
                                   WHERE p.deleted = 0 AND {overdue_clause(db)}""").fetchone()[0] if supervisor() else 0
    return render_template("critical/list.html", rows=rows, mode=mode, show=show, q=q, methods=METHODS,
                           todo_count=db.execute(count_sql, count_params).fetchone()[0], overdue_count=overdue_count,
                           limit=escalate_min(db), supervisor=supervisor())


@bp.route("/lab")
@requires("lab_critical", "view")
def lab_list():
    return alert_list("lab")


@bp.route("/emr")
@requires("emr_critical", "view")
def doctor_list():
    return alert_list("emr")


def get_alert(aid):
    a = get_db().execute(f"{ALERT_SQL} AND a.id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    return a


def back(default):
    return redirect(safe_path(request.form.get("back"), default))


@bp.route("/<int:aid>/notify", methods=("POST",))
@requires("lab_critical", "edit")
def notify(aid):
    a = get_alert(aid)
    f = request.form
    to = " ".join(f.get("notified_to", "").split())[:120]
    method = f.get("notify_method", "")
    if a["status"] != "Open":
        flash("The doctor was already informed of this result.", "error")
    elif not to:
        flash("Enter whom you informed (name of the doctor or nurse).", "error")
    elif method not in METHODS:
        flash("Choose how they were informed.", "error")
    else:
        db = get_db()
        db.execute("""UPDATE critical_alerts SET status = 'Notified', notified_by = ?, notified_at = datetime('now', 'localtime'),
                      notified_to = ?, notify_method = ?, read_back = ?, notify_note = ? WHERE id = ? AND status = 'Open'""",
                   (g.user["id"], to, method, 1 if f.get("read_back") else 0, f.get("notify_note", "").strip()[:300] or None, aid))
        audit("notify", "critical_alert", aid)
        db.commit()
        flash(f"Recorded: {to} was informed of the critical result of {a['patient_name']}.", "success")
    return back(url_for("critical.lab_list"))


@bp.route("/<int:aid>/acknowledge", methods=("POST",))
@requires("emr_critical", "acknowledge")
def acknowledge(aid):
    a = get_alert(aid)
    if g.user["role"] == "doctor" and a["doctor_id"] != g.user["doctor_id"] and not can("emr_critical", "supervise"):
        abort(403)
    note = request.form.get("ack_note", "").strip()[:500]
    if a["status"] == "Acknowledged":
        flash("This critical result was already acknowledged.", "error")
    elif not note:
        flash("Enter the action taken (e.g. patient called back, treatment started, repeat test ordered).", "error")
    else:
        db = get_db()
        db.execute("""UPDATE critical_alerts SET status = 'Acknowledged', acknowledged_by = ?,
                      acknowledged_at = datetime('now', 'localtime'), ack_note = ? WHERE id = ? AND status != 'Acknowledged'""",
                   (g.user["id"], note, aid))
        audit("acknowledge", "critical_alert", aid)
        db.commit()
        flash(f"Critical result of {a['patient_name']} acknowledged.", "success")
    return back(url_for("critical.doctor_list"))


@bp.route("/<int:aid>/escalate", methods=("POST",))
def escalate(aid):
    """A supervisor records whom an overdue critical result was escalated to (on-call doctor, head of department)."""
    if not supervisor():
        abort(403)
    db = get_db()
    a = get_alert(aid)
    to = " ".join(request.form.get("escalated_to", "").split())[:120]
    if a["status"] == "Acknowledged":
        flash("This critical result was already acknowledged.", "error")
    elif a["age_min"] < escalate_min(db):
        flash("This critical result is not overdue yet.", "error")
    elif not to:
        flash("Enter whom the result was escalated to.", "error")
    else:
        db.execute("""UPDATE critical_alerts SET escalated_by = ?, escalated_at = datetime('now', 'localtime'),
                      escalated_to = ?, escalate_note = ? WHERE id = ?""",
                   (g.user["id"], to, request.form.get("escalate_note", "").strip()[:300] or None, aid))
        audit("escalate", "critical_alert", aid)
        db.commit()
        flash(f"Escalation of the critical result of {a['patient_name']} to {to} recorded.", "success")
    return back(url_for("critical.lab_list" if can("lab_critical") else "critical.doctor_list", show="overdue"))
