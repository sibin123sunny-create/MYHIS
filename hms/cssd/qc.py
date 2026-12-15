"""CSSD → Machine QC and Instrument Repairs (phase 59b-2).

Machine QC log (MOH GDIPC *Guidelines for Central Sterile Processing*, AAMI ST79): Bowie-Dick (air removal) test every
day a dynamic-air-removal steam sterilizer is used, before the first load – the latest test today must be a Pass or
the sterilizer takes no load; leak (vacuum) test; washer-disinfector soil test, ultrasonic foil test and sealer seal
check weekly (overdue shown as a warning). Instrument repairs: every instrument found damaged or missing at
inspection opens a repair record (Open → Sent for repair → Repaired / Replaced / Condemned / Found).

Blueprint `cssdqc` (/cssd/qc; menu `cssd_process` – view, `edit` to record).
"""
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..modules import require, requires
from . import now_str

bp = Blueprint("cssdqc", __name__, url_prefix="/cssd/qc")

# test → (machine kinds, every n days, gates loads)
QC_TESTS = {
    "Bowie-Dick": (("Steam",), 1, True),
    "Leak test": (("Steam",), 7, False),
    "Soil test": (("Washer-disinfector",), 7, False),
    "Foil test": (("Ultrasonic",), 7, False),
    "Seal check": (("Sealer",), 7, False),
}
QC_RESULTS = ["Pass", "Fail"]
REPAIR_STATUSES = ["Open", "Sent for repair", "Repaired", "Replaced", "Condemned", "Found"]
REPAIR_CLOSED = ("Repaired", "Replaced", "Condemned", "Found")


def tests_for(kind):
    return [t for t, (kinds, _d, _g) in QC_TESTS.items() if kind in kinds]


def latest(db, machine_id, test, since=None):
    sql = "SELECT * FROM cssd_qc_tests WHERE machine_id = ? AND test = ?"
    args = [machine_id, test]
    if since:
        sql += " AND done_at >= ?"
        args.append(since)
    return db.execute(sql + " ORDER BY done_at DESC, id DESC LIMIT 1", args).fetchone()


def load_problem(db, machine):
    """Why a sterilizer may not take a load now (None = it may): a steam sterilizer needs a passed Bowie-Dick test
    today, and its latest test today must not be a failure."""
    if machine["kind"] != "Steam":
        return None
    today = datetime.now().strftime("%Y-%m-%d 00:00:00")
    bd = latest(db, machine["id"], "Bowie-Dick", today)
    if bd is None:
        return f"{machine['name']}: record today's Bowie-Dick test before the first load."
    if bd["result"] != "Pass":
        return f"{machine['name']}: today's Bowie-Dick test failed – the sterilizer is out of use until a test passes."
    return None


def status(db):
    """Per active machine: each due test with its last result and whether it is due / overdue / failed."""
    now = datetime.now()
    out = []
    for m in db.execute("SELECT * FROM cssd_machines WHERE active = 1 ORDER BY kind, name").fetchall():
        rows = []
        for t in tests_for(m["kind"]):
            _k, days, gate = QC_TESTS[t]
            last = latest(db, m["id"], t)
            if last is None:
                state = "Due"
            else:
                at = datetime.strptime(last["done_at"][:19], "%Y-%m-%d %H:%M:%S")
                fresh = at.date() == now.date() if days == 1 else now - at <= timedelta(days=days)
                state = "Failed" if last["result"] == "Fail" else ("OK" if fresh else "Due")
            rows.append({"test": t, "last": last, "state": state, "gate": gate, "days": days})
        out.append({"m": m, "tests": rows})
    return out


@bp.route("/", methods=("GET", "POST"))
@requires("cssd_process", "view")
def index():
    db = get_db()
    if request.method == "POST":
        require("cssd_process", "edit")
        f = request.form
        back = url_for("cssdqc.index")
        m = db.execute("SELECT * FROM cssd_machines WHERE id = ? AND active = 1", (f.get("machine_id", type=int),)).fetchone()
        if m is None:
            raise RuleError("Choose the machine.", back=back)
        test = f.get("test")
        if test not in tests_for(m["kind"]):
            raise RuleError(f"{test or 'This test'} is not done on a {m['kind'].lower()} machine.", back=back)
        result = f.get("result")
        if result not in QC_RESULTS:
            raise RuleError("Choose Pass or Fail.", back=back)
        note = " ".join((f.get("note") or "").split())[:300] or None
        if result == "Fail" and not note:
            raise RuleError("Describe the failure and the action taken.", back=back)
        qid = db.execute("""INSERT INTO cssd_qc_tests (machine_id, test, result, cycle_no, lot, note, done_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?)""",
                         (m["id"], test, result, " ".join((f.get("cycle_no") or "").split())[:30] or None,
                          " ".join((f.get("lot") or "").split())[:40] or None, note, g.user["id"])).lastrowid
        audit("cssd_qc", "cssd_qc_test", qid, f"{m['name']} {test}: {result}")
        db.commit()
        flash(f"{test} recorded: {result}." if result == "Pass" else
              f"{test} failed: {m['name']} needs maintenance before use.", "success" if result == "Pass" else "error")
        return redirect(back)
    log = db.execute("""SELECT q.*, m.name AS machine_name, u.full_name AS by_name FROM cssd_qc_tests q
                        JOIN cssd_machines m ON m.id = q.machine_id LEFT JOIN users u ON u.id = q.done_by
                        ORDER BY q.done_at DESC, q.id DESC LIMIT 100""").fetchall()
    return render_template("cssd/qc.html", status=status(db), log=log, results=QC_RESULTS)


def open_repairs(db, inspection_id, copy_id, set_id, lines, user_id):
    """Inspection lines with damaged or missing instruments → repair records."""
    for ln in lines:
        e, found, damaged = ln
        missing = max(0, e["qty"] - found)
        for reason, qty in (("Damaged", damaged), ("Missing", missing)):
            if qty:
                db.execute("""INSERT INTO cssd_repairs (set_id, copy_id, inspection_id, instrument, item_id, qty, reason,
                                                        created_by)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                           (set_id, copy_id, inspection_id, e["name"], e.get("item_id"), qty, reason, user_id))


@bp.route("/repairs", methods=("GET", "POST"))
@requires("cssd_process", "view")
def repairs():
    db = get_db()
    if request.method == "POST":
        require("cssd_process", "edit")
        f = request.form
        back = url_for("cssdqc.repairs")
        r = db.execute("SELECT * FROM cssd_repairs WHERE id = ?", (f.get("repair_id", type=int),)).fetchone()
        if r is None:
            abort(404)
        new = f.get("status")
        if new not in REPAIR_STATUSES[1:] or r["status"] in REPAIR_CLOSED:
            raise RuleError("Choose the next status of an open repair.", back=back)
        note = " ".join((f.get("note") or "").split())[:300] or None
        vendor = " ".join((f.get("vendor") or "").split())[:80] or None
        if new == "Sent for repair" and not vendor:
            raise RuleError("Enter who repairs the instrument.", back=back)
        if new == "Condemned" and not note:
            raise RuleError("Give the reason for condemning the instrument.", back=back)
        db.execute("""UPDATE cssd_repairs SET status = ?, vendor = COALESCE(?, vendor), note = COALESCE(?, note),
                      updated_at = ?, updated_by = ?, closed_at = CASE WHEN ? IN ('Repaired', 'Replaced', 'Condemned', 'Found')
                      THEN ? END WHERE id = ?""",
                   (new, vendor, note, now_str(), g.user["id"], new, now_str(), r["id"]))
        audit("cssd_repair", "cssd_repair", r["id"], new)
        db.commit()
        flash(f"Repair updated: {new}.", "success")
        return redirect(back)
    show = request.args.get("show", "open")
    rows = db.execute(f"""SELECT r.*, s.name AS set_name, c.barcode FROM cssd_repairs r JOIN cssd_sets s ON s.id = r.set_id
                          LEFT JOIN cssd_copies c ON c.id = r.copy_id
                          {"WHERE r.status NOT IN ('Repaired', 'Replaced', 'Condemned', 'Found')" if show == "open" else ""}
                          ORDER BY r.created_at DESC LIMIT 200""").fetchall()
    return render_template("cssd/repairs.html", rows=rows, show=show, statuses=REPAIR_STATUSES, closed=REPAIR_CLOSED)
