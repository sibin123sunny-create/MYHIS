"""Reports & BI (R-1 report builder, R-2 MOH statistical returns).

R-1: users build reports from a fixed catalogue of datasets – they pick columns (list) or group-by fields and
measures, filters, a date range, sort and a row limit. The SQL is put together only from the catalogue's own
expressions; every value is a parameter (no free SQL). Each dataset also needs its source menu's view privilege;
patient-identifying columns (MRN, name, phone) need `bi_builder:confidential`. Reports can be saved (private or
shared), exported as CSV (formula-safe, audited) and printed.
R-2: the monthly hospital statistical return (MOH Statistical Yearbook indicators: beds, bed-days, inpatient days,
admissions, discharges, deaths < / ≥ 48 h, ALOS, occupancy, turnover, gross / net death rate, outpatient / ER visits,
operations, deliveries, laboratory / radiology tests). Draft (recomputed on demand) → Approved by another user (the
figures are frozen) → Submitted with the MOH reference.
"""
import io
import json
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires

bp = Blueprint("bi", __name__, url_prefix="/reports/bi")

MAX_ROWS = 5000
AGE_BAND = ("CASE WHEN p.date_of_birth IS NULL THEN 'Unknown' "
            "WHEN (julianday({d}) - julianday(p.date_of_birth)) / 365.25 < 15 THEN '0-14' "
            "WHEN (julianday({d}) - julianday(p.date_of_birth)) / 365.25 < 45 THEN '15-44' "
            "WHEN (julianday({d}) - julianday(p.date_of_birth)) / 365.25 < 65 THEN '45-64' ELSE '65+' END")
SAUDI = "CASE WHEN p.nationality = 'Saudi' THEN 'Saudi' ELSE 'Non-Saudi' END"


def _c(label, expr, pii=False, numeric=False):
    return {"label": label, "expr": expr, "pii": pii, "numeric": numeric}


PATIENT_COLS = {
    "gender": _c("Gender", "p.gender"), "nationality": _c("Nationality", "p.nationality"),
    "saudi": _c("Saudi / non-Saudi", SAUDI),
    "mrn": _c("MRN", "p.mrn", pii=True), "patient": _c("Patient", "p.full_name", pii=True), "phone": _c("Phone", "p.phone", pii=True),
}

DATASETS = {
    "visits": {
        "label": "Outpatient and ER visits", "menu": "encounters",
        "from": "encounters e JOIN patients p ON p.id = e.patient_id LEFT JOIN doctors d ON d.id = e.doctor_id "
                "LEFT JOIN departments dep ON dep.id = e.department_id",
        "where": "e.encounter_type != 'IP' AND p.deleted = 0 AND e.status != 'Cancelled'", "date": "e.encounter_at",
        "columns": {"visit_no": _c("Visit", "e.encounter_no"), "date": _c("Date", "date(e.encounter_at)"),
                    "month": _c("Month", "substr(e.encounter_at, 1, 7)"), "type": _c("Type", "e.encounter_type"),
                    "visit_type": _c("Visit type", "e.visit_type"), "department": _c("Department", "dep.name"),
                    "doctor": _c("Doctor", "d.full_name"), "payer": _c("Payer", "e.payer_type"), "status": _c("Status", "e.status"),
                    "age_band": _c("Age band", AGE_BAND.format(d="e.encounter_at")), **PATIENT_COLS},
        "measures": {"count": ("Visits", "COUNT(*)"), "patients": ("Patients", "COUNT(DISTINCT e.patient_id)")},
    },
    "admissions": {
        "label": "Admissions", "menu": "adt_inpatients",
        "from": "admissions a JOIN patients p ON p.id = a.patient_id JOIN encounters e ON e.id = a.encounter_id "
                "LEFT JOIN departments dep ON dep.id = e.department_id LEFT JOIN doctors d ON d.id = e.doctor_id",
        "where": "a.status != 'Cancelled' AND p.deleted = 0", "date": "a.admitted_at",
        "columns": {"date": _c("Admitted", "date(a.admitted_at)"), "month": _c("Month", "substr(a.admitted_at, 1, 7)"),
                    "admission_type": _c("Admission type", "a.admission_type"), "status": _c("Status", "a.status"),
                    "discharge_type": _c("Discharge type", "a.discharge_type"), "department": _c("Department", "dep.name"),
                    "doctor": _c("Doctor", "d.full_name"), "payer": _c("Payer", "e.payer_type"),
                    "los": _c("Length of stay (days)", "ROUND(julianday(COALESCE(a.discharged_at, datetime('now', 'localtime'))) - julianday(a.admitted_at), 1)", numeric=True),
                    "age_band": _c("Age band", AGE_BAND.format(d="a.admitted_at")), **PATIENT_COLS},
        "measures": {"count": ("Admissions", "COUNT(*)"),
                     "avg_los": ("Average length of stay", "ROUND(AVG(julianday(COALESCE(a.discharged_at, datetime('now', 'localtime'))) - julianday(a.admitted_at)), 2)")},
    },
    "bills": {
        "label": "Bills", "menu": "billing",
        "from": "bills b JOIN patients p ON p.id = b.patient_id LEFT JOIN encounters e ON e.id = b.encounter_id "
                "LEFT JOIN departments dep ON dep.id = e.department_id",
        "where": "b.status != 'Cancelled' AND p.deleted = 0", "date": "b.bill_at",
        "columns": {"bill_no": _c("Bill", "b.bill_no"), "date": _c("Date", "date(b.bill_at)"), "month": _c("Month", "substr(b.bill_at, 1, 7)"),
                    "payer": _c("Payer", "b.payer_type"), "status": _c("Status", "b.status"), "department": _c("Department", "dep.name"),
                    "net": _c("Net", "b.net", numeric=True), "paid": _c("Paid", "b.paid", numeric=True), **PATIENT_COLS},
        "measures": {"count": ("Bills", "COUNT(*)"), "gross": ("Gross", "ROUND(SUM(b.gross), 2)"),
                     "discount": ("Discount", "ROUND(SUM(b.discount), 2)"), "net": ("Net", "ROUND(SUM(b.net), 2)"),
                     "paid": ("Paid", "ROUND(SUM(b.paid), 2)"), "due": ("Due", "ROUND(SUM(b.net - b.paid), 2)")},
    },
    "orders": {
        "label": "Ordered services (lab, radiology, procedures)", "menu": "billing",
        "from": "service_orders o JOIN patients p ON p.id = o.patient_id LEFT JOIN departments dep ON dep.id = o.department_id",
        "where": "o.status != 'Cancelled' AND p.deleted = 0", "date": "o.ordered_at",
        "columns": {"date": _c("Date", "date(o.ordered_at)"), "month": _c("Month", "substr(o.ordered_at, 1, 7)"),
                    "category": _c("Category", "o.category_name"), "subcategory": _c("Sub-category", "o.subcategory_name"),
                    "service": _c("Service", "o.service_name"), "priority": _c("Priority", "o.priority"),
                    "status": _c("Status", "o.status"), "department": _c("Department", "dep.name"), **PATIENT_COLS},
        "measures": {"count": ("Orders", "COUNT(*)"), "qty": ("Quantity", "SUM(o.qty)"), "amount": ("Amount", "ROUND(SUM(o.amount), 2)")},
    },
    "appointments": {
        "label": "Appointments", "menu": "appointments",
        "from": "appointments ap LEFT JOIN patients p ON p.id = ap.patient_id JOIN doctors d ON d.id = ap.doctor_id",
        "where": "(ap.patient_id IS NULL OR p.deleted = 0)", "date": "ap.appt_date",
        "columns": {"date": _c("Date", "ap.appt_date"), "month": _c("Month", "substr(ap.appt_date, 1, 7)"),
                    "doctor": _c("Doctor", "d.full_name"), "status": _c("Status", "ap.status"),
                    "telemedicine": _c("Telemedicine", "CASE WHEN ap.telemedicine = 1 THEN 'Yes' ELSE 'No' END"),
                    "cancelled_by": _c("Cancelled by", "COALESCE(ap.cancel_source, '')"),
                    "late_cancel": _c("Late cancellation", "CASE WHEN ap.late_cancel = 1 THEN 'Yes' ELSE 'No' END"), **PATIENT_COLS},
        "measures": {"count": ("Appointments", "COUNT(*)"),
                     "no_shows": ("No-shows", "SUM(ap.status = 'No-show')")},
    },
    "claims": {
        "label": "Insurance claims and denials (NPHIES)", "menu": "ins_claims",
        "from": "insurance_claims c JOIN patients p ON p.id = c.patient_id",
        "where": "c.status NOT IN ('Draft', 'Cancelled') AND p.deleted = 0", "date": "COALESCE(c.submitted_on, c.created_at)",
        "columns": {"claim_no": _c("Claim", "c.claim_no"), "month": _c("Month", "substr(COALESCE(c.submitted_on, c.created_at), 1, 7)"),
                    "payer": _c("Payer", "c.ins_company"), "plan": _c("Plan", "c.ins_plan"), "status": _c("Status", "c.status"),
                    "denial_reason": _c("Denial reason", "COALESCE(c.denial_reason, '')"),
                    "resubmitted": _c("Resubmission", "CASE WHEN c.resubmitted_from_id IS NULL THEN 'No' ELSE 'Yes' END"),
                    "claimed": _c("Claimed", "c.total_claimed", numeric=True), "disallowed": _c("Disallowed", "c.total_disallowed", numeric=True),
                    **PATIENT_COLS},
        "measures": {"count": ("Claims", "COUNT(*)"), "claimed": ("Claimed", "ROUND(SUM(c.total_claimed), 2)"),
                     "approved": ("Approved", "ROUND(SUM(c.total_approved), 2)"), "paid": ("Paid", "ROUND(SUM(c.total_paid), 2)"),
                     "disallowed": ("Disallowed", "ROUND(SUM(c.total_disallowed), 2)"),
                     "denied": ("Denied claims", "SUM(c.status = 'Denied')"),
                     "denial_rate": ("Denial rate %", "ROUND(100.0 * SUM(c.status = 'Denied') / COUNT(*), 1)"),
                     "disallowed_rate": ("Disallowed % of claimed", "ROUND(100.0 * SUM(c.total_disallowed) / NULLIF(SUM(c.total_claimed), 0), 1)")},
    },
    "prescriptions": {
        "label": "Prescribed medicines", "menu": "emr_patients",
        "from": "medications m JOIN patients p ON p.id = m.patient_id",
        "where": "p.deleted = 0", "date": "m.created_at",
        "columns": {"date": _c("Date", "date(m.created_at)"), "month": _c("Month", "substr(m.created_at, 1, 7)"),
                    "drug": _c("Medicine", "m.drug"), "route": _c("Route", "m.route"), "status": _c("Status", "m.status"), **PATIENT_COLS},
        "measures": {"count": ("Prescriptions", "COUNT(*)"), "patients": ("Patients", "COUNT(DISTINCT m.patient_id)")},
    },
}


def dataset_allowed(key):
    ds = DATASETS.get(key)
    return ds is not None and can(ds["menu"], "view")


def build_query(defn, may_pii):
    """(sql, params, header, problems) from a report definition – catalogue expressions only, values as parameters."""
    problems = []
    ds = DATASETS.get(defn.get("dataset"))
    if ds is None:
        return None, None, None, ["Choose a dataset."]
    cols = ds["columns"]
    group = [k for k in defn.get("group") or [] if k in cols][:3]
    listing = [k for k in defn.get("columns") or [] if k in cols]
    measures = [k for k in defn.get("measures") or [] if k in ds["measures"]]
    filters = {k: str(v) for k, v in (defn.get("filters") or {}).items() if k in cols and str(v).strip()}
    used = set(group) | set(listing) | set(filters)
    if not may_pii and any(cols[k]["pii"] for k in used):
        problems.append("Patient-identifying columns (MRN, name, phone) need the Confidential privilege on the report builder.")
    if group and not measures:
        measures = ["count"]
    if not group and not listing:
        problems.append("Choose the columns to list, or the fields to group by.")
    try:
        d1, d2 = date.fromisoformat(defn.get("from") or ""), date.fromisoformat(defn.get("to") or "")
        if d2 < d1:
            problems.append("The end date is before the start date.")
        if (d2 - d1).days > 3660:
            problems.append("Choose a period of at most ten years.")
    except ValueError:
        problems.append("Enter the period (from and to dates).")
        d1 = d2 = None
    if problems:
        return None, None, None, problems
    where = [ds["where"], f"date({ds['date']}) BETWEEN ? AND ?"]
    params = [d1.isoformat(), d2.isoformat()]
    for k, v in filters.items():
        where.append(f"COALESCE(CAST({cols[k]['expr']} AS TEXT), '') = ?")
        params.append(v)
    limit = min(max(int(defn.get("limit") or 500), 1), MAX_ROWS)
    if group:
        sel = [f"{cols[k]['expr']} AS g{i}" for i, k in enumerate(group)] + [f"{ds['measures'][m][1]} AS m{i}" for i, m in enumerate(measures)]
        header = [cols[k]["label"] for k in group] + [ds["measures"][m][0] for m in measures]
        sort_keys = group + measures
        sql = f"SELECT {', '.join(sel)} FROM {ds['from']} WHERE {' AND '.join(where)} GROUP BY {', '.join(f'g{i}' for i in range(len(group)))}"
        order_alias = {k: f"g{i}" for i, k in enumerate(group)} | {m: f"m{i}" for i, m in enumerate(measures)}
    else:
        sel = [f"{cols[k]['expr']} AS c{i}" for i, k in enumerate(listing)]
        header = [cols[k]["label"] for k in listing]
        sort_keys = listing
        sql = f"SELECT {', '.join(sel)} FROM {ds['from']} WHERE {' AND '.join(where)}"
        order_alias = {k: f"c{i}" for i, k in enumerate(listing)}
    sort = defn.get("sort") if defn.get("sort") in sort_keys else sort_keys[0]
    sql += f" ORDER BY {order_alias[sort]} {'DESC' if defn.get('desc') else 'ASC'} LIMIT {limit}"
    return sql, params, header, []


def read_definition(form):
    return {"dataset": form.get("dataset"), "from": (form.get("from") or "").strip(), "to": (form.get("to") or "").strip(),
            "group": form.getlist("group"), "columns": form.getlist("columns"), "measures": form.getlist("measures"),
            "filters": {k[2:]: v for k, v in form.items() if k.startswith("f_") and v.strip()},
            "sort": form.get("sort"), "desc": bool(form.get("desc")), "limit": form.get("limit", type=int) or 500}


def run_report(db, defn):
    """(header, rows, problems) after the dataset privilege check."""
    if not dataset_allowed(defn.get("dataset")):
        return None, None, ["You don't have access to that dataset's menu."]
    sql, params, header, problems = build_query(defn, can("bi_builder", "confidential"))
    if problems:
        return None, None, problems
    return header, [list(r) for r in db.execute(sql, params).fetchall()], []


def _csv(name, header, rows):
    from .security import csv_writer
    buf = io.StringIO()
    w = csv_writer(buf)
    w.writerow(header)
    for r in rows:
        w.writerow(r)
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={name}.csv"})


def _saved_visible(db):
    return db.execute("""SELECT r.*, u.full_name AS owner FROM bi_reports r JOIN users u ON u.id = r.owner_id
                         WHERE r.owner_id = ? OR r.shared = 1 ORDER BY r.name""", (g.user["id"],)).fetchall()


@bp.route("/builder", methods=("GET", "POST"))
@requires("bi_builder", "view")
def builder():
    db = get_db()
    defn = read_definition(request.form) if request.method == "POST" else None
    rid = request.args.get("rid", type=int)
    saved = None
    if rid:
        saved = db.execute("SELECT * FROM bi_reports WHERE id = ? AND (owner_id = ? OR shared = 1)", (rid, g.user["id"])).fetchone()
        if saved is None:
            abort(404)
        defn = json.loads(saved["definition_json"])
        if request.args.get("from"):
            defn.update({"from": request.args["from"], "to": request.args.get("to") or defn.get("to")})
    if defn is None:
        today = date.today()
        defn = {"dataset": request.args.get("dataset") or "visits", "from": today.replace(day=1).isoformat(), "to": today.isoformat(),
                "group": [], "columns": [], "measures": ["count"], "filters": {}, "limit": 500}
    header = rows = None
    fmt = request.values.get("format")
    if request.method == "POST" or rid:
        header, rows, problems = run_report(db, defn)
        for p in problems:
            flash(p, "error")
        if rows is not None and fmt in ("csv", "print"):
            from .modules import require
            require("bi_builder", "export" if fmt == "csv" else "view")
            audit("export" if fmt == "csv" else "print", "bi_report", rid, f"{defn['dataset']} {defn['from']}..{defn['to']} {len(rows)} rows")
            db.commit()
            if fmt == "csv":
                return _csv("report", header, rows)
            return render_template("bi/print.html", header=header, rows=rows, defn=defn, title=saved["name"] if saved else "Report",
                                   ds_label=DATASETS[defn["dataset"]]["label"])
    datasets = {k: v for k, v in DATASETS.items() if can(v["menu"], "view")}
    return render_template("bi/builder.html", datasets=datasets, defn=defn, header=header, rows=rows, saved=saved,
                           saved_list=_saved_visible(db), may_pii=can("bi_builder", "confidential"), max_rows=MAX_ROWS)


@bp.route("/builder/save", methods=("POST",))
@requires("bi_builder", "create")
def save():
    db = get_db()
    defn = read_definition(request.form)
    name = " ".join((request.form.get("name") or "").split())[:120]
    _sql, _p, _h, problems = build_query(defn, can("bi_builder", "confidential"))
    if not dataset_allowed(defn.get("dataset")):
        problems = ["You don't have access to that dataset's menu."]
    if not name:
        problems.append("Name the report.")
    if problems:
        for p in problems:
            flash(p, "error")
        return redirect(url_for("bi.builder"))
    rid = request.form.get("rid", type=int)
    if rid:
        own = db.execute("SELECT 1 FROM bi_reports WHERE id = ? AND owner_id = ?", (rid, g.user["id"])).fetchone()
        if not own:
            abort(403)
        db.execute("UPDATE bi_reports SET name = ?, dataset = ?, definition_json = ?, shared = ?, updated_at = datetime('now', 'localtime') WHERE id = ?",
                   (name, defn["dataset"], json.dumps(defn), 1 if request.form.get("shared") else 0, rid))
    else:
        rid = db.execute("INSERT INTO bi_reports (name, dataset, definition_json, owner_id, shared) VALUES (?, ?, ?, ?, ?)",
                         (name, defn["dataset"], json.dumps(defn), g.user["id"], 1 if request.form.get("shared") else 0)).lastrowid
    audit("save", "bi_report", rid, name)
    db.commit()
    flash("Report saved.", "success")
    return redirect(url_for("bi.builder", rid=rid))


@bp.route("/builder/<int:rid>/delete", methods=("POST",))
@requires("bi_builder", "edit")
def delete(rid):
    db = get_db()
    if not db.execute("SELECT 1 FROM bi_reports WHERE id = ? AND owner_id = ?", (rid, g.user["id"])).fetchone():
        abort(403)
    db.execute("DELETE FROM bi_reports WHERE id = ?", (rid,))
    audit("delete", "bi_report", rid)
    db.commit()
    flash("Report deleted.", "success")
    return redirect(url_for("bi.builder"))


# ---------------- R-2 MOH statistical return ----------------

def _month_range(period):
    d1 = date.fromisoformat(period + "-01")
    d2 = (d1.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    return d1, min(d2, date.today())


def _pct(n, d):
    return round(n * 100.0 / d, 2) if d else 0.0


def moh_figures(db, period):
    """[(section, [(indicator, value, how it is counted)])] for a month 'YYYY-MM'."""
    from .reports import occupancy_metrics
    d1, d2 = _month_range(period)
    a, b = d1.isoformat(), d2.isoformat()
    occ = occupancy_metrics(db, d1, d2)
    disc = db.execute("""SELECT a.discharge_type, a.admitted_at, a.discharged_at FROM admissions a JOIN patients p ON p.id = a.patient_id
                         WHERE p.deleted = 0 AND a.status = 'Discharged' AND date(a.discharged_at) BETWEEN ? AND ?""", (a, b)).fetchall()
    deaths = [x for x in disc if x["discharge_type"] == "Death"]

    def hours(x):
        try:
            return (datetime.fromisoformat(x["discharged_at"][:19]) - datetime.fromisoformat(x["admitted_at"][:19])).total_seconds() / 3600
        except (TypeError, ValueError):
            return 0
    early = sum(1 for x in deaths if hours(x) < 48)
    late = len(deaths) - early
    q = lambda sql, *p: db.execute(sql, p).fetchone()[0] or 0  # noqa: E731
    op = q("""SELECT COUNT(*) FROM encounters e JOIN patients p ON p.id = e.patient_id WHERE p.deleted = 0 AND e.status != 'Cancelled'
              AND e.encounter_type = 'OP' AND date(e.encounter_at) BETWEEN ? AND ?""", a, b)
    op_new = q("""SELECT COUNT(*) FROM encounters e JOIN patients p ON p.id = e.patient_id WHERE p.deleted = 0 AND e.status != 'Cancelled'
                  AND e.encounter_type = 'OP' AND COALESCE(e.visit_type, '') != 'Follow-up' AND date(e.encounter_at) BETWEEN ? AND ?""", a, b)
    er = q("""SELECT COUNT(*) FROM encounters e JOIN patients p ON p.id = e.patient_id WHERE p.deleted = 0 AND e.status != 'Cancelled'
              AND e.encounter_type = 'ER' AND date(e.encounter_at) BETWEEN ? AND ?""", a, b)
    er_adm = q("""SELECT COUNT(*) FROM encounters e WHERE e.encounter_type = 'ER' AND e.er_disposition = 'Admitted'
                  AND date(e.encounter_at) BETWEEN ? AND ?""", a, b)
    ops = q("""SELECT COUNT(*) FROM ot_cases c WHERE c.surgery_end_at IS NOT NULL AND date(c.surgery_end_at) BETWEEN ? AND ?""", a, b)
    deliv = q("SELECT COUNT(*) FROM ob_deliveries WHERE date(delivered_at) BETWEEN ? AND ?", a, b)
    cs = q("SELECT COUNT(*) FROM ob_deliveries WHERE mode LIKE '%aesarean%' AND date(delivered_at) BETWEEN ? AND ?", a, b)
    live = q("""SELECT COUNT(*) FROM ob_babies x JOIN ob_deliveries d ON d.id = x.delivery_id WHERE x.outcome = 'Live birth'
                AND date(d.delivered_at) BETWEEN ? AND ?""", a, b)
    still = q("""SELECT COUNT(*) FROM ob_babies x JOIN ob_deliveries d ON d.id = x.delivery_id WHERE x.outcome = 'Stillbirth'
                 AND date(d.delivered_at) BETWEEN ? AND ?""", a, b)
    lbw = q("""SELECT COUNT(*) FROM ob_babies x JOIN ob_deliveries d ON d.id = x.delivery_id WHERE x.outcome = 'Live birth'
               AND x.weight_g < 2500 AND date(d.delivered_at) BETWEEN ? AND ?""", a, b)
    lab = q("""SELECT COALESCE(SUM(o.qty), 0) FROM diag_results r JOIN service_orders o ON o.id = r.order_id WHERE r.section = 'Laboratory'
               AND r.status = 'Authorised' AND date(r.authorised_at) BETWEEN ? AND ?""", a, b)
    rad = q("""SELECT COALESCE(SUM(o.qty), 0) FROM diag_results r JOIN service_orders o ON o.id = r.order_id WHERE r.section = 'Radiology'
               AND r.status = 'Authorised' AND date(r.authorised_at) BETWEEN ? AND ?""", a, b)
    n_disc = len(disc)
    return [
        ("Inpatient", [
            ("Beds in service", occ["beds"], "Active beds"),
            ("Bed-days available", occ["avail_days"], "Beds × days in the month (to today)"),
            ("Inpatient days", occ["patient_days"], "Occupied bed-days (bed stays, held / temporary beds excluded)"),
            ("Admissions", occ["admitted"], "Admitted in the month, cancelled excluded"),
            ("Discharges (including deaths)", n_disc, "Discharged in the month"),
            ("Deaths", len(deaths), "Discharge type Death"),
            ("Deaths within 48 hours of admission", early, "Death less than 48 h after admission"),
            ("Deaths after 48 hours", late, "Death 48 h or more after admission"),
            ("Average length of stay (days)", occ["alos"], "Discharged patients' days ÷ discharges"),
            ("Bed occupancy rate %", occ["occupancy"], "Inpatient days ÷ bed-days available × 100"),
            ("Bed turnover rate", round(n_disc / occ["beds"], 2) if occ["beds"] else 0.0, "Discharges ÷ beds"),
            ("Gross death rate %", _pct(len(deaths), n_disc), "Deaths ÷ discharges × 100"),
            ("Net death rate %", _pct(late, n_disc - early), "Deaths after 48 h ÷ (discharges − deaths within 48 h) × 100"),
            ("30-day readmissions", occ["readmissions"], "Discharges followed by another admission within 30 days"),
        ]),
        ("Outpatient and emergency", [
            ("Outpatient visits", op, "OP visits, cancelled excluded"),
            ("New outpatient visits", op_new, "OP visits that are not follow-ups"),
            ("Follow-up outpatient visits", op - op_new, "OP visits of visit type Follow-up"),
            ("Emergency visits", er, "ER visits, cancelled excluded"),
            ("Emergency visits admitted", er_adm, "ER disposition Admitted"),
        ]),
        ("Surgery and maternity", [
            ("Operations", ops, "Theatre cases with the surgery end time in the month"),
            ("Deliveries", deliv, "Deliveries recorded"),
            ("Caesarean sections", cs, "Delivery mode Caesarean"),
            ("Caesarean section rate %", _pct(cs, deliv), "Caesarean sections ÷ deliveries × 100"),
            ("Live births", live, "Babies born alive"),
            ("Stillbirths", still, "Babies stillborn"),
            ("Low birth weight (< 2500 g)", lbw, "Live births under 2500 g"),
        ]),
        ("Diagnostics", [
            ("Laboratory tests", lab, "Authorised laboratory results (quantity)"),
            ("Radiology examinations", rad, "Authorised radiology reports (quantity)"),
        ]),
    ]


def _return(db, rid):
    r = db.execute("""SELECT r.*, pu.full_name AS prepared_name, au.full_name AS approved_name, su.full_name AS submitted_name
                      FROM moh_returns r LEFT JOIN users pu ON pu.id = r.prepared_by LEFT JOIN users au ON au.id = r.approved_by
                      LEFT JOIN users su ON su.id = r.submitted_by WHERE r.id = ?""", (rid,)).fetchone()
    if r is None:
        abort(404)
    return r


@bp.route("/moh")
@requires("bi_moh", "view")
def moh():
    db = get_db()
    rows = db.execute("SELECT * FROM moh_returns ORDER BY period DESC").fetchall()
    return render_template("bi/moh_index.html", rows=rows, this_month=date.today().strftime("%Y-%m"))


@bp.route("/moh/prepare", methods=("POST",))
@requires("bi_moh", "create")
def moh_prepare():
    """Make (or recompute while Draft) the return of a month that has started."""
    db = get_db()
    period = (request.form.get("period") or "").strip()
    try:
        d1 = date.fromisoformat(period + "-01")
    except ValueError:
        flash("Choose the month (YYYY-MM).", "error")
        return redirect(url_for("bi.moh"))
    if d1 > date.today():
        flash("A return can't be prepared for a month that hasn't started.", "error")
        return redirect(url_for("bi.moh"))
    r = db.execute("SELECT * FROM moh_returns WHERE period = ?", (period,)).fetchone()
    if r and r["status"] != "Draft":
        flash("This month's return is already approved: its figures are frozen.", "error")
        return redirect(url_for("bi.moh_view", rid=r["id"]))
    figs = json.dumps(moh_figures(db, period))
    if r:
        db.execute("UPDATE moh_returns SET figures_json = ?, prepared_by = ?, prepared_at = datetime('now', 'localtime') WHERE id = ?",
                   (figs, g.user["id"], r["id"]))
        rid = r["id"]
    else:
        rid = db.execute("INSERT INTO moh_returns (period, figures_json, prepared_by) VALUES (?, ?, ?)", (period, figs, g.user["id"])).lastrowid
    audit("prepare", "moh_return", rid, period)
    db.commit()
    flash("Return prepared from the current data.", "success")
    return redirect(url_for("bi.moh_view", rid=rid))


@bp.route("/moh/<int:rid>")
@requires("bi_moh", "view")
def moh_view(rid):
    db = get_db()
    r = _return(db, rid)
    sections = json.loads(r["figures_json"])
    fmt = request.args.get("format")
    if fmt in ("csv", "print"):
        from .modules import require
        require("bi_moh", "print")
        audit("export" if fmt == "csv" else "print", "moh_return", rid, r["period"])
        db.commit()
        if fmt == "csv":
            return _csv(f"moh-return-{r['period']}", ["Section", "Indicator", "Value", "How it is counted"],
                        [[s, i, v, h] for s, items in sections for i, v, h in items])
        return render_template("bi/moh_print.html", r=r, sections=sections)
    month_closed = (date.fromisoformat(r["period"] + "-01").replace(day=28) + timedelta(days=4)).replace(day=1) <= date.today()
    return render_template("bi/moh_view.html", r=r, sections=sections, month_closed=month_closed)


@bp.route("/moh/<int:rid>/approve", methods=("POST",))
@requires("bi_moh", "approve")
def moh_approve(rid):
    db = get_db()
    r = _return(db, rid)
    nxt = (date.fromisoformat(r["period"] + "-01").replace(day=28) + timedelta(days=4)).replace(day=1)
    if r["status"] != "Draft":
        flash("Only a draft return can be approved.", "error")
    elif nxt > date.today():
        flash("The month isn't over yet: approve the return after it ends.", "error")
    elif r["prepared_by"] == g.user["id"]:
        flash("The return must be approved by someone other than the person who prepared it.", "error")
    else:
        db.execute("UPDATE moh_returns SET status = 'Approved', approved_by = ?, approved_at = datetime('now', 'localtime') WHERE id = ?",
                   (g.user["id"], rid))
        audit("approve", "moh_return", rid, r["period"])
        db.commit()
        flash("Return approved: the figures are frozen.", "success")
    return redirect(url_for("bi.moh_view", rid=rid))


@bp.route("/moh/<int:rid>/submit", methods=("POST",))
@requires("bi_moh", "approve")
def moh_submit(rid):
    db = get_db()
    r = _return(db, rid)
    ref = " ".join((request.form.get("submission_ref") or "").split())[:80]
    if r["status"] != "Approved":
        flash("Approve the return before recording its submission.", "error")
    elif not ref:
        flash("Enter the MOH submission reference.", "error")
    else:
        db.execute("""UPDATE moh_returns SET status = 'Submitted', submission_ref = ?, submitted_by = ?,
                      submitted_at = datetime('now', 'localtime') WHERE id = ?""", (ref, g.user["id"], rid))
        audit("submit", "moh_return", rid, f"{r['period']} {ref}")
        db.commit()
        flash("Submission recorded.", "success")
    return redirect(url_for("bi.moh_view", rid=rid))


def moh_texts():
    """Section, indicator and 'how it is counted' texts of the return (for the Arabic catalogue check): read from the
    source of moh_figures, so the list never drifts from the figures."""
    import ast
    import inspect
    out = set()
    tree = ast.parse(inspect.getsource(moh_figures))
    for node in ast.walk(tree):
        if isinstance(node, ast.Tuple) and node.elts and isinstance(node.elts[0], ast.Constant) and isinstance(node.elts[0].value, str):
            for e in node.elts:
                if isinstance(e, ast.Constant) and isinstance(e.value, str):
                    out.add(e.value)
    return out

