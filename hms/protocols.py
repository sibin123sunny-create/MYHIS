"""Clinical pharmacy CP5: PCA protocol, antimicrobial stewardship and adverse drug reaction (ADR) reports.

- **PCA** (patient-controlled analgesia): the doctor orders it on the IP chart (`pcadoc.order`: drug, concentration,
  bolus, lockout, basal rate, 1-hour or 4-hour limit, loading dose); nurses chart the monitoring (`pcanurse`: pain,
  sedation – Pasero Opioid-induced Sedation Scale –, respiratory rate, SpO2, attempts vs doses delivered, amount used).
  Alerts are computed: sedation 3–4, RR < 10, SpO2 < 92, the hourly / 4-hour limit exceeded, many unsuccessful demands
  with pain ≥ 7 (review the settings).
- **Stewardship:** generics flagged *restricted antimicrobial* on the Generic Master need approval (Approved / Declined
  with the indication) before they are dispensed; every active antimicrobial order gets a 72-hour review (Continue /
  De-escalate / IV to oral / Stop recommended), listed in the stewardship queue (`clinpharm` menu).
- **ADR reports** (Saudi Vigilance fields): suspect medicine, reaction, onset, seriousness, outcome, action taken,
  WHO-UMC causality, and whether / when it was sent to the SFDA with the reference.
"""
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires

doc = Blueprint("pcadoc", __name__, url_prefix="/emr/pca")
nurse = Blueprint("pcanurse", __name__, url_prefix="/nursing/pca")
amr = Blueprint("amr", __name__, url_prefix="/pharmacy/stewardship")
adr = Blueprint("adr", __name__, url_prefix="/pharmacy/adr")

PCA_DRUGS = ["Morphine", "Fentanyl", "Hydromorphone", "Pethidine", "Other"]
PCA_UNITS = ["mg", "microgram"]
LIMIT_KINDS = ["1-hour limit", "4-hour limit"]
POSS = {"S": "Sleeping, easy to arouse", "1": "Awake and alert", "2": "Slightly drowsy, easily aroused",
        "3": "Frequently drowsy, drifts off to sleep during conversation", "4": "Somnolent, minimal or no response"}
PCA_ALERTS = ["Sedation 3–4: stop the PCA and call the doctor", "Respiratory rate below 10",
              "SpO2 below 92 %", "Dose limit exceeded", "Many unsuccessful demands with pain ≥ 7: review the settings"]
AMR_DECISIONS = ["Approved", "Declined"]
REVIEW_DECISIONS = ["Continue", "De-escalate", "IV to oral", "Stop recommended"]
REVIEW_HOURS = 72
SERIOUSNESS = ["Non-serious", "Serious – hospitalisation", "Serious – life-threatening", "Serious – disability",
               "Serious – death", "Serious – other medically important"]
OUTCOMES = ["Recovered", "Recovering", "Not recovered", "Recovered with sequelae", "Fatal", "Unknown"]
ACTIONS_TAKEN = ["Drug withdrawn", "Dose reduced", "Dose not changed", "Not applicable"]
CAUSALITY = ["Certain", "Probable", "Possible", "Unlikely", "Conditional", "Unassessable"]


def _num(f, name, lo, hi, label, errors, required=False):
    v = (f.get(name) or "").strip()
    if not v:
        if required:
            errors.append(f"{label}: enter a value.")
        return None
    try:
        n = float(v)
    except ValueError:
        n = None
    if n is None or not lo <= n <= hi:
        errors.append(f"{label}: enter a number from {lo} to {hi}.")
        return None
    return round(n, 3)


# ---------------------------------------------------------------- PCA

def pca_alerts(p, o, recent):
    """The alerts of one PCA observation `o` for order `p`; `recent` = the order's observations up to it (for limits)."""
    out = []
    if o["sedation"] in ("3", "4"):
        out.append(PCA_ALERTS[0])
    if o["resp_rate"] is not None and o["resp_rate"] < 10:
        out.append(PCA_ALERTS[1])
    if o["spo2"] is not None and o["spo2"] < 92:
        out.append(PCA_ALERTS[2])
    if p["limit_dose"]:
        window = 1 if p["limit_kind"] == "1-hour limit" else 4
        try:
            at = datetime.strptime(o["observed_at"][:16], "%Y-%m-%d %H:%M")
        except ValueError:
            at = None
        if at:
            used = sum(r["amount_used"] or 0 for r in recent
                       if at - timedelta(hours=window) < datetime.strptime(r["observed_at"][:16], "%Y-%m-%d %H:%M") <= at)
            if used > p["limit_dose"] + 1e-9:
                out.append(PCA_ALERTS[3])
    if o["attempts"] and o["delivered"] is not None and o["pain"] is not None and o["pain"] >= 7 \
            and o["attempts"] >= 2 * max(o["delivered"], 1):
        out.append(PCA_ALERTS[4])
    return out


def _pca(db, pid):
    p = db.execute("""SELECT c.*, p.full_name AS patient_name, p.mrn, u.full_name AS ordered_by_name, a.encounter_id
                      FROM pca_orders c JOIN patients p ON p.id = c.patient_id JOIN admissions a ON a.id = c.admission_id
                      LEFT JOIN users u ON u.id = c.ordered_by WHERE c.id = ? AND p.deleted = 0""", (pid,)).fetchone()
    if p is None:
        abort(404)
    return p


def _obs_rows(db, p):
    rows, seen = [], []
    for o in db.execute("""SELECT o.*, u.full_name AS by_name FROM pca_obs o LEFT JOIN users u ON u.id = o.recorded_by
                           WHERE o.pca_id = ? ORDER BY o.observed_at, o.id""", (p["id"],)).fetchall():
        seen.append(o)
        rows.append({"o": o, "alerts": pca_alerts(p, o, seen)})
    return rows


@doc.route("/admission/<int:aid>", methods=("GET", "POST"))
@requires("emr_patients", "view")
def order(aid):
    """The doctor's PCA order (one active at a time) and its monitoring."""
    from .ipd import CURRENT, get_admission
    db = get_db()
    a = get_admission(aid)
    if request.method == "POST":
        if not can("emr_patients", "consult"):
            abort(403)
        f = request.form
        errors = []
        if a["status"] not in CURRENT:
            errors.append("The patient is not admitted.")
        elif db.execute("SELECT 1 FROM pca_orders WHERE admission_id = ? AND status = 'Active'", (aid,)).fetchone():
            errors.append("Stop the active PCA before ordering a new one.")
        drug, unit, limit_kind = f.get("drug"), f.get("unit"), f.get("limit_kind")
        if drug not in PCA_DRUGS:
            errors.append("Choose the drug.")
        if unit not in PCA_UNITS:
            errors.append("Choose the unit.")
        if limit_kind not in LIMIT_KINDS:
            errors.append("Choose the dose limit: 1 hour or 4 hours.")
        conc = _num(f, "concentration", 0.001, 1000, "Concentration (per mL)", errors, True)
        bolus = _num(f, "bolus", 0.001, 1000, "Bolus dose", errors, True)
        lockout = _num(f, "lockout_min", 5, 60, "Lockout (minutes)", errors, True)
        basal = _num(f, "basal_rate", 0, 100, "Basal rate (per hour)", errors)
        limit = _num(f, "limit_dose", 0.001, 5000, "Dose limit", errors, True)
        loading = _num(f, "loading_dose", 0, 1000, "Loading dose", errors)
        if not errors and bolus and lockout and limit:
            window_h = 1 if limit_kind == "1-hour limit" else 4
            if limit < bolus:
                errors.append("The dose limit is smaller than one bolus.")
            elif limit > (bolus * (60 / lockout) + (basal or 0)) * window_h + 1e-9:
                errors.append("The dose limit is more than the boluses the lockout allows: check the settings.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("pcadoc.order", aid=aid))
        pid = db.execute("""INSERT INTO pca_orders (admission_id, patient_id, drug, drug_other, unit, concentration, bolus,
                                lockout_min, basal_rate, limit_kind, limit_dose, loading_dose, note, ordered_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (aid, a["patient_id"], drug, (f.get("drug_other") or "").strip()[:60] or None, unit, conc, bolus,
                          lockout, basal or 0, limit_kind, limit, loading, (f.get("note") or "").strip()[:300] or None,
                          g.user["id"])).lastrowid
        audit("create", "pca_order", pid)
        db.commit()
        flash("PCA ordered.", "success")
        return redirect(url_for("pcadoc.order", aid=aid))
    orders = db.execute("SELECT * FROM pca_orders WHERE admission_id = ? ORDER BY id DESC", (aid,)).fetchall()
    return render_template("protocols/pca_order.html", a=a, orders=orders, drugs=PCA_DRUGS, units=PCA_UNITS,
                           limit_kinds=LIMIT_KINDS, can_write=can("emr_patients", "consult") and a["status"] in CURRENT)


@doc.route("/<int:pid>/stop", methods=("POST",))
@requires("emr_patients", "consult")
def stop(pid):
    db = get_db()
    p = _pca(db, pid)
    reason = (request.form.get("reason") or "").strip()[:300]
    if p["status"] != "Active":
        flash("This PCA is not active.", "error")
    elif not reason:
        flash("Enter the reason for stopping.", "error")
    else:
        db.execute("""UPDATE pca_orders SET status = 'Stopped', stop_reason = ?, stopped_at = datetime('now', 'localtime'),
                      stopped_by = ? WHERE id = ?""", (reason, g.user["id"], pid))
        audit("stop", "pca_order", pid)
        db.commit()
        flash("PCA stopped.", "success")
    return redirect(url_for("pcadoc.order", aid=p["admission_id"]))


@nurse.route("/")
@requires("nursing_mar", "view")
def index():
    """Active PCAs with the last observation and its alerts."""
    db = get_db()
    out = []
    for p in db.execute("""SELECT c.*, p.full_name AS patient_name, p.mrn FROM pca_orders c JOIN patients p ON p.id = c.patient_id
                           WHERE c.status = 'Active' AND p.deleted = 0 ORDER BY c.id""").fetchall():
        rows = _obs_rows(db, p)
        out.append({"p": p, "last": rows[-1] if rows else None})
    return render_template("protocols/pca_list.html", rows=out)


@nurse.route("/<int:pid>", methods=("GET", "POST"))
@requires("nursing_mar", "view")
def chart(pid):
    """PCA monitoring chart: record pain, sedation, RR, SpO2, attempts, delivered and the amount used."""
    db = get_db()
    p = _pca(db, pid)
    if request.method == "POST":
        if not can("nursing_mar", "create"):
            abort(403)
        f = request.form
        errors = []
        if p["status"] != "Active":
            errors.append("This PCA is not active.")
        raw = (f.get("observed_at") or "").strip().replace("T", " ")
        try:
            at = datetime.strptime(raw[:16], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:00")
        except ValueError:
            at = None
            errors.append("Enter the time of the observation.")
        if at and at > datetime.now().strftime("%Y-%m-%d %H:%M:59"):
            errors.append("The time can't be in the future.")
        sedation = f.get("sedation")
        if sedation not in POSS:
            errors.append("Choose the sedation score.")
        vals = {"pain": _num(f, "pain", 0, 10, "Pain score", errors), "resp_rate": _num(f, "resp_rate", 0, 60, "Respiratory rate", errors),
                "spo2": _num(f, "spo2", 50, 100, "SpO2 (%)", errors), "attempts": _num(f, "attempts", 0, 500, "Attempts", errors),
                "delivered": _num(f, "delivered", 0, 500, "Doses delivered", errors),
                "amount_used": _num(f, "amount_used", 0, 5000, "Amount used", errors)}
        if vals["attempts"] is not None and vals["delivered"] is not None and vals["delivered"] > vals["attempts"]:
            errors.append("Doses delivered can't be more than the attempts.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("pcanurse.chart", pid=pid))
        oid = db.execute("""INSERT INTO pca_obs (pca_id, observed_at, pain, sedation, resp_rate, spo2, attempts, delivered,
                                amount_used, note, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (pid, at, vals["pain"], sedation, vals["resp_rate"], vals["spo2"], vals["attempts"],
                          vals["delivered"], vals["amount_used"], (f.get("note") or "").strip()[:300] or None,
                          g.user["id"])).lastrowid
        audit("create", "pca_obs", oid)
        db.commit()
        last = _obs_rows(db, p)
        alerts = next((r["alerts"] for r in last if r["o"]["id"] == oid), [])
        if alerts:
            flash("Observation recorded. Check the flagged values.", "error")
        else:
            flash("Observation recorded.", "success")
        return redirect(url_for("pcanurse.chart", pid=pid))
    rows = _obs_rows(db, p)
    return render_template("protocols/pca_chart.html", p=p, rows=rows, poss=POSS,
                           total=round(sum(r["o"]["amount_used"] or 0 for r in rows), 3),
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


# ---------------------------------------------------------------- antimicrobial stewardship

def restricted(db, m):
    if not m["generic_id"]:
        return False
    r = db.execute("SELECT restricted_amr FROM drug_generics WHERE id = ?", (m["generic_id"],)).fetchone()
    return bool(r and r["restricted_amr"])


def amr_problem(db, m):
    """Why a medicine can't be dispensed for stewardship (None when it can): a restricted antimicrobial not approved."""
    if restricted(db, m) and m["amr_status"] != "Approved":
        return f"{m['drug']} is a restricted antimicrobial: it needs stewardship approval first."
    return None


STEW_SQL = """SELECT m.*, p.full_name AS patient_name, p.mrn, e.encounter_no, e.encounter_type, d.full_name AS doctor_name,
                     gen.restricted_amr, gen.drug_class,
                     (SELECT MAX(r.created_at) FROM amr_reviews r WHERE r.medication_id = m.id AND r.kind = '72-hour review')
                        AS reviewed_at
              FROM medications m JOIN encounters e ON e.id = m.encounter_id JOIN patients p ON p.id = m.patient_id
              JOIN doctors d ON d.id = e.doctor_id JOIN drug_generics gen ON gen.id = m.generic_id
              WHERE m.status = 'Active' AND COALESCE(m.deleted, 0) = 0 AND p.deleted = 0 AND m.dispense_status IS NOT NULL
                AND (gen.restricted_amr = 1 OR lower(COALESCE(gen.drug_class, '')) LIKE '%antibiotic%'
                     OR lower(COALESCE(gen.drug_class, '')) LIKE '%antimicrobial%'
                     OR lower(COALESCE(gen.drug_class, '')) LIKE '%antifungal%'
                     OR lower(COALESCE(gen.drug_class, '')) LIKE '%antiviral%')"""


def review_due(m, now=None):
    try:
        start = datetime.strptime(m["created_at"][:16], "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return False
    return not m["reviewed_at"] and (now or datetime.now()) - start >= timedelta(hours=REVIEW_HOURS)


@amr.route("/")
@requires("pharmacy_verify", "view")
def queue():
    """Restricted antimicrobials waiting for approval and antimicrobial orders due for the 72-hour review."""
    db = get_db()
    rows = db.execute(f"{STEW_SQL} ORDER BY m.created_at").fetchall()
    pending = [m for m in rows if m["restricted_amr"] and not m["amr_status"]]
    due = [m for m in rows if review_due(m)]
    reviews = db.execute("""SELECT r.*, m.drug, p.full_name AS patient_name, u.full_name AS by_name FROM amr_reviews r
                            JOIN medications m ON m.id = r.medication_id JOIN patients p ON p.id = m.patient_id
                            LEFT JOIN users u ON u.id = r.created_by ORDER BY r.id DESC LIMIT 50""").fetchall()
    from .microbiology import bug_drug_mismatches
    return render_template("protocols/stewardship.html", pending=pending, due=due, active=rows, reviews=reviews,
                           mismatches=bug_drug_mismatches(db),
                           decisions=AMR_DECISIONS, review_decisions=REVIEW_DECISIONS, review_hours=REVIEW_HOURS)


@amr.route("/<int:mid>", methods=("POST",))
@requires("pharmacy_verify", "approve")
def decide(mid):
    """Approve / decline a restricted antimicrobial (indication required), or record the 72-hour review."""
    db = get_db()
    m = db.execute(f"{STEW_SQL} AND m.id = ?", (mid,)).fetchone()
    if m is None:
        abort(404)
    f = request.form
    kind, decision = f.get("kind"), f.get("decision")
    note = (f.get("note") or "").strip()[:500]
    if kind == "Approval":
        if not m["restricted_amr"]:
            flash("This antimicrobial is not restricted.", "error")
            return redirect(url_for("amr.queue"))
        if decision not in AMR_DECISIONS or not note:
            flash("Choose the decision and enter the indication / reason.", "error")
            return redirect(url_for("amr.queue"))
        db.execute("UPDATE medications SET amr_status = ? WHERE id = ?", (decision, mid))
    elif kind == "72-hour review":
        if decision not in REVIEW_DECISIONS:
            flash("Choose the review decision.", "error")
            return redirect(url_for("amr.queue"))
        if decision != "Continue" and not note:
            flash("Enter the recommendation for the prescriber.", "error")
            return redirect(url_for("amr.queue"))
    else:
        abort(400)
    rid = db.execute("INSERT INTO amr_reviews (medication_id, kind, decision, note, created_by) VALUES (?, ?, ?, ?, ?)",
                     (mid, kind, decision, note or None, g.user["id"])).lastrowid
    audit("create", "amr_review", rid, f"{kind}: {decision}")
    db.commit()
    flash("Stewardship decision recorded.", "success")
    return redirect(url_for("amr.queue"))


# ---------------------------------------------------------------- ADR reports (Saudi Vigilance)

@adr.route("/", methods=("GET", "POST"))
@requires("pharmacy_verify", "view")
def reports():
    """Adverse drug reaction reports: record (pharmacist) and mark as sent to the SFDA with the reference."""
    db = get_db()
    if request.method == "POST":
        if not can("pharmacy_verify", "verify"):
            abort(403)
        f = request.form
        errors = []
        p = db.execute("SELECT id FROM patients WHERE mrn = ? AND deleted = 0", ((f.get("mrn") or "").strip(),)).fetchone()
        if p is None:
            errors.append("No patient with this MRN.")
        drug = (f.get("suspect_drug") or "").strip()[:150]
        reaction = (f.get("reaction") or "").strip()[:1000]
        if not drug:
            errors.append("Enter the suspect medicine.")
        if not reaction:
            errors.append("Describe the reaction.")
        onset = (f.get("onset_date") or "").strip()
        try:
            datetime.strptime(onset, "%Y-%m-%d")
            if onset > datetime.now().strftime("%Y-%m-%d"):
                errors.append("The onset date can't be in the future.")
        except ValueError:
            errors.append("Enter the onset date.")
        checks = (("seriousness", SERIOUSNESS), ("outcome", OUTCOMES), ("action_taken", ACTIONS_TAKEN), ("causality", CAUSALITY))
        vals = {}
        for key, options in checks:
            vals[key] = f.get(key)
            if vals[key] not in options:
                errors.append("Choose a value from the list.")
        if errors:
            for m in errors:
                flash(m, "error")
            return redirect(url_for("adr.reports"))
        rid = db.execute("""INSERT INTO adr_reports (patient_id, suspect_drug, dose_route, reaction, onset_date, seriousness,
                                outcome, action_taken, causality, concomitant, reported_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (p["id"], drug, (f.get("dose_route") or "").strip()[:150] or None, reaction, onset,
                          vals["seriousness"], vals["outcome"], vals["action_taken"], vals["causality"],
                          (f.get("concomitant") or "").strip()[:500] or None, g.user["id"])).lastrowid
        audit("create", "adr_report", rid)
        db.commit()
        flash("ADR report recorded: send it to the SFDA (Saudi Vigilance) and record the reference.", "success")
        return redirect(url_for("adr.reports"))
    rows = db.execute("""SELECT r.*, p.full_name AS patient_name, p.mrn, u.full_name AS by_name FROM adr_reports r
                         JOIN patients p ON p.id = r.patient_id LEFT JOIN users u ON u.id = r.reported_by
                         WHERE p.deleted = 0 ORDER BY r.id DESC LIMIT 200""").fetchall()
    return render_template("protocols/adr.html", rows=rows, seriousness=SERIOUSNESS, outcomes=OUTCOMES,
                           actions=ACTIONS_TAKEN, causality=CAUSALITY, today_iso=datetime.now().strftime("%Y-%m-%d"))


@adr.route("/<int:rid>/sent", methods=("POST",))
@requires("pharmacy_verify", "verify")
def sent(rid):
    db = get_db()
    ref = (request.form.get("sfda_reference") or "").strip()[:60]
    r = db.execute("SELECT * FROM adr_reports WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    if not ref:
        flash("Enter the SFDA reference.", "error")
    else:
        db.execute("UPDATE adr_reports SET sfda_reference = ?, sent_at = datetime('now', 'localtime') WHERE id = ?", (ref, rid))
        audit("update", "adr_report", rid, "sent to SFDA")
        db.commit()
        flash("Marked as sent to the SFDA.", "success")
    return redirect(url_for("adr.reports"))
