"""Housekeeping module (blueprint `housekeeping`, /housekeeping): beds left by a patient wait here until cleaned.

A job is opened by `open_cleaning` on discharge, transfer or a cancelled admission after arrival; the bed's state is
Cleaning (not offered for admission or transfer) until housekeeping marks the job Done.
"""
from datetime import datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..auth import safe_path
from ..db import audit, get_db
from ..modules import requires

from . import LOC_COLS, loc_join, now, stations

bp = Blueprint("housekeeping", __name__, url_prefix="/housekeeping")

JOB_SQL = f"""SELECT cl.*, b.bed_no, {LOC_COLS}, s.id AS station_id, s.name AS station,
                     p.full_name AS patient_name, p.mrn, us.full_name AS started_by_name, ud.full_name AS done_by_name
              FROM bed_cleaning cl JOIN ip_beds b ON b.id = cl.bed_id {loc_join()}
              LEFT JOIN admissions a ON a.id = cl.admission_id LEFT JOIN patients p ON p.id = a.patient_id
              LEFT JOIN users us ON us.id = cl.started_by LEFT JOIN users ud ON ud.id = cl.done_by"""


def minutes_since(ts, until=None):
    if not ts:
        return None
    end = datetime.strptime(until, "%Y-%m-%d %H:%M:%S") if until else datetime.now()
    return max(0, int((end - datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")).total_seconds() // 60))


def duration(minutes):
    if minutes is None:
        return ""
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


@bp.route("/")
@requires("housekeeping", "view")
def index():
    db = get_db()
    station_id = request.args.get("station_id", type=int)
    where, params = "", []
    if station_id:
        where, params = " AND s.id = ?", [station_id]
    open_jobs = db.execute(f"""{JOB_SQL} WHERE cl.status != 'Done'{where}
                               ORDER BY cl.status = 'Pending', cl.requested_at""", params).fetchall()
    by_station = {}
    for j in open_jobs:
        by_station.setdefault(j["station"], []).append(j)
    done = db.execute(f"""{JOB_SQL} WHERE cl.status = 'Done' AND cl.done_at >= date('now', 'localtime'){where}
                          ORDER BY cl.done_at DESC""", params).fetchall()
    return render_template("ip/housekeeping.html", by_station=by_station, done=done, stations=stations(db),
                           station_id=station_id, waiting=minutes_since, duration=duration,
                           pending=sum(1 for j in open_jobs if j["status"] == "Pending"),
                           in_progress=sum(1 for j in open_jobs if j["status"] == "In progress"))


def _job(db, jid):
    j = db.execute(f"{JOB_SQL} WHERE cl.id = ?", (jid,)).fetchone()
    if j is None:
        abort(404)
    return j


def _back():
    return redirect(safe_path(request.form.get("back"), url_for("housekeeping.index")))


@bp.route("/<int:jid>/start", methods=("POST",))
@requires("housekeeping", "edit")
def start(jid):
    db = get_db()
    j = _job(db, jid)
    if j["status"] != "Pending":
        flash(f"Bed {j['bed_no']}: cleaning is already {j['status'].lower()}.", "error")
        return _back()
    db.execute("UPDATE bed_cleaning SET status = 'In progress', started_at = ?, started_by = ? WHERE id = ?",
               (now(), g.user["id"], jid))
    audit("cleaning_start", "ip_bed", j["bed_id"])
    db.commit()
    flash(f"Bed {j['bed_no']}: cleaning started.", "success")
    return _back()


@bp.route("/<int:jid>/done", methods=("POST",))
@requires("housekeeping", "edit")
def done(jid):
    db = get_db()
    j = _job(db, jid)
    if j["status"] == "Done":
        flash(f"Bed {j['bed_no']} is already clean.", "error")
        return _back()
    at = now()
    db.execute("""UPDATE bed_cleaning SET status = 'Done', started_at = COALESCE(started_at, ?),
                  started_by = COALESCE(started_by, ?), done_at = ?, done_by = ?, note = ? WHERE id = ?""",
               (at, g.user["id"], at, g.user["id"], request.form.get("note", "").strip()[:200] or None, jid))
    audit("cleaning_done", "ip_bed", j["bed_id"])
    db.commit()
    blocked = db.execute("SELECT blocked_reason FROM ip_beds WHERE id = ?", (j["bed_id"],)).fetchone()[0]
    flash(f"Bed {j['bed_no']} is clean" + (f" (still blocked: {blocked})." if blocked else " and available again."),
          "success")
    return _back()
