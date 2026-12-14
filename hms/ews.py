"""Early warning: NEWS2, escalation alerts, sepsis screen (plan phase 53a).

Every adult vital-sign set is scored with the National Early Warning Score 2 (Royal College of Physicians, 2017,
SpO₂ Scale 1) when it is saved (`nursing.record` → `score_set`). The score, the risk band, the points per
parameter and the sepsis screen are stored on the set and never recomputed.

    Risk   Low         total 0–4
           Low-medium  a single parameter scoring 3 (total below 5)
           Medium      total 5–6
           High        total 7 or more

A set missing any of the seven inputs is *Incomplete* (no partial score); patients under 16 are *Not scored*.

Low-medium, Medium, High or a positive sepsis screen raises an alert for the visit's doctor:

    Open → Acknowledged (the doctor records the action taken)
         → Superseded (a newer alerting set of the same visit; a newer set that does not alert leaves it open)

A deleted set hides its alert (alerts are read through `vitals.deleted = 0`) and re-opens the alerts it superseded.
Nurses see Nursing → Early Warning (station inpatients or the ER), doctors EMR → Early Warning Alerts, the header
badge and a banner on the chart."""
import json
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import safe_path
from .db import audit, get_db
from .modules import can, requires

bp = Blueprint("ews", __name__)

INPUTS = [  # code, label – the seven NEWS2 parameters
    ("resp_rate", "Respiration rate"), ("spo2", "SpO₂"), ("oxygen", "Air or oxygen"), ("bp_systolic", "Systolic BP"),
    ("pulse", "Pulse"), ("consciousness", "Consciousness"), ("temperature", "Temperature"),
]
LABEL = dict(INPUTS)
SHORT = {"resp_rate": "RR", "spo2": "SpO₂", "oxygen": "O₂", "bp_systolic": "SBP", "pulse": "P",
         "consciousness": "ACVPU", "temperature": "T"}
CONSCIOUSNESS = ["Alert", "New confusion", "Voice", "Pain", "Unresponsive"]
OXYGEN = ["Air", "Oxygen"]
RISKS = ["Low", "Low-medium", "Medium", "High"]
ALERT_RISKS = ("Low-medium", "Medium", "High")
RISK_CLASS = {"Low": "ews-low", "Low-medium": "ews-lowmed", "Medium": "ews-med", "High": "ews-high",
              "Incomplete": "ews-none", "Not scored": "ews-none"}
RESPONSE = {
    "Low": "Ward-based response: registered nurse assesses; observations at least every 4–6 hours (12 hours at 0).",
    "Low-medium": "Urgent ward-based response: nurse informs the doctor, who assesses the patient; hourly observations.",
    "Medium": "Key threshold for urgent response: urgent review by a doctor competent in acute illness; hourly "
              "observations.",
    "High": "Urgent or emergency response: emergency assessment by a critical-care team; continuous monitoring.",
}
INFECTION_CODES = ("A", "B", "G00", "G01", "G02", "G03", "G04", "J09", "J10", "J11", "J12", "J13", "J14", "J15",
                   "J16", "J17", "J18", "J20", "J21", "J22", "K65", "L03", "N10", "N30", "N39.0", "T81.4")
MIN_AGE = 16


# ---------------- scoring (pure) ----------------

def _band(value, bands):
    """Points for value: bands = [(upper limit inclusive, points), …, (None, points)]."""
    for upper, pts in bands:
        if upper is None or value <= upper:
            return pts
    return bands[-1][1]


def points(code, value):
    """NEWS2 points of one parameter, or None when the value can't be scored."""
    if value is None or value == "":
        return None
    if code == "oxygen":
        return {"Air": 0, "Oxygen": 2}.get(value)
    if code == "consciousness":
        return None if value not in CONSCIOUSNESS else (0 if value == "Alert" else 3)
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if code == "resp_rate":
        return _band(v, [(8, 3), (11, 1), (20, 0), (24, 2), (None, 3)])
    if code == "spo2":
        return _band(v, [(91, 3), (93, 2), (95, 1), (None, 0)])
    if code == "bp_systolic":
        return _band(v, [(90, 3), (100, 2), (110, 1), (219, 0), (None, 3)])
    if code == "pulse":
        return _band(v, [(40, 3), (50, 1), (90, 0), (110, 1), (130, 2), (None, 3)])
    if code == "temperature":
        return _band(round(v, 1), [(35.0, 3), (36.0, 1), (38.0, 0), (39.0, 1), (None, 2)])
    return None


def risk_of(total, parts):
    if total >= 7:
        return "High"
    if total >= 5:
        return "Medium"
    if any(p == 3 for p in parts):
        return "Low-medium"
    return "Low"


def news2(values):
    """{code: value} → {"score", "risk", "points": {code: pts}, "missing": [codes]}."""
    pts, missing = {}, []
    for code, _label in INPUTS:
        p = points(code, values.get(code))
        if p is None:
            missing.append(code)
        else:
            pts[code] = p
    if missing:
        return {"score": None, "risk": "Incomplete", "points": pts, "missing": missing}
    total = sum(pts.values())
    return {"score": total, "risk": risk_of(total, pts.values()), "points": pts, "missing": []}


def temp_abnormal(t):
    return t is not None and (round(float(t), 1) <= 36.0 or round(float(t), 1) >= 38.1)


def infection_codes(codes):
    return [c for c in codes if c and str(c).upper().startswith(INFECTION_CODES)]


def sepsis_screen(result, temperature, dx_codes):
    """Positive when NEWS2 ≥ 5 and the temperature is abnormal or the visit has an infection diagnosis."""
    if result["score"] is None or result["score"] < 5:
        return False
    return temp_abnormal(temperature) or bool(infection_codes(dx_codes))


def age_on(dob, day=None):
    if not dob:
        return None
    try:
        b = date.fromisoformat(str(dob)[:10])
    except ValueError:
        return None
    day = day or date.today()
    return day.year - b.year - ((day.month, day.day) < (b.month, b.day))


def interval_min(risk, score):
    """Minutes until the next observations are due (NEWS2 clinical response)."""
    if risk == "High":
        return 15
    if risk in ("Medium", "Low-medium"):
        return 60
    if risk == "Low":
        return 12 * 60 if not score else 4 * 60
    return None


# ---------------- saving a set ----------------

def score_set(db, vid):
    """Score a just-saved set, store the result on it and raise an alert when it calls for a response."""
    v = db.execute("""SELECT v.*, p.date_of_birth, e.doctor_id FROM vitals v JOIN patients p ON p.id = v.patient_id
                      LEFT JOIN encounters e ON e.id = v.encounter_id WHERE v.id = ?""", (vid,)).fetchone()
    values = {r["code"]: (r["value_num"] if r["value_num"] is not None else r["value_text"]) for r in db.execute(
        "SELECT p.code, x.value_num, x.value_text FROM vital_values x JOIN vital_params p ON p.id = x.param_id "
        "WHERE x.vitals_id = ?", (vid,))}
    if not any(code in values for code, _l in INPUTS):
        return None  # e.g. weight only, or triage alone: not an observation set
    age = age_on(v["date_of_birth"], date.fromisoformat(v["recorded_at"][:10]))
    if age is not None and age < MIN_AGE:
        db.execute("UPDATE vitals SET ews_risk = 'Not scored', ews_detail = ? WHERE id = ?",
                   (json.dumps({"reason": f"under {MIN_AGE}"}), vid))
        return None
    res = news2(values)
    dx = [r[0] for r in db.execute("SELECT code FROM encounter_diagnoses WHERE encounter_id = ?",
                                   (v["encounter_id"] or -1,))] if res["score"] is not None else []
    sepsis = sepsis_screen(res, values.get("temperature"), dx)
    detail = {"points": res["points"], "missing": res["missing"]}
    if sepsis:
        detail["sepsis"] = ("temperature " + f"{float(values['temperature']):g} °C"
                            if temp_abnormal(values.get("temperature")) else "infection diagnosis " +
                            ", ".join(infection_codes(dx)))
    db.execute("UPDATE vitals SET ews_score = ?, ews_risk = ?, ews_sepsis = ?, ews_detail = ? WHERE id = ?",
               (res["score"], res["risk"], int(sepsis), json.dumps(detail), vid))
    if res["risk"] not in ALERT_RISKS and not sepsis:
        return None
    summary = f"NEWS2 {res['score']} ({res['risk']})"
    threes = [LABEL[c] for c, p in res["points"].items() if p == 3]
    if threes:
        summary += " – " + ", ".join(threes) + " scoring 3"
    if sepsis:
        summary += f"; sepsis screen positive ({detail['sepsis']})"
    # superseding must not hide a worse picture the doctor has not seen: carry the earlier peak forward
    rank = {r: i for i, r in enumerate(RISKS)}
    prior = db.execute("""SELECT a.score, a.risk, a.sepsis FROM ews_alerts a JOIN vitals v ON v.id = a.vitals_id
                          WHERE a.encounter_id = ? AND a.status = 'Open' AND v.deleted = 0""",
                       (v["encounter_id"] or -1,)).fetchall()
    worse = [p for p in prior if rank.get(p["risk"], 0) > rank[res["risk"]] or (p["sepsis"] and not sepsis)]
    if worse:
        peak = max(worse, key=lambda p: (rank.get(p["risk"], 0), p["score"] or 0))
        summary += (f"; earlier unacknowledged: NEWS2 {peak['score']} {peak['risk']}" +
                    (", sepsis screen positive" if any(p["sepsis"] for p in worse) else ""))
    aid = db.execute("""INSERT INTO ews_alerts (vitals_id, patient_id, encounter_id, doctor_id, score, risk, sepsis,
                            summary) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                     (vid, v["patient_id"], v["encounter_id"], v["doctor_id"], res["score"], res["risk"],
                      int(sepsis), summary[:500])).lastrowid
    if v["encounter_id"]:
        db.execute("""UPDATE ews_alerts SET status = 'Superseded', superseded_by = ?
                      WHERE encounter_id = ? AND status = 'Open' AND id != ?""", (aid, v["encounter_id"], aid))
    audit("raise", "ews_alert", aid, summary)
    return aid


def set_deleted(db, vid):
    """A set was removed (entered in error): re-open the alerts its alert had superseded."""
    a = db.execute("SELECT id FROM ews_alerts WHERE vitals_id = ?", (vid,)).fetchone()
    if a:
        db.execute("UPDATE ews_alerts SET status = 'Open', superseded_by = NULL WHERE superseded_by = ? "
                   "AND status = 'Superseded'", (a["id"],))


def detail_of(v):
    try:
        return json.loads(v["ews_detail"] or "{}")
    except (TypeError, ValueError):
        return {}


# ---------------- alerts ----------------

ALERT_SQL = """SELECT a.*, CAST((julianday('now', 'localtime') - julianday(a.created_at)) * 1440 AS INTEGER) AS age_min,
                      v.recorded_at, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth,
                      e.encounter_no, e.encounter_type, d.full_name AS doctor_name, au.full_name AS acknowledged_by_name
               FROM ews_alerts a JOIN vitals v ON v.id = a.vitals_id JOIN patients p ON p.id = a.patient_id
               LEFT JOIN encounters e ON e.id = a.encounter_id LEFT JOIN doctors d ON d.id = a.doctor_id
               LEFT JOIN users au ON au.id = a.acknowledged_by
               WHERE v.deleted = 0 AND p.deleted = 0"""


def doctor_scope(sql, params):
    """A doctor sees the alerts of their own visits."""
    if g.user["role"] == "doctor":
        sql += " AND a.doctor_id = ?"
        params.append(g.user["doctor_id"] or -1)
    return sql, params


def patient_alerts(db, pid):
    """Open alerts of a patient, for the chart banner."""
    sql, params = doctor_scope(f"{ALERT_SQL} AND a.patient_id = ? AND a.status = 'Open'", [pid])
    return db.execute(sql + " ORDER BY a.created_at", params).fetchall()


def header_count():
    """(open alerts waiting for this user, url) for the header badge."""
    if g.get("user") is None or not can("emr_ews", "acknowledge"):
        return 0, None
    sql, params = doctor_scope(f"SELECT COUNT(*) FROM ({ALERT_SQL} AND a.status = 'Open') a WHERE 1 = 1", [])
    return get_db().execute(sql, params).fetchone()[0], url_for("ews.doctor_list")


def latest_by_encounter(db, encounter_ids):
    """{encounter_id: latest scored set (dict, with 'detail', 'due_at', 'overdue')}."""
    ids = [i for i in encounter_ids if i]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    out, now = {}, datetime.now()
    for r in db.execute(f"""SELECT v.id, v.encounter_id, v.recorded_at, v.ews_score, v.ews_risk, v.ews_sepsis,
                                   v.ews_detail FROM vitals v
                            WHERE v.encounter_id IN ({marks}) AND v.deleted = 0 AND v.ews_risk IS NOT NULL
                            ORDER BY v.recorded_at, v.id""", ids):
        out[r["encounter_id"]] = dict(r)
    for s in out.values():
        s["detail"] = detail_of(s)
        mins = interval_min(s["ews_risk"], s["ews_score"])
        due = datetime.fromisoformat(s["recorded_at"]) + timedelta(minutes=mins) if mins else None
        s["due_at"], s["overdue"] = due, bool(due and due < now)
    return out


def open_alerts_by_encounter(db, encounter_ids):
    ids = [i for i in encounter_ids if i]
    if not ids:
        return {}
    out = {}
    for a in db.execute(f"{ALERT_SQL} AND a.status = 'Open' AND a.encounter_id IN ({','.join('?' * len(ids))}) "
                        "ORDER BY a.created_at", ids):
        out.setdefault(a["encounter_id"], []).append(a)
    return out


@bp.app_context_processor
def helpers():
    return {"EWS_RISK_CLASS": RISK_CLASS, "EWS_LABEL": LABEL, "ews_detail": detail_of, "ews_header": header_count}


# ---------------- pages ----------------

def _rank(row):
    s = row["ews"]
    if not s:
        return (9, 0)
    order = {"High": 0, "Medium": 1, "Low-medium": 2, "Low": 3}.get(s["ews_risk"], 4)
    return (order - (0.5 if s["ews_sepsis"] else 0), -(s["ews_score"] or 0))


@bp.route("/nursing/ews/")
@requires("nursing_ews", "view")
def board():
    """Ward (the session's nursing station) or ER: patients by latest NEWS2 risk, highest first."""
    from .ipd import inpatients, stations
    from .nursing_shift import _station
    db = get_db()
    area = "er" if request.args.get("area") == "er" else "ward"
    station = None
    if area == "er":
        pts = [dict(r) for r in db.execute(
            """SELECT e.id AS encounter_id, e.encounter_no, e.encounter_at, e.er_bay AS place, e.patient_id,
                      p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, d.full_name AS doctor_name
               FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
               WHERE e.encounter_type = 'ER' AND e.status = 'Open' AND p.deleted = 0 ORDER BY e.encounter_at""")]
    else:
        station = _station(db)
        pts = []
        for r in (inpatients(db, "AND sn.id = ?", [station["id"]]) if station else []):
            pts.append({"encounter_id": r["encounter_id"], "encounter_no": r["encounter_no"],
                        "place": f"{r['ward'] or ''} · bed {r['bed_no'] or ''}" if r["bed_no"] else "No bed",
                        "patient_id": r["patient_id"], "patient_name": r["patient_name"], "mrn": r["mrn"],
                        "gender": r["gender"], "date_of_birth": r["date_of_birth"], "doctor_name": r["doctor_name"]})
    latest = latest_by_encounter(db, [p["encounter_id"] for p in pts])
    alerts = open_alerts_by_encounter(db, [p["encounter_id"] for p in pts])
    for p in pts:
        p["ews"], p["alerts"] = latest.get(p["encounter_id"]), alerts.get(p["encounter_id"], [])
    pts.sort(key=_rank)
    counts = {k: sum(1 for p in pts if p["ews"] and p["ews"]["ews_risk"] == k) for k in RISKS}
    counts["sepsis"] = sum(1 for p in pts if p["ews"] and p["ews"]["ews_sepsis"])
    counts["overdue"] = sum(1 for p in pts if p["ews"] and p["ews"]["overdue"])
    counts["none"] = sum(1 for p in pts if not p["ews"])
    return render_template("ews/board.html", rows=pts, area=area, station=station, stations=stations(db),
                           counts=counts, risks=RISKS, response=RESPONSE, inputs=INPUTS, short=SHORT)


@bp.route("/emr/ews-alerts")
@requires("emr_ews", "view")
def doctor_list():
    db = get_db()
    show = request.args.get("show") if request.args.get("show") in ("open", "done") else "open"
    q = request.args.get("q", "").strip()
    sql, params = doctor_scope(ALERT_SQL, [])
    sql += " AND a.status = 'Open'" if show == "open" else " AND a.status != 'Open'"
    if q:
        sql += " AND (p.mrn LIKE ? OR p.full_name LIKE ? OR e.encounter_no LIKE ?)"
        params += [f"%{q}%"] * 3
    rows = db.execute(sql + (" ORDER BY a.created_at" if show == "open" else " ORDER BY a.created_at DESC LIMIT 200"),
                      params).fetchall()
    return render_template("ews/doctor_list.html", rows=rows, show=show, q=q, response=RESPONSE)


@bp.route("/emr/ews-alerts/<int:aid>/acknowledge", methods=("POST",))
@requires("emr_ews", "acknowledge")
def acknowledge(aid):
    db = get_db()
    sql, params = doctor_scope(f"{ALERT_SQL} AND a.id = ?", [aid])
    a = db.execute(sql, params).fetchone()
    if a is None:
        abort(404)
    back = safe_path(request.form.get("back"), url_for("ews.doctor_list"))
    note = request.form.get("ack_note", "").strip()[:500]
    if a["status"] != "Open":
        flash("This alert is no longer open.", "error")
        return redirect(back)
    if not note:
        flash("Enter the action taken.", "error")
        return redirect(back)
    db.execute("""UPDATE ews_alerts SET status = 'Acknowledged', acknowledged_by = ?,
                      acknowledged_at = datetime('now', 'localtime'), action_taken = ? WHERE id = ?""",
               (g.user["id"], note, aid))
    audit("acknowledge", "ews_alert", aid, note)
    db.commit()
    flash(f"Early warning alert for {a['patient_name']} acknowledged.", "success")
    return redirect(back)
