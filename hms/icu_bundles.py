"""ICU I3: daily device bundles (VAP / CLABSI / CAUTI), sedation holds (SAT) with breathing trials (SBT), and bedside
monitor readings that a nurse validates before they enter the flowsheet.

Bundles (IHI / CDC, CBAHI IPC): a bundle is due for each day a qualifying device is in – VAP for an endotracheal tube or
tracheostomy, CLABSI for a central / PICC / dialysis line, CAUTI for a urinary catheter. Every element is Yes / No /
Not applicable; a "No" needs the corrective action; compliance = every element Yes or N/A ("all or none").
Sedation hold: each day an intubated patient is on the ventilator, either the reason they are not eligible (safety
screen) or the hold with the RASS before / after and the outcome (failure → restart at half the dose), and the SBT.
Monitor feed: a monitor / gateway posts readings with its device key (`ICU_DEVICE_KEYS` / `HMS_ICU_DEVICE_KEYS`); they
wait as Pending until a nurse accepts (→ icu_obs, "from monitor") or rejects them as artefact.
"""
import hmac
import json
import os
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("icub", __name__, url_prefix="/icu/bundles")

BUNDLES = {
    "VAP": {"devices": ("Endotracheal tube", "Tracheostomy"),
            "items": ("Head of bed raised 30–45°", "Daily sedation interruption done or not eligible",
                      "Readiness to wean (SBT) assessed", "Oral care with chlorhexidine", "DVT prophylaxis given",
                      "Stress ulcer prophylaxis given", "Cuff pressure 20–30 cmH2O")},
    "CLABSI": {"devices": ("Central venous catheter", "PICC line", "Dialysis catheter"),
               "items": ("Line still needed (reviewed today)", "Dressing clean, dry, intact and dated",
                         "Hub scrubbed before every access", "Chlorhexidine bathing done", "Site free of redness or discharge")},
    "CAUTI": {"devices": ("Urinary catheter",),
              "items": ("Catheter still indicated (reviewed today)", "Closed drainage system kept", "Bag below the bladder, not on the floor",
                        "Catheter secured", "Meatal hygiene done")},
}
ANSWERS = ("Yes", "No", "N/A")
SAT_EXCLUSIONS = ("Active seizures", "Alcohol withdrawal", "Escalating sedation", "Neuromuscular blockade",
                  "Myocardial ischaemia in the last 24 h", "Raised intracranial pressure", "Comfort care only")
SAT_FAILURES = ("Agitation (RASS +2 or more)", "SpO2 below 88 % for 5 minutes", "Respiratory rate above 35",
                "New arrhythmia", "Acute distress")
SAT_OUTCOMES = ("Passed", "Failed")
SBT_OUTCOMES = ("Not done – failed screen", "Passed", "Failed")
FEED_FIELDS = {"heart_rate": (20, 250), "resp_rate": (4, 70), "sbp": (40, 260), "dbp": (20, 180), "map": (20, 200),
               "spo2": (50, 100), "temperature": (30, 44)}


def _today():
    return date.today().isoformat()


def due_bundles(db, episode_id, day=None):
    """{bundle: [device kinds]} due on the day: a qualifying device in at any time that day."""
    day = day or _today()
    out = {}
    for d in db.execute("""SELECT kind FROM icu_devices WHERE episode_id = ? AND date(inserted_at) <= ?
                           AND (removed_at IS NULL OR date(removed_at) >= ?)""", (episode_id, day, day)):
        for b, spec in BUNDLES.items():
            if d["kind"] in spec["devices"]:
                out.setdefault(b, []).append(d["kind"])
    return out


def ventilated_on(db, episode_id, day=None):
    day = day or _today()
    return bool(due_bundles(db, episode_id, day).get("VAP"))


def missing(db, episode_id, day=None):
    """Bundles due that day without a check, and whether the sedation hold record is missing."""
    day = day or _today()
    done = {r["bundle"] for r in db.execute("SELECT bundle FROM icu_bundle_checks WHERE episode_id = ? AND day = ?", (episode_id, day))}
    gaps = [b for b in due_bundles(db, episode_id, day) if b not in done]
    sat = ventilated_on(db, episode_id, day) and not db.execute(
        "SELECT 1 FROM icu_sedation_holds WHERE episode_id = ? AND day = ?", (episode_id, day)).fetchone()
    return gaps, sat


def _episode(db, iid):
    e = db.execute("""SELECT i.*, p.full_name AS patient_name, p.mrn FROM icu_episodes i JOIN patients p ON p.id = i.patient_id
                      WHERE i.id = ?""", (iid,)).fetchone()
    if e is None:
        abort(404)
    return e


@bp.route("/<int:iid>", methods=("GET",))
@requires("icu", "view")
def episode(iid):
    db = get_db()
    e = _episode(db, iid)
    day = request.args.get("day") or _today()
    checks = db.execute("""SELECT c.*, u.full_name AS by_name FROM icu_bundle_checks c LEFT JOIN users u ON u.id = c.checked_by
                           WHERE c.episode_id = ? ORDER BY c.day DESC, c.bundle""", (iid,)).fetchall()
    holds = db.execute("""SELECT h.*, u.full_name AS by_name FROM icu_sedation_holds h LEFT JOIN users u ON u.id = h.recorded_by
                          WHERE h.episode_id = ? ORDER BY h.day DESC""", (iid,)).fetchall()
    sat_today = db.execute("SELECT * FROM icu_sedation_holds WHERE episode_id = ? AND day = ?", (iid, day)).fetchone()
    pending = db.execute("SELECT * FROM icu_device_readings WHERE episode_id = ? AND status = 'Pending' ORDER BY observed_at",
                         (iid,)).fetchall()
    gaps, sat_missing = missing(db, iid, day)
    return render_template("icu/bundles.html", e=e, day=day, due=due_bundles(db, iid, day), gaps=gaps, sat_missing=sat_missing,
                           checks=checks, holds=holds, bundles=BUNDLES, answers=ANSWERS, exclusions=SAT_EXCLUSIONS,
                           failures=SAT_FAILURES, sat_outcomes=SAT_OUTCOMES, sbt_outcomes=SBT_OUTCOMES, pending=pending,
                           sat_today=sat_today, json=json)


@bp.route("/<int:iid>/check/<bundle>", methods=("POST",))
@requires("icu", "create")
def check(iid, bundle):
    db = get_db()
    e = _episode(db, iid)
    back = redirect(url_for("icub.episode", iid=iid))
    if bundle not in BUNDLES:
        abort(404)
    day = request.form.get("day") or _today()
    problems = []
    if e["status"] != "Active":
        problems.append("This ICU episode has ended.")
    if day > _today():
        problems.append("A bundle can't be checked for a future day.")
    if bundle not in due_bundles(db, iid, day):
        problems.append("This bundle isn't due: the patient has no such device that day.")
    if db.execute("SELECT 1 FROM icu_bundle_checks WHERE episode_id = ? AND day = ? AND bundle = ?", (iid, day, bundle)).fetchone():
        problems.append("This bundle is already checked for the day.")
    answers = {}
    for i, item in enumerate(BUNDLES[bundle]["items"]):
        a = request.form.get(f"a_{i}")
        if a not in ANSWERS:
            problems.append("Answer every element (Yes, No or N/A).")
            break
        answers[item] = a
    note = " ".join((request.form.get("note") or "").split())[:500]
    if "No" in answers.values() and not note:
        problems.append("An element answered No needs the corrective action taken.")
    if problems:
        for m in problems:
            flash(m, "error")
        return back
    compliant = 1 if all(a in ("Yes", "N/A") for a in answers.values()) else 0
    cid = db.execute("""INSERT INTO icu_bundle_checks (episode_id, day, bundle, answers_json, compliant, note, checked_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""", (iid, day, bundle, json.dumps(answers), compliant, note or None,
                                                         g.user["id"])).lastrowid
    audit("bundle_check", "icu_episode", iid, f"{bundle} {day} {'compliant' if compliant else 'not compliant'}")
    db.commit()
    first = BUNDLES[bundle]["items"][0]
    if answers.get(first) == "No":
        flash("The device is no longer needed: remove it and record the removal.", "warning")
    flash("Bundle recorded: compliant." if compliant else "Bundle recorded: not compliant.", "success" if compliant else "warning")
    return back


@bp.route("/<int:iid>/sedation", methods=("POST",))
@requires("icu", "create")
def sedation(iid):
    """The day's sedation hold: not eligible (reason) or done (RASS before / after, outcome, failure reasons), plus the SBT."""
    db = get_db()
    e = _episode(db, iid)
    back = redirect(url_for("icub.episode", iid=iid))
    f = request.form
    day = f.get("day") or _today()
    problems = []
    if e["status"] != "Active" or day > _today():
        problems.append("Record the sedation hold for today or an earlier day of an active episode.")
    if not ventilated_on(db, iid, day):
        problems.append("A sedation hold is recorded only on ventilator days (endotracheal tube or tracheostomy in).")
    if db.execute("SELECT 1 FROM icu_sedation_holds WHERE episode_id = ? AND day = ?", (iid, day)).fetchone():
        problems.append("The sedation hold is already recorded for the day.")
    eligible = f.get("eligible") == "1"
    excl = f.get("exclusion")
    rb, ra = f.get("rass_before", type=int), f.get("rass_after", type=int)
    outcome, fails = f.get("outcome"), [x for x in f.getlist("failure") if x in SAT_FAILURES]
    sbt = f.get("sbt")
    if not eligible and excl not in SAT_EXCLUSIONS:
        problems.append("Choose why the patient isn't eligible for a sedation hold.")
    if eligible:
        if rb is None or ra is None or not (-5 <= rb <= 4 and -5 <= ra <= 4):
            problems.append("Enter the RASS before and after the hold (−5 to +4).")
        if outcome not in SAT_OUTCOMES:
            problems.append("Choose the outcome of the hold.")
        if outcome == "Failed" and not fails:
            problems.append("A failed hold needs the failure signs; sedation restarts at half the previous dose.")
        if outcome == "Passed" and sbt not in SBT_OUTCOMES:
            problems.append("A passed hold goes on to the breathing trial screen: record the SBT.")
    if problems:
        for m in problems:
            flash(m, "error")
        return back
    hid = db.execute("""INSERT INTO icu_sedation_holds (episode_id, day, eligible, exclusion, started_at, rass_before, rass_after, outcome,
                        failures, sbt, note, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (iid, day, 1 if eligible else 0, None if eligible else excl, (f.get("started_at") or "").replace("T", " ")[:16] or None,
                      rb if eligible else None, ra if eligible else None, outcome if eligible else None,
                      "; ".join(fails) or None, sbt if eligible and outcome == "Passed" else None,
                      " ".join((f.get("note") or "").split())[:300] or None, g.user["id"])).lastrowid
    audit("sedation_hold", "icu_episode", iid, f"{day} {'eligible ' + outcome if eligible else 'not eligible: ' + excl}")
    db.commit()
    if eligible and outcome == "Failed":
        flash("Hold failed: restart sedation at half the previous dose and retry tomorrow.", "warning")
    else:
        flash("Sedation hold recorded.", "success")
    return back


def _keys():
    raw = current_app.config.get("ICU_DEVICE_KEYS")
    if raw is None:
        raw = [k.strip() for k in os.environ.get("HMS_ICU_DEVICE_KEYS", "").split(",") if k.strip()]
    return [k for k in raw if len(k) >= 24]


@bp.route("/feed", methods=("POST",))
def feed():
    """Bedside monitor / gateway feed (no staff sign-in): X-Device-Key must match a configured key; readings wait for a
    nurse. Body: {"mrn": "...", "observed_at": "YYYY-MM-DD HH:MM", "device": "name", "values": {"heart_rate": 88, ...}}."""
    key = request.headers.get("X-Device-Key", "")
    if not key or not any(hmac.compare_digest(key.encode(), k.encode()) for k in _keys()):
        return jsonify(ok=False, error="Unknown device."), 401
    data = request.get_json(silent=True) or {}
    db = get_db()
    ep = db.execute("""SELECT i.id FROM icu_episodes i JOIN patients p ON p.id = i.patient_id
                       WHERE p.mrn = ? AND i.status = 'Active'""", (str(data.get("mrn") or ""),)).fetchone()
    if ep is None:
        return jsonify(ok=False, error="No active ICU episode for that MRN."), 404
    try:
        at = datetime.strptime(str(data.get("observed_at") or "")[:16].replace("T", " "), "%Y-%m-%d %H:%M")
    except ValueError:
        return jsonify(ok=False, error="observed_at must be YYYY-MM-DD HH:MM."), 400
    if at > datetime.now() + timedelta(minutes=5) or at < datetime.now() - timedelta(hours=24):
        return jsonify(ok=False, error="observed_at must be within the last 24 hours."), 400
    vals = {}
    for k, v in (data.get("values") or {}).items():
        if k in FEED_FIELDS and isinstance(v, (int, float)) and FEED_FIELDS[k][0] <= v <= FEED_FIELDS[k][1]:
            vals[k] = v
    if not vals:
        return jsonify(ok=False, error="No reading within the accepted ranges."), 400
    rid = db.execute("""INSERT INTO icu_device_readings (episode_id, device, observed_at, values_json) VALUES (?, ?, ?, ?)""",
                     (ep["id"], str(data.get("device") or "")[:60] or None, at.strftime("%Y-%m-%d %H:%M"), json.dumps(vals))).lastrowid
    db.commit()
    return jsonify(ok=True, id=rid, status="Pending"), 201


@bp.route("/reading/<int:rid>/<action>", methods=("POST",))
@requires("icu", "create")
def reading(rid, action):
    db = get_db()
    r = db.execute("SELECT * FROM icu_device_readings WHERE id = ?", (rid,)).fetchone()
    if r is None or action not in ("accept", "reject"):
        abort(404)
    back = redirect(url_for("icub.episode", iid=r["episode_id"]))
    if r["status"] != "Pending":
        flash("This reading is already handled.", "error")
        return back
    if action == "reject":
        reason = " ".join((request.form.get("reason") or "").split())[:200]
        if not reason:
            flash("Give the reason (e.g. artefact, probe off).", "error")
            return back
        db.execute("UPDATE icu_device_readings SET status = 'Rejected', reason = ?, handled_by = ?, handled_at = datetime('now', 'localtime') WHERE id = ?",
                   (reason, g.user["id"], rid))
        audit("reject", "icu_device_reading", rid, reason)
    else:
        vals = json.loads(r["values_json"])
        last = db.execute("SELECT MAX(observed_at) FROM icu_obs WHERE episode_id = ?", (r["episode_id"],)).fetchone()[0]
        if last and r["observed_at"] < last[:16]:
            flash("A later flowsheet entry exists: this reading can only be rejected.", "error")
            return back
        cols = {"episode_id": r["episode_id"], "observed_at": r["observed_at"], "note": f"From monitor {r['device'] or ''}".strip(),
                "recorded_by": g.user["id"], **vals}
        oid = db.execute(f"INSERT INTO icu_obs ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})", list(cols.values())).lastrowid
        db.execute("UPDATE icu_device_readings SET status = 'Accepted', obs_id = ?, handled_by = ?, handled_at = datetime('now', 'localtime') WHERE id = ?",
                   (oid, g.user["id"], rid))
        audit("accept", "icu_device_reading", rid, f"obs {oid}")
    db.commit()
    flash("Monitor reading accepted into the flowsheet." if action == "accept" else "Monitor reading rejected.", "success")
    return back


@bp.route("/compliance")
@requires("icu", "view")
def compliance():
    """Bundle compliance and device-days over a period; device-associated infections per 1000 device-days."""
    db = get_db()
    end = request.args.get("end") or _today()
    start = request.args.get("start") or (date.fromisoformat(end) - timedelta(days=29)).isoformat()
    rows = []
    for b, spec in BUNDLES.items():
        r = db.execute("""SELECT COUNT(*) AS n, SUM(compliant) AS ok FROM icu_bundle_checks WHERE bundle = ? AND day BETWEEN ? AND ?""",
                       (b, start, end)).fetchone()
        dev_days = 0
        marks = ",".join("?" for _ in spec["devices"])
        for d in db.execute(f"SELECT inserted_at, removed_at FROM icu_devices WHERE kind IN ({marks})", spec["devices"]):
            s = max(date.fromisoformat(d["inserted_at"][:10]), date.fromisoformat(start))
            e2 = min(date.fromisoformat(d["removed_at"][:10]) if d["removed_at"] else date.today(), date.fromisoformat(end))
            if e2 >= s:
                dev_days += (e2 - s).days + 1
        hai = db.execute("""SELECT COUNT(*) FROM hai_cases WHERE kind = ? AND status = 'Confirmed' AND onset_date BETWEEN ? AND ?""",
                         (b, start, end)).fetchone()[0]
        rows.append({"bundle": b, "checks": r["n"] or 0, "compliant": r["ok"] or 0, "device_days": dev_days,
                     "pct": round((r["ok"] or 0) * 100 / r["n"], 1) if r["n"] else None,
                     "checked_pct": round((r["n"] or 0) * 100 / dev_days, 1) if dev_days else None,
                     "hai": hai, "rate": round(hai * 1000 / dev_days, 2) if dev_days else None})
    sat = db.execute("""SELECT COUNT(*) AS n, SUM(eligible) AS el, SUM(outcome = 'Passed') AS passed FROM icu_sedation_holds
                        WHERE day BETWEEN ? AND ?""", (start, end)).fetchone()
    return render_template("icu/compliance.html", rows=rows, sat=sat, start=start, end=end)
