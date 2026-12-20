"""Neonatal ICU (N1): the clinical episode on a baby's ADT admission and the NICU flowsheet.

The bed, the IP account and the infant wristband belong to ADT; a NICU episode (`nicu_episodes`) adds the neonatal
record on top of the baby's current admission. Birth gestation and weight come from the delivery (`ob_babies`) when the
baby was born here. Flowsheet alerts use neonatal ranges and are computed from each entry, never stored.
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("nicu", __name__, url_prefix="/nicu")

STATUSES = ["Active", "Discharged", "Transferred", "Died"]
END_STATUSES = ["Discharged", "Transferred", "Died"]
SUPPORT = ["Room air", "Oxygen", "High-flow", "CPAP", "Ventilator"]
FEEDS = ["Breast milk", "Donor milk", "Formula", "Nil by mouth", "IV only"]
ALERTS = ["Temperature below 36.5 or above 37.5 °C", "Heart rate below 100 or above 180",
          "Respiratory rate below 30 or above 60", "SpO2 below 90 %",
          "SpO2 above 95 % on oxygen (born before 32 weeks: ROP risk)", "FiO2 above 40 %",
          "Glucose below 2.6 mmol/L", "Mean BP below the gestational age in weeks"]


def obs_alerts(o, birth_weeks):
    """The neonatal alerts of one flowsheet entry (ALERTS texts)."""
    out = []
    if o["temperature"] is not None and (o["temperature"] < 36.5 or o["temperature"] > 37.5):
        out.append(ALERTS[0])
    if o["heart_rate"] is not None and (o["heart_rate"] < 100 or o["heart_rate"] > 180):
        out.append(ALERTS[1])
    if o["resp_rate"] is not None and (o["resp_rate"] < 30 or o["resp_rate"] > 60):
        out.append(ALERTS[2])
    if o["spo2"] is not None and o["spo2"] < 90:
        out.append(ALERTS[3])
    on_oxygen = o["resp_support"] not in (None, "", "Room air") and (o["fio2"] or 21) > 21
    if o["spo2"] is not None and o["spo2"] > 95 and on_oxygen and birth_weeks is not None and birth_weeks < 32:
        out.append(ALERTS[4])
    if o["fio2"] is not None and o["fio2"] > 40:
        out.append(ALERTS[5])
    if o["glucose"] is not None and o["glucose"] < 2.6:
        out.append(ALERTS[6])
    if o["mean_bp"] is not None and birth_weeks is not None and o["mean_bp"] < birth_weeks:
        out.append(ALERTS[7])
    return out


def birth_details(db, patient_id):
    """(ob_babies row, gestation weeks, days, birth weight) when the baby was born here, else (None, None, None, None)."""
    from .obstetrics import gest_days_now
    b = db.execute("""SELECT b.*, p.lmp_date, p.edd_date FROM ob_babies b JOIN ob_deliveries d ON d.id = b.delivery_id
                      JOIN ob_labours l ON l.id = d.labour_id JOIN ob_pregnancies p ON p.id = l.pregnancy_id
                      WHERE b.baby_patient_id = ? ORDER BY b.id DESC LIMIT 1""", (patient_id,)).fetchone()
    if b is None:
        return None, None, None, None
    days = gest_days_now(b, date.fromisoformat(b["born_at"][:10]))
    return b, (days // 7 if days is not None else None), (days % 7 if days is not None else None), b["weight_g"]


EP_SQL = """SELECT n.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, a.status AS admission_status,
                   a.encounter_id
            FROM nicu_episodes n JOIN patients p ON p.id = n.patient_id JOIN admissions a ON a.id = n.admission_id
            WHERE p.deleted = 0"""


def _episode(db, nid):
    e = db.execute(f"{EP_SQL} AND n.id = ?", (nid,)).fetchone()
    if e is None:
        abort(404)
    return e


def _obs(db, nid):
    return db.execute("""SELECT o.*, u.full_name AS recorded_by_name FROM nicu_obs o LEFT JOIN users u ON u.id = o.recorded_by
                         WHERE o.episode_id = ? ORDER BY o.observed_at, o.id""", (nid,)).fetchall()


def age_label(dob, now=None):
    """The baby's age as days (or hours on the first day)."""
    try:
        born = date.fromisoformat(dob[:10])
    except (TypeError, ValueError):
        return None
    return ((now or date.today()) - born).days


@bp.route("/")
@requires("nicu", "view")
def index():
    db = get_db()
    status = request.args.get("status") if request.args.get("status") in STATUSES else "Active"
    rows = []
    for e in db.execute(f"{EP_SQL} AND n.status = ? ORDER BY n.started_at DESC LIMIT 300", (status,)).fetchall():
        obs = _obs(db, e["id"])
        last = obs[-1] if obs else None
        rows.append({"e": e, "last": last, "alerts": obs_alerts(last, e["birth_gest_weeks"]) if last else [],
                     "age": age_label(e["date_of_birth"])})
    return render_template("nicu/index.html", rows=rows, status=status, statuses=STATUSES)


@bp.route("/admit", methods=("GET", "POST"))
@requires("nicu", "create")
def admit():
    """Start a NICU episode on the baby's current ADT admission (the baby must be admitted in ADT first)."""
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
            errors.append("Admit the baby in ADT first (bed, wristband and IP account), then start the NICU episode.")
        elif db.execute("SELECT 1 FROM nicu_episodes WHERE patient_id = ? AND status = 'Active'", (pid,)).fetchone():
            errors.append("This baby already has an active NICU episode.")
        reason = (f.get("reason") or "").strip()[:300]
        if not errors and not reason:
            errors.append("Enter the reason for NICU admission.")
        baby, weeks, days, weight = birth_details(db, pid)
        for name, lo, hi, label in (("birth_gest_weeks", 20, 44, "Gestation at birth (weeks)"),
                                    ("birth_gest_days", 0, 6, "Gestation at birth (days)"),
                                    ("birth_weight_g", 200, 7000, "Birth weight (g)")):
            v = (f.get(name) or "").strip()
            if v and (not v.isdigit() or not lo <= int(v) <= hi):
                errors.append(f"{label}: enter a whole number from {lo} to {hi}.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("nicu.admit", q=q or pt["mrn"]))
        num = lambda n, default: int(f.get(n)) if (f.get(n) or "").strip().isdigit() else default
        nid = db.execute("""INSERT INTO nicu_episodes (patient_id, admission_id, baby_id, reason, birth_gest_weeks,
                                                       birth_gest_days, birth_weight_g, started_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                         (pid, adm["id"], baby["id"] if baby else None, reason, num("birth_gest_weeks", weeks),
                          num("birth_gest_days", days), num("birth_weight_g", weight), g.user["id"])).lastrowid
        audit("create", "nicu_episode", nid)
        db.commit()
        flash("NICU episode started.", "success")
        return redirect(url_for("nicu.view", nid=nid))
    found = []
    if len(q) >= 2:
        like = f"%{q}%"
        for p in db.execute("""SELECT * FROM patients WHERE deleted = 0 AND (full_name LIKE ? OR mrn LIKE ?)
                               ORDER BY date_of_birth DESC, id DESC LIMIT 20""", (like, like)).fetchall():
            baby, weeks, days, weight = birth_details(db, p["id"])
            found.append({"p": p, "admission": current_admission(db, p["id"]), "weeks": weeks, "days": days,
                          "weight": weight, "age": age_label(p["date_of_birth"]),
                          "active": db.execute("SELECT id FROM nicu_episodes WHERE patient_id = ? AND status = 'Active'",
                                               (p["id"],)).fetchone()})
    return render_template("nicu/admit.html", q=q, found=found)


@bp.route("/<int:nid>")
@requires("nicu", "view")
def view(nid):
    db = get_db()
    e = _episode(db, nid)
    obs = _obs(db, nid)
    return render_template("nicu/view.html", e=e, rows=[{"o": o, "alerts": obs_alerts(o, e["birth_gest_weeks"])} for o in obs],
                           age=age_label(e["date_of_birth"]), support=SUPPORT, feeds=FEEDS, end_statuses=END_STATUSES,
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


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
    return round(n, 1) if decimal else n


@bp.route("/<int:nid>/obs", methods=("POST",))
@requires("nicu", "create")
def add_obs(nid):
    """Record a flowsheet entry (any of the values; time not in the future, not before the last entry)."""
    db = get_db()
    e = _episode(db, nid)
    back = redirect(url_for("nicu.view", nid=nid) + "#obs")
    if e["status"] != "Active":
        flash("This NICU episode has ended.", "error")
        return back
    f = request.form
    errors = []
    raw = (f.get("observed_at") or "").strip().replace("T", " ")
    try:
        at = datetime.strptime(raw[:16], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:00")
    except ValueError:
        at = None
        errors.append("Enter the time of the observation.")
    if at:
        last = db.execute("SELECT MAX(observed_at) FROM nicu_obs WHERE episode_id = ?", (nid,)).fetchone()[0]
        if at > datetime.now().strftime("%Y-%m-%d %H:%M:59"):
            errors.append("The observation time can't be in the future.")
        elif last and at < last:
            errors.append("The observation time can't be before the last observation.")
    vals = {"temperature": _num(f, "temperature", 30, 43, "Temperature (°C)", errors, True),
            "heart_rate": _num(f, "heart_rate", 30, 300, "Heart rate", errors),
            "resp_rate": _num(f, "resp_rate", 0, 150, "Respiratory rate", errors),
            "spo2": _num(f, "spo2", 30, 100, "SpO2 (%)", errors),
            "mean_bp": _num(f, "mean_bp", 10, 120, "Mean BP", errors),
            "glucose": _num(f, "glucose", 0, 40, "Glucose (mmol/L)", errors, True),
            "fio2": _num(f, "fio2", 21, 100, "FiO2 (%)", errors),
            "peep": _num(f, "peep", 0, 20, "PEEP", errors, True), "pip": _num(f, "pip", 0, 60, "PIP", errors, True),
            "vent_rate": _num(f, "vent_rate", 0, 150, "Ventilator rate", errors),
            "feed_ml": _num(f, "feed_ml", 0, 500, "Feed volume (mL)", errors, True),
            "iv_ml_h": _num(f, "iv_ml_h", 0, 100, "IV fluids (mL/h)", errors, True),
            "urine_ml": _num(f, "urine_ml", 0, 500, "Urine (mL)", errors, True),
            "bilirubin": _num(f, "bilirubin", 0, 900, "Bilirubin (µmol/L)", errors)}
    for key, options in (("resp_support", SUPPORT), ("feed_type", FEEDS)):
        v = f.get(key) or None
        if v and v not in options:
            errors.append("Choose a value from the list.")
            v = None
        vals[key] = v
    vals["stool"] = (f.get("stool") or "").strip()[:100] or None
    vals["note"] = (f.get("note") or "").strip()[:500] or None
    vals["phototherapy"] = 1 if f.get("phototherapy") else 0
    if not errors and all(vals[k] in (None, 0) for k in vals):
        errors.append("Enter at least one observation.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    cols = list(vals)
    oid = db.execute(f"""INSERT INTO nicu_obs (episode_id, observed_at, {', '.join(cols)}, recorded_by)
                         VALUES (?, ?, {', '.join('?' * len(cols))}, ?)""",
                     (nid, at, *[vals[c] for c in cols], g.user["id"])).lastrowid
    audit("create", "nicu_obs", oid)
    db.commit()
    alerts = obs_alerts(vals, e["birth_gest_weeks"])
    flash("Observation recorded." + (" Check the flagged values." if alerts else ""), "error" if alerts else "success")
    return back


@bp.route("/<int:nid>/end", methods=("POST",))
@requires("nicu", "edit")
def end(nid):
    """End the NICU episode: discharged (to the ward / home), transferred out, or died (note required)."""
    db = get_db()
    e = _episode(db, nid)
    status = request.form.get("status")
    note = (request.form.get("end_note") or "").strip()[:500]
    if e["status"] != "Active":
        flash("This NICU episode has ended.", "error")
    elif status not in END_STATUSES:
        flash("Choose how the episode ended.", "error")
    elif not note:
        flash("Enter a note.", "error")
    else:
        db.execute("""UPDATE nicu_episodes SET status = ?, end_note = ?, ended_at = datetime('now', 'localtime'), ended_by = ?
                      WHERE id = ?""", (status, note, g.user["id"], nid))
        audit("end", "nicu_episode", nid, status)
        db.commit()
        flash("NICU episode ended.", "success")
    return redirect(url_for("nicu.view", nid=nid))
