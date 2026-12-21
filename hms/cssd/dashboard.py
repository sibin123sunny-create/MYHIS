"""CSSD dashboard, MIS report and par levels (phase 59d-2).

Dashboard: sets by stage, loads running / in quarantine, biological indicators unread after 48 h, sterile packs
expiring within 7 days, packs not in a bin, open requests / recalls / non-conformances / repairs, machine QC due.
MIS for a period: sets received, wash cycles (failed), packs made, loads per sterilizer (failed / recalled),
biological-indicator and Bowie-Dick failure rates, turnaround from dirty receipt to sterile release, packs issued per
location, consumables taken from the CSSD sub-store (CSV export; print from the browser).
Par levels (`cssd_par_levels`: location × set × quantity): issued packs at each location against its par, and
*Request the shortfall* raises a set request for that location.

Blueprint `cssddash` (/cssd/dashboard, on menu `cssd_process`).
"""
import csv
import io
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..security import csv_writer as safe_csv_writer
from ..diagnostics import next_no
from ..errors import RuleError
from ..modules import require, requires
from . import COPY_STATUSES, now_str

bp = Blueprint("cssddash", __name__, url_prefix="/cssd/dashboard")

BI_OVERDUE_HOURS = 48
EXPIRY_WARN_DAYS = 7


def _ago(hours):
    return (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")


def _ahead(days):
    return (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def figures(db):
    one = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    stages = {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) AS n FROM cssd_copies GROUP BY status")}
    from .qc import status as qc_status
    qc = [(x["m"], t) for x in qc_status(db) for t in x["tests"] if t["state"] in ("Due", "Failed")]
    return {
        "stages": [(s, stages.get(s, 0)) for s in COPY_STATUSES if s != "Retired"],
        "running": one("SELECT COUNT(*) FROM cssd_loads WHERE status = 'Running'"),
        "quarantine": one("SELECT COUNT(*) FROM cssd_loads WHERE status = 'Quarantine'"),
        "bi_overdue": db.execute("""SELECT l.id, l.load_no, l.started_at, m.name AS machine_name FROM cssd_loads l
                                    JOIN cssd_machines m ON m.id = l.machine_id
                                    WHERE l.bi_result = 'Pending' AND l.started_at < ? ORDER BY l.started_at""",
                                 (_ago(BI_OVERDUE_HOURS),)).fetchall(),
        "expiring": one("""SELECT COUNT(*) FROM cssd_packs k JOIN cssd_copies c ON c.pack_id = k.id
                           WHERE k.status = 'Sterile' AND c.status = 'Sterile' AND k.expires_at BETWEEN ? AND ?""",
                        now_str(), _ahead(EXPIRY_WARN_DAYS)),
        "expired": one("SELECT COUNT(*) FROM cssd_packs WHERE status = 'Sterile' AND expires_at < ?", now_str()),
        "unshelved": one("""SELECT COUNT(*) FROM cssd_packs k JOIN cssd_copies c ON c.pack_id = k.id
                            WHERE k.status = 'Sterile' AND c.status = 'Sterile' AND k.bin_id IS NULL"""),
        "requests": one("SELECT COUNT(*) FROM cssd_requests WHERE status IN ('Requested', 'Approved', 'Partly issued')"),
        "recalls": one("SELECT COUNT(*) FROM cssd_recalls WHERE status = 'Open'"),
        "nonconformances": one("""SELECT COUNT(*) FROM cssd_nonconformances n JOIN incidents i ON i.id = n.incident_id
                                  WHERE i.status IN ('Reported', 'Under investigation')"""),
        "repairs": one("SELECT COUNT(*) FROM cssd_repairs WHERE status IN ('Open', 'Sent for repair')"),
        "loaners": one("SELECT COUNT(*) FROM cssd_loaners WHERE status = 'Received'"),
        "qc": qc,
        "shortfalls": sum(1 for x in par_rows(db) if x["short"] > 0),
    }


@bp.route("/")
@requires("cssd_process", "view")
def index():
    db = get_db()
    return render_template("cssd/dashboard.html", f=figures(db), bi_hours=BI_OVERDUE_HOURS, warn_days=EXPIRY_WARN_DAYS)


def _period():
    today = date.today()
    try:
        d_to = date.fromisoformat(request.args.get("to") or today.isoformat())
        d_from = date.fromisoformat(request.args.get("from") or (d_to - timedelta(days=29)).isoformat())
    except ValueError:
        abort(400)
    if d_from > d_to:
        d_from, d_to = d_to, d_from
    if (d_to - d_from).days > 366:
        d_from = d_to - timedelta(days=366)
    return d_from, d_to


def mis(db, d_from, d_to):
    a, b = f"{d_from.isoformat()} 00:00:00", f"{d_to.isoformat()} 23:59:59"
    one = lambda sql, *x: db.execute(sql, x).fetchone()[0]
    loads = db.execute("""SELECT m.name AS machine, m.kind, COUNT(l.id) AS loads,
                                 SUM(l.status = 'Failed') AS failed, SUM(l.status = 'Recalled') AS recalled,
                                 SUM(l.bi_result IN ('Negative', 'Positive')) AS bi_read, SUM(l.bi_result = 'Positive') AS bi_positive
                          FROM cssd_loads l JOIN cssd_machines m ON m.id = l.machine_id
                          WHERE l.started_at BETWEEN ? AND ? GROUP BY m.id ORDER BY m.name""", (a, b)).fetchall()
    bd = db.execute("""SELECT COUNT(*) AS n, SUM(result = 'Fail') AS failed FROM cssd_qc_tests
                       WHERE test = 'Bowie-Dick' AND done_at BETWEEN ? AND ?""", (a, b)).fetchone()
    turn = db.execute("""SELECT AVG((julianday(k.sterilized_at) - julianday(
                                 (SELECT MAX(e.at) FROM cssd_events e WHERE e.copy_id = k.copy_id AND e.event = 'Received dirty'
                                  AND e.at <= k.packed_at))) * 24) AS hours, COUNT(*) AS n
                         FROM cssd_packs k WHERE k.sterilized_at BETWEEN ? AND ?
                           AND EXISTS (SELECT 1 FROM cssd_events e WHERE e.copy_id = k.copy_id AND e.event = 'Received dirty'
                                       AND e.at <= k.packed_at)""", (a, b)).fetchone()
    issued = db.execute("""SELECT COALESCE(lo.name, '—') AS location, COUNT(*) AS n FROM cssd_events e
                           JOIN cssd_packs k ON k.id = e.pack_id LEFT JOIN cssd_locations lo ON lo.id = k.location_id
                           WHERE e.event = 'Issued' AND e.at BETWEEN ? AND ? GROUP BY lo.id ORDER BY n DESC""", (a, b)).fetchall()
    consumables = db.execute("""SELECT d.brand_name AS item, d.code, SUM(-m.qty) AS qty FROM stock_moves m
                                JOIN inv_stores s ON s.id = m.store_id JOIN drug_items d ON d.id = m.item_id
                                WHERE s.is_cssd = 1 AND m.qty < 0 AND m.at BETWEEN ? AND ?
                                GROUP BY d.id ORDER BY qty DESC""", (a, b)).fetchall()
    total_loads = sum(x["loads"] for x in loads)
    bi_read = sum(x["bi_read"] or 0 for x in loads)
    return {
        "received": one("SELECT COUNT(*) FROM cssd_receipt_lines x JOIN cssd_receipts r ON r.id = x.receipt_id WHERE r.received_at BETWEEN ? AND ?", a, b),
        "washes": one("SELECT COUNT(*) FROM cssd_washes WHERE done_at BETWEEN ? AND ?", a, b),
        "washes_failed": one("SELECT COUNT(*) FROM cssd_washes WHERE result = 'Fail' AND done_at BETWEEN ? AND ?", a, b),
        "packed": one("SELECT COUNT(*) FROM cssd_packs WHERE packed_at BETWEEN ? AND ?", a, b),
        "loads": loads, "total_loads": total_loads,
        "load_failed": sum(x["failed"] or 0 for x in loads), "load_recalled": sum(x["recalled"] or 0 for x in loads),
        "bi_read": bi_read, "bi_positive": sum(x["bi_positive"] or 0 for x in loads),
        "bd_tests": bd["n"] or 0, "bd_failed": bd["failed"] or 0,
        "turnaround_hours": round(turn["hours"], 1) if turn["hours"] is not None else None, "turnaround_n": turn["n"],
        "issued": issued, "consumables": consumables,
        "nonconformances": db.execute("""SELECT kind, COUNT(*) AS n FROM cssd_nonconformances WHERE raised_at BETWEEN ? AND ?
                                         GROUP BY kind ORDER BY n DESC""", (a, b)).fetchall(),
    }


def pct(n, d):
    return round(100.0 * n / d, 1) if d else None


@bp.route("/report")
@requires("cssd_process", "view")
def report():
    db = get_db()
    d_from, d_to = _period()
    m = mis(db, d_from, d_to)
    if request.args.get("format") == "csv":
        buf = io.StringIO()
        w = safe_csv_writer(buf)
        w.writerow(["Measure", "Value"])
        for label, value in [("Period from", d_from.isoformat()), ("Period to", d_to.isoformat()),
                             ("Sets received", m["received"]), ("Wash cycles", m["washes"]),
                             ("Wash cycles failed", m["washes_failed"]), ("Packs made", m["packed"]),
                             ("Loads", m["total_loads"]), ("Loads failed", m["load_failed"]),
                             ("Loads recalled", m["load_recalled"]), ("BI read", m["bi_read"]),
                             ("BI positive", m["bi_positive"]), ("Bowie-Dick tests", m["bd_tests"]),
                             ("Bowie-Dick failed", m["bd_failed"]),
                             ("Turnaround dirty to sterile (hours)", m["turnaround_hours"] if m["turnaround_hours"] is not None else "")]:
            w.writerow([label, value])
        w.writerow([])
        w.writerow(["Sterilizer", "Loads", "Failed", "Recalled", "BI read", "BI positive"])
        for x in m["loads"]:
            w.writerow([x["machine"], x["loads"], x["failed"] or 0, x["recalled"] or 0, x["bi_read"] or 0, x["bi_positive"] or 0])
        w.writerow([])
        w.writerow(["Location", "Packs issued"])
        for x in m["issued"]:
            w.writerow([x["location"], x["n"]])
        w.writerow([])
        w.writerow(["Consumable", "Code", "Quantity"])
        for x in m["consumables"]:
            w.writerow([x["item"], x["code"] or "", x["qty"]])
        audit("export", "cssd_report", None, f"{d_from} – {d_to}")
        db.commit()
        return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f"attachment; filename=cssd-report-{d_from}-{d_to}.csv"})
    return render_template("cssd/report.html", m=m, d_from=d_from, d_to=d_to, pct=pct)


# ---------------------------------------------------------------- par levels

def par_rows(db, location_id=None):
    rows = db.execute(f"""SELECT p.*, lo.name AS location_name, s.code, s.name AS set_name,
                                 (SELECT COUNT(*) FROM cssd_packs k JOIN cssd_copies c ON c.pack_id = k.id
                                  WHERE k.location_id = p.location_id AND k.set_id = p.set_id AND k.status = 'Issued'
                                    AND c.status = 'Issued' AND k.expires_at >= ?) AS held,
                                 (SELECT COALESCE(SUM(n.qty - n.issued_qty), 0) FROM cssd_request_lines n
                                  JOIN cssd_requests q ON q.id = n.request_id
                                  WHERE q.location_id = p.location_id AND n.set_id = p.set_id
                                    AND q.status IN ('Requested', 'Approved', 'Partly issued')) AS on_order
                          FROM cssd_par_levels p JOIN cssd_locations lo ON lo.id = p.location_id
                          JOIN cssd_sets s ON s.id = p.set_id
                          WHERE lo.active = 1 AND s.active = 1 {'AND p.location_id = ?' if location_id else ''}
                          ORDER BY lo.name, s.name""", (now_str(), location_id) if location_id else (now_str(),)).fetchall()
    return [{**dict(r), "short": max(r["qty"] - r["held"] - r["on_order"], 0)} for r in rows]


@bp.route("/par", methods=("GET", "POST"))
@requires("cssd_process", "view")
def par():
    db = get_db()
    if request.method == "POST":
        require("cssd_process", "edit")
        f = request.form
        loc = db.execute("SELECT * FROM cssd_locations WHERE id = ? AND active = 1", (f.get("location_id", type=int),)).fetchone()
        st = db.execute("SELECT * FROM cssd_sets WHERE id = ? AND active = 1", (f.get("set_id", type=int),)).fetchone()
        qty = f.get("qty", type=int)
        back = url_for("cssddash.par")
        if loc is None or st is None:
            raise RuleError("Choose the location and the set.", back=back)
        if qty is None or not 0 <= qty <= 100:
            raise RuleError("Par level: 0 to 100 packs (0 removes it).", back=back)
        if qty == 0:
            db.execute("DELETE FROM cssd_par_levels WHERE location_id = ? AND set_id = ?", (loc["id"], st["id"]))
        else:
            db.execute("""INSERT INTO cssd_par_levels (location_id, set_id, qty, updated_by) VALUES (?, ?, ?, ?)
                          ON CONFLICT(location_id, set_id) DO UPDATE SET qty = excluded.qty, updated_by = excluded.updated_by,
                          updated_at = datetime('now', 'localtime')""", (loc["id"], st["id"], qty, g.user["id"]))
        audit("cssd_par", "cssd_location", loc["id"], f"{st['code']} = {qty}")
        db.commit()
        flash(f"Par level for {st['name']} at {loc['name']}: {qty}." if qty else f"Par level for {st['name']} at {loc['name']} removed.",
              "success")
        return redirect(back)
    return render_template("cssd/par.html", rows=par_rows(db),
                           locations=db.execute("SELECT * FROM cssd_locations WHERE active = 1 ORDER BY kind, name").fetchall(),
                           sets=db.execute("SELECT id, code, name FROM cssd_sets WHERE active = 1 AND vendor_id IS NULL ORDER BY name").fetchall())


@bp.route("/par/<int:lid>/request", methods=("POST",))
@requires("cssd_process", "edit")
def request_shortfall(lid):
    """Raise a set request for everything the location is short of (par − packs held − already on order)."""
    db = get_db()
    loc = db.execute("SELECT * FROM cssd_locations WHERE id = ?", (lid,)).fetchone()
    if loc is None:
        abort(404)
    back = url_for("cssddash.par")
    short = [x for x in par_rows(db, lid) if x["short"] > 0]
    if not short:
        raise RuleError(f"{loc['name']} has no shortfall against its par levels.", back=back)
    no = next_no(db, "cssd_requests", "request_no", "CRQ")
    rid = db.execute("""INSERT INTO cssd_requests (request_no, location_id, department_id, priority, note, requested_by)
                        VALUES (?, ?, ?, 'Routine', 'Par level top-up', ?)""",
                     (no, loc["id"], loc["department_id"], g.user["id"])).lastrowid
    for x in short:
        db.execute("INSERT INTO cssd_request_lines (request_id, set_id, qty) VALUES (?, ?, ?)", (rid, x["set_id"], x["short"]))
    audit("create", "cssd_request", rid, f"{no} par top-up")
    db.commit()
    flash(f"Request {no} raised for {loc['name']}: {sum(x['short'] for x in short)} packs.", "success")
    return redirect(url_for("cssdalloc.view", rid=rid))
