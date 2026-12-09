"""Discharge summary (IPD phase 2): written by the doctor from the IP chart, required to discharge.

Advising discharge opens a draft (`ensure_draft`) with sections copied from the chart: diagnoses, reason for
admission, procedures, key authorised results, last vitals and the medicines on discharge. The copies are text in
`discharge_summaries`, so later chart changes don't alter the summary; *Refresh from chart* copies them again while
it is a draft. The doctor completes it and verifies it (`emr_patients:verify`); ADT's *Discharge* needs a verified
summary. A verified summary can be reopened with a reason until the patient is discharged. Printed A4 (audited).
"""
from flask import abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..modules import can, requires
from . import CURRENT, get_admission, ipemr, now, stay_days

SECTIONS = [  # field, label, required to verify, pre-filled from the chart
    ("diagnoses", "Diagnoses", True, True),
    ("presenting", "Reason for admission / presenting complaints", True, True),
    ("course", "Course in hospital", True, False),
    ("procedures", "Procedures", False, True),
    ("investigations", "Key investigations", False, True),
    ("condition", "Condition at discharge", True, True),
    ("medications", "Medicines on discharge", False, True),
    ("advice", "Advice (diet, activity, warning signs)", False, False),
    ("follow_up", "Follow-up", True, False),
]
DIAG_SECTIONS = ("Laboratory", "Radiology", "Cardiology")


def get_summary(db, aid):
    return db.execute("""SELECT s.*, u.full_name AS prepared_name, v.full_name AS verified_name, w.full_name AS updated_name
                         FROM discharge_summaries s LEFT JOIN users u ON u.id = s.prepared_by
                         LEFT JOIN users v ON v.id = s.verified_by LEFT JOIN users w ON w.id = s.updated_by
                         WHERE s.admission_id = ?""", (aid,)).fetchone()


def summary_status(db, aids):
    """{admission id: 'Draft' | 'Verified'}."""
    if not aids:
        return {}
    return {r[0]: r[1] for r in db.execute(
        f"SELECT admission_id, status FROM discharge_summaries WHERE admission_id IN ({','.join('?' * len(aids))})",
        list(aids))}


def _lines(rows):
    return "\n".join(rows) or None


def from_chart(db, a):
    """The pre-filled sections, as text, from the admission's chart now."""
    eid = a["encounter_id"]
    dx = db.execute("""SELECT * FROM encounter_diagnoses WHERE encounter_id = ?
                       ORDER BY dx_type != 'Primary', sort_order, id""", (eid,)).fetchall()
    diagnoses = _lines([f"{d['dx_type']}: {d['code']} {d['description']} ({d['certainty']})"
                        + (f" – {d['remark']}" if d["remark"] else "") for d in dx])
    if not diagnoses and a["reason"]:
        diagnoses = f"Provisional: {a['reason']}"
    req = db.execute("SELECT reason, notes, encounter_id FROM admission_requests WHERE id = ?", (a["request_id"],)).fetchone() \
        if a["request_id"] else None
    encs = [eid] + ([req["encounter_id"]] if req and req["encounter_id"] else [])
    cc = db.execute(f"""SELECT name, duration, duration_unit FROM encounter_complaints
                        WHERE encounter_id IN ({','.join('?' * len(encs))}) ORDER BY encounter_id, sort_order, id""",
                    encs).fetchall()
    presenting = [f"{a['admission_type']} admission: {a['reason'] or (req['reason'] if req else '') or '—'}"]
    if cc:
        presenting.append("Complaints: " + ", ".join(c["name"] + (f" ({c['duration']} {(c['duration_unit'] or '').lower()})" if c["duration"] else "") for c in cc))
    orders = db.execute("""SELECT service_name, category_name, ordered_at FROM service_orders
                           WHERE encounter_id = ? AND status != 'Cancelled' ORDER BY ordered_at, id""", (eid,)).fetchall()
    procedures = _lines([f"{o['ordered_at'][:10]} {o['service_name']} ({o['category_name']})"
                         for o in orders if o["category_name"] not in DIAG_SECTIONS])
    results = []
    for r in db.execute("""SELECT r.*, o.service_name FROM diag_results r JOIN service_orders o ON o.id = r.order_id
                           WHERE o.encounter_id = ? AND r.status = 'Authorised' ORDER BY r.authorised_at, r.id""", (eid,)):
        vals = db.execute("SELECT * FROM diag_result_values WHERE result_id = ? ORDER BY sort_order, id", (r["id"],)).fetchall()
        flagged = [f"{v['name']} {v['value']}{(' ' + v['unit']) if v['unit'] else ''} {v['flag']}" for v in vals if v["flag"]]
        if vals:
            text = ", ".join(flagged) if flagged else "within normal limits"
        else:
            text = r["impression"] or r["findings"] or "reported"
        results.append(f"{r['authorised_at'][:10]} {r['service_name']}: {text}")
    from ..nursing import latest_vitals
    v = latest_vitals(db, [eid]).get(eid)
    condition = None
    if v:
        items = ", ".join(f"{i['short']} {i['value']}{(' ' + i['unit']) if i.get('unit') else ''}"
                          for i in v["shown"] if i["code"] != "height_cm")
        condition = f"Last vitals ({v['recorded_at'][:16]}): {items}"
    meds = db.execute("""SELECT * FROM medications WHERE encounter_id = ? AND deleted = 0 AND status = 'Active'
                         ORDER BY created_at, id""", (eid,)).fetchall()
    medications = _lines([" ".join(x for x in (m["drug"], m["dose"], m["route"], m["frequency"],
                                                f"for {m['duration']}" if m["duration"] else None,
                                                f"– {m['instructions']}" if m["instructions"] else None) if x)
                          for m in meds])
    return {"diagnoses": diagnoses, "presenting": "\n".join(presenting), "procedures": procedures,
            "investigations": _lines(results), "condition": condition, "medications": medications}


def ensure_draft(db, a):
    """The admission's summary, opening a pre-filled draft when there is none (on discharge advice)."""
    s = get_summary(db, a["id"])
    if s is None:
        pre = from_chart(db, a)
        cols = ["admission_id", "prepared_by", "prepared_at", *pre]
        db.execute(f"INSERT INTO discharge_summaries ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                   [a["id"], g.user["id"], now(), *pre.values()])
        audit("create", "discharge_summary", a["id"])
        s = get_summary(db, a["id"])
    return s


def verified(db, aid):
    s = get_summary(db, aid)
    return s is not None and s["status"] == "Verified"


def _open(aid):
    from ..emr import chart_patient
    a = get_admission(aid)
    chart_patient(a["patient_id"])
    return a


@ipemr.route("/admission/<int:aid>/discharge-summary")
@requires("emr_patients", "view")
def summary(aid):
    db = get_db()
    a = _open(aid)
    s = get_summary(db, aid)
    editable = s is not None and s["status"] == "Draft" and a["status"] in CURRENT and can("emr_patients", "consult")
    return render_template("ip/discharge_summary.html", a=a, s=s, sections=SECTIONS, editable=editable,
                           days=stay_days, can_start=a["status"] in CURRENT and can("emr_patients", "consult"),
                           chart_url=url_for("emr.chart", pid=a["patient_id"], eid=a["encounter_id"]))


@ipemr.route("/admission/<int:aid>/discharge-summary", methods=("POST",))
@requires("emr_patients", "consult")
def summary_save(aid):
    db = get_db()
    a = _open(aid)
    back = url_for("ipemr.summary", aid=aid)
    action = request.form.get("action", "save")
    if a["status"] not in CURRENT:
        raise RuleError("The patient is no longer admitted: the summary can't be changed.", back=back)
    if action == "start":
        ensure_draft(db, a)
        db.commit()
        flash("Discharge summary started from the chart.", "success")
        return redirect(back)
    s = get_summary(db, aid)
    if s is None:
        raise RuleError("Start the discharge summary first.", back=back)
    if action == "reopen":
        if not can("emr_patients", "verify"):
            abort(403)
        reason = request.form.get("reason", "").strip()[:300]
        if s["status"] != "Verified":
            raise RuleError("The summary is not verified.", back=back)
        if not reason:
            raise RuleError("Enter why the verified summary is reopened.", back=back)
        db.execute("""UPDATE discharge_summaries SET status = 'Draft', verified_by = NULL, verified_at = NULL,
                      reopen_reason = ? WHERE id = ?""", (reason, s["id"]))
        audit("reopen", "discharge_summary", aid)
        db.commit()
        flash("Summary reopened for changes; verify it again before discharge.", "success")
        return redirect(back)
    if s["status"] != "Draft":
        raise RuleError("The summary is verified: reopen it to make changes.", back=back)
    if action == "refresh":
        pre = from_chart(db, a)
        db.execute(f"""UPDATE discharge_summaries SET {', '.join(f'{k} = ?' for k in pre)}, updated_by = ?, updated_at = ?
                       WHERE id = ?""", [*pre.values(), g.user["id"], now(), s["id"]])
        audit("refresh", "discharge_summary", aid)
        db.commit()
        flash("Diagnoses, reason, procedures, investigations, condition and medicines copied again from the chart.", "success")
        return redirect(back)
    f = request.form
    vals = {k: (f.get(k) or "").strip()[:4000] or None for k, *_ in SECTIONS}
    fdate = (f.get("follow_up_date") or "").strip()[:10] or None
    db.execute(f"""UPDATE discharge_summaries SET {', '.join(f'{k} = ?' for k in vals)}, follow_up_date = ?,
                   updated_by = ?, updated_at = ? WHERE id = ?""", [*vals.values(), fdate, g.user["id"], now(), s["id"]])
    if action == "verify":
        if not can("emr_patients", "verify"):
            db.commit()
            flash("Saved. Verifying needs the EMR verify privilege.", "error")
            return redirect(back)
        missing = [label for k, label, req, _ in SECTIONS if req and not vals[k]]
        if missing:
            db.commit()
            raise RuleError(f"Saved, but to verify fill in: {', '.join(missing)}.", back=back)
        db.execute("UPDATE discharge_summaries SET status = 'Verified', verified_by = ?, verified_at = ? WHERE id = ?",
                   (g.user["id"], now(), s["id"]))
        audit("verify", "discharge_summary", aid)
        db.commit()
        flash("Discharge summary verified: ADT can discharge once billing is cleared.", "success")
        return redirect(back)
    audit("update", "discharge_summary", aid)
    db.commit()
    flash("Discharge summary saved (draft).", "success")
    return redirect(back)


@ipemr.route("/admission/<int:aid>/discharge-summary/print")
@requires("emr_patients", "print")
def summary_print(aid):
    db = get_db()
    a = _open(aid)
    s = get_summary(db, aid)
    if s is None:
        abort(404)
    audit("print_discharge_summary", "admission", aid)
    db.commit()
    return render_template("ip/discharge_summary_print.html", a=a, s=s, sections=SECTIONS, days=stay_days,
                           printed_at=now())
