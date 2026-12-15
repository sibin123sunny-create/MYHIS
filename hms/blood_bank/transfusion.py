"""Nursing → Blood Transfusion (phase 58c-2): the bedside check, transfusion monitoring and reaction reporting.

- Bedside check (CBAHI / JCI two-person independent check): scan the patient's wristband (MRN, as on the band's
  Code 128) and the unit's bag label (`=DIN00` or the DIN), confirm the product, and name a second nurse (another
  active user). A wrong patient or wrong unit is refused and logged (`bb_bedside_logs`); every check is logged.
- Start: after a passed check, not recalled, within `bb_settings.completion_hours` of issue; pre-transfusion vitals
  required. Vitals at 15 minutes and during; end with post vitals and the volume given (the unit becomes Transfused;
  `over_time` when it ended after the completion window).
- Reaction: stop the transfusion, type / severity / symptoms / actions → `bb_reactions` (Open) for the blood bank to
  investigate (`bbissue.reaction`). Severe and life-threatening reactions are also reported as incidents.

Blueprint `bbtx` (/nursing/transfusion, menu `nursing_transfusion` view / edit; granted on upgrade to MAR nurses).
"""
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..modules import require, requires
from . import (
    REACTION_SEVERITIES, REACTION_TYPES, VITAL_STAGES, bb_setting, din_display, donor_group_text, iso7064_check,
    now_str,
)

bp = Blueprint("bbtx", __name__, url_prefix="/nursing/transfusion")

ISSUE_SQL = """SELECT i.*, u.din, u.product_code, u.product_name, u.abo_group, u.rh_d, u.expires_at, u.volume_ml AS unit_ml,
                      u.untested, u.recall_at, u.recall_reason, u.status AS unit_status, p.full_name AS patient_name, p.mrn,
                      p.gender, p.date_of_birth, q.request_no, cu.full_name AS checked_name, su.full_name AS second_name
               FROM bb_issues i JOIN bb_units u ON u.id = i.unit_id JOIN patients p ON p.id = i.patient_id
               JOIN bb_requests q ON q.id = i.request_id LEFT JOIN users cu ON cu.id = i.checked_by
               LEFT JOIN users su ON su.id = i.second_checker_id"""


def get_issue(db, iid):
    i = db.execute(f"{ISSUE_SQL} WHERE i.id = ?", (iid,)).fetchone()
    if i is None:
        abort(404)
    return i


def deadline(db, i):
    hours = bb_setting(db, "completion_hours") or 4
    return (datetime.strptime(i["issued_at"][:19], "%Y-%m-%d %H:%M:%S") + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def scanned_din(raw):
    """DIN from a scanned bag label (`=DIN00` / `=DIN`) or typed text (spaces and the check character ignored)."""
    t = "".join((raw or "").split()).upper().lstrip("=")
    return t[:13]


def read_vitals(f, back, required=True):
    vals = {}
    spec = (("temperature", float, 30, 45), ("pulse", int, 20, 250), ("bp_systolic", int, 40, 300),
            ("bp_diastolic", int, 20, 200), ("resp_rate", int, 4, 80), ("spo2", int, 40, 100))
    for name, kind, lo, hi in spec:
        raw = (f.get(name) or "").strip()
        if not raw:
            vals[name] = None
            continue
        try:
            v = kind(raw)
        except ValueError:
            raise RuleError("Enter the vital signs as numbers.", back=back)
        if not lo <= v <= hi:
            raise RuleError("A vital sign is out of the possible range.", back=back)
        vals[name] = v
    if required and None in (vals["temperature"], vals["pulse"], vals["bp_systolic"], vals["bp_diastolic"]):
        raise RuleError("Enter at least temperature, pulse and blood pressure.", back=back)
    return vals


def save_vitals(db, iid, stage, vals):
    db.execute("""INSERT INTO bb_transfusion_vitals (issue_id, stage, temperature, pulse, bp_systolic, bp_diastolic,
                                                     resp_rate, spo2, recorded_by)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (iid, stage, vals["temperature"], vals["pulse"], vals["bp_systolic"], vals["bp_diastolic"],
                vals["resp_rate"], vals["spo2"], g.user["id"]))


@bp.route("/")
@requires("nursing_transfusion", "view")
def index():
    db = get_db()
    rows = db.execute(f"""{ISSUE_SQL} WHERE i.status IN ('Issued', 'In progress')
                          OR (i.status IN ('Completed', 'Stopped') AND date(COALESCE(i.ended_at, i.issued_at)) = date('now', 'localtime'))
                          ORDER BY CASE i.status WHEN 'In progress' THEN 0 WHEN 'Issued' THEN 1 ELSE 2 END, i.issued_at""").fetchall()
    return render_template("blood_bank/tx_list.html", rows=rows, din_display=din_display, now=now_str(),
                           deadline=lambda i: deadline(db, i))


@bp.route("/<int:iid>")
@requires("nursing_transfusion", "view")
def view(iid):
    db = get_db()
    i = get_issue(db, iid)
    vitals = db.execute("""SELECT v.*, u.full_name AS recorded_name FROM bb_transfusion_vitals v
                           LEFT JOIN users u ON u.id = v.recorded_by WHERE v.issue_id = ? ORDER BY v.recorded_at, v.id""",
                        (iid,)).fetchall()
    reactions = db.execute("SELECT * FROM bb_reactions WHERE issue_id = ? ORDER BY id", (iid,)).fetchall()
    nurses = db.execute("""SELECT id, full_name FROM users WHERE active = 1 AND id != ? AND username IS NOT NULL
                           ORDER BY full_name""", (g.user["id"],)).fetchall()
    return render_template("blood_bank/tx_view.html", i=i, vitals=vitals, reactions=reactions, nurses=nurses,
                           din_text=din_display(i["din"]), check=iso7064_check(i["din"]), deadline=deadline(db, i),
                           now=now_str(), stages=VITAL_STAGES, types=REACTION_TYPES, severities=REACTION_SEVERITIES,
                           donor_group_text=donor_group_text)


def _log(db, iid, mrn, unit, result):
    db.execute("""INSERT INTO bb_bedside_logs (issue_id, user_id, scanned_mrn, scanned_unit, result)
                  VALUES (?, ?, ?, ?, ?)""", (iid, g.user["id"], mrn[:40], unit[:40], result))


@bp.route("/<int:iid>/check", methods=("POST",))
@requires("nursing_transfusion", "edit")
def check(iid):
    db = get_db()
    i = get_issue(db, iid)
    back = url_for("bbtx.view", iid=iid)
    if i["status"] != "Issued":
        raise RuleError("The bedside check is done before the transfusion starts.", back=back)
    f = request.form
    mrn = "".join((f.get("scan_mrn") or "").split()).upper()
    unit = scanned_din(f.get("scan_unit"))
    if not mrn or not unit:
        raise RuleError("Scan the patient's wristband and the blood bag label.", back=back)
    if mrn != (i["mrn"] or "").upper():
        _log(db, iid, mrn, unit, "Wrong patient")
        audit("bedside_block", "bb_issue", iid, f"wristband {mrn}")
        db.commit()
        raise RuleError(f"WRONG PATIENT: the wristband ({mrn}) is not {i['mrn']}. Do not transfuse; the event is logged.",
                        back=back)
    if unit != i["din"] or (f.get("product_code") or "").upper() != i["product_code"]:
        _log(db, iid, mrn, unit, "Wrong unit")
        audit("bedside_block", "bb_issue", iid, f"unit {unit}")
        db.commit()
        raise RuleError("WRONG UNIT: the bag scanned is not the unit issued for this patient. Do not transfuse; the "
                        "event is logged.", back=back)
    second = db.execute("SELECT id FROM users WHERE id = ? AND active = 1", (f.get("second_checker_id", type=int),)).fetchone()
    if second is None or second["id"] == g.user["id"]:
        raise RuleError("Choose the second nurse who checks with you (not yourself).", back=back)
    for k, label in (("chk_identity", "patient identity"), ("chk_group", "blood group and compatibility"),
                     ("chk_expiry", "expiry and bag condition")):
        if f.get(k) != "1":
            raise RuleError(f"Confirm the {label} check.", back=back)
    _log(db, iid, mrn, unit, "OK")
    db.execute("UPDATE bb_issues SET checked_at = ?, checked_by = ?, second_checker_id = ? WHERE id = ?",
               (now_str(), g.user["id"], second["id"], iid))
    audit("bedside_check", "bb_issue", iid)
    db.commit()
    flash("Bedside check passed.", "success")
    return redirect(back)


@bp.route("/<int:iid>/start", methods=("POST",))
@requires("nursing_transfusion", "edit")
def start(iid):
    db = get_db()
    i = get_issue(db, iid)
    back = url_for("bbtx.view", iid=iid)
    if i["status"] != "Issued":
        raise RuleError("This transfusion has already started or ended.", back=back)
    if not i["checked_at"]:
        raise RuleError("Do the bedside check first.", back=back)
    if i["recall_at"]:
        raise RuleError(f"The unit is recalled: {i['recall_reason']}. Return it to the blood bank.", back=back)
    if now_str() > deadline(db, i) or i["expires_at"] < now_str():
        raise RuleError("Too late to start: return the unit to the blood bank.", back=back)
    save_vitals(db, iid, "Pre", read_vitals(request.form, back))
    db.execute("UPDATE bb_issues SET status = 'In progress', started_at = ?, started_by = ? WHERE id = ?",
               (now_str(), g.user["id"], iid))
    audit("transfusion_start", "bb_issue", iid)
    db.commit()
    flash("Transfusion started. Record the vital signs at 15 minutes.", "success")
    return redirect(back)


@bp.route("/<int:iid>/vitals", methods=("POST",))
@requires("nursing_transfusion", "edit")
def vitals(iid):
    db = get_db()
    i = get_issue(db, iid)
    back = url_for("bbtx.view", iid=iid)
    if i["status"] != "In progress":
        raise RuleError("Vital signs are recorded while the transfusion runs.", back=back)
    stage = request.form.get("stage") if request.form.get("stage") in ("15 min", "During") else "During"
    save_vitals(db, iid, stage, read_vitals(request.form, back))
    audit("transfusion_vitals", "bb_issue", iid, stage)
    db.commit()
    flash("Vital signs recorded.", "success")
    return redirect(back)


@bp.route("/<int:iid>/end", methods=("POST",))
@requires("nursing_transfusion", "edit")
def end(iid):
    db = get_db()
    i = get_issue(db, iid)
    back = url_for("bbtx.view", iid=iid)
    if i["status"] != "In progress":
        raise RuleError("Only a running transfusion can be ended.", back=back)
    volume = request.form.get("volume_ml", type=int)
    if volume is None or not 1 <= volume <= 1000:
        raise RuleError("Enter the volume given (mL).", back=back)
    save_vitals(db, iid, "Post", read_vitals(request.form, back))
    over = 1 if now_str() > deadline(db, i) else 0
    db.execute("""UPDATE bb_issues SET status = 'Completed', ended_at = ?, ended_by = ?, volume_ml = ?, over_time = ?
                  WHERE id = ?""", (now_str(), g.user["id"], volume, over, iid))
    db.execute("UPDATE bb_units SET status = 'Transfused' WHERE id = ? AND status = 'Issued'", (i["unit_id"],))
    audit("transfusion_end", "bb_issue", iid, f"{volume} mL" + (" over time" if over else ""))
    db.commit()
    flash("Transfusion completed." + (" It ran past the completion time limit." if over else ""),
          "success" if not over else "error")
    return redirect(back)


@bp.route("/<int:iid>/reaction", methods=("POST",))
@requires("nursing_transfusion", "edit")
def reaction(iid):
    db = get_db()
    i = get_issue(db, iid)
    back = url_for("bbtx.view", iid=iid)
    if i["status"] not in ("In progress", "Completed"):
        raise RuleError("A reaction is reported once the transfusion has started.", back=back)
    f = request.form
    rtype, severity = f.get("reaction_type") or "", f.get("severity") or ""
    symptoms = " ".join((f.get("symptoms") or "").split())[:500]
    actions = " ".join((f.get("actions") or "").split())[:500] or None
    if rtype not in REACTION_TYPES or severity not in REACTION_SEVERITIES:
        raise RuleError("Choose the reaction type and severity.", back=back)
    if not symptoms:
        raise RuleError("Describe the signs and symptoms.", back=back)
    vals = read_vitals(f, back, required=False)
    if any(v is not None for v in vals.values()):
        save_vitals(db, iid, "During", vals)
    rid = db.execute("""INSERT INTO bb_reactions (issue_id, patient_id, reaction_type, severity, symptoms, actions, reported_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (iid, i["patient_id"], rtype, severity, symptoms, actions, g.user["id"])).lastrowid
    if i["status"] == "In progress":
        volume = f.get("volume_ml", type=int)
        db.execute("""UPDATE bb_issues SET status = 'Stopped', ended_at = ?, ended_by = ?, volume_ml = ? WHERE id = ?""",
                   (now_str(), g.user["id"], volume if volume and 0 < volume <= 1000 else None, iid))
        db.execute("UPDATE bb_units SET status = 'Transfused' WHERE id = ? AND status = 'Issued'", (i["unit_id"],))
    if severity in ("Severe", "Life-threatening"):
        report_incident(db, i, rtype, severity, symptoms)
    audit("transfusion_reaction", "bb_issue", iid, f"{rtype} ({severity})")
    db.commit()
    flash("Reaction reported to the blood bank. Keep the bag and giving set; send the post-reaction samples.", "error")
    return redirect(back)


def report_incident(db, i, rtype, severity, symptoms):
    """A severe or life-threatening transfusion reaction is also reported as an incident (Quality & Safety, category
    Blood / transfusion, sentinel with an RCA due in 45 days), by the reporting nurse."""
    from datetime import date
    from ..diagnostics import next_no
    from ..incidents import RCA_DAYS
    iid = db.execute("""INSERT INTO incidents (incident_no, kind, category, occurred_at, location, patient_id, encounter_id,
                                               harm, description, immediate_action, reported_by, sentinel, rca_due)
                        VALUES (?, 'Incident', 'Blood / transfusion', ?, 'Bedside – blood transfusion', ?, ?, 'Severe', ?,
                                'Transfusion stopped; reported to the blood bank', ?, 1, ?)""",
                     (next_no(db, "incidents", "incident_no", "INC"), now_str(), i["patient_id"], i["encounter_id"],
                      f"Transfusion reaction ({rtype}, {severity}): unit {din_display(i['din'])} {i['product_code']}, "
                      f"issue {i['issue_no']}. {symptoms}", g.user["id"],
                      (date.today() + timedelta(days=RCA_DAYS)).isoformat())).lastrowid
    audit("report", "incident", iid, f"Transfusion reaction {severity}")
