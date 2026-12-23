"""ICU2: continuous infusions with a mL/h calculator, and CCU heart-attack (STEMI) times.

Infusions: a drug from the standard-concentration list (ISMP / Saudi critical-care practice: one standard strength
per drug) or a custom strength; the ordered dose in its unit and the weight give the pump rate in mL/h:
    mcg/kg/min → dose × kg × 60 ÷ 1000 mg/h;  mcg/min → dose × 60 ÷ 1000;  mg/kg/h → dose × kg;  mg/h, units/h → dose;
    units/kg/h → dose × kg;  mcg/h → dose ÷ 1000;  rate = (mg or units per hour) ÷ (amount ÷ volume).
Weight-based units need the episode weight. A dose above the drug's usual maximum needs a reason. A dose change
stops the running line and starts a new one (each rate kept); stopping needs nothing more. A second running line of the
same drug is refused.
CCU STEMI times (ACC/AHA, Saudi Heart Association STEMI programme): door-to-ECG ≤ 10 minutes, door-to-balloon
≤ 90 minutes (primary PCI), door-to-needle ≤ 30 minutes (thrombolysis); times in order, not in the future.
"""
from datetime import datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .modules import requires

bp = Blueprint("icuinf", __name__, url_prefix="/icu/infusions")

DOSE_UNITS = ("mcg/kg/min", "mcg/min", "mcg/h", "mg/kg/h", "mg/h", "units/kg/h", "units/h")
# drug: (amount, amount unit, volume mL, dose unit, usual maximum)
STANDARD = {
    "Noradrenaline": (4, "mg", 50, "mcg/kg/min", 1.0),
    "Adrenaline": (4, "mg", 50, "mcg/kg/min", 1.0),
    "Dopamine": (200, "mg", 50, "mcg/kg/min", 20),
    "Dobutamine": (250, "mg", 50, "mcg/kg/min", 20),
    "Vasopressin": (20, "units", 50, "units/h", 2.4),
    "Propofol 1 %": (500, "mg", 50, "mg/kg/h", 4),
    "Midazolam": (50, "mg", 50, "mg/h", 10),
    "Fentanyl": (1, "mg", 50, "mcg/h", 200),
    "Morphine": (50, "mg", 50, "mg/h", 10),
    "Dexmedetomidine": (0.4, "mg", 100, "mcg/kg/min", 0.025),
    "Heparin": (25000, "units", 50, "units/h", 2000),
    "Insulin (regular)": (50, "units", 50, "units/h", 20),
    "Amiodarone": (900, "mg", 500, "mg/h", 60),
    "Nitroglycerin": (50, "mg", 250, "mcg/min", 200),
    "Furosemide": (250, "mg", 50, "mg/h", 40),
}
STEMI_TARGETS = {"door_to_ecg": 10, "door_to_balloon": 90, "door_to_needle": 30}


def per_hour(dose, unit, kg):
    """mg/h (or units/h) for the dose."""
    return {"mcg/kg/min": lambda: dose * kg * 60 / 1000, "mcg/min": lambda: dose * 60 / 1000, "mcg/h": lambda: dose / 1000,
            "mg/kg/h": lambda: dose * kg, "mg/h": lambda: dose, "units/kg/h": lambda: dose * kg, "units/h": lambda: dose}[unit]()


def rate_ml_h(dose, unit, kg, amount, volume):
    conc = amount / volume
    return round(per_hour(dose, unit, kg) / conc, 2)


def _episode(db, iid):
    e = db.execute("SELECT i.*, p.full_name AS patient_name, p.mrn FROM icu_episodes i JOIN patients p ON p.id = i.patient_id WHERE i.id = ?",
                   (iid,)).fetchone()
    if e is None:
        abort(404)
    return e


@bp.route("/<int:iid>", methods=("GET", "POST"))
@requires("icu", "view")
def episode(iid):
    db = get_db()
    e = _episode(db, iid)
    if request.method == "POST":
        from .modules import require
        require("icu", "create")
        f = request.form
        back = redirect(url_for("icuinf.episode", iid=iid))
        drug = " ".join((f.get("drug") or "").split())[:80]
        std = STANDARD.get(drug)
        try:
            dose = f.get("dose", type=finite_float)
            amount = f.get("amount", type=finite_float) or (std[0] if std else None)
            volume = f.get("volume", type=finite_float) or (std[2] if std else None)
        except ValueError:
            dose = amount = volume = None
        unit = f.get("unit") or (std[3] if std else None)
        replaces = f.get("replaces", type=int)
        problem = None
        if e["status"] != "Active":
            problem = "This ICU episode has ended."
        elif not drug or unit not in DOSE_UNITS or not dose or dose <= 0 or not amount or amount <= 0 or not volume or volume <= 0:
            problem = "Enter the drug, its strength (amount in volume), the dose and its unit."
        elif "/kg/" in unit and not e["weight_kg"]:
            problem = "A weight-based dose needs the patient's weight on the ICU episode."
        elif std and dose > std[4] and not (f.get("reason") or "").strip():
            problem = "The dose is above the usual maximum for this drug: give the reason."
        elif not replaces and db.execute("SELECT 1 FROM icu_infusions WHERE episode_id = ? AND drug = ? AND stopped_at IS NULL", (iid, drug)).fetchone():
            problem = "This drug is already running: change its dose instead."
        if problem:
            flash(problem, "error")
            return back
        rate = rate_ml_h(dose, unit, e["weight_kg"] or 0, amount, volume)
        if replaces:
            old = db.execute("SELECT * FROM icu_infusions WHERE id = ? AND episode_id = ? AND stopped_at IS NULL", (replaces, iid)).fetchone()
            if old is None or old["drug"] != drug:
                flash("Choose a running line of the same drug.", "error")
                return back
            db.execute("UPDATE icu_infusions SET stopped_at = datetime('now', 'localtime'), stopped_by = ?, stop_reason = 'Dose changed' WHERE id = ?",
                       (g.user["id"], replaces))
        nid = db.execute("""INSERT INTO icu_infusions (episode_id, drug, amount, amount_unit, volume_ml, dose, dose_unit, weight_kg, rate_ml_h,
                            above_max_reason, started_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (iid, drug, amount, "units" if unit.startswith("units") else "mg", volume, dose, unit, e["weight_kg"], rate,
                          (f.get("reason") or "").strip()[:300] or None, g.user["id"])).lastrowid
        audit("infusion", "icu_episode", iid, f"{drug} {dose} {unit} = {rate} mL/h")
        db.commit()
        flash(f"{drug}: {dose} {unit} = {rate} mL/h.", "success")
        return back
    rows = db.execute("SELECT * FROM icu_infusions WHERE episode_id = ? ORDER BY stopped_at IS NOT NULL, started_at DESC", (iid,)).fetchall()
    stemi = db.execute("SELECT * FROM icu_stemi WHERE episode_id = ?", (iid,)).fetchone()
    return render_template("icu/infusions.html", e=e, rows=rows, standard=STANDARD, units=DOSE_UNITS, stemi=stemi,
                           stemi_times=stemi_figures(stemi) if stemi else None, targets=STEMI_TARGETS)


@bp.route("/line/<int:lid>/stop", methods=("POST",))
@requires("icu", "create")
def stop(lid):
    db = get_db()
    r = db.execute("SELECT * FROM icu_infusions WHERE id = ?", (lid,)).fetchone()
    if r is None:
        abort(404)
    if r["stopped_at"]:
        flash("This infusion is already stopped.", "error")
    else:
        db.execute("UPDATE icu_infusions SET stopped_at = datetime('now', 'localtime'), stopped_by = ?, stop_reason = ? WHERE id = ?",
                   (g.user["id"], (request.form.get("reason") or "Stopped").strip()[:120], lid))
        audit("stop_infusion", "icu_episode", r["episode_id"], r["drug"])
        db.commit()
        flash("Infusion stopped.", "success")
    return redirect(url_for("icuinf.episode", iid=r["episode_id"]))


def _minutes(a, b):
    if not a or not b:
        return None
    return int((datetime.strptime(b[:16], "%Y-%m-%d %H:%M") - datetime.strptime(a[:16], "%Y-%m-%d %H:%M")).total_seconds() // 60)


def stemi_figures(s):
    return {"door_to_ecg": _minutes(s["door_at"], s["ecg_at"]), "door_to_balloon": _minutes(s["door_at"], s["balloon_at"]),
            "door_to_needle": _minutes(s["door_at"], s["needle_at"])}


@bp.route("/<int:iid>/stemi", methods=("POST",))
@requires("icu", "create")
def stemi(iid):
    db = get_db()
    e = _episode(db, iid)
    f = request.form
    back = redirect(url_for("icuinf.episode", iid=iid) + "#stemi")
    vals = {}
    for k in ("door_at", "ecg_at", "balloon_at", "needle_at"):
        raw = (f.get(k) or "").replace("T", " ").strip()[:16]
        if raw:
            try:
                vals[k] = datetime.strptime(raw, "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M")
            except ValueError:
                flash("Enter the times as date and time.", "error")
                return back
        else:
            vals[k] = None
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    if e["unit"] != "CCU":
        flash("STEMI times are recorded on a CCU episode.", "error")
    elif not vals["door_at"] or not vals["ecg_at"]:
        flash("Enter at least the arrival (door) and first ECG times.", "error")
    elif any(v and v > now for v in vals.values()):
        flash("The times can't be in the future.", "error")
    elif any(v and v < vals["door_at"] for v in vals.values()):
        flash("Every time comes after the arrival (door) time.", "error")
    elif vals["balloon_at"] and vals["needle_at"]:
        flash("Record primary PCI (balloon) or thrombolysis (needle), not both.", "error")
    else:
        db.execute("""INSERT INTO icu_stemi (episode_id, door_at, ecg_at, balloon_at, needle_at, recorded_by) VALUES (?, ?, ?, ?, ?, ?)
                      ON CONFLICT (episode_id) DO UPDATE SET door_at = excluded.door_at, ecg_at = excluded.ecg_at,
                      balloon_at = excluded.balloon_at, needle_at = excluded.needle_at, recorded_by = excluded.recorded_by""",
                   (iid, vals["door_at"], vals["ecg_at"], vals["balloon_at"], vals["needle_at"], g.user["id"]))
        audit("stemi", "icu_episode", iid)
        db.commit()
        fig = stemi_figures(vals)
        late = [k for k, v in fig.items() if v is not None and v > STEMI_TARGETS[k]]
        flash("STEMI times saved." if not late else "STEMI times saved – a target was missed: record the reason in the notes.",
              "success" if not late else "warning")
    return back
