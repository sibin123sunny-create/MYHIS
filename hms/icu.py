"""Adult ICU (I1): the clinical episode on a patient's ADT admission, the ICU flowsheet and invasive devices.

The bed, the IP account and the wristband belong to ADT; an ICU episode (`icu_episodes`) adds the critical-care record on
top of the patient's current admission. Flowsheet alerts (Surviving Sepsis 2021, ARDS, NICE-SUGAR ranges) are computed
from each entry, never stored. Device days are the denominators infection control uses for CLABSI / VAP / CAUTI rates.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("icu", __name__, url_prefix="/icu")

STATUSES = ["Active", "Transferred to ward", "Discharged", "Transferred to another hospital", "Died"]
END_STATUSES = STATUSES[1:]
SOURCES = ["Emergency", "Ward", "Operation theatre", "Other hospital"]
SUPPORT = ["Room air", "Nasal cannula", "Face mask", "High-flow nasal oxygen", "Non-invasive ventilation",
           "Invasive ventilation"]
VENT_MODES = ["Volume control", "Pressure control", "SIMV", "Pressure support", "CPAP", "PRVC"]
VASOPRESSORS = ["Noradrenaline", "Adrenaline", "Vasopressin", "Dopamine", "Dobutamine", "Phenylephrine"]
DEVICES = ["Central venous catheter", "Arterial line", "Endotracheal tube", "Tracheostomy", "Urinary catheter",
           "Dialysis catheter", "PICC line", "Nasogastric tube"]
ALERTS = ["MAP below 65 mmHg", "Heart rate below 40 or above 130", "Respiratory rate above 30", "SpO2 below 90 %",
          "Temperature below 36 or above 38.3 °C", "GCS fell by 2 or more", "RASS agitated (+2 or more)",
          "RASS deeply sedated (−4 or less)", "Lactate above 2 mmol/L", "P/F ratio below 300 (ARDS range)",
          "P/F ratio below 100 (severe)", "Plateau pressure above 30 cmH2O", "Glucose below 4 or above 10 mmol/L",
          "Urine output below 0.5 mL/kg/h"]
UNITS = ("ICU", "CCU", "PICU")
RHYTHMS = ("Sinus rhythm", "Sinus tachycardia", "Sinus bradycardia", "Atrial fibrillation", "Atrial flutter", "SVT",
           "Ventricular tachycardia", "Ventricular fibrillation", "Complete heart block", "Second-degree heart block",
           "Paced rhythm", "Asystole", "Other")
DANGEROUS_RHYTHMS = ("Ventricular tachycardia", "Ventricular fibrillation", "Complete heart block", "Asystole")
UNIT_ALERTS = ["Heart rate outside the normal range for age", "Respiratory rate outside the normal range for age",
               "Hypotension for age (PALS)", "Dangerous rhythm", "Chest pain 4/10 or more"]
# PICU (PALS / APLS): upper age limit in years, heart rate low–high, respiratory rate low–high
PICU_BANDS = ((1, 100, 160, 30, 60), (2, 90, 150, 24, 40), (5, 80, 140, 22, 34), (12, 70, 120, 18, 30))


def age_years(dob, on=None):
    try:
        b = date.fromisoformat((dob or "")[:10])
    except ValueError:
        return None
    t = on or date.today()
    return (t - b).days / 365.25


def picu_band(age):
    return next((b for b in PICU_BANDS if age < b[0]), None)


def hypotension(sbp, age):
    """PALS: SBP < 70 under 1 year, < 70 + 2 × age (years) from 1 to 10, < 90 from 10."""
    if sbp is None or age is None:
        return False
    limit = 70 if age < 1 else (70 + 2 * int(age) if age < 10 else 90)
    return sbp < limit


def gcs(o):
    """The GCS total, or None unless all three parts are recorded."""
    parts = [o["gcs_e"], o["gcs_v"], o["gcs_m"]]
    return sum(parts) if all(p is not None for p in parts) else None


def pf_ratio(o):
    """PaO2 (mmHg) / FiO2 (fraction), or None."""
    if o["pao2"] is None:
        return None
    fio2 = o["fio2"] or 21
    return round(o["pao2"] / (fio2 / 100.0))


def _hours(a, b):
    try:
        return (datetime.strptime(b[:16], "%Y-%m-%d %H:%M") - datetime.strptime(a[:16], "%Y-%m-%d %H:%M")).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def obs_alerts(o, prev=None, weight_kg=None, unit=None, age=None):
    """The ICU alerts of one flowsheet entry (ALERTS texts); `prev` = the entry before it (GCS fall, urine rate).
    PICU with a known age under 12: heart / respiratory rates by age band and PALS hypotension instead of the adult
    MAP / HR / RR limits. CCU: dangerous rhythm, chest pain ≥ 4/10."""
    out = []
    band = picu_band(age) if unit == "PICU" and age is not None else None
    if band:
        if o["heart_rate"] is not None and not band[1] <= o["heart_rate"] <= band[2]:
            out.append(UNIT_ALERTS[0])
        if o["resp_rate"] is not None and not band[3] <= o["resp_rate"] <= band[4]:
            out.append(UNIT_ALERTS[1])
        if hypotension(o["sbp"], age):
            out.append(UNIT_ALERTS[2])
    else:
        if o["map"] is not None and o["map"] < 65:
            out.append(ALERTS[0])
        if o["heart_rate"] is not None and (o["heart_rate"] < 40 or o["heart_rate"] > 130):
            out.append(ALERTS[1])
        if o["resp_rate"] is not None and o["resp_rate"] > 30:
            out.append(ALERTS[2])
    keys = o.keys() if hasattr(o, "keys") else []
    if "rhythm" in keys and o["rhythm"] in DANGEROUS_RHYTHMS:
        out.append(UNIT_ALERTS[3])
    if "chest_pain" in keys and o["chest_pain"] is not None and o["chest_pain"] >= 4:
        out.append(UNIT_ALERTS[4])
    if o["spo2"] is not None and o["spo2"] < 90:
        out.append(ALERTS[3])
    if o["temperature"] is not None and (o["temperature"] < 36 or o["temperature"] > 38.3):
        out.append(ALERTS[4])
    now_gcs, before = gcs(o), (gcs(prev) if prev else None)
    if now_gcs is not None and before is not None and before - now_gcs >= 2:
        out.append(ALERTS[5])
    if o["rass"] is not None and o["rass"] >= 2:
        out.append(ALERTS[6])
    if o["rass"] is not None and o["rass"] <= -4:
        out.append(ALERTS[7])
    if o["lactate"] is not None and o["lactate"] > 2:
        out.append(ALERTS[8])
    pf = pf_ratio(o)
    if pf is not None and pf < 100:
        out.append(ALERTS[10])
    elif pf is not None and pf < 300:
        out.append(ALERTS[9])
    if o["plateau"] is not None and o["plateau"] > 30:
        out.append(ALERTS[11])
    if o["glucose"] is not None and (o["glucose"] < 4 or o["glucose"] > 10):
        out.append(ALERTS[12])
    if o["urine_ml"] is not None and prev is not None and weight_kg:
        h = _hours(prev["observed_at"], o["observed_at"]) if "observed_at" in o.keys() else None
        if h and h > 0 and o["urine_ml"] / h / weight_kg < 0.5:
            out.append(ALERTS[13])
    return out


def with_alerts(obs, weight_kg, unit=None, age=None):
    rows, prev = [], None
    for o in obs:
        rows.append({"o": o, "gcs": gcs(o), "pf": pf_ratio(o), "alerts": obs_alerts(o, prev, weight_kg, unit, age)})
        prev = o
    return rows


def device_days(d, today=None):
    """Calendar days the device has been in (the insertion day counts as day 1)."""
    try:
        start = date.fromisoformat(d["inserted_at"][:10])
        end = date.fromisoformat(d["removed_at"][:10]) if d["removed_at"] else (today or date.today())
    except (TypeError, ValueError):
        return None
    return (end - start).days + 1


EP_SQL = """SELECT i.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, a.status AS admission_status,
                   a.encounter_id
            FROM icu_episodes i JOIN patients p ON p.id = i.patient_id JOIN admissions a ON a.id = i.admission_id
            WHERE p.deleted = 0"""


def _episode(db, iid):
    e = db.execute(f"{EP_SQL} AND i.id = ?", (iid,)).fetchone()
    if e is None:
        abort(404)
    return e


def _obs(db, iid):
    return db.execute("""SELECT o.*, u.full_name AS recorded_by_name FROM icu_obs o LEFT JOIN users u ON u.id = o.recorded_by
                         WHERE o.episode_id = ? ORDER BY o.observed_at, o.id""", (iid,)).fetchall()


def _devices(db, iid):
    return db.execute("SELECT * FROM icu_devices WHERE episode_id = ? ORDER BY removed_at IS NOT NULL, inserted_at",
                      (iid,)).fetchall()


def _num(f, name, lo, hi, label, errors, decimal=False):
    v = (f.get(name) or "").strip()
    if not v:
        return None
    try:
        n = float(v) if decimal else int(v)
    except ValueError:
        n = None
    if n is None or not lo <= n <= hi:
        errors.append(f"{label}: enter a number from {lo} to {hi}.")
        return None
    return round(n, 2) if decimal else n


def _when(raw, errors, label="Enter the time."):
    raw = (raw or "").strip().replace("T", " ")
    try:
        at = datetime.strptime(raw[:16], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:00")
    except ValueError:
        errors.append(label)
        return None
    if at > datetime.now().strftime("%Y-%m-%d %H:%M:59"):
        errors.append("The time can't be in the future.")
        return None
    return at


@bp.route("/")
@requires("icu", "view")
def index():
    db = get_db()
    status = request.args.get("status") if request.args.get("status") in STATUSES else "Active"
    rows = []
    for e in db.execute(f"{EP_SQL} AND i.status = ? ORDER BY i.started_at DESC LIMIT 300", (status,)).fetchall():
        obs = _obs(db, e["id"])
        last = with_alerts(obs, e["weight_kg"], e["unit"], age_years(e["date_of_birth"]))[-1] if obs else None
        devs = [d for d in _devices(db, e["id"]) if not d["removed_at"]]
        from .ipd import current_admission
        rows.append({"e": e, "last": last, "devices": devs, "bed": current_admission(db, e["patient_id"]),
                     "ventilated": bool(obs) and obs[-1]["resp_support"] == "Invasive ventilation"})
    return render_template("icu/index.html", rows=rows, status=status, statuses=STATUSES)


@bp.route("/admit", methods=("GET", "POST"))
@requires("icu", "create")
def admit():
    """Start an ICU episode on the patient's current ADT admission (admit or transfer to the ICU bed in ADT first)."""
    from .ipd import current_admission
    db = get_db()
    q = (request.values.get("q") or "").strip()
    if request.method == "POST":
        pid = request.form.get("patient_id", type=int)
        pt = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
        if pt is None:
            abort(404)
        f = request.form
        errors = []
        adm = current_admission(db, pid)
        if adm is None:
            errors.append("Admit the patient in ADT first (ICU bed and IP account), then start the ICU episode.")
        elif db.execute("SELECT 1 FROM icu_episodes WHERE patient_id = ? AND status = 'Active'", (pid,)).fetchone():
            errors.append("This patient already has an active ICU episode.")
        reason = (f.get("reason") or "").strip()[:300]
        source = f.get("source")
        if not errors and not reason:
            errors.append("Enter the reason for ICU admission.")
        if not errors and source not in SOURCES:
            errors.append("Choose where the patient came from.")
        unit = f.get("unit") if f.get("unit") in UNITS else "ICU"
        if not errors and unit == "PICU" and (age_years(pt["date_of_birth"]) or 99) >= 18:
            errors.append("PICU is for patients under 18 years.")
        weight = _num(f, "weight_kg", 0.5 if unit == "PICU" else 20, 300, "Weight (kg)", errors, True)
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("icu.admit", q=q or pt["mrn"]))
        iid = db.execute("""INSERT INTO icu_episodes (patient_id, admission_id, source, reason, weight_kg, unit, started_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?)""", (pid, adm["id"], source, reason, weight, unit, g.user["id"])).lastrowid
        audit("create", "icu_episode", iid)
        db.commit()
        flash("ICU episode started.", "success")
        return redirect(url_for("icu.view", iid=iid))
    found = []
    if len(q) >= 2:
        like = f"%{q}%"
        for p in db.execute("""SELECT * FROM patients WHERE deleted = 0 AND (full_name LIKE ? OR mrn LIKE ?)
                               ORDER BY id DESC LIMIT 20""", (like, like)).fetchall():
            found.append({"p": p, "admission": current_admission(db, p["id"]),
                          "active": db.execute("SELECT id FROM icu_episodes WHERE patient_id = ? AND status = 'Active'",
                                               (p["id"],)).fetchone()})
    return render_template("icu/admit.html", q=q, found=found, sources=SOURCES)


@bp.route("/<int:iid>")
@requires("icu", "view")
def view(iid):
    db = get_db()
    e = _episode(db, iid)
    devs = [{"d": d, "days": device_days(d)} for d in _devices(db, iid)]
    return render_template("icu/view.html", e=e, rows=with_alerts(_obs(db, iid), e["weight_kg"], e["unit"], age_years(e["date_of_birth"])),
                           devices=devs, units=UNITS, rhythms=RHYTHMS,
                           support=SUPPORT, vent_modes=VENT_MODES, vasopressors=VASOPRESSORS, device_kinds=DEVICES,
                           end_statuses=END_STATUSES, now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
                           **scores_context(db, e))


@bp.route("/<int:iid>/obs", methods=("POST",))
@requires("icu", "create")
def add_obs(iid):
    """Record a flowsheet entry (any of the values; time not in the future, not before the last entry)."""
    db = get_db()
    e = _episode(db, iid)
    back = redirect(url_for("icu.view", iid=iid) + "#obs")
    if e["status"] != "Active":
        flash("This ICU episode has ended.", "error")
        return back
    f = request.form
    errors = []
    at = _when(f.get("observed_at"), errors, "Enter the time of the observation.")
    prev = db.execute("SELECT * FROM icu_obs WHERE episode_id = ? ORDER BY observed_at DESC, id DESC LIMIT 1",
                      (iid,)).fetchone()
    if at and prev and at < prev["observed_at"]:
        errors.append("The observation time can't be before the last observation.")
    vals = {"temperature": _num(f, "temperature", 25, 45, "Temperature (°C)", errors, True),
            "heart_rate": _num(f, "heart_rate", 0, 300, "Heart rate", errors),
            "resp_rate": _num(f, "resp_rate", 0, 80, "Respiratory rate", errors),
            "sbp": _num(f, "sbp", 20, 300, "Systolic BP", errors), "dbp": _num(f, "dbp", 10, 200, "Diastolic BP", errors),
            "map": _num(f, "map", 10, 250, "Mean arterial pressure", errors),
            "spo2": _num(f, "spo2", 30, 100, "SpO2 (%)", errors),
            "gcs_e": _num(f, "gcs_e", 1, 4, "GCS eyes", errors), "gcs_v": _num(f, "gcs_v", 1, 5, "GCS verbal", errors),
            "gcs_m": _num(f, "gcs_m", 1, 6, "GCS motor", errors), "rass": _num(f, "rass", -5, 4, "RASS", errors),
            "cpot": _num(f, "cpot", 0, 8, "CPOT pain score", errors),
            "fio2": _num(f, "fio2", 21, 100, "FiO2 (%)", errors), "peep": _num(f, "peep", 0, 30, "PEEP", errors, True),
            "tidal_ml": _num(f, "tidal_ml", 50, 1500, "Tidal volume (mL)", errors),
            "vent_rate": _num(f, "vent_rate", 0, 60, "Set rate", errors),
            "plateau": _num(f, "plateau", 0, 60, "Plateau pressure", errors, True),
            "ph": _num(f, "ph", 6.5, 8.0, "pH", errors, True), "pao2": _num(f, "pao2", 10, 700, "PaO2 (mmHg)", errors, True),
            "paco2": _num(f, "paco2", 5, 200, "PaCO2 (mmHg)", errors, True),
            "hco3": _num(f, "hco3", 1, 60, "HCO3 (mmol/L)", errors, True),
            "lactate": _num(f, "lactate", 0, 30, "Lactate (mmol/L)", errors, True),
            "vaso_dose": _num(f, "vaso_dose", 0, 50, "Vasopressor dose (µg/kg/min)", errors, True),
            "glucose": _num(f, "glucose", 0.5, 60, "Glucose (mmol/L)", errors, True),
            "intake_ml": _num(f, "intake_ml", 0, 10000, "Intake (mL)", errors, True),
            "urine_ml": _num(f, "urine_ml", 0, 5000, "Urine (mL)", errors, True),
            "chest_pain": _num(f, "chest_pain", 0, 10, "Chest pain (0–10)", errors)}
    if vals["map"] is None and vals["sbp"] is not None and vals["dbp"] is not None:
        vals["map"] = round((vals["sbp"] + 2 * vals["dbp"]) / 3)
    for key, options in (("resp_support", SUPPORT), ("vent_mode", VENT_MODES), ("vasopressor", VASOPRESSORS), ("rhythm", RHYTHMS)):
        v = f.get(key) or None
        if v and v not in options:
            errors.append("Choose a value from the list.")
            v = None
        vals[key] = v
    if vals["vaso_dose"] is not None and not vals["vasopressor"]:
        errors.append("Choose the vasopressor for the dose.")
    vals["note"] = (f.get("note") or "").strip()[:500] or None
    if not errors and all(vals[k] is None for k in vals):
        errors.append("Enter at least one observation.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    cols = list(vals)
    oid = db.execute(f"""INSERT INTO icu_obs (episode_id, observed_at, {', '.join(cols)}, recorded_by)
                         VALUES (?, ?, {', '.join('?' * len(cols))}, ?)""",
                     (iid, at, *[vals[c] for c in cols], g.user["id"])).lastrowid
    audit("create", "icu_obs", oid)
    db.commit()
    new = db.execute("SELECT * FROM icu_obs WHERE id = ?", (oid,)).fetchone()
    alerts = obs_alerts(new, prev, e["weight_kg"], e["unit"], age_years(e["date_of_birth"]))
    if alerts:
        flash("Observation recorded. Check the flagged values.", "error")
    else:
        flash("Observation recorded.", "success")
    return back


@bp.route("/<int:iid>/device", methods=("POST",))
@requires("icu", "create")
def add_device(iid):
    db = get_db()
    e = _episode(db, iid)
    back = redirect(url_for("icu.view", iid=iid) + "#devices")
    f = request.form
    errors = []
    kind = f.get("kind")
    if e["status"] != "Active":
        errors.append("This ICU episode has ended.")
    if kind not in DEVICES:
        errors.append("Choose the device.")
    at = _when(f.get("inserted_at"), errors, "Enter the insertion time.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    did = db.execute("""INSERT INTO icu_devices (episode_id, kind, site, inserted_at, note, recorded_by)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (iid, kind, (f.get("site") or "").strip()[:100] or None, at,
                      (f.get("note") or "").strip()[:300] or None, g.user["id"])).lastrowid
    audit("create", "icu_device", did)
    db.commit()
    flash("Device recorded.", "success")
    return back


@bp.route("/<int:iid>/device/<int:did>/remove", methods=("POST",))
@requires("icu", "create")
def remove_device(iid, did):
    db = get_db()
    _episode(db, iid)
    d = db.execute("SELECT * FROM icu_devices WHERE id = ? AND episode_id = ?", (did, iid)).fetchone()
    if d is None:
        abort(404)
    back = redirect(url_for("icu.view", iid=iid) + "#devices")
    errors = []
    at = _when(request.form.get("removed_at"), errors, "Enter the removal time.")
    if d["removed_at"]:
        errors.append("This device is already removed.")
    elif at and at < d["inserted_at"]:
        errors.append("The removal time can't be before the insertion.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    db.execute("UPDATE icu_devices SET removed_at = ?, removed_by = ? WHERE id = ?", (at, g.user["id"], did))
    audit("remove", "icu_device", did)
    db.commit()
    flash("Device removed.", "success")
    return back


@bp.route("/<int:iid>/end", methods=("POST",))
@requires("icu", "edit")
def end(iid):
    """End the ICU episode (note required); devices still in are recorded as removed at the end."""
    db = get_db()
    e = _episode(db, iid)
    status = request.form.get("status")
    note = (request.form.get("end_note") or "").strip()[:500]
    if e["status"] != "Active":
        flash("This ICU episode has ended.", "error")
    elif status not in END_STATUSES:
        flash("Choose how the episode ended.", "error")
    elif not note:
        flash("Enter a note.", "error")
    else:
        db.execute("""UPDATE icu_episodes SET status = ?, end_note = ?, ended_at = datetime('now', 'localtime'), ended_by = ?
                      WHERE id = ?""", (status, note, g.user["id"], iid))
        db.execute("""UPDATE icu_devices SET removed_at = datetime('now', 'localtime'), removed_by = ?
                      WHERE episode_id = ? AND removed_at IS NULL""", (g.user["id"], iid))
        audit("end", "icu_episode", iid, status)
        amb_req_no = None
        if status == "Transferred to another hospital":
            from .ambulance import create_request_from_source
            from .ipd import ADM_SQL  # the current bed is the admission's main bed stay (admissions has no bed column)
            adm = db.execute(f"{ADM_SQL} WHERE a.id = ?", (e["admission_id"],)).fetchone()
            from_loc = f"ICU {adm['bed_no']}" if adm and adm["bed_no"] else "ICU"
            _rid, amb_req_no = create_request_from_source(
                db, source="ICU transfer", patient_id=e["patient_id"], encounter_id=adm["encounter_id"] if adm else None,
                admission_id=e["admission_id"], icu_episode_id=iid, from_location=from_loc,
                to_location=(request.form.get("transfer_to") or "Another hospital"),
                urgency="Urgent", level_needed="Critical care", note=note)
        db.commit()
        msg = "ICU episode ended."
        if amb_req_no:
            msg += f" Transport request {amb_req_no} created."
        flash(msg, "success")
    return redirect(url_for("icu.view", iid=iid))


# ---------------------------------------------------------------- I2: APACHE II, daily SOFA, discharge summary

CHRONIC = ["None", "Elective postoperative", "Non-operative or emergency postoperative"]


def _band(v, bands):
    """Points for v from [(low inclusive, high inclusive, points)] (None when v is None or outside every band)."""
    if v is None:
        return None
    for lo, hi, pts in bands:
        if (lo is None or v >= lo) and (hi is None or v <= hi):
            return pts
    return None


APACHE_BANDS = {
    "temperature": [(41, None, 4), (39, 40.99, 3), (38.5, 38.99, 1), (36, 38.49, 0), (34, 35.99, 1), (32, 33.99, 2),
                    (30, 31.99, 3), (None, 29.99, 4)],
    "map": [(160, None, 4), (130, 159, 3), (110, 129, 2), (70, 109, 0), (50, 69, 2), (None, 49, 4)],
    "heart_rate": [(180, None, 4), (140, 179, 3), (110, 139, 2), (70, 109, 0), (55, 69, 2), (40, 54, 3), (None, 39, 4)],
    "resp_rate": [(50, None, 4), (35, 49, 3), (25, 34, 1), (12, 24, 0), (10, 11, 1), (6, 9, 2), (None, 5, 4)],
    "ph": [(7.7, None, 4), (7.6, 7.699, 3), (7.5, 7.599, 1), (7.33, 7.499, 0), (7.25, 7.329, 2), (7.15, 7.249, 3),
           (None, 7.149, 4)],
    "sodium": [(180, None, 4), (160, 179.9, 3), (155, 159.9, 2), (150, 154.9, 1), (130, 149.9, 0), (120, 129.9, 2),
               (111, 119.9, 3), (None, 110.9, 4)],
    "potassium": [(7, None, 4), (6, 6.99, 3), (5.5, 5.99, 1), (3.5, 5.49, 0), (3, 3.49, 1), (2.5, 2.99, 2),
                  (None, 2.49, 4)],
    "creatinine_mg": [(3.5, None, 4), (2, 3.49, 3), (1.5, 1.99, 2), (0.6, 1.49, 0), (None, 0.59, 2)],
    "hematocrit": [(60, None, 4), (50, 59.9, 2), (46, 49.9, 1), (30, 45.9, 0), (20, 29.9, 2), (None, 19.9, 4)],
    "wbc": [(40, None, 4), (20, 39.9, 2), (15, 19.9, 1), (3, 14.9, 0), (1, 2.9, 2), (None, 0.99, 4)],
    "age": [(75, None, 6), (65, 74, 5), (55, 64, 3), (45, 54, 2), (None, 44, 0)],
}


def apache_oxygenation(fio2, pao2, paco2):
    """FiO2 ≥ 50 %: A–a gradient points; below: PaO2 points (None without the values)."""
    if pao2 is None:
        return None
    f = (fio2 or 21) / 100.0
    if f >= 0.5:
        if paco2 is None:
            return None
        aa = f * 713 - paco2 / 0.8 - pao2
        return _band(aa, [(500, None, 4), (350, 499.99, 3), (200, 349.99, 2), (None, 199.99, 0)])
    return _band(pao2, [(70.01, None, 0), (61, 70, 1), (55, 60.99, 3), (None, 54.99, 4)])


def apache_score(a):
    """(total, {part: points}, missing parts) for an `icu_apache` row / dict. Creatinine in µmol/L (doubled points with
    acute renal failure); missing values count 0 and are listed."""
    parts = {}
    for key in ("temperature", "map", "heart_rate", "resp_rate", "ph", "sodium", "potassium", "hematocrit", "wbc", "age"):
        parts[key] = _band(a[key], APACHE_BANDS[key])
    cr = a["creatinine"]
    pts = _band(cr / 88.4 if cr is not None else None, APACHE_BANDS["creatinine_mg"])
    parts["creatinine"] = pts * 2 if pts is not None and a["acute_renal_failure"] else pts
    parts["oxygenation"] = apache_oxygenation(a["fio2"], a["pao2"], a["paco2"])
    parts["gcs"] = 15 - a["gcs"] if a["gcs"] is not None else None
    parts["chronic_health"] = {"None": 0, "Elective postoperative": 2,
                               "Non-operative or emergency postoperative": 5}.get(a["chronic_health"], 0)
    missing = [k for k, v in parts.items() if v is None]
    return sum(v for v in parts.values() if v is not None), parts, missing


def sofa_score(s):
    """(total, {organ: points}) for an `icu_sofa` row / dict (missing values count 0). Bilirubin / creatinine in µmol/L,
    platelets ×10⁹/L, vasopressors µg/kg/min (dopamine / dobutamine µg/kg/min too), urine mL for the day."""
    pf = s["pf_ratio"]
    if pf is None:
        resp = None
    elif pf < 100 and s["ventilated"]:
        resp = 4
    elif pf < 200 and s["ventilated"]:
        resp = 3
    else:
        resp = _band(pf, [(400, None, 0), (300, 399.99, 1), (None, 299.99, 2)])
    coag = _band(s["platelets"], [(150, None, 0), (100, 149.99, 1), (50, 99.99, 2), (20, 49.99, 3), (None, 19.99, 4)])
    liver = _band(s["bilirubin"], [(None, 19.99, 0), (20, 32.99, 1), (33, 101.99, 2), (102, 204, 3), (204.01, None, 4)])
    dop, dob, adr, nor = (s["dopamine"] or 0), (s["dobutamine"] or 0), (s["adrenaline"] or 0), (s["noradrenaline"] or 0)
    if dop > 15 or adr > 0.1 or nor > 0.1:
        cv = 4
    elif dop > 5 or adr > 0 or nor > 0:
        cv = 3
    elif dop > 0 or dob > 0:
        cv = 2
    elif s["map"] is not None:
        cv = 1 if s["map"] < 70 else 0
    else:
        cv = None
    cns = _band(s["gcs"], [(15, None, 0), (13, 14, 1), (10, 12, 2), (6, 9, 3), (None, 5, 4)])
    renal = _band(s["creatinine"], [(None, 109.99, 0), (110, 170.99, 1), (171, 299.99, 2), (300, 440, 3), (440.01, None, 4)])
    if s["urine_ml"] is not None:
        uo = 4 if s["urine_ml"] < 200 else 3 if s["urine_ml"] < 500 else 0
        renal = max(renal or 0, uo)
    parts = {"Respiration": resp, "Coagulation": coag, "Liver": liver, "Cardiovascular": cv,
             "Central nervous system": cns, "Renal": renal}
    return sum(v for v in parts.values() if v is not None), parts


def _first_day(obs, e):
    start = e["started_at"][:16]
    try:
        end = (datetime.strptime(start, "%Y-%m-%d %H:%M") + timedelta(hours=24)).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return obs
    return [o for o in obs if start <= o["observed_at"][:16] <= end] or obs[:1]


def _worst(obs, key, bands):
    """The flowsheet value with the most APACHE points (ties: the latest)."""
    best = None
    for o in obs:
        v = o[key]
        if v is None:
            continue
        pts = _band(v, bands) or 0
        if best is None or pts >= best[0]:
            best = (pts, v)
    return best[1] if best else None


def apache_prefill(db, e):
    """Worst values of the first 24 h from the flowsheet, the patient's age; labs are entered by hand."""
    obs = _first_day(_obs(db, e["id"]), e)
    pre = {k: _worst(obs, k, APACHE_BANDS[k]) for k in ("temperature", "map", "heart_rate", "resp_rate", "ph")}
    gcs_vals = [gcs(o) for o in obs if gcs(o) is not None]
    pre["gcs"] = min(gcs_vals) if gcs_vals else None
    ox = [(apache_oxygenation(o["fio2"], o["pao2"], o["paco2"]) or 0, o) for o in obs if o["pao2"] is not None]
    if ox:
        o = max(ox, key=lambda x: x[0])[1]
        pre.update(fio2=o["fio2"], pao2=o["pao2"], paco2=o["paco2"])
    try:
        born = date.fromisoformat(e["date_of_birth"][:10])
        today = date.fromisoformat(e["started_at"][:10])
        pre["age"] = today.year - born.year - ((today.month, today.day) < (born.month, born.day))
    except (TypeError, ValueError):
        pass
    return pre


def sofa_prefill(db, e, day):
    """The day's flowsheet: worst P/F (ventilated if on invasive ventilation), lowest MAP, highest vasopressor doses,
    lowest GCS, total urine; labs are entered by hand."""
    obs = [o for o in _obs(db, e["id"]) if o["observed_at"][:10] == day]
    pre = {}
    pfs = [(pf_ratio(o), o) for o in obs if pf_ratio(o) is not None]
    if pfs:
        pf, o = min(pfs, key=lambda x: x[0])
        pre.update(pf_ratio=pf, ventilated=1 if o["resp_support"] == "Invasive ventilation" else 0)
    maps = [o["map"] for o in obs if o["map"] is not None]
    if maps:
        pre["map"] = min(maps)
    for drug, col in (("Dopamine", "dopamine"), ("Dobutamine", "dobutamine"), ("Adrenaline", "adrenaline"),
                      ("Noradrenaline", "noradrenaline")):
        doses = [o["vaso_dose"] for o in obs if o["vasopressor"] == drug and o["vaso_dose"] is not None]
        if doses:
            pre[col] = max(doses)
    gv = [gcs(o) for o in obs if gcs(o) is not None]
    if gv:
        pre["gcs"] = min(gv)
    urine = [o["urine_ml"] for o in obs if o["urine_ml"] is not None]
    if urine:
        pre["urine_ml"] = round(sum(urine))
    return pre


def ventilator_days(obs):
    """Calendar days with at least one entry on invasive ventilation."""
    return len({o["observed_at"][:10] for o in obs if o["resp_support"] == "Invasive ventilation"})


def scores_context(db, e):
    """APACHE II, the SOFA days (with the change from the previous day) and the ventilator / device days."""
    a = db.execute("SELECT * FROM icu_apache WHERE episode_id = ?", (e["id"],)).fetchone()
    sofa, prev = [], None
    for s in db.execute("SELECT * FROM icu_sofa WHERE episode_id = ? ORDER BY day", (e["id"],)).fetchall():
        total, parts = sofa_score(s)
        sofa.append({"s": s, "total": total, "parts": parts, "delta": total - prev if prev is not None else None})
        prev = total
    devices = _devices(db, e["id"])
    return {"scores_built": True, "apache": a, "apache_score": apache_score(a) if a else None, "sofa": sofa,
            "vent_days": ventilator_days(_obs(db, e["id"])),
            "device_totals": {k: sum(device_days(d) or 0 for d in devices if d["kind"] == k)
                              for k in DEVICES if any(d["kind"] == k for d in devices)},
            "today_iso": date.today().isoformat()}


APACHE_FIELDS = [("temperature", 25, 45, "Temperature (°C)", True), ("map", 10, 250, "Mean arterial pressure", False),
                 ("heart_rate", 0, 300, "Heart rate", False), ("resp_rate", 0, 80, "Respiratory rate", False),
                 ("fio2", 21, 100, "FiO2 (%)", False), ("pao2", 10, 700, "PaO2 (mmHg)", True),
                 ("paco2", 5, 200, "PaCO2 (mmHg)", True), ("ph", 6.5, 8.0, "pH", True),
                 ("sodium", 90, 220, "Sodium (mmol/L)", True), ("potassium", 1, 12, "Potassium (mmol/L)", True),
                 ("creatinine", 10, 3000, "Creatinine (µmol/L)", True), ("hematocrit", 5, 80, "Haematocrit (%)", True),
                 ("wbc", 0, 300, "White cells (×10⁹/L)", True), ("gcs", 3, 15, "GCS (lowest)", False),
                 ("age", 16, 120, "Age (years)", False)]
SOFA_FIELDS = [("pf_ratio", 10, 700, "P/F ratio", False), ("platelets", 0, 2000, "Platelets (×10⁹/L)", True),
               ("bilirubin", 0, 1000, "Bilirubin (µmol/L)", True), ("map", 10, 250, "Lowest MAP", False),
               ("dopamine", 0, 50, "Dopamine (µg/kg/min)", True), ("dobutamine", 0, 50, "Dobutamine (µg/kg/min)", True),
               ("adrenaline", 0, 5, "Adrenaline (µg/kg/min)", True),
               ("noradrenaline", 0, 5, "Noradrenaline (µg/kg/min)", True), ("gcs", 3, 15, "GCS (lowest)", False),
               ("creatinine", 10, 3000, "Creatinine (µmol/L)", True), ("urine_ml", 0, 20000, "Urine (mL / day)", True)]


@bp.route("/<int:iid>/apache", methods=("GET", "POST"))
@requires("icu", "create")
def apache(iid):
    """APACHE II on admission: the worst values of the first 24 h (prefilled from the flowsheet), saved once and
    editable; the score is computed."""
    db = get_db()
    e = _episode(db, iid)
    row = db.execute("SELECT * FROM icu_apache WHERE episode_id = ?", (iid,)).fetchone()
    if request.method == "POST":
        f = request.form
        errors = []
        vals = {k: _num(f, k, lo, hi, label, errors, dec) for k, lo, hi, label, dec in APACHE_FIELDS}
        vals["acute_renal_failure"] = 1 if f.get("acute_renal_failure") else 0
        vals["chronic_health"] = f.get("chronic_health") if f.get("chronic_health") in CHRONIC else None
        if vals["chronic_health"] is None:
            errors.append("Choose the chronic health status.")
        if errors:
            for m in errors:
                flash(m, "error")
            return render_template("icu/apache.html", e=e, form=f, chronic=CHRONIC, fields=APACHE_FIELDS)
        cols = list(vals)
        if row:
            db.execute(f"UPDATE icu_apache SET {', '.join(c + ' = ?' for c in cols)}, recorded_by = ?, "
                       "recorded_at = datetime('now', 'localtime') WHERE id = ?", (*vals.values(), g.user["id"], row["id"]))
            audit("update", "icu_apache", row["id"])
        else:
            aid = db.execute(f"INSERT INTO icu_apache (episode_id, {', '.join(cols)}, recorded_by) VALUES "
                             f"(?, {', '.join('?' * len(cols))}, ?)", (iid, *vals.values(), g.user["id"])).lastrowid
            audit("create", "icu_apache", aid)
        db.commit()
        total, _parts, missing = apache_score(vals)
        flash(f"APACHE II saved: {total}.", "success")
        if missing:
            flash("Some values are missing and count as normal (0 points).", "warning")
        return redirect(url_for("icu.view", iid=iid) + "#scores")
    form = dict(row) if row else apache_prefill(db, e)
    return render_template("icu/apache.html", e=e, form=form, chronic=CHRONIC, fields=APACHE_FIELDS)


@bp.route("/<int:iid>/sofa", methods=("GET", "POST"))
@requires("icu", "create")
def sofa(iid):
    """The day's SOFA (one per day; prefilled from that day's flowsheet, labs by hand); the score is computed."""
    db = get_db()
    e = _episode(db, iid)
    day = (request.values.get("day") or date.today().isoformat())[:10]
    try:
        date.fromisoformat(day)
    except ValueError:
        abort(400)
    if day > date.today().isoformat() or day < e["started_at"][:10]:
        flash("Choose a day of the ICU stay.", "error")
        return redirect(url_for("icu.view", iid=iid) + "#scores")
    row = db.execute("SELECT * FROM icu_sofa WHERE episode_id = ? AND day = ?", (iid, day)).fetchone()
    if request.method == "POST":
        f = request.form
        errors = []
        vals = {k: _num(f, k, lo, hi, label, errors, dec) for k, lo, hi, label, dec in SOFA_FIELDS}
        vals["ventilated"] = 1 if f.get("ventilated") else 0
        if errors:
            for m in errors:
                flash(m, "error")
            return render_template("icu/sofa.html", e=e, form=f, day=day, fields=SOFA_FIELDS)
        cols = list(vals)
        if row:
            db.execute(f"UPDATE icu_sofa SET {', '.join(c + ' = ?' for c in cols)}, recorded_by = ?, "
                       "recorded_at = datetime('now', 'localtime') WHERE id = ?", (*vals.values(), g.user["id"], row["id"]))
            audit("update", "icu_sofa", row["id"])
        else:
            sid = db.execute(f"INSERT INTO icu_sofa (episode_id, day, {', '.join(cols)}, recorded_by) VALUES "
                             f"(?, ?, {', '.join('?' * len(cols))}, ?)", (iid, day, *vals.values(), g.user["id"])).lastrowid
            audit("create", "icu_sofa", sid)
        db.commit()
        flash(f"SOFA saved: {sofa_score(vals)[0]}.", "success")
        return redirect(url_for("icu.view", iid=iid) + "#scores")
    form = dict(row) if row else sofa_prefill(db, e, day)
    return render_template("icu/sofa.html", e=e, form=form, day=day, fields=SOFA_FIELDS)


@bp.route("/<int:iid>/summary")
@requires("icu", "print")
def summary(iid):
    """The ICU discharge summary (audited): reason, course, scores, ventilator and device days, outcome."""
    db = get_db()
    e = _episode(db, iid)
    obs = _obs(db, iid)
    supports = [o["resp_support"] for o in obs if o["resp_support"]]
    order = {s: i for i, s in enumerate(SUPPORT)}
    course = {"max_support": max(supports, key=lambda s: order.get(s, 0)) if supports else None,
              "vasopressors": sorted({o["vasopressor"] for o in obs if o["vasopressor"]}),
              "max_lactate": max((o["lactate"] for o in obs if o["lactate"] is not None), default=None),
              "entries": len(obs)}
    audit("print", "icu_episode", iid)
    db.commit()
    return render_template("icu/summary.html", e=e, course=course,
                           devices=[{"d": d, "days": device_days(d)} for d in _devices(db, iid)],
                           **scores_context(db, e))
