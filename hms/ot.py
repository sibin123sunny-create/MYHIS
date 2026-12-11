"""Operation Theatre: the surgeon's surgery request (from the EMR chart) with its estimate, and the OT list.

`ot_requests` (one per planned operation) + `ot_request_procedures` (the procedures, side, primary). The estimate is
worked out by `ot_tariff.compute` from the planned procedures, anaesthesia, theatre, duration, assistant, urgency and
the expected room category, under the visit's payer price list; the lines and the tariff values used are kept on the
request (`estimate_json`), so later tariff changes don't alter it until it is recalculated. Billing is unchanged
until the final OT charge is built: the estimate charges nothing.

Blueprints: `otdoc` (/emr/ot, menu `emr_patients`: request, estimate, cancel) and `ot` (/ot, menu `ot_requests`: the
OT list). `otdoc.view` / `otdoc.print_estimate` are shared: the EMR or the OT staff may open them.
"""
import json
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import can, require, requires
from . import ot_tariff as tariff

doc = Blueprint("otdoc", __name__, url_prefix="/emr/ot")
bp = Blueprint("ot", __name__, url_prefix="/ot")

STATUSES = ["Requested", "PAC done", "Scheduled", "In OT", "Recovery", "Completed", "Postponed", "Cancelled"]
OPEN = ("Requested", "PAC done", "Scheduled", "Postponed")
URGENCIES = ["Elective", "Urgent", "Emergency"]

REQ_SQL = """SELECT r.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, d.full_name AS surgeon_name,
                    ad.full_name AS assistant_name, an.name AS anaesthesia_name, t.name AS theatre_name,
                    c.name AS room_category_name, e.encounter_no, e.encounter_type, an2.full_name AS anaesthetist_name
             FROM ot_requests r JOIN patients p ON p.id = r.patient_id JOIN doctors d ON d.id = r.surgeon_id
             LEFT JOIN doctors ad ON ad.id = r.assistant_id LEFT JOIN ot_anaesthesia_types an ON an.id = r.anaesthesia_type_id
             LEFT JOIN ot_theatres t ON t.id = r.theatre_id LEFT JOIN ip_bed_categories c ON c.id = r.room_category_id
             LEFT JOIN encounters e ON e.id = r.encounter_id LEFT JOIN doctors an2 ON an2.id = r.anaesthetist_id"""


def next_request_no(db):
    prefix = f"SRQ{date.today().year}"
    row = db.execute("SELECT request_no FROM ot_requests WHERE request_no LIKE ? ORDER BY request_no DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    return f"{prefix}{(int(row[0][len(prefix):]) + 1) if row else 1:06d}"


def get_request(rid):
    r = get_db().execute(f"{REQ_SQL} WHERE r.id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    return r


def procedures(db, rid):
    return db.execute("SELECT * FROM ot_request_procedures WHERE request_id = ? ORDER BY is_primary DESC, id",
                      (rid,)).fetchall()


def for_patient(pid):
    """Jinja: the patient's surgery requests that are not finished (for the EMR chart)."""
    marks = ",".join("?" * len(OPEN + ("In OT", "Recovery")))
    return get_db().execute(f"{REQ_SQL} WHERE r.patient_id = ? AND r.status IN ({marks}) ORDER BY r.planned_date",
                            (pid, *OPEN, "In OT", "Recovery")).fetchall()


def estimate(db, r, procs):
    """Run the tariff on the request's planned values."""
    from .price_lists import for_encounter
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (r["encounter_id"],)).fetchone()
    services = []
    for pr in procs:
        s = db.execute("SELECT * FROM services WHERE id = ?", (pr["service_id"],)).fetchone()
        services.append((s, pr["side"]))
    one = lambda table, i: db.execute(f"SELECT * FROM {table} WHERE id = ?", (i,)).fetchone() if i else None
    return tariff.compute(db, services, anaesthesia=one("ot_anaesthesia_types", r["anaesthesia_type_id"]),
                          theatre=one("ot_theatres", r["theatre_id"]), minutes=r["planned_minutes"],
                          assistant=bool(r["assistant_id"]), recovery=True, emergency=r["urgency"] == "Emergency",
                          asa=r["asa"],
                          room_category=one("ip_bed_categories", r["room_category_id"]), price_list=for_encounter(db, e))


def save_estimate(db, rid):
    r = db.execute("SELECT * FROM ot_requests WHERE id = ?", (rid,)).fetchone()
    est = estimate(db, r, procedures(db, rid))
    db.execute("""UPDATE ot_requests SET estimate_total = ?, estimate_json = ?, estimated_at = datetime('now', 'localtime')
                  WHERE id = ?""", (est["total"], json.dumps({"lines": est["lines"], "snapshot": est["snapshot"]}), rid))
    return est


def _read(db, f, e, back):
    """Validated request fields and procedures from the form."""
    from .ipd import current_admission
    svc = {s["id"]: s for s in tariff.surgery_services(db)}
    procs, seen = [], set()
    for sid, side in zip(f.getlist("service_id"), f.getlist("side")):
        if not sid:
            continue
        sid = int(sid) if sid.isdigit() else 0
        if sid not in svc:
            raise RuleError("Choose procedures from the Surgery list of the Service Master.", back=back)
        if side not in tariff.SIDES:
            raise RuleError(f"Side of {svc[sid]['name']}: choose {', '.join(tariff.SIDES)}.", back=back)
        if (sid, side) in seen:
            raise RuleError(f"{svc[sid]['name']} is listed twice.", back=back)
        seen.add((sid, side))
        procs.append((svc[sid], side))
    if not procs:
        raise RuleError("Add at least one procedure.", back=back)
    primary = f.get("primary", type=int) or 0
    if not 0 <= primary < len(procs):
        primary = 0
    surgeon = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (f.get("surgeon_id", type=int),)).fetchone()
    if surgeon is None:
        raise RuleError("Choose the operating surgeon.", back=back)
    assistant = f.get("assistant_id", type=int) or None
    if assistant and (assistant == surgeon["id"] or not db.execute("SELECT 1 FROM doctors WHERE id = ? AND active = 1",
                                                                     (assistant,)).fetchone()):
        raise RuleError("The assistant surgeon must be another active doctor.", back=back)
    urgency = f.get("urgency")
    if urgency not in URGENCIES:
        raise RuleError("Choose the urgency.", back=back)
    try:
        planned = date.fromisoformat(f.get("planned_date", ""))
    except ValueError:
        raise RuleError("Enter the planned date.", back=back)
    if planned < date.today():
        raise RuleError("The planned date can't be in the past.", back=back)
    minutes = f.get("planned_minutes", type=int)
    if not minutes or not 10 <= minutes <= 1440:
        raise RuleError("Expected duration: 10 to 1440 minutes.", back=back)
    diagnosis = f.get("diagnosis", "").strip()[:300]
    if not diagnosis:
        raise RuleError("Enter the diagnosis / indication.", back=back)
    an = f.get("anaesthesia_type_id", type=int)
    if an and not db.execute("SELECT 1 FROM ot_anaesthesia_types WHERE id = ? AND active = 1", (an,)).fetchone():
        raise RuleError("Choose a valid anaesthesia type.", back=back)
    th = f.get("theatre_id", type=int)
    if th and not db.execute("SELECT 1 FROM ot_theatres WHERE id = ? AND active = 1", (th,)).fetchone():
        raise RuleError("Choose a valid theatre.", back=back)
    room = f.get("room_category_id", type=int)
    if room and not db.execute("SELECT 1 FROM ip_bed_categories WHERE id = ?", (room,)).fetchone():
        raise RuleError("Choose a valid room category.", back=back)
    blood = f.get("blood_units", type=int) if (f.get("blood_units") or "").strip() else None
    if blood is not None and not 0 <= blood <= 20:
        raise RuleError("Blood units: 0 to 20.", back=back)
    cols = {"surgeon_id": surgeon["id"], "assistant_id": assistant, "urgency": urgency, "planned_date": planned.isoformat(),
            "planned_minutes": minutes, "diagnosis": diagnosis, "anaesthesia_type_id": an or None, "theatre_id": th or None,
            "room_category_id": room or None, "blood_units": blood or None,
            "implants_note": f.get("implants_note", "").strip()[:300] or None,
            "equipment_note": f.get("equipment_note", "").strip()[:300] or None,
            "notes": f.get("notes", "").strip()[:500] or None}
    return cols, procs, primary


def _save_procs(db, rid, procs, primary):
    db.execute("DELETE FROM ot_request_procedures WHERE request_id = ?", (rid,))
    for i, (s, side) in enumerate(procs):
        db.execute("""INSERT INTO ot_request_procedures (request_id, service_id, code, name, side, is_primary)
                      VALUES (?, ?, ?, ?, ?, ?)""", (rid, s["id"], s["code"], s["name"], side, 1 if i == primary else 0))


def _form_context(db, e, r=None):
    from .ipd import current_admission
    adm = current_admission(db, e["patient_id"]) if e else None
    cat = db.execute("SELECT id FROM ip_bed_categories WHERE name = ?", (adm["category"],)).fetchone() if adm else None
    return {"services": tariff.surgery_services(db), "sides": tariff.SIDES, "urgencies": URGENCIES,
            "doctors": db.execute("SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall(),
            "anaesthesia": tariff.anaesthesia_types(db), "theatres": tariff.theatres(db),
            "rooms": db.execute("SELECT * FROM ip_bed_categories WHERE active = 1 ORDER BY name").fetchall(),
            "default_room": cat["id"] if cat else None, "today": date.today().isoformat()}


@doc.route("/request/new", methods=("GET", "POST"))
@requires("emr_patients", "consult")
def new():
    from .encounters import get_encounter
    db = get_db()
    e = get_encounter(request.values.get("eid", type=int) or 0)
    back = url_for("otdoc.new", eid=e["id"])
    if e["status"] == "Cancelled":
        raise RuleError("This visit is cancelled.", back=url_for("emr.chart", pid=e["patient_id"]))
    if request.method == "POST":
        cols, procs, primary = _read(db, request.form, e, back)
        rid = db.execute(f"""INSERT INTO ot_requests (request_no, patient_id, encounter_id, created_by, {', '.join(cols)})
                             VALUES (?, ?, ?, ?, {', '.join('?' * len(cols))})""",
                         [next_request_no(db), e["patient_id"], e["id"], g.user["id"], *cols.values()]).lastrowid
        _save_procs(db, rid, procs, primary)
        est = save_estimate(db, rid)
        audit("create", "ot_request", rid)
        db.commit()
        flash(f"Surgery requested; estimated charge {est['total']:.2f}.", "success")
        return redirect(url_for("otdoc.view", rid=rid))
    p = db.execute("SELECT * FROM patients WHERE id = ?", (e["patient_id"],)).fetchone()
    return render_template("ot/request_form.html", e=e, p=p, r=None, procs=[], **_form_context(db, e))


def _can_see():
    if not (can("emr_patients") or can("ot_requests")):
        abort(403)


@doc.route("/request/<int:rid>")
def view(rid):
    _can_see()
    db = get_db()
    r = get_request(rid)
    from .ot_pac import KINDS, consents, latest_pac, needed_kinds, readiness
    est = json.loads(r["estimate_json"]) if r["estimate_json"] else {"lines": [], "snapshot": {}}
    return render_template("ot/request.html", r=r, procs=procedures(db, rid), est=est, open_=r["status"] in OPEN,
                           can_write=can("emr_patients", "consult"), consents=consents(db, rid), kinds=KINDS,
                           needed=needed_kinds(db, r), missing=readiness(db, r), pac=latest_pac(db, rid),
                           doctors=db.execute("SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall())


@doc.route("/request/<int:rid>/estimate/print")
def print_estimate(rid):
    _can_see()
    db = get_db()
    r = get_request(rid)
    audit("print", "ot_estimate", rid)
    db.commit()
    return render_template("ot/estimate_print.html", r=r, procs=procedures(db, rid),
                           est=json.loads(r["estimate_json"] or '{"lines": []}'))


@doc.route("/request/<int:rid>/edit", methods=("GET", "POST"))
@requires("emr_patients", "consult")
def edit(rid):
    db = get_db()
    r = get_request(rid)
    back = url_for("otdoc.edit", rid=rid)
    if r["status"] not in ("Requested", "PAC done", "Postponed"):
        raise RuleError(f"{r['request_no']} is {r['status'].lower()}: it can no longer be changed.",
                        back=url_for("otdoc.view", rid=rid))
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (r["encounter_id"],)).fetchone()
    if request.method == "POST":
        cols, procs, primary = _read(db, request.form, e, back)
        db.execute(f"UPDATE ot_requests SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), rid])
        _save_procs(db, rid, procs, primary)
        est = save_estimate(db, rid)
        audit("update", "ot_request", rid)
        db.commit()
        flash(f"Surgery request saved; estimate {est['total']:.2f}.", "success")
        return redirect(url_for("otdoc.view", rid=rid))
    p = db.execute("SELECT * FROM patients WHERE id = ?", (r["patient_id"],)).fetchone()
    return render_template("ot/request_form.html", e=e, p=p, r=r, procs=procedures(db, rid), **_form_context(db, e))


@doc.route("/request/<int:rid>/estimate", methods=("POST",))
@requires("emr_patients", "consult")
def recalc(rid):
    db = get_db()
    r = get_request(rid)
    if r["status"] not in OPEN:
        raise RuleError("Only a planned operation's estimate is recalculated.", back=url_for("otdoc.view", rid=rid))
    est = save_estimate(db, rid)
    audit("estimate", "ot_request", rid)
    db.commit()
    flash(f"Estimate recalculated with today's tariff: {est['total']:.2f}.", "success")
    return redirect(url_for("otdoc.view", rid=rid))


@doc.route("/request/<int:rid>/cancel", methods=("POST",))
@requires("emr_patients", "consult")
def cancel(rid):
    db = get_db()
    r = get_request(rid)
    back = url_for("otdoc.view", rid=rid)
    if r["status"] not in OPEN:
        raise RuleError(f"{r['request_no']} is {r['status'].lower()}: it can't be cancelled.", back=back)
    reason = request.form.get("reason", "").strip()[:200]
    if not reason:
        raise RuleError("Give the reason for cancelling.", back=back)
    db.execute("UPDATE ot_requests SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, rid))
    audit("cancel", "ot_request", rid)
    db.commit()
    flash(f"{r['request_no']} cancelled.", "success")
    return redirect(back)


# ---------------------------------------------------------------- OT list

@bp.route("/")
@requires("ot_requests", "view")
def index():
    db = get_db()
    status = request.args.get("status") or "open"
    where, params = [], []
    if status == "open":
        where.append(f"r.status IN ({','.join('?' * len(OPEN))})")
        params += list(OPEN)
    elif status in STATUSES:
        where.append("r.status = ?")
        params.append(status)
    day = request.args.get("date") or ""
    if day:
        where.append("r.planned_date = ?")
        params.append(day)
    rows = db.execute(f"""{REQ_SQL} {'WHERE ' + ' AND '.join(where) if where else ''}
                          ORDER BY CASE r.urgency WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                          r.planned_date, r.id""", params).fetchall()
    from .ot_pac import readiness
    missing = {r["id"]: readiness(db, r) for r in rows}
    procs = {}
    for x in db.execute(f"""SELECT * FROM ot_request_procedures WHERE request_id IN ({','.join('?' * len(rows)) or 'NULL'})
                            ORDER BY is_primary DESC, id""", [r["id"] for r in rows]):
        procs.setdefault(x["request_id"], []).append(x)
    return render_template("ot/list.html", rows=rows, procs=procs, status=status, statuses=STATUSES, day=day,
                           missing=missing)


# ---------------------------------------------------------------- consents (surgeon: surgery, blood)

def _surgeon_kind(c):
    if c["kind"] == "anaesthesia":
        abort(403)


@doc.route("/request/<int:rid>/consent/<kind>", methods=("POST",))
@requires("emr_patients", "consult")
def prepare_consent(rid, kind):
    from .ot_pac import KINDS, prepare
    if kind not in ("surgery", "blood"):
        abort(404)
    db = get_db()
    r = get_request(rid)
    back = url_for("otdoc.view", rid=rid)
    prepare(db, r, kind, back)
    db.commit()
    flash(f"{KINDS[kind]} prepared: print it, have it signed, then record it.", "success")
    return redirect(back + "#consents")


@doc.route("/consent/<int:cid>/sign", methods=("POST",))
@requires("emr_patients", "consult")
def sign_consent(cid):
    from .ot_pac import _consent_route, record_signed
    return _consent_route(cid, record_signed, _surgeon_kind)


@doc.route("/consent/<int:cid>/withdraw", methods=("POST",))
@requires("emr_patients", "consult")
def withdraw_consent(cid):
    from .ot_pac import _consent_route, withdraw
    return _consent_route(cid, withdraw, _surgeon_kind)


@doc.route("/consent/<int:cid>/print")
def print_consent(cid):
    from .ot_pac import get_consent
    if not (can("emr_patients") or can("ot_pac") or can("ot_requests")):
        abort(403)
    db = get_db()
    c = get_consent(db, cid)
    audit("print", "ot_consent", cid)
    db.commit()
    return render_template("ot/consent_print.html", c=c, r=get_request(c["request_id"]))
