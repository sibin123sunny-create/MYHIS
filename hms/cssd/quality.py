"""CSSD non-conformance and recall workflow (phase 59d-1).

Non-conformance (`cssd_nonconformances`, NC…): a wet pack, damaged packaging, unchanged indicator, failed load,
positive BI, missing / wrong instrument, soiled instrument after cleaning, expired pack issued … Raising one also
opens a Quality incident (category *Sterilization / CSSD*) so the investigation, the corrective / preventive actions
and the closure follow the incidents module (CBAHI CAPA); the CSSD list shows the incident's status.

Recall (`cssd_recalls`, RC…, one per load, + `cssd_recall_notices`): opened when a released load is recalled – a
positive biological indicator (automatic) or by hand (`override`, reason). Every pack of the load is listed: packs
already used become notices (the treating doctor of each patient, plus infection control) that are recorded when given;
packs not used must come back. MOH GDIPC: a positive BI recalls the loads of that sterilizer back to its last negative
BI – they are listed with *Recall these loads too*. Closing (`override`) needs every notice recorded, no recalled pack
still out, and a closure note. Opening a recall raises a non-conformance (and so an incident).

Blueprint `cssdnc` (/cssd/quality, on menu `cssd_process`).
"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..diagnostics import next_no
from ..errors import RuleError
from ..modules import requires
from . import now_str

bp = Blueprint("cssdnc", __name__, url_prefix="/cssd/quality")

NC_KINDS = ["Wet pack", "Torn or damaged packaging", "Indicator not changed", "Failed load", "Positive BI",
            "Missing or wrong instrument", "Soiled after cleaning", "Expired pack issued", "Other"]
INCIDENT_CATEGORY = "Sterilization / CSSD"
NOTICE_KINDS = ["Treating doctor", "Infection control"]


def raise_nc(db, kind, description, immediate_action=None, load_id=None, pack_id=None, copy_id=None, recall_id=None,
             patient_id=None):
    """Record a non-conformance and open its Quality incident; returns (nc id, incident number)."""
    from ..incidents import categories
    category = INCIDENT_CATEGORY if INCIDENT_CATEGORY in categories(db) else "Other"
    encounter = None
    if patient_id:
        e = db.execute("""SELECT id FROM encounters WHERE patient_id = ? AND status = 'Open'
                          ORDER BY encounter_at DESC LIMIT 1""", (patient_id,)).fetchone()
        encounter = e["id"] if e else None
    inc_no = next_no(db, "incidents", "incident_no", "INC")
    iid = db.execute("""INSERT INTO incidents (incident_no, kind, category, occurred_at, location, patient_id, encounter_id,
                                               harm, description, immediate_action, anonymous, reported_by)
                        VALUES (?, ?, ?, ?, 'CSSD', ?, ?, 'No harm', ?, ?, 0, ?)""",
                     (inc_no, "Incident" if patient_id else "Unsafe condition", category, now_str(), patient_id,
                      encounter, f"[CSSD – {kind}] {description}"[:4000], immediate_action, g.user["id"])).lastrowid
    audit("report", "incident", iid, f"{inc_no} CSSD non-conformance – {kind}")
    nc_no = next_no(db, "cssd_nonconformances", "nc_no", "NC")
    nid = db.execute("""INSERT INTO cssd_nonconformances (nc_no, kind, description, immediate_action, load_id, pack_id, copy_id,
                                                         recall_id, patient_id, incident_id, raised_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (nc_no, kind, description, immediate_action, load_id, pack_id, copy_id, recall_id, patient_id, iid,
                      g.user["id"])).lastrowid
    audit("create", "cssd_nonconformance", nid, f"{nc_no} {kind}")
    if copy_id:
        from . import log
        log(db, copy_id, "Non-conformance", pack_id, note=f"{nc_no} · {kind}", user_id=g.user["id"])
    return nid, inc_no


def _doctor_for(db, pack):
    """Whom to tell about a used pack: the surgeon of its surgery, else the visit's doctor."""
    if pack["ot_request_id"]:
        r = db.execute("""SELECT d.full_name FROM ot_requests r JOIN doctors d ON d.id = r.surgeon_id WHERE r.id = ?""",
                       (pack["ot_request_id"],)).fetchone()
        if r:
            return r["full_name"]
    if pack["encounter_id"]:
        r = db.execute("""SELECT d.full_name FROM encounters e JOIN doctors d ON d.id = e.doctor_id WHERE e.id = ?""",
                       (pack["encounter_id"],)).fetchone()
        if r:
            return r["full_name"]
    return None


def open_recall(db, load, reason, source_load_id=None):
    """Recall record for a recalled load: notices for the packs already used, a non-conformance; returns its id."""
    have = db.execute("SELECT id FROM cssd_recalls WHERE load_id = ?", (load["id"],)).fetchone()
    if have:
        return have["id"]
    no = next_no(db, "cssd_recalls", "recall_no", "RC")
    rid = db.execute("""INSERT INTO cssd_recalls (recall_no, load_id, reason, source_load_id, opened_by)
                        VALUES (?, ?, ?, ?, ?)""", (no, load["id"], reason, source_load_id, g.user["id"])).lastrowid
    used = db.execute("SELECT * FROM cssd_packs WHERE load_id = ? AND status = 'Used' AND patient_id IS NOT NULL",
                      (load["id"],)).fetchall()
    for k in used:
        db.execute("""INSERT INTO cssd_recall_notices (recall_id, pack_id, patient_id, kind, notify_whom)
                      VALUES (?, ?, ?, 'Treating doctor', ?)""", (rid, k["id"], k["patient_id"], _doctor_for(db, k)))
    if used:
        db.execute("""INSERT INTO cssd_recall_notices (recall_id, kind, notify_whom)
                      VALUES (?, 'Infection control', 'Infection prevention and control')""", (rid,))
    nid, _ = raise_nc(db, "Positive BI" if "biological indicator" in (reason or "").lower() else "Failed load",
                      f"Load {load['load_no']} recalled: {reason}. Packs already used on patients: {len(used)}.",
                      load_id=load["id"], recall_id=rid)
    db.execute("UPDATE cssd_recalls SET nc_id = ? WHERE id = ?", (nid, rid))
    audit("create", "cssd_recall", rid, f"{no} {load['load_no']}: {reason}")
    return rid


def recall_load(db, load, reason, source_load_id=None):
    """Recall a released load: its packs not yet used are recalled (process rules) and a recall record is opened."""
    from .process import _fail_packs
    db.execute("UPDATE cssd_loads SET status = 'Recalled' WHERE id = ?", (load["id"],))
    _fail_packs(db, load["id"], "Recalled", reason, "Recalled")
    return open_recall(db, load, reason, source_load_id)


def suspect_loads(db, load):
    """Other released loads of the same sterilizer since its last negative BI before this load (MOH GDIPC)."""
    last = db.execute("""SELECT MAX(started_at) FROM cssd_loads WHERE machine_id = ? AND bi_result = 'Negative'
                         AND started_at < ?""", (load["machine_id"], load["started_at"])).fetchone()[0]
    return db.execute("""SELECT l.*, (SELECT COUNT(*) FROM cssd_packs k WHERE k.load_id = l.id) AS packs FROM cssd_loads l
                         WHERE l.machine_id = ? AND l.id != ? AND l.status = 'Released' AND l.started_at > ?
                         ORDER BY l.started_at""", (load["machine_id"], load["id"], last or "")).fetchall()


# ---------------------------------------------------------------- pages

NC_SQL = """SELECT n.*, i.incident_no, i.status AS incident_status, l.load_no, k.pack_no, c.barcode, p.full_name AS patient_name,
                   p.mrn, u.full_name AS raised_name, r.recall_no
            FROM cssd_nonconformances n JOIN incidents i ON i.id = n.incident_id LEFT JOIN cssd_loads l ON l.id = n.load_id
            LEFT JOIN cssd_packs k ON k.id = n.pack_id LEFT JOIN cssd_copies c ON c.id = n.copy_id
            LEFT JOIN patients p ON p.id = n.patient_id LEFT JOIN users u ON u.id = n.raised_by
            LEFT JOIN cssd_recalls r ON r.id = n.recall_id"""


@bp.route("/nonconformances", methods=("GET", "POST"))
@requires("cssd_process", "view")
def nonconformances():
    db = get_db()
    form = request.form
    if request.method == "POST":
        from ..modules import require
        require("cssd_process", "edit")
        from .process import _copy_by_code
        errors = []
        kind = form.get("kind") or ""
        if kind not in NC_KINDS:
            errors.append("Choose the kind of non-conformance.")
        description = " ".join((form.get("description") or "").split())[:2000]
        if len(description) < 10:
            errors.append("Describe the non-conformance (at least a sentence).")
        code = "".join((form.get("code") or "").split()).upper()
        load_no = "".join((form.get("load_no") or "").split()).upper()
        copy = _copy_by_code(db, code) if code else None
        if code and copy is None:
            errors.append(f"No set or pack with barcode {code}.")
        load = db.execute("SELECT * FROM cssd_loads WHERE upper(load_no) = ?", (load_no,)).fetchone() if load_no else None
        if load_no and load is None:
            errors.append(f"No load {load_no}.")
        if errors:
            for m in dict.fromkeys(errors):
                flash(m, "error")
        else:
            pack = db.execute("SELECT * FROM cssd_packs WHERE id = ?", (copy["pack_id"],)).fetchone() if copy and copy["pack_id"] else None
            nid, inc_no = raise_nc(db, kind, description, " ".join((form.get("immediate_action") or "").split())[:1000] or None,
                                   load_id=load["id"] if load else (pack["load_id"] if pack else None),
                                   pack_id=pack["id"] if pack else None, copy_id=copy["id"] if copy else None,
                                   patient_id=pack["patient_id"] if pack and pack["status"] == "Used" else None)
            db.commit()
            nc = db.execute("SELECT nc_no FROM cssd_nonconformances WHERE id = ?", (nid,)).fetchone()[0]
            flash(f"Non-conformance {nc} recorded; incident {inc_no} opened for the investigation and actions.", "success")
            return redirect(url_for("cssdnc.nonconformances"))
    show = request.args.get("show") if request.args.get("show") in ("open", "all") else "open"
    rows = db.execute(f"""{NC_SQL} {"WHERE i.status IN ('Reported', 'Under investigation')" if show == 'open' else ''}
                          ORDER BY n.raised_at DESC LIMIT 300""").fetchall()
    return render_template("cssd/nonconformances.html", rows=rows, show=show, kinds=NC_KINDS, form=form)


@bp.route("/recalls")
@requires("cssd_process", "view")
def recalls():
    db = get_db()
    show = request.args.get("show") if request.args.get("show") in ("open", "all") else "open"
    rows = db.execute(f"""SELECT r.*, l.load_no, m.name AS machine_name,
                                 (SELECT COUNT(*) FROM cssd_recall_notices x WHERE x.recall_id = r.id) AS notices,
                                 (SELECT COUNT(*) FROM cssd_recall_notices x WHERE x.recall_id = r.id AND x.notified_at IS NOT NULL) AS given
                          FROM cssd_recalls r JOIN cssd_loads l ON l.id = r.load_id JOIN cssd_machines m ON m.id = l.machine_id
                          {"WHERE r.status = 'Open'" if show == 'open' else ''} ORDER BY r.opened_at DESC LIMIT 200""").fetchall()
    return render_template("cssd/recalls.html", rows=rows, show=show)


def _recall(db, rid):
    r = db.execute("""SELECT r.*, l.load_no, l.machine_id, l.started_at AS load_started, m.name AS machine_name,
                             u.full_name AS opened_name, c.full_name AS closed_name, n.nc_no, i.incident_no, s.load_no AS source_load_no
                      FROM cssd_recalls r JOIN cssd_loads l ON l.id = r.load_id JOIN cssd_machines m ON m.id = l.machine_id
                      LEFT JOIN users u ON u.id = r.opened_by LEFT JOIN users c ON c.id = r.closed_by
                      LEFT JOIN cssd_nonconformances n ON n.id = r.nc_id LEFT JOIN incidents i ON i.id = n.incident_id
                      LEFT JOIN cssd_loads s ON s.id = r.source_load_id WHERE r.id = ?""", (rid,)).fetchone()
    if r is None:
        abort(404)
    return r


def _outstanding(db, load_id):
    """Recalled packs of the load still out at a location (their set not yet received back)."""
    return db.execute("""SELECT k.*, c.barcode, s.name AS set_name, lo.name AS location_name FROM cssd_packs k
                         JOIN cssd_copies c ON c.id = k.copy_id JOIN cssd_sets s ON s.id = k.set_id
                         LEFT JOIN cssd_locations lo ON lo.id = k.location_id
                         WHERE k.load_id = ? AND k.status = 'Recalled' AND c.pack_id = k.id AND c.status = 'Issued'""",
                      (load_id,)).fetchall()


@bp.route("/recalls/<int:rid>")
@requires("cssd_process", "view")
def recall(rid):
    db = get_db()
    r = _recall(db, rid)
    load = db.execute("SELECT * FROM cssd_loads WHERE id = ?", (r["load_id"],)).fetchone()
    notices = db.execute("""SELECT x.*, k.pack_no, c.barcode, s.name AS set_name, p.full_name AS patient_name, p.mrn,
                                   u.full_name AS notified_name, rq.request_no
                            FROM cssd_recall_notices x LEFT JOIN cssd_packs k ON k.id = x.pack_id
                            LEFT JOIN cssd_copies c ON c.id = k.copy_id LEFT JOIN cssd_sets s ON s.id = k.set_id
                            LEFT JOIN patients p ON p.id = x.patient_id LEFT JOIN users u ON u.id = x.notified_by
                            LEFT JOIN ot_requests rq ON rq.id = k.ot_request_id WHERE x.recall_id = ? ORDER BY x.id""",
                         (rid,)).fetchall()
    packs = db.execute("""SELECT k.*, c.barcode, c.status AS copy_status, s.name AS set_name, lo.name AS location_name
                          FROM cssd_packs k JOIN cssd_copies c ON c.id = k.copy_id JOIN cssd_sets s ON s.id = k.set_id
                          LEFT JOIN cssd_locations lo ON lo.id = k.location_id WHERE k.load_id = ? ORDER BY k.id""",
                       (r["load_id"],)).fetchall()
    return render_template("cssd/recall.html", r=r, notices=notices, packs=packs, outstanding=_outstanding(db, r["load_id"]),
                           suspects=suspect_loads(db, load) if r["status"] == "Open" else [])


@bp.route("/load/<int:lid>/recall", methods=("POST",))
@requires("cssd_process", "override")
def recall_by_hand(lid):
    """Recall a released load found unsafe after release (wrong parameters on review, wet packs …)."""
    db = get_db()
    load = db.execute("SELECT * FROM cssd_loads WHERE id = ?", (lid,)).fetchone()
    if load is None:
        abort(404)
    back = url_for("cssd.load", lid=lid)
    if load["status"] != "Released":
        raise RuleError("Only a released load can be recalled.", back=back)
    reason = " ".join((request.form.get("reason") or "").split())[:300]
    if len(reason) < 5:
        raise RuleError("Give the reason for recalling the load.", back=back)
    rid = recall_load(db, load, reason)
    db.commit()
    flash(f"Load {load['load_no']} recalled: record each notice and get the packs back before closing the recall.", "error")
    return redirect(url_for("cssdnc.recall", rid=rid))


@bp.route("/recalls/<int:rid>/more", methods=("POST",))
@requires("cssd_process", "override")
def recall_more(rid):
    """Recall the other released loads of the sterilizer since its last negative BI."""
    db = get_db()
    r = _recall(db, rid)
    back = url_for("cssdnc.recall", rid=rid)
    if r["status"] != "Open":
        raise RuleError("This recall is closed.", back=back)
    load = db.execute("SELECT * FROM cssd_loads WHERE id = ?", (r["load_id"],)).fetchone()
    chosen = {int(x) for x in request.form.getlist("load_id") if x.isdigit()}
    targets = [x for x in suspect_loads(db, load) if x["id"] in chosen]
    if not targets:
        raise RuleError("Tick the loads to recall.", back=back)
    for x in targets:
        recall_load(db, x, f"Same sterilizer as recalled load {r['load_no']}, since its last negative biological indicator",
                    source_load_id=r["load_id"])
    db.commit()
    flash(f"{len(targets)} more loads recalled.", "error")
    return redirect(url_for("cssdnc.recalls"))


@bp.route("/notice/<int:nid>", methods=("POST",))
@requires("cssd_process", "edit")
def notify(nid):
    db = get_db()
    x = db.execute("SELECT * FROM cssd_recall_notices WHERE id = ?", (nid,)).fetchone()
    if x is None:
        abort(404)
    back = url_for("cssdnc.recall", rid=x["recall_id"])
    if x["notified_at"]:
        raise RuleError("This notice is already recorded.", back=back)
    told = " ".join((request.form.get("notified_to") or "").split())[:100]
    if not told:
        raise RuleError("Enter who was told.", back=back)
    note = " ".join((request.form.get("note") or "").split())[:300] or None
    db.execute("UPDATE cssd_recall_notices SET notified_to = ?, note = ?, notified_at = ?, notified_by = ? WHERE id = ?",
               (told, note, now_str(), g.user["id"], nid))
    audit("cssd_recall_notice", "cssd_recall", x["recall_id"], f"{x['kind']}: {told}")
    db.commit()
    flash("Notice recorded.", "success")
    return redirect(back)


@bp.route("/recalls/<int:rid>/close", methods=("POST",))
@requires("cssd_process", "override")
def close(rid):
    db = get_db()
    r = _recall(db, rid)
    back = url_for("cssdnc.recall", rid=rid)
    if r["status"] != "Open":
        raise RuleError("This recall is already closed.", back=back)
    from . import licence_problem
    problem = licence_problem(db, g.user["id"])
    if problem:
        raise RuleError(problem, back=back)
    waiting = db.execute("SELECT COUNT(*) FROM cssd_recall_notices WHERE recall_id = ? AND notified_at IS NULL",
                         (rid,)).fetchone()[0]
    if waiting:
        raise RuleError(f"Record the {waiting} notices still waiting before closing the recall.", back=back)
    out = _outstanding(db, r["load_id"])
    if out:
        raise RuleError(f"Recalled packs are still out ({', '.join(k['barcode'] for k in out)}): receive them back first.",
                        back=back)
    note = " ".join((request.form.get("close_note") or "").split())[:1000]
    if len(note) < 10:
        raise RuleError("Write the closure note (what was done, outcome for the patients).", back=back)
    db.execute("UPDATE cssd_recalls SET status = 'Closed', close_note = ?, closed_at = ?, closed_by = ? WHERE id = ?",
               (note, now_str(), g.user["id"], rid))
    audit("close", "cssd_recall", rid, note)
    db.commit()
    flash(f"Recall {r['recall_no']} closed.", "success")
    return redirect(back)
