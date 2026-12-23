"""Neonatal ICU (N1): the clinical episode on a baby's ADT admission and the NICU flowsheet.

The bed, the IP account and the infant wristband belong to ADT; a NICU episode (`nicu_episodes`) adds the neonatal
record on top of the baby's current admission. Birth gestation and weight come from the delivery (`ob_babies`) when the
baby was born here. Flowsheet alerts use neonatal ranges and are computed from each entry, never stored.
"""
from datetime import date, datetime, timedelta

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
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"), **n2_context(db, e))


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
        amb_req_no = None
        if status == "Transferred":
            from .ambulance import create_request_from_source
            from .ipd import ADM_SQL  # the current bed is the admission's main bed stay (admissions has no bed column)
            adm = db.execute(f"{ADM_SQL} WHERE a.id = ?", (e["admission_id"],)).fetchone()
            from_loc = f"NICU {adm['bed_no']}" if adm and adm["bed_no"] else "NICU"
            _rid, amb_req_no = create_request_from_source(
                db, source="NICU transfer", patient_id=e["patient_id"], encounter_id=adm["encounter_id"] if adm else None,
                admission_id=e["admission_id"], nicu_episode_id=nid, from_location=from_loc,
                to_location=(request.form.get("transfer_to") or "Another hospital"),
                urgency="Urgent", level_needed="Critical care", need_incubator=1, note=note)
        db.commit()
        msg = "NICU episode ended."
        if amb_req_no:
            msg += f" Transport request {amb_req_no} created."
        flash(msg, "success")
    return redirect(url_for("nicu.view", nid=nid))


# ---------------------------------------------------------------- N2: growth, screening, discharge summary

SCREEN_KINDS = ["ROP eye exam", "Cranial ultrasound", "Hearing"]
SCREEN_RESULTS = ["Normal", "Abnormal", "Refer"]
DUE_STATUSES = ["Done", "Due now", "Overdue", "Upcoming", "Not needed"]


def corrected_age(e, on=None):
    """(weeks, days) of postmenstrual age today: birth gestation + days since birth; None without both."""
    on = on or date.today()
    try:
        born = date.fromisoformat(e["date_of_birth"][:10])
    except (TypeError, ValueError):
        return None
    if e["birth_gest_weeks"] is None:
        return None
    total = e["birth_gest_weeks"] * 7 + (e["birth_gest_days"] or 0) + (on - born).days
    return total // 7, total % 7


def _pma_date(e, weeks):
    """The date the baby reaches this postmenstrual age (weeks)."""
    born = date.fromisoformat(e["date_of_birth"][:10])
    return born + timedelta(days=weeks * 7 - (e["birth_gest_weeks"] * 7 + (e["birth_gest_days"] or 0)))


def screening_due(e, screens, today=None):
    """Each screening item with its due window and status. ROP: born < 32 weeks or < 1500 g, first exam at 31 weeks
    corrected or 4 weeks of age, whichever is later; cranial ultrasound: born < 32 weeks, days 3–7 and 36 weeks
    corrected; hearing: every NICU baby before discharge."""
    today = today or date.today()
    try:
        born = date.fromisoformat(e["date_of_birth"][:10])
    except (TypeError, ValueError):
        return []
    weeks, weight = e["birth_gest_weeks"], e["birth_weight_g"]
    preterm = weeks is not None and weeks < 32
    done = {k: [s for s in screens if s["kind"] == k] for k in SCREEN_KINDS}
    items = []

    def add(label, kind, start, end, needed, nth=1):
        if not needed:
            items.append({"label": label, "kind": kind, "status": "Not needed", "start": None, "end": None})
            return
        if len(done[kind]) >= nth:
            status = "Done"
        elif end and today > end:
            status = "Overdue"
        elif start and today >= start:
            status = "Due now"
        else:
            status = "Upcoming"
        items.append({"label": label, "kind": kind, "status": status, "start": start, "end": end})
    rop_needed = preterm or (weight is not None and weight < 1500)
    rop_start = max(born + timedelta(days=28), _pma_date(e, 31)) if rop_needed and weeks is not None else \
        (born + timedelta(days=28) if rop_needed else None)
    add("First ROP eye exam", "ROP eye exam", rop_start, rop_start + timedelta(days=7) if rop_start else None, rop_needed)
    add("Cranial ultrasound (days 3–7)", "Cranial ultrasound", born + timedelta(days=3), born + timedelta(days=7), preterm)
    cus2 = _pma_date(e, 36) if preterm else None
    add("Cranial ultrasound (36 weeks corrected)", "Cranial ultrasound", cus2, cus2 + timedelta(days=7) if cus2 else None,
        preterm, nth=2)
    add("Hearing screen before discharge", "Hearing", born, None, True)
    return items


def weight_svg(birth_weight, growth, born):
    """Weight over days of life (server-side SVG) with the birth weight as a dashed line."""
    pts = []
    for r in growth:
        try:
            d = (date.fromisoformat(r["measured_on"]) - born).days
        except (TypeError, ValueError):
            continue
        if r["weight_g"]:
            pts.append((d, r["weight_g"]))
    if not pts:
        return ""
    if birth_weight:
        pts = [(0, birth_weight)] + pts
    days = max(28, max(d for d, _w in pts))
    lo = min(w for _d, w in pts) * 0.9
    hi = max(w for _d, w in pts) * 1.1
    w, h, left, top = 520, 220, 46, 10
    pw, ph = w - left - 10, h - top - 26
    x = lambda d: left + d / days * pw
    y = lambda g: top + (hi - g) / (hi - lo) * ph
    svg = [f'<svg class="growth" viewBox="0 0 {w} {h}" width="{w}" height="{h}" dir="ltr" role="img" aria-label="Weight">']
    for i in range(5):
        g_ = lo + (hi - lo) * i / 4
        svg.append(f'<line x1="{left}" y1="{y(g_):.1f}" x2="{left + pw}" y2="{y(g_):.1f}" stroke="#eee"/>'
                   f'<text x="2" y="{y(g_) + 4:.1f}" font-size="10">{int(g_)}</text>')
    for d in range(0, days + 1, 7):
        svg.append(f'<text x="{x(d) - 6:.1f}" y="{h - 8}" font-size="10">{d}d</text>')
    if birth_weight:
        svg.append(f'<line x1="{left}" y1="{y(birth_weight):.1f}" x2="{left + pw}" y2="{y(birth_weight):.1f}" '
                   f'stroke="#c77" stroke-dasharray="4"/>')
    svg.append('<polyline points="' + " ".join(f"{x(d):.1f},{y(g_):.1f}" for d, g_ in sorted(pts)) +
               '" fill="none" stroke="#26a" stroke-width="2"/>')
    svg += [f'<circle cx="{x(d):.1f}" cy="{y(g_):.1f}" r="3" fill="#26a"/>' for d, g_ in pts]
    svg.append("</svg>")
    return "".join(svg)


def regained_day(birth_weight, growth, born):
    """Day of life the baby first weighed the birth weight again after losing weight (None if not yet)."""
    lost = False
    for r in sorted(growth, key=lambda r: r["measured_on"]):
        if not r["weight_g"] or not birth_weight:
            continue
        if r["weight_g"] < birth_weight:
            lost = True
        elif lost:
            return (date.fromisoformat(r["measured_on"]) - born).days
    return None


def _growth(db, nid):
    return db.execute("SELECT * FROM nicu_growth WHERE episode_id = ? ORDER BY measured_on, id", (nid,)).fetchall()


def _screens(db, nid):
    return db.execute("""SELECT s.*, u.full_name AS recorded_by_name FROM nicu_screens s LEFT JOIN users u ON u.id = s.recorded_by
                         WHERE s.episode_id = ? ORDER BY s.done_on, s.id""", (nid,)).fetchall()


def n2_context(db, e):
    growth, screens = _growth(db, e["id"]), _screens(db, e["id"])
    try:
        born = date.fromisoformat(e["date_of_birth"][:10])
    except (TypeError, ValueError):
        born = None
    return {"growth": growth, "screens": screens, "corrected": corrected_age(e),
            "due": screening_due(e, screens), "weight_chart": weight_svg(e["birth_weight_g"], growth, born) if born else "",
            "regained": regained_day(e["birth_weight_g"], growth, born) if born else None,
            "screen_kinds": SCREEN_KINDS, "screen_results": SCREEN_RESULTS}


def _date(value, e, errors):
    try:
        d = date.fromisoformat((value or "").strip())
    except ValueError:
        errors.append("Enter a valid date.")
        return None
    if d > date.today():
        errors.append("The date can't be in the future.")
    elif e["date_of_birth"] and d.isoformat() < e["date_of_birth"][:10]:
        errors.append("The date can't be before the birth.")
    return d.isoformat()


@bp.route("/<int:nid>/growth", methods=("POST",))
@requires("nicu", "create")
def add_growth(nid):
    db = get_db()
    e = _episode(db, nid)
    f = request.form
    errors = []
    on = _date(f.get("measured_on"), e, errors)
    vals = {"weight_g": _num(f, "weight_g", 200, 9000, "Weight (g)", errors),
            "length_cm": _num(f, "length_cm", 20, 80, "Length (cm)", errors, True),
            "head_cm": _num(f, "head_cm", 15, 55, "Head circumference (cm)", errors, True)}
    if not errors and all(v is None for v in vals.values()):
        errors.append("Enter at least one measurement.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("nicu.view", nid=nid) + "#growth")
    gid = db.execute("""INSERT INTO nicu_growth (episode_id, measured_on, weight_g, length_cm, head_cm, recorded_by)
                        VALUES (?, ?, ?, ?, ?, ?)""", (nid, on, vals["weight_g"], vals["length_cm"], vals["head_cm"],
                                                       g.user["id"])).lastrowid
    audit("create", "nicu_growth", gid)
    db.commit()
    flash("Measurement recorded.", "success")
    return redirect(url_for("nicu.view", nid=nid) + "#growth")


@bp.route("/<int:nid>/screen", methods=("POST",))
@requires("nicu", "create")
def add_screen(nid):
    db = get_db()
    e = _episode(db, nid)
    f = request.form
    errors = []
    kind, result = f.get("kind"), f.get("result")
    on = _date(f.get("done_on"), e, errors)
    if kind not in SCREEN_KINDS:
        errors.append("Choose the screening.")
    if result not in SCREEN_RESULTS:
        errors.append("Choose the result.")
    finding = (f.get("finding") or "").strip()[:300] or None
    if result in ("Abnormal", "Refer") and not finding:
        errors.append("Describe the finding.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("nicu.view", nid=nid) + "#screening")
    sid = db.execute("""INSERT INTO nicu_screens (episode_id, kind, done_on, result, finding, follow_up, recorded_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (nid, kind, on, result, finding, (f.get("follow_up") or "").strip()[:300] or None,
                      g.user["id"])).lastrowid
    audit("create", "nicu_screen", sid)
    db.commit()
    flash("Screening result recorded.", "success")
    return redirect(url_for("nicu.view", nid=nid) + "#screening")


@bp.route("/<int:nid>/summary")
@requires("nicu", "print")
def summary(nid):
    """The NICU discharge summary (audited): birth details, course from the flowsheet, growth, screening, outcome."""
    db = get_db()
    e = _episode(db, nid)
    obs = _obs(db, nid)
    supports = [o["resp_support"] for o in obs if o["resp_support"]]
    order = {s: i for i, s in enumerate(SUPPORT)}
    course = {"max_support": max(supports, key=lambda s: order.get(s, 0)) if supports else None,
              "phototherapy": any(o["phototherapy"] for o in obs),
              "max_bilirubin": max((o["bilirubin"] for o in obs if o["bilirubin"] is not None), default=None),
              "alerts": sum(len(obs_alerts(o, e["birth_gest_weeks"])) for o in obs), "entries": len(obs)}
    audit("print", "nicu_episode", nid)
    db.commit()
    return render_template("nicu/summary.html", e=e, course=course, **n2_context(db, e))
