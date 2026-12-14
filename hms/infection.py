"""Infection control (plan phase 54b): isolation precautions and the HAI log.

**Isolation precautions** (`patient_isolations`): Contact, Droplet, Airborne, Contact + Droplet or Protective, with the
reason or organism (MRSA, suspected TB, …). One active isolation per patient and type; ended with a reason. An active
isolation is shown wherever the patient is cared for – chart banner, Nursing IP list, ADT bed board, ER board, Early
Warning board – and a bed left by an isolated patient gets a *terminal clean* (`ipd.open_cleaning`). Starting and
ending isolation is open to the infection control team (`infection_control:isolate`), doctors (EMR consult) and
nurses (Vitals create): `may_isolate()`, so the endpoints are `SELF_CHECKED_ENDPOINTS`.

**HAI log** (`hai_cases`): a hospital-acquired infection of an admission – type, organism, onset date (before hospital
day 3 it is flagged *present on admission*), device, ward at onset (copied) – Suspected → Confirmed / Ruled out.
Rates per 1000 patient-days are on the Quality KPIs page (`kpis.py`)."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .auth import safe_path
from .db import audit, get_db
from .modules import can, requires

bp = Blueprint("infection", __name__, url_prefix="/quality/infection")

TYPES = ["Contact", "Droplet", "Airborne", "Contact + Droplet", "Protective"]
TYPE_ICON = {"Contact": "🧤", "Droplet": "😷", "Airborne": "🌬", "Contact + Droplet": "🧤😷", "Protective": "🛡"}
HAI_TYPES = ["CLABSI (central line bloodstream)", "CAUTI (catheter urinary tract)", "VAP (ventilator pneumonia)",
             "SSI (surgical site)", "C. difficile", "MRSA bacteraemia", "Other"]
HAI_STATUSES = ["Suspected", "Confirmed", "Ruled out"]
POA_DAYS = 2  # onset on hospital day 1–2 (admission day = day 1): present on admission, not an HAI

ISO_SQL = """SELECT i.*, p.full_name AS patient_name, p.mrn, su.full_name AS started_by_name, eu.full_name AS ended_by_name
             FROM patient_isolations i JOIN patients p ON p.id = i.patient_id
             LEFT JOIN users su ON su.id = i.started_by LEFT JOIN users eu ON eu.id = i.ended_by"""


def may_isolate():
    return can("infection_control", "isolate") or can("emr_patients", "consult") or can("nursing_triage", "create")


def active_map():
    """{patient_id: [active isolations]} for the request (one query; the table is small)."""
    if "_isolations" not in g:
        out = {}
        for r in get_db().execute(f"{ISO_SQL} WHERE i.ended_at IS NULL AND p.deleted = 0 ORDER BY i.started_at"):
            out.setdefault(r["patient_id"], []).append(r)
        g._isolations = out
    return g._isolations


def active_for(pid):
    return active_map().get(pid, []) if pid else []


@bp.app_context_processor
def helpers():
    return {"isolations_of": active_for, "ISO_ICON": TYPE_ICON, "may_isolate": may_isolate, "ISO_TYPES": TYPES}


def terminal_note(db, admission_id):
    """For `ipd.open_cleaning`: 'Contact – MRSA; …' when the admission's patient is in isolation, else None."""
    row = db.execute("SELECT patient_id FROM admissions WHERE id = ?", (admission_id or -1,)).fetchone()
    if row is None:
        return None
    iso = db.execute("SELECT kind, reason FROM patient_isolations WHERE patient_id = ? AND ended_at IS NULL",
                     (row["patient_id"],)).fetchall()
    return "; ".join(f"{r['kind']} – {r['reason']}" for r in iso) or None


# ---------------- isolation: chart (doctors, nurses) and the infection control team ----------------

def _back(pid):
    """Where the form came from (`next`), else a page this user can open."""
    if can("emr_patients"):
        default = url_for("emr.chart", pid=pid)
    elif can("infection_control"):
        default = url_for("infection.index")
    else:
        default = url_for("nursing.index") if can("nursing_triage") else url_for("dashboard.index")
    return redirect(safe_path(request.form.get("next"), default))


@bp.route("/patient/<int:pid>/isolate", methods=("POST",))
def isolate(pid):
    if not may_isolate():
        abort(403)
    db = get_db()
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    kind, reason = request.form.get("kind"), request.form.get("reason", "").strip()[:150]
    if kind not in TYPES or not reason:
        flash("Choose the isolation type and enter the reason or organism (e.g. MRSA, suspected TB).", "error")
        return _back(pid)
    if db.execute("SELECT 1 FROM patient_isolations WHERE patient_id = ? AND kind = ? AND ended_at IS NULL",
                  (pid, kind)).fetchone():
        flash(f"{p['full_name']} is already in {kind.lower()} isolation.", "error")
        return _back(pid)
    iid = db.execute("INSERT INTO patient_isolations (patient_id, kind, reason, started_by) VALUES (?, ?, ?, ?)",
                     (pid, kind, reason, g.user["id"])).lastrowid
    audit("isolate", "patient", pid, f"{kind} – {reason}")
    db.commit()
    flash(f"{kind} isolation started for {p['full_name']} ({reason}).", "success")
    return _back(pid)


@bp.route("/isolate", methods=("POST",))
@requires("infection_control", "isolate")
def isolate_mrn():
    """The infection control team starts isolation from its own list, by MRN."""
    db = get_db()
    mrn = request.form.get("mrn", "").strip()
    p = db.execute("SELECT id FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0", (mrn,)).fetchone() if mrn else None
    if p is None:
        flash(f"No patient with MRN {mrn or '(empty)'}.", "error")
        return redirect(url_for("infection.index"))
    return isolate(p["id"])


@bp.route("/isolation/<int:iid>/end", methods=("POST",))
def end_isolation(iid):
    if not may_isolate():
        abort(403)
    db = get_db()
    i = db.execute(f"{ISO_SQL} WHERE i.id = ?", (iid,)).fetchone()
    if i is None:
        abort(404)
    reason = request.form.get("end_reason", "").strip()[:200]
    if i["ended_at"]:
        flash("This isolation has already ended.", "error")
    elif not reason:
        flash("Enter why isolation ends (e.g. 3 negative screens, discharged, ruled out).", "error")
    else:
        db.execute("""UPDATE patient_isolations SET ended_at = datetime('now', 'localtime'), ended_by = ?, end_reason = ?
                      WHERE id = ?""", (g.user["id"], reason, iid))
        audit("end_isolation", "patient", i["patient_id"], f"{i['kind']}: {reason}")
        db.commit()
        flash(f"{i['kind']} isolation of {i['patient_name']} ended.", "success")
    return _back(i["patient_id"])


def _where_now(db, pids):
    """{patient_id: 'Station · ward · bed'} for admitted patients, else the open ER visit's bay."""
    from .ipd import inpatients
    out = {}
    for a in inpatients(db):
        if a["patient_id"] in pids and a["bed_no"]:
            out[a["patient_id"]] = f"{a['station'] or ''} · {a['ward'] or ''} · bed {a['bed_no']}"
    for r in db.execute("SELECT patient_id, er_bay FROM encounters WHERE encounter_type = 'ER' AND status = 'Open'"):
        if r["patient_id"] in pids and r["patient_id"] not in out:
            out[r["patient_id"]] = f"ER{' · ' + r['er_bay'] if r['er_bay'] else ''}"
    return out


@bp.route("/")
@requires("infection_control", "view")
def index():
    db = get_db()
    active = db.execute(f"{ISO_SQL} WHERE i.ended_at IS NULL AND p.deleted = 0 ORDER BY i.started_at").fetchall()
    ended = db.execute(f"""{ISO_SQL} WHERE i.ended_at IS NOT NULL AND p.deleted = 0
                           AND i.ended_at >= datetime('now', 'localtime', '-30 days') ORDER BY i.ended_at DESC""").fetchall()
    where = _where_now(db, {r["patient_id"] for r in active})
    counts = {t: sum(1 for r in active if r["kind"] == t) for t in TYPES}
    return render_template("infection/index.html", active=active, ended=ended, where=where, counts=counts)


# ---------------- HAI log ----------------

HAI_SQL = """SELECT h.*, p.full_name AS patient_name, p.mrn, en.encounter_no, a.admitted_at,
                    ru.full_name AS reported_by_name, cu.full_name AS confirmed_by_name
             FROM hai_cases h JOIN patients p ON p.id = h.patient_id JOIN admissions a ON a.id = h.admission_id
             JOIN encounters en ON en.id = a.encounter_id
             LEFT JOIN users ru ON ru.id = h.reported_by LEFT JOIN users cu ON cu.id = h.confirmed_by"""


def hospital_day(admitted_at, onset):
    return (date.fromisoformat(onset) - date.fromisoformat(admitted_at[:10])).days + 1


@bp.route("/hai")
@requires("infection_control", "view")
def hai():
    from .reports import _period
    db = get_db()
    dfrom, dto = _period(request.args)
    status = request.args.get("status", "")
    sql, params = f"{HAI_SQL} WHERE h.onset_date BETWEEN ? AND ? AND p.deleted = 0", [dfrom.isoformat(), dto.isoformat()]
    if status in HAI_STATUSES:
        sql += " AND h.status = ?"
        params.append(status)
    rows = db.execute(sql + " ORDER BY h.onset_date DESC, h.id DESC", params).fetchall()
    return render_template("infection/hai.html", rows=rows, dfrom=dfrom, dto=dto, status=status, types=HAI_TYPES,
                           statuses=HAI_STATUSES, hospital_day=hospital_day, poa_days=POA_DAYS)


@bp.route("/hai/new", methods=("POST",))
@requires("infection_control", "hai")
def hai_new():
    from .ipd import inpatients
    db = get_db()
    f = request.form
    back = redirect(url_for("infection.hai"))
    mrn, kind, organism, device = (f.get("mrn", "").strip(), f.get("kind"), f.get("organism", "").strip()[:150] or None,
                                   f.get("device", "").strip()[:150] or None)
    onset = f.get("onset_date", "")
    p = db.execute("SELECT * FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0", (mrn,)).fetchone() if mrn else None
    if p is None:
        flash("Enter the MRN of an inpatient (or a recently discharged one).", "error")
        return back
    try:
        onset_d = date.fromisoformat(onset)
    except ValueError:
        flash("Enter the onset date.", "error")
        return back
    if kind not in HAI_TYPES:
        flash("Choose the type of infection.", "error")
        return back
    a = db.execute("""SELECT a.* FROM admissions a WHERE a.patient_id = ? AND a.status != 'Cancelled'
                      AND date(a.admitted_at) <= ? AND (a.discharged_at IS NULL OR date(a.discharged_at) >= date(?, '-30 days'))
                      ORDER BY a.admitted_at DESC LIMIT 1""", (p["id"], onset, onset)).fetchone()
    if a is None:
        flash(f"{p['full_name']} has no admission covering {onset_d.strftime('%d %b %Y')}: an HAI belongs to a stay "
              "(or the 30 days after discharge, e.g. a surgical site infection).", "error")
        return back
    if onset_d > date.today():
        flash("The onset date can't be in the future.", "error")
        return back
    ward = next((f"{x['station'] or ''} · {x['ward'] or ''}" for x in inpatients(db) if x["id"] == a["id"]), None)
    hid = db.execute("""INSERT INTO hai_cases (patient_id, admission_id, kind, organism, onset_date, device, ward,
                            notes, reported_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (p["id"], a["id"], kind, organism, onset, device, ward, f.get("notes", "").strip()[:1000] or None,
                      g.user["id"])).lastrowid
    audit("create", "hai_case", hid, f"{kind} {organism or ''}")
    db.commit()
    day = hospital_day(a["admitted_at"], onset)
    if day <= POA_DAYS:
        flash(f"HAI logged for {p['full_name']}, but onset on hospital day {day} suggests the infection was present on "
              "admission – review before confirming.", "error")
    else:
        flash(f"HAI logged for {p['full_name']} (onset hospital day {day}).", "success")
    return back


@bp.route("/hai/<int:hid>/status", methods=("POST",))
@requires("infection_control", "hai")
def hai_status(hid):
    db = get_db()
    h = db.execute(f"{HAI_SQL} WHERE h.id = ?", (hid,)).fetchone()
    if h is None:
        abort(404)
    status, note = request.form.get("status"), request.form.get("note", "").strip()[:500]
    if h["status"] != "Suspected" or status not in ("Confirmed", "Ruled out"):
        flash("Only a suspected case can be confirmed or ruled out.", "error")
    elif not note:
        flash("Enter the basis (e.g. culture result, criteria met) or why it is ruled out.", "error")
    else:
        db.execute("""UPDATE hai_cases SET status = ?, status_note = ?, confirmed_by = ?,
                      confirmed_at = datetime('now', 'localtime') WHERE id = ?""", (status, note, g.user["id"], hid))
        audit(status.lower().replace(" ", "_"), "hai_case", hid, note)
        db.commit()
        flash(f"HAI case of {h['patient_name']} {status.lower()}.", "success")
    return redirect(url_for("infection.hai", **{k: v for k, v in request.args.items()}))
