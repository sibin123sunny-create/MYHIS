"""One patient's records at the other facilities of the group (stage E2-3): a notice on the chart, and a read-only page.

The notice only says that something exists and where. The page needs the patient's care team or a reason (8 hours, audited). Nothing on
it can be changed: the database refuses changes to another facility's rows.
"""
import json

from flask import Blueprint, abort, g, redirect, render_template, url_for

from .db import audit, get_db
from .modules import can, requires
from .sites import everywhere, here

bp = Blueprint("groupchart", __name__, url_prefix="/emr/other-facilities")
LIMIT = 200


def elsewhere(db, pid):
    """[{id, name, name_ar, visits, last_visit, admitted, medicines, critical, pregnancy}] for each other facility that knows the patient."""
    if not here():
        return []
    count = {
        "visits": "SELECT COUNT(*) FROM encounters x WHERE x.status != 'Cancelled'",
        "last_visit": "SELECT MAX(x.encounter_at) FROM encounters x WHERE x.status != 'Cancelled'",
        "admitted": "SELECT COUNT(*) FROM admissions x WHERE x.status IN ('Admitted', 'Discharge advised')",
        "medicines": "SELECT COUNT(*) FROM medications x WHERE x.status = 'Active' AND x.deleted = 0",
        "critical": "SELECT COUNT(*) FROM critical_alerts x WHERE x.status != 'Acknowledged'",
        "pregnancy": "SELECT COUNT(*) FROM ob_pregnancies x WHERE x.status = 'Active'",
    }
    with everywhere(db):
        rows = db.execute(f"""SELECT f.id, f.name, f.name_ar,
                                     {', '.join(f"({sql} AND x.patient_id = ? AND x.facility_id = f.id) AS {k}" for k, sql in count.items())}
                              FROM facilities f WHERE f.id != ? ORDER BY f.name""", [pid] * len(count) + [here()]).fetchall()
    return [dict(r) for r in rows if any(r[k] for k in count)]


def may_read(db, pid):
    """The care team here, or a reason given in the last 8 hours."""
    from .frontdesk import broke_glass, in_care_team
    return in_care_team(db, pid, g.user) or broke_glass(db, pid)


def _records(db, pid):
    """Everything shown on the page, newest first, of the other facilities only."""
    def rows(sql):
        return db.execute(f"{sql} LIMIT {LIMIT}", (pid, here())).fetchall()
    with everywhere(db):
        out = {
            "visits": rows("""SELECT e.id, e.encounter_no, e.encounter_type, e.encounter_type_name, e.encounter_at, e.status, e.facility_id,
                                     d.full_name AS doctor_name FROM encounters e JOIN doctors d ON d.id = e.doctor_id
                              WHERE e.patient_id = ? AND e.facility_id != ? AND e.status != 'Cancelled' ORDER BY e.encounter_at DESC"""),
            "diagnoses": rows("""SELECT x.encounter_id, x.code, x.description, x.dx_type, x.certainty FROM encounter_diagnoses x
                                 WHERE x.patient_id = ? AND x.facility_id != ? ORDER BY x.dx_type, x.id"""),
            "medicines": rows("""SELECT m.* FROM medications m WHERE m.patient_id = ? AND m.facility_id != ? AND m.deleted = 0
                                 ORDER BY CASE WHEN m.status = 'Active' THEN 0 ELSE 1 END, m.start_date DESC, m.id DESC"""),
            "results": rows("""SELECT r.id, r.section, r.authorised_at, r.facility_id, o.service_name FROM diag_results r
                               JOIN service_orders o ON o.id = r.order_id
                               WHERE o.patient_id = ? AND r.facility_id != ? AND r.status = 'Authorised' ORDER BY r.authorised_at DESC"""),
            "vals": rows("""SELECT x.* FROM diag_result_values x JOIN diag_results r ON r.id = x.result_id JOIN service_orders o ON o.id = r.order_id
                            WHERE o.patient_id = ? AND r.facility_id != ? AND r.status = 'Authorised' ORDER BY r.authorised_at DESC, x.sort_order, x.id""".replace("LIMIT", "")),
            "notes": rows("""SELECT n.*, u.full_name AS by_name FROM clinical_notes n LEFT JOIN users u ON u.id = n.recorded_by
                             WHERE n.patient_id = ? AND n.facility_id != ? AND n.deleted = 0 AND n.status != 'Pending verification'
                             ORDER BY n.recorded_at DESC"""),
            "summaries": rows("""SELECT s.*, a.discharged_at FROM discharge_summaries s JOIN admissions a ON a.id = s.admission_id
                                 WHERE a.patient_id = ? AND s.facility_id != ? AND s.status = 'Verified' ORDER BY s.verified_at DESC"""),
            "reports": rows("""SELECT r.* FROM clinical_reports r WHERE r.patient_id = ? AND r.facility_id != ? AND r.deleted = 0
                               ORDER BY r.report_date DESC, r.id DESC"""),
        }
        out["names"] = {f["id"]: f for f in db.execute("SELECT id, name, name_ar FROM facilities").fetchall()}
    return out


@bp.route("/<int:pid>")
@requires("emr_patients", "view")
def page(pid):
    from .emr import chart_patient
    db = get_db()
    p = chart_patient(pid)
    if not here():
        abort(404)
    if not may_read(db, pid):
        return redirect(url_for("fo.break_glass", pid=pid, scope="other", next=url_for("groupchart.page", pid=pid)))
    r = _records(db, pid)
    audit("view", "patient_other_facilities", pid)
    db.commit()
    dx, vals = {}, {}
    for d in r["diagnoses"]:
        dx.setdefault(d["encounter_id"], []).append(d)
    for v in r["vals"]:
        vals.setdefault(v["result_id"], []).append(v)
    notes = [{"n": n, "structure": json.loads(n["structure"]), "vals": json.loads(n["vals"] or "{}")} for n in r["notes"]]
    return render_template("emr/other_facilities.html", p=p, r=r, dx=dx, vals=vals, notes=notes, limit=LIMIT,
                           show_conf=can("emr_patients", "confidential"))


def register(app):
    app.register_blueprint(bp)

    @app.context_processor
    def helpers():
        def other_facilities(pid):
            return elsewhere(get_db(), pid)
        return {"other_facilities": other_facilities}
