"""Quality KPIs for accreditation (plan phase 54b; CBAHI / JCI evidence).

One page, for any period, of indicators computed from data the system already holds. Each KPI carries its
numerator, denominator and formula so a surveyor can follow it. Patient-days come from `bed_stays`
(`reports.occupancy_metrics`, the Reports & BI rule); rates are per 1000 patient-days.

    Safety      incidents reported, near-miss share, harm, sentinel events and RCA within 45 days, overdue actions,
                falls and medication incidents per 1000 patient-days
    Infection   confirmed HAI per 1000 patient-days (by type), isolation days
    Response    critical results acknowledged within the escalation time, early warning alerts acknowledged within
                60 minutes
    Outcome     30-day readmissions, ALOS, bed occupancy, ER door-to-triage time"""
from datetime import date, datetime, timedelta

from flask import Blueprint, render_template, request

from .db import audit, get_db
from .modules import requires

bp = Blueprint("kpis", __name__, url_prefix="/quality/kpis")
EWS_ACK_MIN = 60


def _rate(n, pdays):
    return round(n * 1000 / pdays, 2) if pdays else None


def _pct(n, d):
    return round(100 * n / d, 1) if d else None


def _minutes(a, b):
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60


def compute(db, dfrom, dto):
    """[(group, [kpi dicts])]: each kpi = name, value, unit, num, den, formula."""
    from .critical import escalate_min
    from .reports import er_metrics, occupancy_metrics
    start, end = dfrom.isoformat(), dto.isoformat()
    occ = occupancy_metrics(db, dfrom, dto)
    er = er_metrics(db, dfrom, dto)
    pdays = occ["patient_days"]

    inc = db.execute("SELECT * FROM incidents WHERE date(reported_at) BETWEEN ? AND ? AND status != 'Rejected'",
                     (start, end)).fetchall()
    near = sum(1 for i in inc if i["kind"] == "Near miss")
    harmful = sum(1 for i in inc if i["harm"] in ("Moderate", "Severe", "Death"))
    sentinel = [i for i in inc if i["sentinel"]]
    rca_ok = sum(1 for i in sentinel if i["status"] == "Closed" and i["closed_at"][:10] <= (i["rca_due"] or ""))
    # inpatient rates: only incidents that happened during an admission (the denominator is inpatient patient-days)
    occurred = lambda cat: db.execute("""SELECT COUNT(*) FROM incidents i WHERE i.category = ? AND i.status != 'Rejected'
                                         AND i.kind = 'Incident' AND date(i.occurred_at) BETWEEN ? AND ?
                                         AND EXISTS (SELECT 1 FROM admissions a WHERE a.patient_id = i.patient_id
                                                     AND a.status != 'Cancelled' AND a.admitted_at <= i.occurred_at
                                                     AND (a.discharged_at IS NULL OR a.discharged_at >= i.occurred_at))""",
                                      (cat, start, end)).fetchone()[0]
    falls, meds = occurred("Patient fall"), occurred("Medication error")
    actions_overdue = db.execute("SELECT COUNT(*) FROM incident_actions WHERE status = 'Open' AND due_date < ?",
                                 (date.today().isoformat(),)).fetchone()[0]
    safety = [
        {"name": "Incidents reported", "value": len(inc), "unit": "", "num": len(inc), "den": None,
         "formula": "Reports in the period (rejected excluded)"},
        {"name": "Near-miss share", "value": _pct(near, len(inc)), "unit": "%", "num": near, "den": len(inc),
         "formula": "Near misses / reports × 100 (a high share is a sign of a good reporting culture)"},
        {"name": "Moderate or worse harm", "value": harmful, "unit": "", "num": harmful, "den": len(inc),
         "formula": "Reports with moderate, severe harm or death"},
        {"name": "Sentinel events", "value": len(sentinel), "unit": "", "num": len(sentinel), "den": None,
         "formula": "Reports flagged sentinel (severe harm, death or set by the investigator)"},
        {"name": "Sentinel RCA closed within 45 days", "value": _pct(rca_ok, len(sentinel)), "unit": "%", "num": rca_ok,
         "den": len(sentinel), "formula": "Sentinel reports closed on or before their RCA due date / sentinel reports × 100"},
        {"name": "Corrective actions overdue (now)", "value": actions_overdue, "unit": "", "num": actions_overdue,
         "den": None, "formula": "Open incident actions past their due date today"},
        {"name": "Patient falls per 1000 patient-days", "value": _rate(falls, pdays), "unit": "", "num": falls,
         "den": pdays, "formula": "Falls of inpatients (during an admission, by date occurred) × 1000 / patient-days"},
        {"name": "Medication incidents per 1000 patient-days", "value": _rate(meds, pdays), "unit": "", "num": meds,
         "den": pdays, "formula": "Medication-error incidents of inpatients × 1000 / patient-days"},
    ]

    hai = db.execute("SELECT kind FROM hai_cases WHERE status = 'Confirmed' AND onset_date BETWEEN ? AND ?",
                     (start, end)).fetchall()
    infection = [{"name": "Confirmed HAI per 1000 patient-days", "value": _rate(len(hai), pdays), "unit": "",
                  "num": len(hai), "den": pdays, "formula": "Confirmed HAI with onset in the period × 1000 / patient-days"}]
    for kind in sorted({h["kind"] for h in hai}):
        n = sum(1 for h in hai if h["kind"] == kind)
        infection.append({"name": f"– {kind}", "value": _rate(n, pdays), "unit": "", "num": n, "den": pdays,
                          "formula": "Confirmed cases of this type × 1000 / patient-days"})
    w_start = datetime.combine(dfrom, datetime.min.time())
    w_end = min(datetime.combine(dto + timedelta(days=1), datetime.min.time()), datetime.now())
    iso_days = 0.0
    for r in db.execute("""SELECT started_at, ended_at FROM patient_isolations WHERE started_at < ?
                           AND (ended_at IS NULL OR ended_at >= ?)""", (w_end.isoformat(" "), w_start.isoformat(" "))):
        s = max(datetime.fromisoformat(r["started_at"]), w_start)
        e = min(datetime.fromisoformat(r["ended_at"]) if r["ended_at"] else w_end, w_end)
        iso_days += max((e - s).total_seconds(), 0) / 86400
    infection.append({"name": "Isolation days", "value": round(iso_days, 1), "unit": "", "num": round(iso_days, 1),
                      "den": None, "formula": "Days of isolation precautions within the period (all types)"})

    esc = escalate_min(db)
    crit = db.execute("SELECT created_at, acknowledged_at FROM critical_alerts WHERE date(created_at) BETWEEN ? AND ?",
                      (start, end)).fetchall()
    crit_ok = sum(1 for c in crit if c["acknowledged_at"] and _minutes(c["created_at"], c["acknowledged_at"]) <= esc)
    ews = db.execute("""SELECT a.created_at, a.acknowledged_at FROM ews_alerts a JOIN vitals v ON v.id = a.vitals_id
                        WHERE v.deleted = 0 AND a.status != 'Superseded' AND date(a.created_at) BETWEEN ? AND ?""",
                     (start, end)).fetchall()
    ews_ok = sum(1 for a in ews if a["acknowledged_at"] and _minutes(a["created_at"], a["acknowledged_at"]) <= EWS_ACK_MIN)
    response = [
        {"name": f"Critical results acknowledged within {esc} min", "value": _pct(crit_ok, len(crit)), "unit": "%",
         "num": crit_ok, "den": len(crit), "formula": "Critical-result alerts acknowledged by the doctor within the "
                                                     "escalation time / alerts raised × 100"},
        {"name": f"Early warning alerts acknowledged within {EWS_ACK_MIN} min", "value": _pct(ews_ok, len(ews)),
         "unit": "%", "num": ews_ok, "den": len(ews),
         "formula": "NEWS2 / sepsis alerts acknowledged within 60 minutes / alerts raised (superseded excluded) × 100"},
    ]
    outcome = [
        {"name": "30-day readmission rate", "value": occ["readmission_rate"], "unit": "%", "num": occ["readmissions"],
         "den": occ["discharged"], "formula": "Discharges followed by a readmission within 30 days / discharges × 100"},
        {"name": "Average length of stay", "value": occ["alos"], "unit": "days", "num": None, "den": occ["discharged"],
         "formula": "Mean days from admission to discharge of the period's discharges"},
        {"name": "Bed occupancy", "value": occ["occupancy"], "unit": "%", "num": pdays, "den": occ["avail_days"],
         "formula": "Patient-days / available bed-days × 100"},
        {"name": "ER door-to-triage (average)", "value": er["avg_triage_wait"], "unit": "min", "num": None,
         "den": er["triaged"], "formula": "Mean minutes from ER arrival to the first triage"},
    ]
    return [("Patient safety", safety), ("Infection control", infection), ("Timely response", response),
            ("Outcomes and flow", outcome)], pdays


def _page(template):
    from .reports import _period
    db = get_db()
    dfrom, dto = _period(request.args)
    groups, pdays = compute(db, dfrom, dto)
    return db, render_template(template, groups=groups, pdays=pdays, dfrom=dfrom, dto=dto)


@bp.route("/")
@requires("quality_kpis", "view")
def index():
    return _page("kpis/index.html")[1]


@bp.route("/print")
@requires("quality_kpis", "print")
def print_view():
    db, html = _page("kpis/print.html")
    audit("print", "quality_kpis", None, f"{request.args.get('from', '')} – {request.args.get('to', '')}")
    db.commit()
    return html
