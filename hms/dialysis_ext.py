"""Dialysis follow-ups: monthly lab dashboard against KDIGO / KDOQI targets, and peritoneal dialysis (PD).

Dashboard: per month (last 12), each marker's latest authorised laboratory value of the patient, found by the
parameter name (Hb, albumin, phosphate, calcium, potassium, PTH) and converted to one unit; Kt/V and URR are the
month's average of completed sessions. Targets: Hb 10–11.5 g/dL (KDIGO anaemia – don't exceed 11.5 on ESA), albumin
≥ 35 g/L, phosphate 1.13–1.78 mmol/L, calcium 2.1–2.5 mmol/L, potassium 3.5–5.5 mmol/L, PTH 130–585 pg/mL (2–9 × the
upper normal, KDIGO CKD-MBD), spKt/V ≥ 1.2 (KDOQI 2015 minimum; target 1.4), URR ≥ 65 %.
PD: a patient's modality is HD or PD; the PD prescription (CAPD / APD: exchanges, fill volume, dextrose, last fill /
icodextrin) is signed by a doctor (`emr_patients:consult`); the home exchange diary is kept by the unit or by the
patient in the portal. A cloudy bag (ISPD 2022: presumed peritonitis until proven otherwise) or a red / discharging exit
site opens an alert that a clinician closes with the action taken (effluent cell count and culture, antibiotics …).
"""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .modules import can, requires
from .portal import portal_required

bp = Blueprint("dialx", __name__, url_prefix="/dialysis/x")

# marker: (label, name patterns, unit, low, high, {source unit: factor})
MARKERS = {
    "hb": ("Haemoglobin", ("haemoglobin", "hemoglobin", "hb", "hgb"), "g/dL", 10, 11.5, {"g/l": 0.1}),
    "albumin": ("Albumin", ("albumin",), "g/L", 35, None, {"g/dl": 10}),
    "phosphate": ("Phosphate", ("phosphate", "phosphorus", "po4"), "mmol/L", 1.13, 1.78, {"mg/dl": 0.3229}),
    "calcium": ("Calcium", ("calcium", "ca"), "mmol/L", 2.1, 2.5, {"mg/dl": 0.2495}),
    "potassium": ("Potassium", ("potassium", "k"), "mmol/L", 3.5, 5.5, {}),
    "pth": ("PTH", ("pth", "parathyroid hormone", "intact pth"), "pg/mL", 130, 585, {"pmol/l": 9.43}),
}
PD_KINDS = ("CAPD", "APD")
EFFLUENT = ("Clear", "Cloudy", "Bloody", "Fibrin")
EXIT_SITE = ("Normal", "Red", "Discharge")
MODALITIES = ("HD", "PD")


def _matches(name, patterns):
    n = (name or "").strip().lower()
    return any(n == p or n.startswith(p + " ") or n.startswith(p + "(") for p in patterns)


def _convert(value, unit, marker):
    try:
        v = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    factor = marker[5].get((unit or "").strip().lower())
    return round(v * factor, 2) if factor else round(v, 2)


def status(key, v):
    m = MARKERS[key]
    if v is None:
        return None
    if m[3] is not None and v < m[3]:
        return "Low"
    if m[4] is not None and v > m[4]:
        return "High"
    return "In target"


def dashboard(db, dp):
    """{months: [YYYY-MM …], rows: [{key, label, unit, target, cells: [{value, status}]}]} for the last 12 months."""
    today = date.today()
    months = []
    y, m = today.year, today.month
    for _ in range(12):
        months.append(f"{y}-{m:02d}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    months.reverse()
    vals = {}
    for r in db.execute("""SELECT v.name, v.unit, v.value, substr(COALESCE(r.authorised_at, r.entered_at), 1, 7) AS month,
                                  COALESCE(r.authorised_at, r.entered_at) AS at
                           FROM diag_result_values v JOIN diag_results r ON r.id = v.result_id
                           JOIN service_orders o ON o.id = r.order_id
                           WHERE o.patient_id = ? AND r.status = 'Authorised' AND r.section = 'Laboratory'
                           AND COALESCE(r.authorised_at, r.entered_at) >= ? ORDER BY at""", (dp["patient_id"], months[0] + "-01")):
        for key, mk in MARKERS.items():
            if _matches(r["name"], mk[1]):
                v = _convert(r["value"], r["unit"], mk)
                if v is not None:
                    vals[(key, r["month"])] = v   # ordered by time: the month's latest wins
    rows = []
    for key, mk in MARKERS.items():
        target = (f"{mk[3]}–{mk[4]}" if mk[4] is not None else f"≥ {mk[3]}") + f" {mk[2]}"
        rows.append({"key": key, "label": mk[0], "unit": mk[2], "target": target,
                     "cells": [{"value": vals.get((key, mo)), "status": status(key, vals.get((key, mo)))} for mo in months]})
    ktv = {r["month"]: r for r in db.execute("""SELECT substr(session_date, 1, 7) AS month, ROUND(AVG(ktv), 2) AS ktv, ROUND(AVG(urr_pct), 1) AS urr
                                                FROM dialysis_sessions WHERE dp_id = ? AND status = 'Completed' AND session_date >= ?
                                                GROUP BY month""", (dp["id"], months[0] + "-01"))}
    rows.append({"key": "ktv", "label": "Kt/V", "unit": "", "target": "≥ 1.2",
                 "cells": [{"value": ktv[mo]["ktv"] if ktv.get(mo) else None,
                            "status": None if not ktv.get(mo) or ktv[mo]["ktv"] is None else ("In target" if ktv[mo]["ktv"] >= 1.2 else "Low")}
                           for mo in months]})
    rows.append({"key": "urr", "label": "URR %", "unit": "%", "target": "≥ 65 %",
                 "cells": [{"value": ktv[mo]["urr"] if ktv.get(mo) else None,
                            "status": None if not ktv.get(mo) or ktv[mo]["urr"] is None else ("In target" if ktv[mo]["urr"] >= 65 else "Low")}
                           for mo in months]})
    return {"months": months, "rows": rows}


def _dp(db, dp_id):
    from .dialysis import _dp as base
    return base(db, dp_id)


@bp.route("/patient/<int:dp_id>/labs")
@requires("dialysis", "view")
def labs(dp_id):
    db = get_db()
    dp = _dp(db, dp_id)
    return render_template("dialysis/labs.html", dp=dp, d=dashboard(db, dp))


# ---------------- peritoneal dialysis ----------------

@bp.route("/patient/<int:dp_id>/modality", methods=("POST",))
@requires("dialysis", "edit")
def modality(dp_id):
    db = get_db()
    dp = _dp(db, dp_id)
    mod = request.form.get("modality")
    if mod not in MODALITIES:
        flash("Choose HD or PD.", "error")
    else:
        db.execute("UPDATE dialysis_patients SET modality = ? WHERE id = ?", (mod, dp_id))
        audit("modality", "dialysis_patient", dp_id, mod)
        db.commit()
        flash("Modality saved.", "success")
    return redirect(url_for("dialx.pd", dp_id=dp_id) if mod == "PD" else url_for("dialysis.patient", dp_id=dp_id))


def pd_problem(f):
    kind = f.get("kind")
    try:
        exch, fill, conc = f.get("exchanges", type=int), f.get("fill_ml", type=int), f.get("dextrose_pct", type=finite_float)
    except ValueError:
        return "Enter the numbers of the prescription."
    if kind not in PD_KINDS:
        return "Choose CAPD or APD."
    if not exch or not 1 <= exch <= (10 if kind == "APD" else 6):
        return "Exchanges a day: 1–6 for CAPD, cycles 1–10 for APD."
    if not fill or not 500 <= fill <= 3000:
        return "Fill volume: 500–3000 mL."
    if conc not in (1.5, 2.5, 4.25):
        return "Dextrose: 1.5 %, 2.5 % or 4.25 %."
    return None


@bp.route("/patient/<int:dp_id>/pd", methods=("GET", "POST"))
@requires("dialysis", "view")
def pd(dp_id):
    db = get_db()
    dp = _dp(db, dp_id)
    if request.method == "POST":
        f = request.form
        back = redirect(url_for("dialx.pd", dp_id=dp_id))
        if f.get("what") == "prescription":
            if not can("emr_patients", "consult"):
                abort(403)
            problem = pd_problem(f)
            if problem:
                flash(problem, "error")
                return back
            db.execute("UPDATE dialysis_pd_prescriptions SET active = 0 WHERE dp_id = ?", (dp_id,))
            pid = db.execute("""INSERT INTO dialysis_pd_prescriptions (dp_id, kind, exchanges, fill_ml, dextrose_pct, last_fill, note, signed_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (dp_id, f.get("kind"), f.get("exchanges", type=int), f.get("fill_ml", type=int), f.get("dextrose_pct", type=float),
                              " ".join((f.get("last_fill") or "").split())[:60] or None, " ".join((f.get("note") or "").split())[:300] or None,
                              g.user["id"])).lastrowid
            audit("pd_prescription", "dialysis_patient", dp_id, str(pid))
            db.commit()
            flash("PD prescription signed.", "success")
            return back
        from .modules import require
        require("dialysis", "create")
        problem = log_entry(db, dp, f, "Unit")
        if problem:
            flash(problem, "error")
        else:
            db.commit()
        return back
    rx = db.execute("SELECT p.*, u.full_name AS signed_name FROM dialysis_pd_prescriptions p LEFT JOIN users u ON u.id = p.signed_by "
                    "WHERE p.dp_id = ? AND p.active = 1", (dp_id,)).fetchone()
    logs = db.execute("SELECT * FROM dialysis_pd_logs WHERE dp_id = ? ORDER BY log_date DESC, id DESC LIMIT 60", (dp_id,)).fetchall()
    return render_template("dialysis/pd.html", dp=dp, rx=rx, logs=logs, kinds=PD_KINDS, effluent=EFFLUENT, exit_site=EXIT_SITE,
                           today=date.today().isoformat())


def log_entry(db, dp, f, source):
    """Validate and store a diary day; returns a problem or None (flashes the alert itself)."""
    try:
        day = date.fromisoformat(f.get("log_date") or "")
    except ValueError:
        return "Enter the date."
    exch = f.get("exchanges", type=int)
    try:
        uf = f.get("uf_ml", type=finite_float)
        weight = f.get("weight_kg", type=finite_float)
    except ValueError:
        return "Enter the numbers as numbers."
    eff, site = f.get("effluent"), f.get("exit_site") or "Normal"
    if day > date.today() or day < date.today() - timedelta(days=31):
        return "The date must be within the last month."
    if not exch or not 1 <= exch <= 10 or eff not in EFFLUENT or site not in EXIT_SITE:
        return "Enter the exchanges, the bag appearance and the exit site."
    if uf is not None and not -3000 <= uf <= 5000:
        return "Ultrafiltration: −3000 to 5000 mL."
    if db.execute("SELECT 1 FROM dialysis_pd_logs WHERE dp_id = ? AND log_date = ?", (dp["id"], day.isoformat())).fetchone():
        return "This day is already in the diary."
    alert = 1 if eff == "Cloudy" or site != "Normal" else 0
    lid = db.execute("""INSERT INTO dialysis_pd_logs (dp_id, log_date, exchanges, uf_ml, weight_kg, effluent, exit_site, note, source, alert, entered_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (dp["id"], day.isoformat(), exch, uf, weight, eff, site, " ".join((f.get("note") or "").split())[:300] or None,
                      source, alert, g.user["id"] if source == "Unit" else None)).lastrowid
    audit("pd_log", "dialysis_patient", dp["id"], f"{day} {eff}{' ALERT' if alert else ''}")
    if eff == "Cloudy":
        flash("Cloudy bag: possible peritonitis. Contact the dialysis unit today and bring the bag.", "warning")
    elif alert:
        flash("Exit-site problem recorded: the dialysis unit will review it.", "warning")
    else:
        flash("Diary day saved.", "success")
    return None


@bp.route("/pd-alerts")
@requires("dialysis", "view")
def pd_alerts():
    db = get_db()
    rows = db.execute("""SELECT l.*, p.full_name AS patient_name, p.mrn FROM dialysis_pd_logs l JOIN dialysis_patients d ON d.id = l.dp_id
                         JOIN patients p ON p.id = d.patient_id WHERE l.alert = 1 AND l.reviewed_at IS NULL ORDER BY l.log_date""").fetchall()
    return render_template("dialysis/pd_alerts.html", rows=rows)


@bp.route("/pd-log/<int:lid>/review", methods=("POST",))
@requires("dialysis", "edit")
def review(lid):
    db = get_db()
    r = db.execute("SELECT * FROM dialysis_pd_logs WHERE id = ?", (lid,)).fetchone()
    if r is None:
        abort(404)
    action = " ".join((request.form.get("action") or "").split())[:300]
    if not r["alert"] or r["reviewed_at"]:
        flash("Nothing to review.", "error")
    elif not action:
        flash("Record the action taken (e.g. effluent cell count and culture sent, antibiotics started).", "error")
    else:
        db.execute("UPDATE dialysis_pd_logs SET reviewed_by = ?, reviewed_at = datetime('now', 'localtime'), review_action = ? WHERE id = ?",
                   (g.user["id"], action, lid))
        audit("pd_review", "dialysis_patient", r["dp_id"], action)
        db.commit()
        flash("Alert reviewed.", "success")
    return redirect(url_for("dialx.pd_alerts"))


# ---------------- patient portal: PD diary ----------------

pbp = Blueprint("portalpd", __name__, url_prefix="/portal/pd")


@pbp.route("/", methods=("GET", "POST"))
@portal_required
def diary():
    db = get_db()
    dp = db.execute("""SELECT d.* FROM dialysis_patients d WHERE d.patient_id = ? AND d.modality = 'PD' AND d.status = 'Active'""",
                    (g.portal_pid,)).fetchone()
    if dp is None:
        flash("The PD diary is for patients on peritoneal dialysis.", "error")
        return redirect(url_for("portal.home"))
    if request.method == "POST":
        problem = log_entry(db, dp, request.form, "Patient")
        if problem:
            flash(problem, "error")
        else:
            db.commit()
        return redirect(url_for("portalpd.diary"))
    rx = db.execute("SELECT * FROM dialysis_pd_prescriptions WHERE dp_id = ? AND active = 1", (dp["id"],)).fetchone()
    logs = db.execute("SELECT * FROM dialysis_pd_logs WHERE dp_id = ? ORDER BY log_date DESC LIMIT 30", (dp["id"],)).fetchall()
    return render_template("portal/pd.html", rx=rx, logs=logs, effluent=EFFLUENT, exit_site=EXIT_SITE, today=date.today().isoformat())


@bp.app_context_processor
def helpers():
    def portal_on_pd():
        pid = g.get("portal_pid")
        return bool(pid and get_db().execute("SELECT 1 FROM dialysis_patients WHERE patient_id = ? AND modality = 'PD' AND status = 'Active'",
                                            (pid,)).fetchone())
    return {"portal_on_pd": portal_on_pd}
