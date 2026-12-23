"""BIT-3 preventive maintenance / calibration / electrical safety, BIT-6 recalls / condemnation / disposal /
depreciation and BIT-7 dashboard / reports – routes on the `assets` blueprint (imported at the end of assets.py).

CBAHI FMS.25.2.2–25.2.4 (PM per the manufacturer, checks with acceptance criteria and action on failure, failure
follow-up), FMS.25.8 (recall system), FMS.25.10 (repair history for replacement), SFDA MDS-REQ 11 (FSCA / safety
alerts), NCA (data wiped before disposal). Depreciation reaches the ledger only through the `gl_post` sweep
(sources `asset_depreciation`, `asset_disposal`).
"""
import io
import json
from datetime import date, datetime, timedelta

from flask import Response, abort, flash, g, redirect, render_template, request, url_for

from .assets import FILE_KINDS, _asset, _int, _money, _save_upload, _text, bp
from .db import audit, get_db
from .diagnostics import next_no
from .modules import can, require, requires
from .security import csv_writer

PM_KINDS = ("Preventive maintenance", "Calibration", "Electrical safety", "IT patching", "IT backup check")
WO_KIND_OF_PLAN = {"Preventive maintenance": "Preventive", "Calibration": "Calibration", "Electrical safety": "Safety",
                   "IT patching": "Preventive", "IT backup check": "Preventive"}
WO_KINDS = ("Preventive", "Calibration", "Safety", "Corrective", "Recall")
WO_STATUSES = ("Open", "In progress", "Completed", "Closed", "Cancelled")
DUE_SOON_DAYS = 14
RECALL_ACTIONS = ("Inspected", "Updated", "Removed", "Not affected")
DISPOSAL_REASONS = ("Beyond economic repair", "Obsolete", "Unsafe", "Lost / stolen")
DISPOSAL_METHODS = ("Sold", "Scrapped", "Returned to vendor", "Donated", "Recycled")
WIPE_METHODS = ("Software overwrite", "Degaussing", "Physical destruction", "Factory reset (vendor certified)")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------- BIT-3 PM plans and due dates ----------------

def _checklist(raw):
    """One line per check: "check | acceptance criteria" (FMS.25.2.3 – criteria for each check)."""
    items = []
    for line in (raw or "").replace("\r", "\n").split("\n"):
        line = line.strip()
        if line:
            text, _, crit = line.partition("|")
            items.append({"text": text.strip()[:200], "criteria": crit.strip()[:200]})
    return items


def plan_due(plan, today=None):
    """(due date, state) – computed, never stored: Overdue after the due date, Due within 14 days, else OK."""
    today = today or date.today()
    if not plan["last_done_at"]:
        return today.isoformat(), "Due"
    due = date.fromisoformat(plan["last_done_at"][:10]) + timedelta(days=plan["interval_days"])
    if due < today:
        return due.isoformat(), "Overdue"
    return due.isoformat(), "Due" if due <= today + timedelta(days=DUE_SOON_DAYS) else "OK"


def refresh_tag_dates(db, asset_id):
    """The tag shows the next PM due date: the earliest due of the asset's active plans."""
    dues = [plan_due(p)[0] for p in db.execute("SELECT * FROM asset_pm_plans WHERE asset_id = ? AND active = 1", (asset_id,))]
    db.execute("UPDATE assets SET pm_due_date = ? WHERE id = ?", (min(dues) if dues else None, asset_id))


def calibration_valid(db, asset_id):
    """Test equipment is usable only while its own calibration is current (a Calibration plan, not overdue)."""
    plan = db.execute("SELECT * FROM asset_pm_plans WHERE asset_id = ? AND kind = 'Calibration' AND active = 1 "
                      "ORDER BY id LIMIT 1", (asset_id,)).fetchone()
    return bool(plan and plan["last_done_at"] and plan_due(plan)[1] != "Overdue")


def _plan(db, pid):
    p = db.execute("SELECT p.*, a.asset_tag, a.name AS asset_name FROM asset_pm_plans p JOIN assets a ON a.id = p.asset_id "
                   "WHERE p.id = ?", (pid,)).fetchone()
    if p is None:
        abort(404)
    return p


@bp.route("/pm-plans")
@requires("asset_pm", "view")
def pm_plans():
    db = get_db()
    kind = request.args.get("kind") or ""
    state = request.args.get("state") or ""
    rows = []
    for p in db.execute("""SELECT p.*, a.asset_tag, a.name AS asset_name, a.risk_level FROM asset_pm_plans p
                           JOIN assets a ON a.id = p.asset_id WHERE a.status != 'Disposed'
                           ORDER BY p.active DESC, a.asset_tag, p.kind""").fetchall():
        due, st = plan_due(p)
        if (kind and p["kind"] != kind) or (state and (not p["active"] or st != state)):
            continue
        rows.append({"p": p, "due": due, "state": st if p["active"] else "Inactive"})
    rank = {"Overdue": 0, "Due": 1, "OK": 2, "Inactive": 3}
    rows.sort(key=lambda r: (rank[r["state"]], r["p"]["risk_level"] != "High", r["due"]))
    return render_template("assets/pm_plans.html", rows=rows, kind=kind, state=state, kinds=PM_KINDS)


@bp.route("/pm-plans/new", methods=("GET", "POST"))
@requires("asset_pm", "create")
def pm_plan_new():
    db = get_db()
    assets = db.execute("SELECT id, asset_tag, name, manufacturer, model FROM assets WHERE status NOT IN ('Condemned', 'Disposed') "
                        "ORDER BY asset_tag").fetchall()
    if request.method == "POST":
        f = request.form
        asset = db.execute("SELECT * FROM assets WHERE id = ? AND status NOT IN ('Condemned', 'Disposed')",
                           (f.get("asset_id", type=int),)).fetchone()
        kind = f.get("kind")
        interval = f.get("interval_days", type=int)
        checks = _checklist(f.get("checklist"))
        errors = []
        if not asset:
            errors.append("Choose the asset.")
        if kind not in PM_KINDS:
            errors.append("Choose the kind of maintenance.")
        if not interval or not 1 <= interval <= 3650:
            errors.append("Enter the interval in days (1 to 3650).")
        if not checks:
            errors.append("Add at least one check.")
        elif any(not c["criteria"] for c in checks):
            errors.append("Give each check its acceptance criteria (write: check | criteria).")
        last = (f.get("last_done_at") or "").strip()
        if last:
            try:
                if date.fromisoformat(last) > date.today():
                    errors.append("The last service date can't be in the future.")
            except ValueError:
                errors.append("Enter a valid last service date.")
        if errors:
            for m in errors:
                flash(m, "error")
            return render_template("assets/pm_plan_form.html", current=f, kinds=PM_KINDS, assets=assets)
        targets = [asset]
        if f.get("copy_model") and asset["manufacturer"] and asset["model"]:
            targets = db.execute("""SELECT * FROM assets WHERE manufacturer = ? COLLATE NOCASE AND model = ? COLLATE NOCASE
                                    AND status NOT IN ('Condemned', 'Disposed')""", (asset["manufacturer"], asset["model"])).fetchall()
        made = skipped = 0
        for t in targets:
            if db.execute("SELECT 1 FROM asset_pm_plans WHERE asset_id = ? AND kind = ? AND active = 1", (t["id"], kind)).fetchone():
                skipped += 1
                continue
            db.execute("""INSERT INTO asset_pm_plans (asset_id, kind, interval_days, checklist, method_text, last_done_at, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?)""", (t["id"], kind, interval, json.dumps(checks),
                                                          _text(f, "method_text", 1000) or None, last or None, g.user["id"]))
            refresh_tag_dates(db, t["id"])
            made += 1
        audit("create", "asset_pm_plan", asset["id"], f"{kind} every {interval} days on {made} asset(s)")
        db.commit()
        flash(f"Plan saved for {made} asset(s); {skipped} already had an active plan of that kind." if skipped
              else f"Plan saved for {made} asset(s).", "success")
        return redirect(url_for("assets.pm_plans"))
    return render_template("assets/pm_plan_form.html", current={"asset_id": request.args.get("aid", "")}, kinds=PM_KINDS, assets=assets)


@bp.route("/pm-plans/<int:pid>/toggle", methods=("POST",))
@requires("asset_pm", "edit")
def pm_plan_toggle(pid):
    db = get_db()
    p = _plan(db, pid)
    db.execute("UPDATE asset_pm_plans SET active = 1 - active, updated_at = ?, updated_by = ? WHERE id = ?", (_now(), g.user["id"], pid))
    refresh_tag_dates(db, p["asset_id"])
    audit("edit", "asset_pm_plan", pid, "stopped" if p["active"] else "restarted")
    db.commit()
    flash("Plan updated.", "success")
    return redirect(url_for("assets.pm_plans"))


# ---------------- BIT-3 work orders ----------------

def create_wo(db, asset_id, kind, plan=None, due_date=None, note=None):
    wo_no = next_no(db, "asset_work_orders", "wo_no", "WO")
    wid = db.execute("""INSERT INTO asset_work_orders (wo_no, asset_id, plan_id, kind, opened_by, due_date, note)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""", (wo_no, asset_id, plan["id"] if plan else None, kind, g.user["id"],
                                                        due_date, note)).lastrowid
    if plan:
        for i, c in enumerate(json.loads(plan["checklist"] or "[]")):
            db.execute("INSERT INTO asset_wo_lines (work_order_id, sort, item_text, criteria) VALUES (?, ?, ?, ?)",
                       (wid, i, c.get("text") or "", c.get("criteria") or ""))
    audit("create", "asset_work_order", wid, wo_no)
    return wid, wo_no


def _wo(db, wid):
    w = db.execute("""SELECT w.*, a.asset_tag, a.name AS asset_name, a.asset_class, a.status AS asset_status, a.risk_level,
                             a.last_acceptance_result, u.full_name AS assigned_name, p.kind AS plan_kind,
                             te.asset_tag AS test_tag
                      FROM asset_work_orders w JOIN assets a ON a.id = w.asset_id
                      LEFT JOIN users u ON u.id = w.assigned_to
                      LEFT JOIN asset_pm_plans p ON p.id = w.plan_id
                      LEFT JOIN assets te ON te.id = w.test_equipment_asset_id
                      WHERE w.id = ?""", (wid,)).fetchone()
    if w is None:
        abort(404)
    return w


def _quarantined(db, wid):
    """A device reported in a patient-safety ticket stays out of service until the Quality incident is closed."""
    return db.execute("""SELECT t.ticket_no, i.incident_no FROM helpdesk_tickets t JOIN incidents i ON i.id = t.incident_id
                         WHERE t.work_order_id = ? AND t.patient_safety = 1 AND i.status NOT IN ('Closed', 'Rejected')""",
                      (wid,)).fetchone()


@bp.route("/work-orders")
@requires("asset_pm", "view")
def work_orders():
    db = get_db()
    status = request.args.get("status") or "open"
    kind = request.args.get("kind") or ""
    where, args = ["1 = 1"], []
    if status == "open":
        where.append("w.status IN ('Open', 'In progress')")
    elif status in WO_STATUSES:
        where.append("w.status = ?")
        args.append(status)
    if kind in WO_KINDS:
        where.append("w.kind = ?")
        args.append(kind)
    rows = db.execute(f"""SELECT w.*, a.asset_tag, a.name AS asset_name, a.risk_level, u.full_name AS assigned_name
                          FROM asset_work_orders w JOIN assets a ON a.id = w.asset_id LEFT JOIN users u ON u.id = w.assigned_to
                          WHERE {' AND '.join(where)} ORDER BY w.status != 'Open', w.due_date IS NULL, w.due_date, w.id DESC
                          LIMIT 500""", args).fetchall()
    return render_template("assets/work_orders.html", rows=rows, status=status, kind=kind, statuses=WO_STATUSES, kinds=WO_KINDS,
                           today=date.today().isoformat())


@bp.route("/work-orders/generate-due", methods=("POST",))
@requires("asset_pm", "create")
def generate_due_wos():
    db = get_db()
    made = 0
    for p in db.execute("""SELECT p.* FROM asset_pm_plans p JOIN assets a ON a.id = p.asset_id
                           WHERE p.active = 1 AND a.status NOT IN ('Condemned', 'Disposed')""").fetchall():
        due, state = plan_due(p)
        if state == "OK" or db.execute("SELECT 1 FROM asset_work_orders WHERE plan_id = ? AND status IN ('Open', 'In progress')",
                                       (p["id"],)).fetchone():
            continue
        create_wo(db, p["asset_id"], WO_KIND_OF_PLAN[p["kind"]], plan=p, due_date=due)
        made += 1
    db.commit()
    flash(f"{made} work order(s) opened for due plans.", "success")
    return redirect(url_for("assets.work_orders"))


@bp.route("/work-orders/new", methods=("GET", "POST"))
@requires("asset_pm", "create")
def work_order_new():
    db = get_db()
    assets = db.execute("SELECT id, asset_tag, name FROM assets WHERE status NOT IN ('Disposed') ORDER BY asset_tag").fetchall()
    if request.method == "POST":
        f = request.form
        asset = db.execute("SELECT id FROM assets WHERE id = ? AND status != 'Disposed'", (f.get("asset_id", type=int),)).fetchone()
        note = _text(f, "note", 1000)
        errors = []
        if not asset:
            errors.append("Choose the asset.")
        if f.get("kind") not in ("Corrective", "Recall"):
            errors.append("Open a repair or recall work order here; planned maintenance comes from the PM plans.")
        if not note:
            errors.append("Describe the fault or the work.")
        due = (f.get("due_date") or "").strip() or None
        if due:
            try:
                date.fromisoformat(due)
            except ValueError:
                errors.append("Enter a valid due date.")
        if errors:
            for m in errors:
                flash(m, "error")
            return render_template("assets/work_order_form.html", current=f, assets=assets)
        wid, wo_no = create_wo(db, asset["id"], f.get("kind"), due_date=due, note=note)
        db.commit()
        flash(f"Work order {wo_no} opened.", "success")
        return redirect(url_for("assets.work_order_view", wid=wid))
    return render_template("assets/work_order_form.html", current={"asset_id": request.args.get("aid", ""), "kind": "Corrective"},
                           assets=assets)


@bp.route("/work-orders/<int:wid>")
@requires("asset_pm", "view")
def work_order_view(wid):
    db = get_db()
    w = _wo(db, wid)
    from .assets import _contract_cover_rows
    lines = db.execute("SELECT * FROM asset_wo_lines WHERE work_order_id = ? ORDER BY sort, id", (wid,)).fetchall()
    parts = db.execute("""SELECT p.*, i.code AS item_code, i.brand_name AS item_name, b.batch_no FROM asset_wo_parts p
                          JOIN drug_items i ON i.id = p.item_id LEFT JOIN stock_batches b ON b.id = p.batch_id
                          WHERE p.work_order_id = ? ORDER BY p.id""", (wid,)).fetchall()
    engineers = db.execute("""SELECT DISTINCT u.id, u.full_name FROM users u JOIN user_privileges p ON p.user_id = u.id
                              WHERE u.active = 1 AND p.menu = 'asset_pm' AND p.action = 'edit' ORDER BY u.full_name""").fetchall()
    test_equipment = [t for t in db.execute("SELECT id, asset_tag, name FROM assets WHERE test_equipment = 1 AND id != ? "
                                            "AND status NOT IN ('Condemned', 'Disposed') ORDER BY asset_tag", (w["asset_id"],))]
    stores = db.execute("SELECT id, name FROM inv_stores WHERE active = 1 AND (is_biomed = 1 OR is_it = 1) ORDER BY name").fetchall()
    total = round((w["parts_cost"] or 0) + (w["labour_hours"] or 0) * (w["labour_rate"] or 0) + (w["vendor_cost"] or 0), 2)
    return render_template("assets/work_order_view.html", w=w, lines=lines, parts=parts, engineers=engineers,
                           test_equipment=test_equipment, stores=stores, total=total, cover=_contract_cover_rows(db, w["asset_id"]),
                           quarantine=_quarantined(db, wid))


@bp.route("/work-orders/<int:wid>/certificate")
@requires("asset_pm", "view")
def wo_certificate(wid):
    w = _wo(get_db(), wid)
    if not w["certificate_file"]:
        abort(404)
    from .uploads import send
    return send(w["certificate_file"], FILE_KINDS)


@bp.route("/work-orders/<int:wid>/start", methods=("POST",))
@requires("asset_pm", "edit")
def work_order_start(wid):
    db = get_db()
    w = _wo(db, wid)
    back = redirect(url_for("assets.work_order_view", wid=wid))
    if w["status"] != "Open":
        flash("Only an open work order can be started.", "error")
        return back
    uid = request.form.get("assigned_to", type=int) or w["assigned_to"]
    if not uid or not db.execute("""SELECT 1 FROM users u JOIN user_privileges p ON p.user_id = u.id
                                    WHERE u.id = ? AND u.active = 1 AND p.menu = 'asset_pm' AND p.action = 'edit'""", (uid,)).fetchone():
        flash("Choose the engineer doing the work.", "error")
        return back
    now = _now()
    db.execute("UPDATE asset_work_orders SET status = 'In progress', assigned_to = ?, started_at = ?, downtime_start = "
               "CASE WHEN kind = 'Corrective' THEN COALESCE(downtime_start, opened_at) ELSE downtime_start END, "
               "updated_at = ?, updated_by = ? WHERE id = ?", (uid, now, now, g.user["id"], wid))
    if w["kind"] == "Corrective" and w["asset_status"] in ("In service", "Out of service"):
        db.execute("UPDATE assets SET status = 'Under repair', updated_at = ?, updated_by = ? WHERE id = ?", (now, g.user["id"], w["asset_id"]))
    audit("start", "asset_work_order", wid, str(uid))
    db.commit()
    flash("Work started.", "success")
    return back


@bp.route("/work-orders/<int:wid>/issue-part", methods=("POST",))
@requires("asset_pm", "edit")
def work_order_issue_part(wid):
    """Spare parts leave the Biomedical / IT sub-store first expiry first (inventory.issue_fefo) at batch cost."""
    from .inventory import issue_fefo
    db = get_db()
    w = _wo(db, wid)
    back = redirect(url_for("assets.work_order_view", wid=wid))
    if w["status"] != "In progress":
        flash("Start the work order before issuing parts.", "error")
        return back
    store = db.execute("SELECT * FROM inv_stores WHERE id = ? AND active = 1 AND (is_biomed = 1 OR is_it = 1)",
                       (request.form.get("store_id", type=int),)).fetchone()
    item = db.execute("SELECT * FROM drug_items WHERE code = ? COLLATE NOCASE AND active = 1",
                      ((request.form.get("item_code") or "").strip(),)).fetchone()
    try:
        qty = float(request.form.get("qty") or 0)
    except ValueError:
        qty = 0
    if not store:
        flash("Choose the Biomedical or IT sub-store.", "error")
        return back
    if not item:
        flash("No active item has that code.", "error")
        return back
    if qty <= 0:
        flash("Enter the quantity.", "error")
        return back
    picks = issue_fefo(db, store["id"], item["id"], qty, "Asset repair", ref_no=w["wo_no"], ref_id=wid, note=w["asset_tag"])
    if picks is None:
        flash("The store doesn't hold enough of that item.", "error")
        return back
    cost = 0.0
    for batch_id, taken in picks:
        rate = db.execute("SELECT cost_rate FROM stock_batches WHERE id = ?", (batch_id,)).fetchone()["cost_rate"] or 0
        db.execute("INSERT INTO asset_wo_parts (work_order_id, item_id, batch_id, qty, cost, issued_by) VALUES (?, ?, ?, ?, ?, ?)",
                   (wid, item["id"], batch_id, taken, round(taken * rate, 2), g.user["id"]))
        cost += taken * rate
    db.execute("UPDATE asset_work_orders SET parts_cost = parts_cost + ?, updated_at = ?, updated_by = ? WHERE id = ?",
               (round(cost, 2), _now(), g.user["id"], wid))
    audit("issue_part", "asset_work_order", wid, f"{item['code']} x{qty:g}")
    db.commit()
    flash("Part issued.", "success")
    return back


@bp.route("/work-orders/<int:wid>/complete", methods=("POST",))
@requires("asset_pm", "edit")
def work_order_complete(wid):
    """Each check Pass / Fail / N/A; any Fail → the work order fails, the asset goes out of service and a corrective
    work order opens (FMS.25.2.3 action on failure). A pass moves the plan and the tag dates on."""
    db = get_db()
    w = _wo(db, wid)
    f = request.form
    back = redirect(url_for("assets.work_order_view", wid=wid))
    if w["status"] != "In progress":
        flash("Start the work order before completing it.", "error")
        return back
    lines = db.execute("SELECT * FROM asset_wo_lines WHERE work_order_id = ? ORDER BY sort, id", (wid,)).fetchall()
    errors, results = [], {}
    for ln in lines:
        r = f.get(f"line_result_{ln['id']}")
        if r not in ("Pass", "Fail", "N/A"):
            errors.append("Record Pass, Fail or N/A for every check.")
            break
        results[ln["id"]] = (r, _text(f, f"line_reading_{ln['id']}", 120) or None)
    work_done = _text(f, "note", 1000)
    if not work_done:
        errors.append("Write the work done.")
    result = "Fail" if any(r == "Fail" for r, _ in results.values()) or f.get("result") == "Fail" else "Pass"
    if result == "Pass" and lines and all(r == "N/A" for r, _ in results.values()):
        errors.append("At least one check must be done.")
    test_id = f.get("test_equipment_asset_id", type=int)
    certificate = None
    if w["kind"] == "Calibration":
        test = db.execute("SELECT * FROM assets WHERE id = ? AND test_equipment = 1", (test_id,)).fetchone() if test_id else None
        if not test:
            errors.append("Calibration needs the test equipment used.")
        elif not calibration_valid(db, test["id"]):
            errors.append("The test equipment's own calibration is overdue or not recorded: use calibrated equipment.")
    if w["kind"] == "Corrective" and result == "Pass" and _quarantined(db, wid):
        errors.append("The device is quarantined for a patient-safety investigation: it can go back into service only "
                      "after the Quality incident is closed.")
    labour_hours = _money(f, "labour_hours", "Labour hours", errors)
    labour_rate = _money(f, "labour_rate", "Labour rate", errors)
    vendor_cost = _money(f, "vendor_cost", "Vendor cost", errors)
    if not errors and w["kind"] == "Calibration":
        certificate, why = _save_upload("cal", field="certificate")
        if why:
            errors.append(why)
        elif not certificate:
            errors.append("Upload the calibration certificate.")
    if errors:
        for m in dict.fromkeys(errors):
            flash(m, "error")
        return back
    now = _now()
    for lid, (r, reading) in results.items():
        db.execute("UPDATE asset_wo_lines SET result = ?, reading = ? WHERE id = ?", (r, reading, lid))
    db.execute("""UPDATE asset_work_orders SET status = 'Completed', result = ?, completed_at = ?, completed_by = ?, note = ?,
                  test_equipment_asset_id = ?, certificate_file = COALESCE(?, certificate_file), labour_hours = ?, labour_rate = ?,
                  vendor_cost = ?, failure_note = ?, root_cause = ?,
                  downtime_end = CASE WHEN downtime_start IS NOT NULL AND ? = 'Pass' THEN ? ELSE downtime_end END,
                  updated_at = ?, updated_by = ? WHERE id = ?""",
               (result, now, g.user["id"], work_done, test_id if w["kind"] == "Calibration" else None, certificate, labour_hours,
                labour_rate, vendor_cost, _text(f, "failure_note", 1000) or None, _text(f, "root_cause", 300) or None,
                result, now, now, g.user["id"], wid))
    day = now[:10]
    if result == "Pass":
        if w["plan_id"]:
            db.execute("UPDATE asset_pm_plans SET last_done_at = ?, updated_at = ?, updated_by = ? WHERE id = ?", (now, now, g.user["id"], w["plan_id"]))
        if w["kind"] == "Preventive":
            db.execute("UPDATE assets SET last_pm_at = ? WHERE id = ?", (day, w["asset_id"]))
        elif w["kind"] == "Calibration":
            db.execute("UPDATE assets SET last_calibration_at = ?, last_calibration_result = 'Pass' WHERE id = ?", (day, w["asset_id"]))
        elif w["kind"] == "Safety":
            db.execute("UPDATE assets SET last_electrical_safety_at = ? WHERE id = ?", (day, w["asset_id"]))
        other_repairs = db.execute("SELECT 1 FROM asset_work_orders WHERE asset_id = ? AND id != ? AND kind = 'Corrective' "
                                   "AND status IN ('Open', 'In progress')", (w["asset_id"], wid)).fetchone()
        if w["kind"] == "Corrective" and w["asset_status"] in ("Out of service", "Under repair") \
                and w["last_acceptance_result"] == "Pass" and not other_repairs:
            db.execute("UPDATE assets SET status = 'In service', updated_at = ?, updated_by = ? WHERE id = ?", (now, g.user["id"], w["asset_id"]))
        flash("Work order completed: passed.", "success")
    else:
        if w["kind"] == "Calibration":
            db.execute("UPDATE assets SET last_calibration_at = ?, last_calibration_result = 'Fail' WHERE id = ?", (day, w["asset_id"]))
        db.execute("UPDATE assets SET status = 'Out of service', updated_at = ?, updated_by = ? WHERE id = ?", (now, g.user["id"], w["asset_id"]))
        if w["kind"] != "Corrective":
            _, wo_no = create_wo(db, w["asset_id"], "Corrective", note=f"Failed {w['wo_no']}: {work_done}"[:1000])
            flash(f"The check failed: the asset is out of service and repair work order {wo_no} is open.", "warning")
        else:
            flash("Not repaired: the asset stays out of service (consider condemnation).", "warning")
    refresh_tag_dates(db, w["asset_id"])
    audit("complete", "asset_work_order", wid, result)
    db.commit()
    return back


@bp.route("/work-orders/<int:wid>/close", methods=("POST",))
@requires("asset_pm", "edit")
def work_order_close(wid):
    db = get_db()
    w = _wo(db, wid)
    back = redirect(url_for("assets.work_order_view", wid=wid))
    if w["status"] == "Completed":
        db.execute("UPDATE asset_work_orders SET status = 'Closed', updated_at = ?, updated_by = ? WHERE id = ?", (_now(), g.user["id"], wid))
        audit("close", "asset_work_order", wid)
    elif w["status"] == "Open" and request.form.get("cancel"):
        reason = _text(request.form, "reason", 300)
        if not reason:
            flash("Give the reason for cancelling.", "error")
            return back
        db.execute("UPDATE asset_work_orders SET status = 'Cancelled', note = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                   (f"Cancelled: {reason}", _now(), g.user["id"], wid))
        audit("cancel", "asset_work_order", wid, reason)
    else:
        flash("Only a completed work order can be closed, or an open one cancelled.", "error")
        return back
    db.commit()
    flash("Work order updated.", "success")
    return back


# ---------------- BIT-6 recalls ----------------

def match_recall(db, recall):
    """Assets of the recalled manufacturer + model whose serial is in the list or the range (all when neither)."""
    args = [recall["manufacturer"]]
    q = "SELECT * FROM assets WHERE manufacturer = ? COLLATE NOCASE AND status != 'Disposed'"
    if recall["model"]:
        q += " AND model = ? COLLATE NOCASE"
        args.append(recall["model"])
    serials = {s.strip().upper() for s in (recall["serial_list"] or "").replace("\n", ",").split(",") if s.strip()}
    start, end = (recall["serial_range_start"] or "").strip().upper(), (recall["serial_range_end"] or "").strip().upper()
    out = []
    for a in db.execute(q, args):
        sn = (a["serial_no"] or "").strip().upper()
        if serials and sn not in serials:
            continue
        if (start or end) and not (sn and (not start or sn >= start) and (not end or sn <= end)):
            continue
        out.append(a)
    return out


def _recall(db, rid):
    r = db.execute("SELECT * FROM asset_recalls WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    return r


@bp.route("/recalls")
@requires("asset_recalls", "view")
def recalls():
    db = get_db()
    rows = db.execute("""SELECT r.*, (SELECT COUNT(*) FROM asset_recall_actions x WHERE x.recall_id = r.id) AS matched,
                                (SELECT COUNT(*) FROM asset_recall_actions x WHERE x.recall_id = r.id AND x.action IS NULL) AS pending
                         FROM asset_recalls r ORDER BY r.status, r.id DESC""").fetchall()
    disposals = db.execute("""SELECT d.*, a.asset_tag, a.name AS asset_name, a.asset_class, a.holds_patient_data,
                                     u.full_name AS requested_name FROM asset_disposals d JOIN assets a ON a.id = d.asset_id
                              LEFT JOIN users u ON u.id = d.requested_by ORDER BY d.status = 'Disposed', d.id DESC LIMIT 200""").fetchall()
    return render_template("assets/recalls.html", rows=rows, disposals=disposals, methods=DISPOSAL_METHODS, wipe_methods=WIPE_METHODS)


@bp.route("/recalls/new", methods=("GET", "POST"))
@requires("asset_recalls", "create")
def recall_new():
    db = get_db()
    if request.method == "POST":
        f = request.form
        errors = []
        manufacturer = _text(f, "manufacturer", 160)
        ref = _text(f, "sfda_ref", 120)
        day = (f.get("recall_date") or "").strip()
        if not manufacturer:
            errors.append("Enter the manufacturer.")
        if not ref:
            errors.append("Enter the SFDA safety alert / FSCA reference.")
        try:
            date.fromisoformat(day)
        except ValueError:
            errors.append("Enter the alert date.")
        if not _text(f, "action_required", 1000):
            errors.append("Write the action required.")
        if errors:
            for m in errors:
                flash(m, "error")
            return render_template("assets/recall_form.html", current=f)
        recall_no = next_no(db, "asset_recalls", "recall_no", "RCL")
        rid = db.execute("""INSERT INTO asset_recalls (recall_no, sfda_ref, recall_date, manufacturer, model, serial_range_start,
                            serial_range_end, serial_list, hazard, action_required, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (recall_no, ref, day, manufacturer, _text(f, "model", 120) or None, _text(f, "serial_range_start", 120) or None,
                          _text(f, "serial_range_end", 120) or None, (f.get("serial_list") or "").strip()[:4000] or None,
                          _text(f, "hazard", 1000) or None, _text(f, "action_required", 1000), g.user["id"])).lastrowid
        matched = match_recall(db, _recall(db, rid))
        for a in matched:
            db.execute("INSERT OR IGNORE INTO asset_recall_actions (recall_id, asset_id) VALUES (?, ?)", (rid, a["id"]))
        audit("create", "asset_recall", rid, f"{recall_no} {ref}: {len(matched)} matching")
        db.commit()
        flash(f"Recall {recall_no} recorded: {len(matched)} matching asset(s) need an action.", "success")
        return redirect(url_for("assets.recall_view", rid=rid))
    return render_template("assets/recall_form.html", current={"recall_date": date.today().isoformat()})


@bp.route("/recalls/<int:rid>")
@requires("asset_recalls", "view")
def recall_view(rid):
    db = get_db()
    r = _recall(db, rid)
    actions = db.execute("""SELECT x.*, a.asset_tag, a.name AS asset_name, a.serial_no, a.status AS asset_status, u.full_name AS by_name
                            FROM asset_recall_actions x JOIN assets a ON a.id = x.asset_id LEFT JOIN users u ON u.id = x.acted_by
                            WHERE x.recall_id = ? ORDER BY a.asset_tag""", (rid,)).fetchall()
    return render_template("assets/recall_view.html", r=r, actions=actions, choices=RECALL_ACTIONS)


@bp.route("/recalls/<int:rid>/action/<int:aid>", methods=("POST",))
@requires("asset_recalls", "edit")
def recall_action(rid, aid):
    db = get_db()
    r = _recall(db, rid)
    back = redirect(url_for("assets.recall_view", rid=rid))
    act = request.form.get("action")
    note = _text(request.form, "note", 500)
    if r["status"] != "Open":
        flash("The recall is closed.", "error")
        return back
    if act not in RECALL_ACTIONS:
        flash("Choose the action taken.", "error")
        return back
    if not note:
        flash("Write what was done.", "error")
        return back
    if not db.execute("SELECT 1 FROM asset_recall_actions WHERE recall_id = ? AND asset_id = ?", (rid, aid)).fetchone():
        abort(404)
    now = _now()
    db.execute("UPDATE asset_recall_actions SET action = ?, note = ?, acted_at = ?, acted_by = ? WHERE recall_id = ? AND asset_id = ?",
               (act, note, now, g.user["id"], rid, aid))
    if act == "Removed":
        db.execute("UPDATE assets SET status = 'Out of service', updated_at = ?, updated_by = ? WHERE id = ?", (now, g.user["id"], aid))
    audit("recall_action", "asset_recall", rid, f"asset {aid}: {act}")
    db.commit()
    flash("Action recorded.", "success")
    return back


@bp.route("/recalls/<int:rid>/review", methods=("POST",))
@requires("asset_recalls", "edit")
def recall_review(rid):
    """Closing = the reply to SFDA's weekly safety-alert report: affected / not affected (MDS-REQ 11). Every matched
    asset needs its action first."""
    db = get_db()
    r = _recall(db, rid)
    back = redirect(url_for("assets.recall_view", rid=rid))
    if r["status"] != "Open":
        flash("The recall is closed.", "error")
        return back
    if db.execute("SELECT 1 FROM asset_recall_actions WHERE recall_id = ? AND action IS NULL", (rid,)).fetchone():
        flash("Record the action for every matching asset before closing the recall.", "error")
        return back
    affected = db.execute("SELECT 1 FROM asset_recall_actions WHERE recall_id = ? AND action != 'Not affected'", (rid,)).fetchone()
    outcome = "Affected" if affected else "Not affected"
    db.execute("UPDATE asset_recalls SET status = 'Closed', reviewed_at = ?, reviewed_by = ?, review_outcome = ?, note = ? WHERE id = ?",
               (_now(), g.user["id"], outcome, _text(request.form, "note", 1000) or None, rid))
    audit("close", "asset_recall", rid, outcome)
    db.commit()
    flash(f"Recall closed – reply to SFDA: {outcome}.", "success")
    return back


# ---------------- BIT-6 condemnation and disposal ----------------

def repair_history(db, asset_id):
    """Facts for a condemnation decision (FMS.25.10): age, repair cost so far, failures in the last 12 months."""
    a = db.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    repairs = db.execute("""SELECT COALESCE(SUM(parts_cost + COALESCE(labour_hours, 0) * COALESCE(labour_rate, 0) + COALESCE(vendor_cost, 0)), 0)
                            FROM asset_work_orders WHERE asset_id = ? AND kind = 'Corrective'""", (asset_id,)).fetchone()[0]
    failures = db.execute("""SELECT COUNT(*) FROM asset_work_orders WHERE asset_id = ? AND kind = 'Corrective'
                             AND opened_at >= datetime('now', 'localtime', '-12 months')""", (asset_id,)).fetchone()[0]
    age = None
    if a["purchase_date"]:
        age = round((date.today() - date.fromisoformat(a["purchase_date"])).days / 365.25, 1)
    return {"age_years": age, "repair_cost": round(repairs, 2), "failures_12m": failures}


@bp.route("/<int:aid>/disposal", methods=("POST",))
@requires("asset_recalls", "create")
def disposal_request(aid):
    db = get_db()
    a = _asset(db, aid)
    back = redirect(url_for("assets.view", aid=aid))
    reason = request.form.get("reason")
    note = _text(request.form, "note", 1000)
    if a["status"] in ("Condemned", "Disposed"):
        flash("The asset is already condemned or disposed.", "error")
        return back
    if db.execute("SELECT 1 FROM asset_disposals WHERE asset_id = ? AND status = 'Requested'", (aid,)).fetchone():
        flash("A condemnation request is already waiting.", "error")
        return back
    if reason not in DISPOSAL_REASONS or not note:
        flash("Choose the reason and write why.", "error")
        return back
    facts = repair_history(db, aid)
    replacement = _money(request.form, "replacement_cost", "Replacement cost", [])
    if reason == "Beyond economic repair" and not (replacement and facts["repair_cost"] + (_money(request.form, "quoted_repair", "Quoted repair", []) or 0)
                                                   > replacement * 0.5):
        flash("Beyond economic repair means repairs (done + quoted) above half the replacement cost: enter the replacement cost and the quote.", "error")
        return back
    did = db.execute("""INSERT INTO asset_disposals (asset_id, requested_by, reason, repair_cost, replacement_cost, age_years,
                        failure_count_12m, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                     (aid, g.user["id"], reason, facts["repair_cost"], replacement, facts["age_years"], facts["failures_12m"], note)).lastrowid
    audit("create", "asset_disposal", did, f"{a['asset_tag']}: {reason}")
    db.commit()
    flash("Condemnation request sent to the committee.", "success")
    return back


@bp.route("/disposals/<int:did>/decide", methods=("POST",))
@requires("asset_recalls", "approve")
def disposal_decide(did):
    """The condemnation committee (an approver who is not the requester) condemns or rejects."""
    db = get_db()
    d = db.execute("SELECT * FROM asset_disposals WHERE id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    back = redirect(url_for("assets.recalls"))
    if d["status"] != "Requested":
        flash("This request is already decided.", "error")
        return back
    if d["requested_by"] == g.user["id"]:
        flash("Someone other than the requester decides a condemnation.", "error")
        return back
    now = _now()
    if request.form.get("decision") == "reject":
        why = _text(request.form, "reject_reason", 300)
        if not why:
            flash("Give the reason for rejecting.", "error")
            return back
        db.execute("UPDATE asset_disposals SET status = 'Rejected', reject_reason = ?, approved_by = ?, approved_at = ? WHERE id = ?",
                   (why, g.user["id"], now, did))
        audit("reject", "asset_disposal", did, why)
    else:
        db.execute("UPDATE asset_disposals SET status = 'Approved', approved_by = ?, approved_at = ? WHERE id = ?", (g.user["id"], now, did))
        db.execute("UPDATE assets SET status = 'Condemned', updated_at = ?, updated_by = ? WHERE id = ?", (now, g.user["id"], d["asset_id"]))
        db.execute("UPDATE asset_pm_plans SET active = 0 WHERE asset_id = ?", (d["asset_id"],))
        audit("condemn", "asset_disposal", did)
    db.commit()
    flash("Decision recorded.", "success")
    return back


@bp.route("/disposals/<int:did>/complete", methods=("POST",))
@requires("asset_recalls", "edit")
def disposal_complete(did):
    """Dispose of a condemned asset; one that holds patient data – and every IT asset with storage – needs the data-wipe
    record with its certificate first (NCA)."""
    db = get_db()
    d = db.execute("SELECT d.*, a.asset_class, a.holds_patient_data, a.asset_tag FROM asset_disposals d JOIN assets a ON a.id = d.asset_id "
                   "WHERE d.id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    back = redirect(url_for("assets.recalls"))
    f = request.form
    errors = []
    if d["status"] != "Approved":
        errors.append("Only a condemned asset can be disposed of.")
    method = f.get("disposal_method")
    if method not in DISPOSAL_METHODS:
        errors.append("Choose the disposal method.")
    value = _money(f, "disposal_value", "Disposal value", errors) or 0
    wipe = f.get("data_wipe_method")
    needs_wipe = d["holds_patient_data"] or d["asset_class"] == "IT hardware"
    if needs_wipe and wipe not in WIPE_METHODS:
        errors.append("This asset may hold data: record the data-wipe method and upload its certificate before disposal.")
    cert = None
    if not errors and needs_wipe:
        cert, why = _save_upload("wipe", field="certificate")
        if why or not cert:
            errors.append(why or "Upload the data-wipe certificate.")
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    now = _now()
    db.execute("""UPDATE asset_disposals SET status = 'Disposed', disposal_method = ?, disposal_value = ?, disposal_date = ?, disposed_by = ?,
                  data_wipe_method = ?, data_wipe_by = ?, data_wipe_at = ?, data_wipe_file = ?, data_wipe_cert = ? WHERE id = ?""",
               (method, value, now[:10], g.user["id"], wipe if needs_wipe else None, g.user["id"] if needs_wipe else None,
                now if needs_wipe else None, cert, _text(f, "data_wipe_cert", 200) or None, did))
    db.execute("UPDATE assets SET status = 'Disposed', disposed_at = ?, updated_at = ?, updated_by = ? WHERE id = ?",
               (now, now, g.user["id"], d["asset_id"]))
    audit("dispose", "asset_disposal", did, f"{d['asset_tag']} {method}")
    db.commit()
    flash("Asset disposed.", "success")
    return back


@bp.route("/disposals/<int:did>/certificate")
@requires("asset_recalls", "view")
def disposal_file(did):
    d = get_db().execute("SELECT data_wipe_file FROM asset_disposals WHERE id = ?", (did,)).fetchone()
    if not d or not d["data_wipe_file"]:
        abort(404)
    from .uploads import send
    return send(d["data_wipe_file"], FILE_KINDS)


# ---------------- BIT-6 depreciation (posted by the gl_post sweep) ----------------

def depreciation_lines(db, period):
    """Straight line: (cost − residual) ÷ months of useful life, from the month after purchase, never beyond
    cost − residual. Capitalised assets not disposed before the month ends."""
    month_end = (date.fromisoformat(period + "-01") + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    out = []
    for a in db.execute("""SELECT * FROM assets WHERE capitalised = 1 AND cost > 0 AND useful_life_years > 0 AND purchase_date IS NOT NULL
                           AND purchase_date <= ? AND (disposed_at IS NULL OR disposed_at > ?)""",
                        (month_end.isoformat(), month_end.isoformat() + " 23:59:59")):
        base = (a["cost"] or 0) - (a["residual_value"] or 0)
        done = db.execute("SELECT COALESCE(SUM(amount), 0) FROM asset_depreciation_lines WHERE asset_id = ?", (a["id"],)).fetchone()[0]
        amount = round(min(base / (a["useful_life_years"] * 12), base - done), 2)
        if amount > 0:
            out.append({"asset": a, "amount": amount, "accumulated": round(done, 2)})
    return out


@bp.route("/depreciation", methods=("GET", "POST"))
@requires("asset_recalls", "view")
def depreciation():
    db = get_db()
    period = (request.values.get("period") or date.today().strftime("%Y-%m"))[:7]
    try:
        date.fromisoformat(period + "-01")
    except ValueError:
        abort(400)
    if request.method == "POST":
        require("asset_recalls", "approve")
        if period >= date.today().strftime("%Y-%m"):
            flash("Run depreciation for a month that has ended.", "error")
        elif db.execute("SELECT 1 FROM asset_depreciation_runs WHERE period = ?", (period,)).fetchone():
            flash("Depreciation for that month has already been run.", "error")
        else:
            lines = depreciation_lines(db, period)
            total = round(sum(x["amount"] for x in lines), 2)
            run = db.execute("INSERT INTO asset_depreciation_runs (period, run_by, total_amount, lines_count, note) VALUES (?, ?, ?, ?, ?)",
                             (period, g.user["id"], total, len(lines), "Straight line")).lastrowid
            for x in lines:
                db.execute("INSERT INTO asset_depreciation_lines (run_id, asset_id, amount) VALUES (?, ?, ?)", (run, x["asset"]["id"], x["amount"]))
            audit("create", "asset_depreciation", run, f"{period}: {total:.2f} on {len(lines)} asset(s)")
            db.commit()
            flash(f"Depreciation for {period}: {total:.2f} on {len(lines)} asset(s). It reaches the ledger with the next posting run.", "success")
        return redirect(url_for("assets.depreciation", period=period))
    runs = db.execute("SELECT r.*, u.full_name AS run_by_name FROM asset_depreciation_runs r LEFT JOIN users u ON u.id = r.run_by "
                      "ORDER BY r.period DESC LIMIT 36").fetchall()
    preview = [] if db.execute("SELECT 1 FROM asset_depreciation_runs WHERE period = ?", (period,)).fetchone() else depreciation_lines(db, period)
    return render_template("assets/depreciation.html", runs=runs, preview=preview, period=period,
                           preview_total=round(sum(x["amount"] for x in preview), 2))


# ---------------- BIT-7 dashboard and reports ----------------

@bp.route("/dashboard")
@requires("asset_reports", "view")
def dashboard():
    db = get_db()
    today = date.today()
    plans = db.execute("""SELECT p.*, a.risk_level FROM asset_pm_plans p JOIN assets a ON a.id = p.asset_id
                          WHERE p.active = 1 AND a.status NOT IN ('Condemned', 'Disposed')""").fetchall()
    states = [(plan_due(p, today)[1], p["risk_level"]) for p in plans]
    soon = (today + timedelta(days=90)).isoformat()
    figures = {
        "by_status": db.execute("SELECT status, COUNT(*) AS n FROM assets GROUP BY status ORDER BY status").fetchall(),
        "by_class": db.execute("SELECT asset_class, COUNT(*) AS n FROM assets WHERE status != 'Disposed' GROUP BY asset_class").fetchall(),
        "pm_due": sum(1 for s, _ in states if s == "Due"),
        "pm_overdue": sum(1 for s, _ in states if s == "Overdue"),
        "pm_overdue_high": sum(1 for s, r in states if s == "Overdue" and r == "High"),
        "tickets": db.execute("""SELECT team, priority, COUNT(*) AS n FROM helpdesk_tickets
                                 WHERE status IN ('New', 'Assigned', 'In progress', 'On hold') GROUP BY team, priority""").fetchall(),
        "contracts_ending": db.execute("SELECT COUNT(*) FROM asset_contracts WHERE status = 'Active' AND end_date BETWEEN ? AND ?",
                                       (today.isoformat(), soon)).fetchone()[0],
        "licences_ending": db.execute("SELECT COUNT(*) FROM sw_licences WHERE active = 1 AND expiry_date BETWEEN ? AND ?",
                                      (today.isoformat(), soon)).fetchone()[0],
        "recalls_open": db.execute("SELECT COUNT(*) FROM asset_recalls WHERE status = 'Open'").fetchone()[0],
        "no_backup": db.execute("""SELECT COUNT(*) FROM assets WHERE asset_class = 'Medical equipment' AND life_support = 1
                                   AND backup_asset_id IS NULL AND status NOT IN ('Condemned', 'Disposed')""").fetchone()[0],
        "wo_open": db.execute("SELECT COUNT(*) FROM asset_work_orders WHERE status IN ('Open', 'In progress')").fetchone()[0],
    }
    from .helpdesk import sla_state
    breached = 0
    for t in db.execute("SELECT * FROM helpdesk_tickets WHERE status IN ('New', 'Assigned', 'In progress', 'On hold')"):
        breached += sla_state(db, t)["resolution_breached"]
    figures["tickets_breached"] = breached
    return render_template("assets/dashboard.html", f=figures)


def _hours(a, b):
    return max((datetime.strptime(b[:19], "%Y-%m-%d %H:%M:%S") - datetime.strptime(a[:19], "%Y-%m-%d %H:%M:%S")).total_seconds() / 3600, 0)


def report_figures(db, start, end):
    """Figures for start..end (dates, inclusive)."""
    s, e = start + " 00:00:00", end + " 23:59:59"
    period_h = _hours(s, e)
    now = _now()
    planned = db.execute("""SELECT w.*, a.risk_level FROM asset_work_orders w JOIN assets a ON a.id = w.asset_id
                            WHERE w.kind IN ('Preventive', 'Calibration', 'Safety') AND w.due_date BETWEEN ? AND ?
                            AND w.status != 'Cancelled'""", (start, end)).fetchall()

    def compliance(rows):
        on_time = sum(1 for w in rows if w["completed_at"] and w["completed_at"][:10] <= w["due_date"] and w["result"] == "Pass")
        return {"due": len(rows), "on_time": on_time, "pct": round(on_time * 100 / len(rows), 1) if rows else None}
    pm = {"all": compliance(planned), "high": compliance([w for w in planned if w["risk_level"] == "High"])}
    corrective = db.execute("""SELECT * FROM asset_work_orders WHERE kind = 'Corrective' AND status != 'Cancelled'
                               AND opened_at <= ? AND COALESCE(completed_at, ?) >= ?""", (e, now, s)).fetchall()
    per_asset = {}
    for w in corrective:
        down = _hours(max(w["opened_at"], s), min(w["completed_at"] or now, e))
        x = per_asset.setdefault(w["asset_id"], {"down": 0.0, "failures": 0})
        x["down"] += down
        if w["opened_at"] >= s:
            x["failures"] += 1
    repaired = [w for w in corrective if w["completed_at"] and s <= w["completed_at"] <= e and w["result"] == "Pass"]
    mttr = round(sum(_hours(w["opened_at"], w["completed_at"]) for w in repaired) / len(repaired), 1) if repaired else None
    failures = sum(x["failures"] for x in per_asset.values())
    in_service = db.execute("SELECT COUNT(*) FROM assets WHERE status NOT IN ('Disposed', 'In store', 'Awaiting acceptance')").fetchone()[0]
    mtbf = round(period_h * in_service / failures, 1) if failures else None
    uptime_rows = []
    for aid, x in per_asset.items():
        a = db.execute("SELECT asset_tag, name, department_id FROM assets WHERE id = ?", (aid,)).fetchone()
        uptime_rows.append({"tag": a["asset_tag"], "name": a["name"], "down_h": round(x["down"], 1), "failures": x["failures"],
                            "uptime": round(100 - x["down"] * 100 / period_h, 1) if period_h else None})
    uptime_rows.sort(key=lambda r: r["uptime"] if r["uptime"] is not None else 100)
    from .helpdesk import sla_state
    tickets = db.execute("SELECT * FROM helpdesk_tickets WHERE resolved_at BETWEEN ? AND ?", (s, e)).fetchall()
    met = sum(1 for t in tickets if not sla_state(db, t)["resolution_breached"])
    sla = {"resolved": len(tickets), "met": met, "pct": round(met * 100 / len(tickets), 1) if tickets else None}
    cost_rows = []
    for a in db.execute("SELECT * FROM assets WHERE status != 'Disposed' ORDER BY asset_tag"):
        work = db.execute("""SELECT COALESCE(SUM(parts_cost), 0) AS parts, COALESCE(SUM(COALESCE(labour_hours, 0) * COALESCE(labour_rate, 0)), 0) AS labour,
                                    COALESCE(SUM(vendor_cost), 0) AS vendor,
                                    SUM(CASE WHEN kind = 'Corrective' AND opened_at >= datetime('now', 'localtime', '-12 months') THEN 1 ELSE 0 END) AS fails,
                                    COALESCE(SUM(CASE WHEN kind = 'Corrective' THEN parts_cost + COALESCE(labour_hours, 0) * COALESCE(labour_rate, 0) + COALESCE(vendor_cost, 0) END), 0) AS repairs
                             FROM asset_work_orders WHERE asset_id = ?""", (a["id"],)).fetchone()
        contracts = db.execute("""SELECT COALESCE(SUM(c.annual_cost), 0) FROM asset_contract_items i JOIN asset_contracts c ON c.id = i.contract_id
                                  WHERE i.asset_id = ? AND c.status IN ('Active', 'Terminated')""", (a["id"],)).fetchone()[0]
        total = round((a["cost"] or 0) + contracts + work["parts"] + work["labour"] + work["vendor"], 2)
        age = round((date.today() - date.fromisoformat(a["purchase_date"])).days / 365.25, 1) if a["purchase_date"] else None
        why = []
        if age is not None and a["useful_life_years"] and age >= a["useful_life_years"]:
            why.append("Past its useful life")
        if a["cost"] and work["repairs"] > a["cost"] * 0.5:
            why.append("Repairs above half its cost")
        if (work["fails"] or 0) >= 3:
            why.append("3 or more failures in 12 months")
        cost_rows.append({"tag": a["asset_tag"], "name": a["name"], "purchase": a["cost"] or 0, "contracts": contracts,
                          "parts": work["parts"], "labour": work["labour"], "vendor": work["vendor"], "total": total,
                          "age": age, "replace": why})
    return {"pm": pm, "mttr": mttr, "mtbf": mtbf, "failures": failures, "uptime": uptime_rows, "sla": sla, "cost": cost_rows,
            "candidates": [r for r in cost_rows if r["replace"]]}


@bp.route("/reports")
@requires("asset_reports", "view")
def reports():
    db = get_db()
    end = request.args.get("end") or date.today().isoformat()
    start = request.args.get("start") or (date.fromisoformat(end) - timedelta(days=30)).isoformat()
    try:
        if date.fromisoformat(start) > date.fromisoformat(end):
            start, end = end, start
    except ValueError:
        abort(400)
    fig = report_figures(db, start, end)
    fmt = request.args.get("format")
    if fmt == "csv":
        buf = io.StringIO()
        w = csv_writer(buf)
        w.writerow(["Asset", "Name", "Purchase", "Contracts", "Parts", "Labour", "Vendor", "Total cost", "Age (years)", "Replacement flags"])
        for r in fig["cost"]:
            w.writerow([r["tag"], r["name"], r["purchase"], r["contracts"], r["parts"], r["labour"], r["vendor"], r["total"],
                        r["age"] if r["age"] is not None else "", "; ".join(r["replace"])])
        audit("export", "asset_report", None, f"{start}..{end}")
        db.commit()
        return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename=asset-report-{start}-{end}.csv"})
    if fmt == "print":
        require("asset_reports", "print")
        audit("print", "asset_report", None, f"{start}..{end}")
        db.commit()
        return render_template("assets/reports_print.html", f=fig, start=start, end=end)
    return render_template("assets/reports.html", f=fig, start=start, end=end)
