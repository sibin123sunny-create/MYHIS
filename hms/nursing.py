"""Nursing → Triage & Vitals.

After check-in, a nurse records the patient's vital signs on the encounter: blood pressure,
pulse, temperature, respiratory rate, SpO₂, weight, height (BMI is calculated), random blood
sugar, pain score, fall risk and a triage level (1 resuscitation … 5 non-urgent). Vitals can be
recorded more than once per visit; the latest set is shown to the doctor on the EMR patient
list and chart. Values outside the usual adult range are flagged (critical ones in red).
A set entered in error is soft-deleted and can be restored from Deleted Records."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("nursing", __name__, url_prefix="/nursing")

# key: label, unit, type, valid (min, max), normal (low, high), critical (low, high); None = no limit.
VITALS = {
    "bp_systolic": ("Systolic BP", "mmHg", int, (50, 300), (90, 139), (80, 180)),
    "bp_diastolic": ("Diastolic BP", "mmHg", int, (20, 200), (60, 89), (None, 120)),
    "pulse": ("Pulse", "/min", int, (20, 250), (60, 100), (40, 130)),
    "temperature": ("Temperature", "°C", float, (30, 45), (36.1, 37.9), (35, 40)),
    "resp_rate": ("Respiratory rate", "/min", int, (4, 80), (12, 20), (8, 30)),
    "spo2": ("SpO₂", "%", int, (50, 100), (95, None), (90, None)),
    "weight_kg": ("Weight", "kg", float, (0.3, 400), (None, None), (None, None)),
    "height_cm": ("Height", "cm", float, (20, 250), (None, None), (None, None)),
    "blood_sugar": ("Blood sugar (random)", "mg/dL", int, (10, 1000), (70, 180), (54, 400)),
    "pain_score": ("Pain score", "/10", int, (0, 10), (None, 6), (None, None)),
}
TRIAGE_LEVELS = {1: "1 – Resuscitation", 2: "2 – Emergent", 3: "3 – Urgent", 4: "4 – Less urgent",
                 5: "5 – Non-urgent"}
FALL_RISK = ["Low", "Moderate", "High"]
TABS = {"pending": "Vitals pending", "done": "Vitals done", "all": "All in clinic"}


def to_number(raw, typ):
    raw = (raw or "").strip().replace(",", ".")
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return "bad"
    return int(round(value)) if typ is int else round(value, 1)


def read_vitals(f):
    """Validated vitals from the form: (data, errors). Temperature may be entered in °F."""
    data, errors = {}, []
    for key, (label, unit, typ, (lo, hi), _n, _c) in VITALS.items():
        raw = f.get(key)
        if key == "temperature" and f.get("temp_unit") == "F":
            v = to_number(raw, float)
            if v not in (None, "bad"):
                v = round((v - 32) * 5 / 9, 1)
        else:
            v = to_number(raw, typ)
        if v == "bad":
            errors.append(f"{label} must be a number.")
            v = None
        elif v is not None and not (lo <= v <= hi):
            errors.append(f"{label} must be between {lo:g} and {hi:g} {unit}" +
                          (" (after converting from °F)." if key == "temperature" and f.get("temp_unit") == "F" else "."))
            v = None
        data[key] = v
    if (data["bp_systolic"] is None) != (data["bp_diastolic"] is None) and not errors:
        errors.append("Enter both systolic and diastolic blood pressure.")
    if data["bp_systolic"] and data["bp_diastolic"] and data["bp_diastolic"] >= data["bp_systolic"]:
        errors.append("Diastolic pressure must be lower than systolic.")
    data["triage_level"] = f.get("triage_level", type=int)
    if data["triage_level"] is not None and data["triage_level"] not in TRIAGE_LEVELS:
        errors.append("Choose a valid triage level.")
    data["fall_risk"] = f.get("fall_risk") or None
    if data["fall_risk"] and data["fall_risk"] not in FALL_RISK:
        errors.append("Choose a valid fall risk.")
    data["notes"] = f.get("notes", "").strip()[:500] or None
    if not errors and all(data[k] is None for k in VITALS) and not data["triage_level"]:
        errors.append("Enter at least one vital sign or the triage level.")
    return data, errors


def flag(key, value):
    """'' (normal), 'high' / 'low', or 'critical' for a value."""
    if value is None or key not in VITALS:
        return ""
    _l, _u, _t, _v, (nlo, nhi), (clo, chi) = VITALS[key]
    if (clo is not None and value < clo) or (chi is not None and value >= chi):
        return "critical"
    if nlo is not None and value < nlo:
        return "low"
    if nhi is not None and value > nhi:
        return "high"
    return ""


def bmi(v):
    if v and v["weight_kg"] and v["height_cm"]:
        return round(v["weight_kg"] / (v["height_cm"] / 100) ** 2, 1)
    return None


def abnormal(v):
    """Labels of the abnormal values in a set, worst first (for list badges)."""
    out = []
    for key in ("bp_systolic", "bp_diastolic", "pulse", "temperature", "resp_rate", "spo2", "blood_sugar"):
        fl = flag(key, v[key])
        if fl:
            out.append((fl, VITALS[key][0]))
    return sorted(out, key=lambda x: x[0] != "critical")


@bp.app_context_processor
def helpers():
    return {"vital_flag": flag, "vital_bmi": bmi, "vital_abnormal": abnormal, "TRIAGE_LEVELS": TRIAGE_LEVELS}


def latest_vitals(db, encounter_ids):
    """{encounter_id: latest vitals row}."""
    ids = [i for i in encounter_ids if i]
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = db.execute(f"""SELECT v.*, u.full_name AS recorded_by_name FROM vitals v
                          LEFT JOIN users u ON u.id = v.recorded_by
                          WHERE v.encounter_id IN ({marks}) AND v.deleted = 0
                          ORDER BY v.recorded_at, v.id""", ids).fetchall()
    return {r["encounter_id"]: r for r in rows}  # later rows overwrite earlier ones


def patient_vitals(db, patient_id, limit=20):
    return db.execute("""SELECT v.*, u.full_name AS recorded_by_name, e.encounter_no FROM vitals v
                         LEFT JOIN users u ON u.id = v.recorded_by LEFT JOIN encounters e ON e.id = v.encounter_id
                         WHERE v.patient_id = ? AND v.deleted = 0
                         ORDER BY v.recorded_at DESC, v.id DESC LIMIT ?""", (patient_id, limit)).fetchall()


@bp.route("/")
@requires("nursing_triage", "view")
def index():
    from .encounters import doctors_list
    db = get_db()
    day = request.args.get("date", date.today().isoformat())
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "pending"
    doctor_id = request.args.get("doctor_id", type=int)
    where, params = ["date(e.encounter_at) = ?", "e.status != 'Cancelled'", "p.deleted = 0"], [day]
    if g.user["role"] == "doctor":
        doctor_id = g.user["doctor_id"] or -1
    if doctor_id:
        where.append("e.doctor_id = ?")
        params.append(doctor_id)
    encs = db.execute(
        f"""SELECT e.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.allergies,
                   d.full_name AS doctor_name
            FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
            WHERE {' AND '.join(where)}
            ORDER BY e.status != 'Open', e.encounter_at""", params).fetchall()
    vit = latest_vitals(db, [e["id"] for e in encs])
    groups = {"pending": [e for e in encs if e["id"] not in vit and e["status"] == "Open"],
              "done": [e for e in encs if e["id"] in vit],
              "all": list(encs)}
    return render_template("nursing/index.html", rows=groups[tab], vit=vit, tab=tab, tabs=TABS,
                           counts={k: len(v) for k, v in groups.items()}, day=day, doctor_id=doctor_id,
                           doctors=doctors_list(), is_today=day == date.today().isoformat())


@bp.route("/encounter/<int:eid>", methods=("GET", "POST"))
@requires("nursing_triage", "view")
def record(eid):
    from .encounters import get_encounter
    from .modules import require
    e = get_encounter(eid)
    db = get_db()
    form = {"temp_unit": "C"}
    if request.method == "POST":
        require("nursing_triage", "create")
        if e["status"] != "Open":
            flash("Vitals can only be recorded while the encounter is open.", "error")
            return redirect(url_for("nursing.record", eid=eid))
        data, errors = read_vitals(request.form)
        if errors:
            for msg in errors:
                flash(msg, "error")
            form = request.form.to_dict()
        else:
            cols = {**data, "patient_id": e["patient_id"], "encounter_id": eid, "recorded_by": g.user["id"]}
            vid = db.execute(f"INSERT INTO vitals ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             list(cols.values())).lastrowid
            audit("create", "vitals", vid)
            db.commit()
            bad = [lbl for fl, lbl in abnormal(data) if fl == "critical"]
            flash(f"Vitals recorded for {e['patient_name']}." +
                  (f" Critical: {', '.join(bad)} – inform the doctor." if bad else ""), "error" if bad else "success")
            nxt = request.form.get("next", "")
            if nxt.startswith("/") and not nxt.startswith("//"):
                return redirect(nxt)
            return redirect(url_for("nursing.index"))
    history = patient_vitals(db, e["patient_id"])
    return render_template("nursing/record.html", e=e, form=form, history=history, vitals=VITALS,
                           triage_levels=TRIAGE_LEVELS, fall_risk=FALL_RISK)


@bp.route("/vitals/<int:vid>/delete", methods=("POST",))
@requires("nursing_triage", "delete")
def delete(vid):
    from .encounters import get_encounter
    from .recycle import soft_delete
    db = get_db()
    v = db.execute("SELECT * FROM vitals WHERE id = ? AND deleted = 0", (vid,)).fetchone()
    if v is None:
        abort(404)
    if v["encounter_id"]:
        get_encounter(v["encounter_id"])  # scope check
    soft_delete(db, "vitals", vid)
    db.commit()
    flash("Vitals removed (entered in error). They can be restored from Master → Deleted Records.", "success")
    return redirect(url_for("nursing.record", eid=v["encounter_id"]) if v["encounter_id"] else url_for("nursing.index"))
