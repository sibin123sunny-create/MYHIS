from datetime import date

from flask import Blueprint, g, render_template

from .auth import login_required
from .appointments import PATIENT_COLS, PATIENT_VISIBLE
from .db import get_db

bp = Blueprint("dashboard", __name__)


@bp.route("/")
@login_required
def index():
    """Home: tiles for the modules this user may open."""
    return render_template("home.html")


@bp.route("/front-office/")
@login_required
def front_office():
    """Front Office → Dashboard: today's appointments and counts."""
    db = get_db()
    today = date.today().isoformat()
    doctor_filter, params = "", [today]
    if g.user["role"] == "doctor":
        doctor_filter, params = " AND a.doctor_id = ?", [today, g.user["doctor_id"] or -1]

    todays = db.execute(
        f"""SELECT a.*, {PATIENT_COLS}, d.full_name AS doctor_name
            FROM appointments a
            LEFT JOIN patients p ON p.id = a.patient_id
            JOIN doctors d ON d.id = a.doctor_id
            WHERE a.appt_date = ? AND {PATIENT_VISIBLE}{doctor_filter}
            ORDER BY a.appt_time""",
        params,
    ).fetchall()

    counts = {s: 0 for s in ("Scheduled", "Checked-in", "Completed", "Cancelled", "No-show")}
    for a in todays:
        counts[a["status"]] += 1

    stats = {
        "patients": db.execute("SELECT COUNT(*) FROM patients WHERE deleted = 0").fetchone()[0],
        "new_patients_today": db.execute(
            "SELECT COUNT(*) FROM patients WHERE date(created_at) = ? AND deleted = 0", (today,)).fetchone()[0],
        "today_total": len(todays),
        "upcoming": db.execute(
            "SELECT COUNT(*) FROM appointments WHERE appt_date > ? AND status = 'Scheduled'"
            + (" AND doctor_id = ?" if g.user["role"] == "doctor" else ""),
            params,
        ).fetchone()[0],
    }
    enc_filter, enc_params = "", []
    if g.user["role"] == "doctor":
        enc_filter, enc_params = " AND e.doctor_id = ?", [g.user["doctor_id"] or -1]
    encounters = db.execute(
        f"""SELECT e.*, p.full_name AS patient_name, p.mrn, d.full_name AS doctor_name
            FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
            WHERE p.deleted = 0 AND (e.status = 'Open' OR date(e.encounter_at) = date('now', 'localtime')){enc_filter}
            ORDER BY e.status = 'Open' DESC, e.encounter_at""", enc_params).fetchall()
    stats["open_encounters"] = sum(1 for e in encounters if e["status"] == "Open")
    return render_template("dashboard.html", todays=todays, counts=counts, stats=stats, encounters=encounters)
