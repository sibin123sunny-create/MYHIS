"""Sample rejection statistics (menu `lab_rejections`, view / print): routes on the `lab` blueprint.

The base is the samples *collected* in the period (as in the Sample Log), optionally of one sample type, collector or
visit type; a sample counts as rejected when its status is Rejected (its recollection is a new sample, counted on its
own). Rates are rejected / collected. The reason filter narrows the rejections only, so its rate is "rejected for
this reason / collected".
"""
import csv
import io
from datetime import date, timedelta

from flask import Response, render_template, request

from .db import audit, get_db
from .security import csv_writer as safe_csv_writer
from .lab import SAMPLE_SQL, bp
from .modules import requires

STAGES = ["Acceptance", "Result entry"]
VISIT = "CASE WHEN e.encounter_type = 'IP' THEN 'Inpatient' WHEN e.encounter_type = 'ER' THEN 'Emergency' ELSE 'Outpatient' END"


def _filters(args):
    today = date.today()
    try:
        dfrom = date.fromisoformat(args.get("from") or "")
    except ValueError:
        dfrom = today.replace(day=1)
    try:
        dto = date.fromisoformat(args.get("to") or "")
    except ValueError:
        dto = today
    if dto < dfrom:
        dfrom, dto = dto, dfrom
    return {"from": dfrom, "to": dto, "reason": args.get("reason", ""), "sample_type": args.get("sample_type", ""),
            "collector": args.get("collector", type=int), "visit": args.get("visit", ""), "stage": args.get("stage", "")}


def _base(f):
    """WHERE for the samples collected in the period (sample type / collector / visit filters)."""
    where = ["p.deleted = 0", "date(s.collected_at) BETWEEN ? AND ?"]
    params = [f["from"].isoformat(), f["to"].isoformat()]
    if f["sample_type"]:
        where.append("s.sample_type = ?"); params.append(f["sample_type"])
    if f["collector"]:
        where.append("s.collected_by = ?"); params.append(f["collector"])
    if f["visit"]:
        where.append(f"{VISIT} = ?"); params.append(f["visit"])
    return " AND ".join(where), params


def _rej(f):
    """Condition for a counted rejection (reason / stage filters), with its params."""
    cond, params = ["s.status = 'Rejected'"], []
    if f["reason"]:
        cond.append("COALESCE(s.reject_code, 'Other') = ?"); params.append(f["reason"])
    if f["stage"]:
        cond.append("COALESCE(s.rejected_stage, 'Acceptance') = ?"); params.append(f["stage"])
    return " AND ".join(cond), params


FROM = """FROM lab_samples s JOIN patients p ON p.id = s.patient_id LEFT JOIN encounters e ON e.id = s.encounter_id
          LEFT JOIN users cu ON cu.id = s.collected_by"""


def statistics(db, f):
    where, params = _base(f)
    rej, rparams = _rej(f)

    def grouped(key, label_sql, order="rejected DESC, collected DESC, label", also=""):  # also: what the label comes from
        rows = db.execute(f"""SELECT {label_sql} AS label, {key} AS k, COUNT(*) AS collected,
                                     SUM(CASE WHEN {rej} THEN 1 ELSE 0 END) AS rejected
                              {FROM} WHERE {where} GROUP BY {key}{also} ORDER BY {order}""", [*rparams, *params]).fetchall()
        return [dict(r, rate=_rate(r["rejected"], r["collected"])) for r in rows]

    total = db.execute(f"""SELECT COUNT(*) AS collected, SUM(CASE WHEN {rej} THEN 1 ELSE 0 END) AS rejected
                           {FROM} WHERE {where}""", [*rparams, *params]).fetchone()
    collected, rejected = total["collected"], total["rejected"] or 0
    reasons = db.execute(f"""SELECT COALESCE(s.reject_code, 'Other') AS label, COUNT(*) AS rejected {FROM}
                             WHERE {where} AND {rej} GROUP BY label ORDER BY rejected DESC, label""",
                         [*params, *rparams]).fetchall()
    stages = db.execute(f"""SELECT COALESCE(s.rejected_stage, 'Acceptance') AS label, COUNT(*) AS rejected {FROM}
                            WHERE {where} AND {rej} GROUP BY label ORDER BY rejected DESC""", [*params, *rparams]).fetchall()
    days = (f["to"] - f["from"]).days + 1
    period = "substr(s.collected_at, 1, 7)" if days > 62 else "date(s.collected_at)"
    trend = grouped(period, period, order="label")
    return {
        "collected": collected, "rejected": rejected, "rate": _rate(rejected, collected),
        "reasons": [dict(r, share=_rate(r["rejected"], rejected)) for r in reasons],
        "stages": [dict(r, share=_rate(r["rejected"], rejected)) for r in stages],
        "types": grouped("s.sample_type", "COALESCE(s.sample_type, 'Unspecified')"),
        "collectors": grouped("s.collected_by", "COALESCE(cu.full_name, '—')", also=", cu.id"),
        "visits": grouped(VISIT, VISIT),
        "trend": trend, "monthly": days > 62,
        "list": db.execute(f"""{SAMPLE_SQL} WHERE {where} AND {rej}
                               ORDER BY s.rejected_at DESC, s.id DESC LIMIT 1000""", [*params, *rparams]).fetchall(),
    }


def _rate(n, d):
    return round(100.0 * (n or 0) / d, 1) if d else 0.0


def _choices(db):
    from .fields import lookups
    reasons = list(lookups()["sample_reject_reason"])
    for r in db.execute("SELECT DISTINCT reject_code FROM lab_samples WHERE reject_code IS NOT NULL ORDER BY 1"):
        if r[0] not in reasons:
            reasons.append(r[0])
    return {"reasons": reasons, "stages": STAGES, "visits": ["Outpatient", "Inpatient", "Emergency"],
            "types": [r[0] for r in db.execute("SELECT DISTINCT sample_type FROM lab_samples WHERE sample_type IS NOT NULL ORDER BY 1")],
            "collectors": db.execute("""SELECT DISTINCT u.id, u.full_name FROM lab_samples s JOIN users u ON u.id = s.collected_by
                                        ORDER BY u.full_name""").fetchall()}


@bp.route("/rejections")
@requires("lab_rejections", "view")
def rejections():
    db = get_db()
    f = _filters(request.args)
    st = statistics(db, f)
    if request.args.get("format") == "csv":
        return _csv(st, f)
    return render_template("diag/lab_rejections.html", f=f, st=st, **_choices(db), query=request.args.to_dict())


@bp.route("/rejections/print")
@requires("lab_rejections", "print")
def rejections_print():
    db = get_db()
    f = _filters(request.args)
    audit("print_rejections", "lab_sample")
    db.commit()
    return render_template("diag/lab_rejections_print.html", f=f, st=statistics(db, f), **_choices(db))


def _csv(st, f):
    out = io.StringIO()
    w = safe_csv_writer(out)
    w.writerow(["Sample", "Collected", "Patient", "MRN", "Visit", "Sample type", "Collected by", "Reason", "Stage",
                "Rejected at", "Rejected by", "Recollected as"])
    for s in st["list"]:
        w.writerow([s["sample_no"], s["collected_at"], s["patient_name"], s["mrn"], s["encounter_no"] or "",
                    s["sample_type"] or "", s["collected_by_name"] or "", s["reject_reason"] or "",
                    s["rejected_stage"] or "Acceptance", s["rejected_at"] or "", s["rejected_by_name"] or "",
                    s["recollected_no"] or ""])
    name = f"sample-rejections-{f['from']}-{f['to']}.csv"
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename={name}"})
