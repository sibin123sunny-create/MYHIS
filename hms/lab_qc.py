"""Laboratory quality control (LQC): internal QC with Westgard rules, external quality assessment, turnaround time.

Internal QC (CLSI C24, Westgard multirules; CBAHI / CAP require daily QC before patient results are released):
control lots per lab parameter and level (lot, expiry, target mean and SD); a QC run records one value per level; each
value's z = (value − mean) ÷ SD; rules on this run and the earlier runs of the same lots:
1-2s warning; reject on 1-3s, 2-2s (two in a row beyond 2 SD on one side – across levels in the run or the same level
in consecutive runs), R-4s (one level beyond +2 SD and another beyond −2 SD in the run), 4-1s (four in a row beyond
1 SD on one side) and 10x (ten in a row on one side of the mean). A rejected run needs the corrective action before
a new run; a server-side Levey-Jennings chart per level.
Gate: authorising a lab result whose parameter has active control lots needs an accepted (or warning) run within the
QC validity (24 h by default); a QC supervisor (`lab_qc:approve`) may override with a reason (audited). Parameters
without control lots are not checked (fail open).
External quality assessment (proficiency testing, e.g. CAP / RIQAS / the national scheme): events per parameter with
the lab's result, the target, the SD (or acceptable range), SDI and outcome; unacceptable results need the
investigation. Turnaround: lab orders authorised in a period – median and 90th percentile from sample acceptance to
authorisation, % within the target (STAT / routine minutes, editable).
"""
import statistics
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("labqc", __name__, url_prefix="/service/lab/qc")

LEVELS = ["Level 1", "Level 2", "Level 3"]
RUN_STATUSES = ["Accepted", "Warning", "Rejected"]
EQA_OUTCOMES = ["Acceptable", "Unacceptable"]
RULE_TEXT = {"1-2s": "1-2s warning: a value beyond 2 SD", "1-3s": "1-3s: a value beyond 3 SD",
             "2-2s": "2-2s: two values beyond 2 SD on the same side", "R-4s": "R-4s: range across levels beyond 4 SD",
             "4-1s": "4-1s: four values beyond 1 SD on the same side", "10x": "10x: ten values on the same side of the mean"}
REJECT_RULES = {"1-3s", "2-2s", "R-4s", "4-1s", "10x"}
DEFAULTS = {"validity_hours": 24, "stat_minutes": 60, "routine_minutes": 240}


def settings(db):
    r = db.execute("SELECT * FROM lab_qc_settings WHERE id = 1").fetchone()
    return {k: (r[k] if r and r[k] is not None else v) for k, v in DEFAULTS.items()}


def westgard(current, history):
    """current: [z of each level in this run]; history: {material_id: [z, … oldest → newest]} including this run.
    Returns the set of rules broken."""
    broken = set()
    if any(abs(z) > 3 for z in current):
        broken.add("1-3s")
    if any(abs(z) > 2 for z in current):
        broken.add("1-2s")
    if any(z > 2 for z in current) and any(z < -2 for z in current):
        broken.add("R-4s")
    if sum(1 for z in current if z > 2) >= 2 or sum(1 for z in current if z < -2) >= 2:
        broken.add("2-2s")
    for zs in history.values():
        last = zs[-2:]
        if len(last) == 2 and (all(z > 2 for z in last) or all(z < -2 for z in last)):
            broken.add("2-2s")
        last = zs[-4:]
        if len(last) == 4 and (all(z > 1 for z in last) or all(z < -1 for z in last)):
            broken.add("4-1s")
        last = zs[-10:]
        if len(last) == 10 and (all(z > 0 for z in last) or all(z < 0 for z in last)):
            broken.add("10x")
    # across levels: the last two runs of every level (two levels × two runs = four values)
    if len(history) >= 2 and all(len(zs) >= 2 for zs in history.values()):
        last = [z for zs in history.values() for z in zs[-2:]]
        if all(z > 1 for z in last) or all(z < -1 for z in last):
            broken.add("4-1s")
    return broken


def run_status(broken):
    return "Rejected" if broken & REJECT_RULES else "Warning" if broken else "Accepted"


def qc_problem(db, parameter_ids, at=None):
    """Why results of these parameters can't be authorised now (None when they can)."""
    st = settings(db)
    since = ((at or datetime.now()) - timedelta(hours=st["validity_hours"])).strftime("%Y-%m-%d %H:%M:%S")
    for pid in {p for p in parameter_ids if p}:
        if not db.execute("SELECT 1 FROM lab_qc_materials WHERE parameter_id = ? AND active = 1", (pid,)).fetchone():
            continue
        last = db.execute("""SELECT r.status, p.name FROM lab_qc_runs r JOIN lab_parameters p ON p.id = r.parameter_id
                             WHERE r.parameter_id = ? AND r.run_at >= ? ORDER BY r.run_at DESC, r.id DESC LIMIT 1""", (pid, since)).fetchone()
        name = db.execute("SELECT name FROM lab_parameters WHERE id = ?", (pid,)).fetchone()["name"]
        if last is None:
            return f"No QC run of {name} in the last {st['validity_hours']} hours: run QC before authorising."
        if last["status"] == "Rejected":
            return f"The latest QC run of {name} was rejected: correct the problem and run QC again before authorising."
    return None


def lj_svg(points, width=640, height=180):
    """Levey-Jennings chart: z of the last runs with ±1/2/3 SD lines; rejected points marked."""
    pad, n = 30, max(len(points), 1)
    y = lambda z: pad + (3.5 - max(min(z, 3.5), -3.5)) / 7 * (height - 2 * pad)
    x = lambda i: pad + (i * (width - 2 * pad) / max(n - 1, 1))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" class="lj-chart" role="img">']
    for sd, colour in ((0, "#2e7d32"), (1, "#9e9e9e"), (-1, "#9e9e9e"), (2, "#f9a825"), (-2, "#f9a825"), (3, "#c62828"), (-3, "#c62828")):
        parts.append(f'<line x1="{pad}" x2="{width - pad}" y1="{y(sd):.1f}" y2="{y(sd):.1f}" stroke="{colour}" stroke-width="1"/>')
        parts.append(f'<text x="2" y="{y(sd) + 4:.1f}" font-size="10">{sd:+d}</text>' if sd else f'<text x="2" y="{y(0) + 4:.1f}" font-size="10">x̄</text>')
    if len(points) > 1:
        parts.append('<polyline fill="none" stroke="#1565c0" stroke-width="1.5" points="' +
                     " ".join(f"{x(i):.1f},{y(p['z']):.1f}" for i, p in enumerate(points)) + '"/>')
    for i, p in enumerate(points):
        colour = "#c62828" if p["status"] == "Rejected" else "#f9a825" if abs(p["z"]) > 2 else "#1565c0"
        parts.append(f'<circle cx="{x(i):.1f}" cy="{y(p["z"]):.1f}" r="3.5" fill="{colour}"><title>{p["at"]} z={p["z"]:+.2f}</title></circle>')
    parts.append("</svg>")
    return "".join(parts)


@bp.route("/", methods=("GET", "POST"))
@requires("lab_qc", "view")
def index():
    db = get_db()
    if request.method == "POST":
        if not can("lab_qc", "approve"):
            abort(403)
        f = request.form
        vals = {k: f.get(k, type=int) for k in DEFAULTS}
        if any(v is None or v <= 0 for v in vals.values()):
            raise RuleError("Enter the QC validity and the turnaround targets as positive numbers.", back=url_for("labqc.index"))
        db.execute("""INSERT INTO lab_qc_settings (id, validity_hours, stat_minutes, routine_minutes) VALUES (1, ?, ?, ?)
                      ON CONFLICT (id) DO UPDATE SET validity_hours = excluded.validity_hours, stat_minutes = excluded.stat_minutes,
                      routine_minutes = excluded.routine_minutes""", (vals["validity_hours"], vals["stat_minutes"], vals["routine_minutes"]))
        audit("update", "lab_qc_settings", 1)
        db.commit()
        flash("Saved.", "success")
        return redirect(url_for("labqc.index"))
    st = settings(db)
    since = (datetime.now() - timedelta(hours=st["validity_hours"])).strftime("%Y-%m-%d %H:%M:%S")
    rows = db.execute("""SELECT p.id, p.name, s.name AS test, COUNT(m.id) AS lots,
                                (SELECT r.status FROM lab_qc_runs r WHERE r.parameter_id = p.id AND r.run_at >= ? ORDER BY r.run_at DESC, r.id DESC LIMIT 1) AS today,
                                (SELECT MAX(run_at) FROM lab_qc_runs r WHERE r.parameter_id = p.id) AS last_run
                         FROM lab_parameters p JOIN services s ON s.id = p.service_id JOIN lab_qc_materials m ON m.parameter_id = p.id AND m.active = 1
                         GROUP BY p.id, s.id ORDER BY s.name, p.name""", (since,)).fetchall()
    params = db.execute("""SELECT p.id, p.name, s.name AS test FROM lab_parameters p JOIN services s ON s.id = p.service_id
                           WHERE p.active = 1 AND p.value_type = 'Numeric' ORDER BY s.name, p.name""").fetchall()
    return render_template("lab/qc_index.html", rows=rows, params=params, st=st)


@bp.route("/parameter/<int:pid>", methods=("GET", "POST"))
@requires("lab_qc", "view")
def parameter(pid):
    db = get_db()
    p = db.execute("""SELECT p.*, s.name AS test FROM lab_parameters p JOIN services s ON s.id = p.service_id WHERE p.id = ?""", (pid,)).fetchone()
    if p is None:
        abort(404)
    back = url_for("labqc.parameter", pid=pid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "material":
            if not can("lab_qc", "approve"):
                abort(403)
            level, lot = f.get("level"), (f.get("lot_no") or "").strip()[:40]
            mean, sd = f.get("mean", type=finite_float), f.get("sd", type=finite_float)
            if level not in LEVELS or not lot or mean is None or not sd or sd <= 0:
                raise RuleError("Enter the level, the lot, the target mean and a positive SD.", back=back)
            db.execute("UPDATE lab_qc_materials SET active = 0 WHERE parameter_id = ? AND level = ? AND active = 1", (pid, level))
            db.execute("""INSERT INTO lab_qc_materials (parameter_id, level, lot_no, manufacturer, expiry, mean, sd, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                       (pid, level, lot, (f.get("manufacturer") or "").strip()[:80] or None, (f.get("expiry") or "")[:10] or None,
                        mean, sd, g.user["id"]))
            audit("create", "lab_qc_material", pid, f"{level} {lot}")
            flash("Control lot saved (the previous lot of this level is retired).", "success")
        elif what == "run":
            if not can("lab_qc", "create"):
                abort(403)
            mats = db.execute("SELECT * FROM lab_qc_materials WHERE parameter_id = ? AND active = 1 ORDER BY level", (pid,)).fetchall()
            if not mats:
                raise RuleError("Add the control lots first.", back=back)
            open_rej = db.execute("""SELECT id FROM lab_qc_runs WHERE parameter_id = ? AND status = 'Rejected' AND corrective_action IS NULL""",
                                  (pid,)).fetchone()
            if open_rej:
                raise RuleError("Record the corrective action of the rejected run before a new run.", back=back)
            values = {}
            for m in mats:
                v = f.get(f"m{m['id']}", type=finite_float)
                if v is None:
                    raise RuleError("Enter a value for every control level.", back=back)
                if m["expiry"] and m["expiry"] < datetime.now().strftime("%Y-%m-%d"):
                    raise RuleError(f"Control lot {m['lot_no']} has expired: add the new lot.", back=back)
                values[m["id"]] = (v, round((v - m["mean"]) / m["sd"], 3))
            history = {}
            for m in mats:
                zs = [r["z"] for r in db.execute("""SELECT v.z FROM lab_qc_values v JOIN lab_qc_runs r ON r.id = v.run_id
                                                    WHERE v.material_id = ? ORDER BY r.run_at, r.id""", (m["id"],))]
                history[m["id"]] = zs + [values[m["id"]][1]]
            broken = westgard([z for _v, z in values.values()], history)
            status = run_status(broken)
            rid = db.execute("""INSERT INTO lab_qc_runs (parameter_id, run_at, analyser, status, rules, performed_by)
                                VALUES (?, datetime('now', 'localtime'), ?, ?, ?, ?)""",
                             (pid, (f.get("analyser") or "").strip()[:60] or None, status, ", ".join(sorted(broken)) or None, g.user["id"])).lastrowid
            db.executemany("INSERT INTO lab_qc_values (run_id, material_id, value, z) VALUES (?, ?, ?, ?)",
                           [(rid, mid, v, z) for mid, (v, z) in values.items()])
            audit("qc_run", "lab_parameter", pid, status)
            if status == "Rejected":
                flash(f"QC rejected ({', '.join(sorted(broken & REJECT_RULES))}): patient results of {p['name']} can't be authorised until a new run passes.", "error")
            elif status == "Warning":
                flash("QC accepted with a 1-2s warning: check the next run.", "info")
            else:
                flash("QC accepted.", "success")
        elif what == "corrective":
            if not can("lab_qc", "create"):
                abort(403)
            note = (f.get("note") or "").strip()[:500]
            if not note:
                raise RuleError("Describe the corrective action.", back=back)
            if not db.execute("""UPDATE lab_qc_runs SET corrective_action = ?, reviewed_by = ? WHERE id = ? AND parameter_id = ?
                                 AND status = 'Rejected' AND corrective_action IS NULL""", (note, g.user["id"], f.get("id", type=int), pid)).rowcount:
                raise RuleError("This run is not waiting for a corrective action.", back=back)
            audit("qc_corrective", "lab_parameter", pid)
            flash("Corrective action recorded: run QC again.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    mats = db.execute("SELECT * FROM lab_qc_materials WHERE parameter_id = ? ORDER BY active DESC, level, id DESC", (pid,)).fetchall()
    charts = []
    for m in [m for m in mats if m["active"]]:
        pts = [{"z": r["z"], "status": r["status"], "at": r["run_at"][:16]} for r in db.execute(
            """SELECT v.z, r.status, r.run_at FROM lab_qc_values v JOIN lab_qc_runs r ON r.id = v.run_id WHERE v.material_id = ?
               ORDER BY r.run_at DESC, r.id DESC LIMIT 30""", (m["id"],))][::-1]
        vals = [r["value"] for r in db.execute("SELECT value FROM lab_qc_values WHERE material_id = ?", (m["id"],))]
        cv = round(100 * statistics.stdev(vals) / statistics.mean(vals), 2) if len(vals) > 2 and statistics.mean(vals) else None
        charts.append({"m": m, "svg": lj_svg(pts), "n": len(vals), "cv": cv,
                       "obs_mean": round(statistics.mean(vals), 3) if vals else None})
    runs = db.execute("""SELECT r.*, u.full_name FROM lab_qc_runs r LEFT JOIN users u ON u.id = r.performed_by WHERE r.parameter_id = ?
                         ORDER BY r.run_at DESC, r.id DESC LIMIT 30""", (pid,)).fetchall()
    vals = {}
    for v in db.execute("""SELECT v.*, m.level FROM lab_qc_values v JOIN lab_qc_materials m ON m.id = v.material_id
                           WHERE v.run_id IN (SELECT id FROM lab_qc_runs WHERE parameter_id = ?)""", (pid,)):
        vals.setdefault(v["run_id"], []).append(v)
    return render_template("lab/qc_parameter.html", p=p, mats=mats, active=[m for m in mats if m["active"]], charts=charts, runs=runs,
                           vals=vals, levels=LEVELS, rule_text=RULE_TEXT)


@bp.route("/eqa", methods=("GET", "POST"))
@requires("lab_qc", "view")
def eqa():
    db = get_db()
    back = url_for("labqc.eqa")
    if request.method == "POST":
        f = request.form
        if f.get("what") == "investigate":
            if not can("lab_qc", "approve"):
                abort(403)
            note = (f.get("note") or "").strip()[:500]
            if not note:
                raise RuleError("Describe the investigation and corrective action.", back=back)
            db.execute("UPDATE lab_eqa SET investigation = ?, investigated_by = ? WHERE id = ? AND outcome = 'Unacceptable'",
                       (note, g.user["id"], f.get("id", type=int)))
            flash("Investigation recorded.", "success")
        else:
            if not can("lab_qc", "create"):
                abort(403)
            pid = f.get("parameter_id", type=int)
            scheme, event = (f.get("scheme") or "").strip()[:60], (f.get("event") or "").strip()[:40]
            result, target, sd = f.get("result", type=finite_float), f.get("target", type=finite_float), f.get("sd", type=finite_float)
            if not db.execute("SELECT 1 FROM lab_parameters WHERE id = ?", (pid,)).fetchone() or not scheme or not event or result is None or target is None:
                raise RuleError("Enter the scheme, the event, the parameter, your result and the target.", back=back)
            sdi = round((result - target) / sd, 2) if sd else None
            lo, hi = f.get("low", type=finite_float), f.get("high", type=finite_float)
            if sdi is not None:
                outcome = "Acceptable" if abs(sdi) <= 2 else "Unacceptable"
            elif lo is not None and hi is not None:
                outcome = "Acceptable" if lo <= result <= hi else "Unacceptable"
            else:
                raise RuleError("Enter the SD or the acceptable range of the scheme.", back=back)
            db.execute("""INSERT INTO lab_eqa (scheme, event, sample_id, parameter_id, result, target, sd, low, high, sdi, outcome, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (scheme, event, (f.get("sample_id") or "").strip()[:40] or None, pid, result, target, sd, lo, hi, sdi, outcome, g.user["id"]))
            audit("create", "lab_eqa", pid, f"{scheme} {event} {outcome}")
            flash(f"EQA result recorded: {outcome}.", "success" if outcome == "Acceptable" else "error")
        db.commit()
        return redirect(back)
    rows = db.execute("""SELECT e.*, p.name AS parameter, s.name AS test FROM lab_eqa e JOIN lab_parameters p ON p.id = e.parameter_id
                         JOIN services s ON s.id = p.service_id ORDER BY e.id DESC LIMIT 200""").fetchall()
    total = len(rows)
    ok = sum(1 for r in rows if r["outcome"] == "Acceptable")
    return render_template("lab/qc_eqa.html", rows=rows, rate=round(100 * ok / total, 1) if total else None,
                           params=db.execute("""SELECT p.id, p.name, s.name AS test FROM lab_parameters p JOIN services s ON s.id = p.service_id
                                                WHERE p.active = 1 ORDER BY s.name, p.name""").fetchall())


@bp.route("/turnaround")
@requires("lab_qc", "view")
def turnaround():
    """Lab TAT: sample accepted → result authorised, per test, for a period; % within the STAT / routine target."""
    db = get_db()
    st = settings(db)
    today = datetime.now().date()
    frm = request.args.get("from") or (today - timedelta(days=30)).isoformat()
    to = request.args.get("to") or today.isoformat()
    rows = db.execute("""SELECT s.name AS test, o.priority, smp.accepted_at, r.authorised_at
                         FROM diag_results r JOIN service_orders o ON o.id = r.order_id JOIN services s ON s.id = o.service_id
                         JOIN lab_samples smp ON smp.id = o.sample_id
                         WHERE r.section = 'Laboratory' AND r.status = 'Authorised' AND smp.accepted_at IS NOT NULL
                         AND date(r.authorised_at) BETWEEN ? AND ?""", (frm, to)).fetchall()
    fmt = "%Y-%m-%d %H:%M:%S"
    by = {}
    for r in rows:
        mins = (datetime.strptime(r["authorised_at"][:19], fmt) - datetime.strptime(r["accepted_at"][:19], fmt)).total_seconds() / 60
        stat = (r["priority"] or "").upper() in ("STAT", "URGENT")
        target = st["stat_minutes"] if stat else st["routine_minutes"]
        d = by.setdefault(r["test"], {"mins": [], "within": 0})
        d["mins"].append(mins)
        d["within"] += 1 if mins <= target else 0
    out_ = []
    for test, d in sorted(by.items()):
        ms = sorted(d["mins"])
        p90 = ms[min(len(ms) - 1, int(round(0.9 * (len(ms) - 1))))]
        out_.append({"test": test, "n": len(ms), "median": round(statistics.median(ms)), "p90": round(p90),
                     "within": round(100 * d["within"] / len(ms), 1)})
    return render_template("lab/qc_tat.html", rows=out_, frm=frm, to=to, st=st)
