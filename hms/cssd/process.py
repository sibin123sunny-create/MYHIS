"""CSSD → Sterile Processing (phase 59a): the set copy's cycle and the sterilization loads.

    Receive dirty (scan, from a department; an issued pack becomes Used / Returned unused) → Wash (washer /
    ultrasonic cycle, Pass / Fail) → Pack (count checked with a second person, packaging) → Load (sterilizer,
    program, cycle, BI – required when a pack holds implants) → Result (physical parameters, external / internal
    chemical indicators, process challenge device: any failure fails the load, its sets go back to reprocessing) →
    Release by someone other than the operator (implant loads stay in Quarantine until the BI reads negative; an
    early release needs `override` and a reason) → Sterile store (expiry = release + packaging shelf life) → Issue to a
    department → Use on a patient (MRN) → back to Receive.
A positive BI fails an unreleased load or recalls a released one (its packs not yet used are recalled; packs already
used are listed with their patients on the load page).

Blueprint `cssd` (/cssd, menu `cssd_process` view / edit / release / override / issue).
"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..modules import require, requires
from . import (
    BI_RESULTS, PASS_FAIL, STERILIZERS, WASHERS, checklist, cssd_stores, current_version, leave_store, log, next_load_no,
    next_pack_no, next_receipt_no, now_str, pack_expiry, release_stale_reservations, set_copy, take_stock,
)


def _store(db, back):
    """The CSSD sub-store chosen on the form (or the only one)."""
    stores = cssd_stores(db)
    sid = request.form.get("store_id", type=int)
    st = next((x for x in stores if x["id"] == sid), None) or (stores[0] if len(stores) == 1 else None)
    if st is None:
        raise RuleError("Choose the CSSD sub-store (Master → Stores & Taxes: mark a sub-store as CSSD).", back=back)
    return st

bp = Blueprint("cssd", __name__, url_prefix="/cssd")

TABS = {"dirty": "Dirty", "washed": "Washed", "packed": "Packed", "loads": "Loads", "store": "Sterile store",
        "issued": "Issued"}

COPY_SQL = """SELECT c.*, s.code, s.name AS set_name, s.implant, s.packaging_id, k.pack_no, k.status AS pack_status,
                     k.expires_at, k.load_id, COALESCE(lo.name, d.name) AS issued_to_name, k.issued_at,
                     pt.mrn AS case_mrn, pt.full_name AS case_patient, k.bin_id, b.code AS bin_code,
                     k.reserved_ot_request_id, rr.request_no AS reserved_no, k.ack_at, k.request_id
              FROM cssd_copies c JOIN cssd_sets s ON s.id = c.set_id LEFT JOIN cssd_packs k ON k.id = c.pack_id
              LEFT JOIN departments d ON d.id = k.issued_to LEFT JOIN cssd_locations lo ON lo.id = k.location_id
              LEFT JOIN patients pt ON pt.id = k.patient_id LEFT JOIN cssd_bins b ON b.id = k.bin_id
              LEFT JOIN ot_requests rr ON rr.id = k.reserved_ot_request_id"""


def _copy_by_code(db, code):
    code = "".join((code or "").split()).upper()
    c = db.execute(f"{COPY_SQL} WHERE upper(c.barcode) = ?", (code,)).fetchone()
    if c is None:  # a pack number scanned instead
        c = db.execute(f"{COPY_SQL} WHERE upper(k.pack_no) = ?", (code,)).fetchone()
    return c


def _codes(raw):
    return [x for x in "".join(ch if ch.isalnum() or ch == "-" else " " for ch in (raw or "")).split() if x]


@bp.route("/")
@requires("cssd_process", "view")
def index():
    db = get_db()
    release_stale_reservations(db, g.user["id"])
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "dirty"
    status = {"dirty": "Dirty", "washed": "Washed", "packed": "Packed", "store": "Sterile", "issued": "Issued"}.get(tab)
    bin_filter = request.args.get("bin", type=int) if tab == "store" else None
    unshelved_only = tab == "store" and request.args.get("unshelved") == "1"
    rows = db.execute(f"""{COPY_SQL} WHERE c.status = ?{' AND k.bin_id = ?' if bin_filter else ''}
                          {' AND k.bin_id IS NULL' if unshelved_only else ''}
                          ORDER BY {'b.code, ' if tab == 'store' else ''}s.name, c.barcode""",
                      (status, bin_filter) if bin_filter else (status,)).fetchall() if status else []
    unshelved = db.execute("""SELECT COUNT(*) FROM cssd_packs k JOIN cssd_copies c ON c.pack_id = k.id
                              WHERE k.status = 'Sterile' AND c.status = 'Sterile' AND k.bin_id IS NULL""").fetchone()[0]
    loads = db.execute("""SELECT l.*, m.name AS machine_name, (SELECT COUNT(*) FROM cssd_packs p WHERE p.load_id = l.id) AS packs
                          FROM cssd_loads l JOIN cssd_machines m ON m.id = l.machine_id
                          ORDER BY CASE l.status WHEN 'Running' THEN 0 WHEN 'Quarantine' THEN 1 ELSE 2 END, l.started_at DESC
                          LIMIT 100""").fetchall() if tab == "loads" else []
    inspected = {r["copy_id"]: r for r in db.execute(
        """SELECT i.* FROM cssd_inspections i JOIN cssd_copies c ON c.id = i.copy_id AND i.wash_id IS NOT DISTINCT FROM c.last_wash_id
           WHERE c.status = 'Washed' ORDER BY i.id""")} if tab == "washed" else {}
    counts = {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) AS n FROM cssd_copies GROUP BY status")}
    counts["loads"] = db.execute("SELECT COUNT(*) FROM cssd_loads WHERE status IN ('Running', 'Quarantine')").fetchone()[0]
    from .qc import status as qc_status
    qc_alerts = [(x["m"], t) for x in qc_status(db) for t in x["tests"] if t["state"] in ("Due", "Failed") and t["gate"]
                 or t["state"] == "Failed"]
    open_repairs = db.execute("SELECT COUNT(*) FROM cssd_repairs WHERE status IN ('Open', 'Sent for repair')").fetchone()[0]
    expired = db.execute("SELECT COUNT(*) FROM cssd_packs WHERE status = 'Sterile' AND expires_at < ?", (now_str(),)).fetchone()[0]
    machines = db.execute("SELECT * FROM cssd_machines WHERE active = 1 ORDER BY kind, name").fetchall()
    return render_template("cssd/index.html", tab=tab, tabs=TABS, rows=rows, loads=loads, counts=counts, expired=expired,
                           washers=[m for m in machines if m["kind"] in WASHERS],
                           sterilizers=[m for m in machines if m["kind"] in STERILIZERS],
                           packagings=db.execute("SELECT * FROM cssd_packaging WHERE active = 1 ORDER BY name").fetchall(),
                           departments=db.execute("SELECT id, name FROM departments WHERE active = 1 ORDER BY name").fetchall(),
                           locations=db.execute("SELECT * FROM cssd_locations WHERE active = 1 ORDER BY kind, name").fetchall(),
                           users=db.execute("""SELECT id, full_name FROM users WHERE active = 1 AND id != ? AND username IS NOT NULL
                                               ORDER BY full_name""", (g.user["id"],)).fetchall(),
                           pass_fail=PASS_FAIL, now=now_str(), stores=cssd_stores(db), inspected=inspected,
                           pack_checks=checklist(db, "Packing"), qc_alerts=qc_alerts, open_repairs=open_repairs,
                           unshelved=unshelved, unshelved_only=unshelved_only, bin_filter=bin_filter,
                           waiting_requests=db.execute("SELECT COUNT(*) FROM cssd_requests WHERE status = 'Requested'").fetchone()[0],
                           open_recalls=db.execute("SELECT COUNT(*) FROM cssd_recalls WHERE status = 'Open'").fetchone()[0],
                           bins=db.execute("SELECT * FROM cssd_bins WHERE active = 1 ORDER BY code").fetchall())


@bp.route("/receive", methods=("POST",))
@requires("cssd_process", "edit")
def receive():
    db = get_db()
    back = url_for("cssd.index", tab="dirty")
    dept = request.form.get("department_id", type=int) or None
    loc = request.form.get("location_id", type=int) or None
    if loc:
        lrow = db.execute("SELECT * FROM cssd_locations WHERE id = ?", (loc,)).fetchone()
        if lrow is None:
            raise RuleError("Choose where the sets come from.", back=back)
        dept = dept or lrow["department_id"]
    note = " ".join((request.form.get("note") or "").split())[:200] or None
    codes = list(dict.fromkeys(x.upper() for x in _codes(request.form.get("codes"))))
    if not codes:
        raise RuleError("Scan or type the set barcodes received.", back=back)
    receipt_no = next_receipt_no(db)
    rid = db.execute("""INSERT INTO cssd_receipts (receipt_no, department_id, location_id, note, received_by)
                        VALUES (?, ?, ?, ?, ?)""", (receipt_no, dept, loc, note, g.user["id"])).lastrowid
    n = 0
    for code in codes:
        c = _copy_by_code(db, code)
        if c is None:
            raise RuleError(f"No set with barcode {code}.", back=back)
        if c["status"] in ("Dirty", "Retired"):
            continue
        if c["pack_id"] and c["pack_status"] in ("Issued", "Sterile"):
            new = "Used" if c["pack_status"] == "Issued" else "Returned unused"
            db.execute("""UPDATE cssd_packs SET status = ?, used_at = COALESCE(used_at, CASE WHEN ? = 'Used' THEN ? END)
                          WHERE id = ? AND status IN ('Issued', 'Sterile')""", (new, new, now_str(), c["pack_id"]))
        outcome = None
        if c["pack_id"]:
            leave_store(db, c["pack_id"])
            outcome = db.execute("SELECT status FROM cssd_packs WHERE id = ?", (c["pack_id"],)).fetchone()[0]
            db.execute("UPDATE cssd_packs SET receipt_id = ? WHERE id = ?", (rid, c["pack_id"]))
        db.execute("INSERT INTO cssd_receipt_lines (receipt_id, copy_id, pack_id, pack_outcome) VALUES (?, ?, ?, ?)",
                   (rid, c["id"], c["pack_id"], outcome))
        set_copy(db, c["id"], "Dirty", None)
        log(db, c["id"], "Received dirty", c["pack_id"], dept, f"{receipt_no}" + (f" · {note}" if note else ""), g.user["id"])
        n += 1
    if not n:
        raise RuleError("These sets are already waiting for reprocessing.", back=back)
    audit("cssd_receive", "cssd_receipt", rid, f"{n} sets")
    db.commit()
    flash(f"Receipt {receipt_no}: {n} sets received for reprocessing.", "success")
    return redirect(back)


@bp.route("/wash", methods=("POST",))
@requires("cssd_process", "edit")
def wash():
    db = get_db()
    back = url_for("cssd.index", tab="dirty")
    f = request.form
    m = db.execute("SELECT * FROM cssd_machines WHERE id = ? AND active = 1", (f.get("machine_id", type=int),)).fetchone()
    if m is None or m["kind"] not in WASHERS:
        raise RuleError("Choose the washer-disinfector or ultrasonic cleaner.", back=back)
    cycle = " ".join((f.get("cycle_no") or "").split())[:30]
    result = f.get("result") or ""
    if not cycle or result not in PASS_FAIL:
        raise RuleError("Enter the cycle number and its result.", back=back)
    ids = [int(x) for x in f.getlist("copy_id") if x.isdigit()]
    copies = [db.execute("SELECT * FROM cssd_copies WHERE id = ? AND status = 'Dirty'", (i,)).fetchone() for i in ids]
    if not ids or None in copies:
        raise RuleError("Tick the dirty sets in this cycle.", back=back)
    wid = db.execute("INSERT INTO cssd_washes (machine_id, cycle_no, result, note, done_by) VALUES (?, ?, ?, ?, ?)",
                     (m["id"], cycle, result, " ".join((f.get("note") or "").split())[:200] or None, g.user["id"])).lastrowid
    for c in copies:
        if result == "Pass":
            set_copy(db, c["id"], "Washed")
            db.execute("UPDATE cssd_copies SET last_wash_id = ? WHERE id = ?", (wid, c["id"]))
        log(db, c["id"], "Washed" if result == "Pass" else "Wash failed", note=f"{m['name']} · {cycle}",
            user_id=g.user["id"])
    audit("cssd_wash", "cssd_wash", wid, result)
    db.commit()
    flash(f"{len(copies)} sets washed." if result == "Pass" else "Wash failed: the sets stay dirty – wash them again.",
          "success" if result == "Pass" else "error")
    return redirect(back)


@bp.route("/inspect/<int:cid>", methods=("GET", "POST"))
@requires("cssd_process", "view")
def inspect(cid):
    """Inspection of a washed set against its current composition version: each instrument found / damaged, the
    inspection checklist (clean, dry, function tested). A shortfall is a discrepancy: the set may still be packed,
    marked incomplete on the label, with the missing instruments listed."""
    import json
    db = get_db()
    c = db.execute(f"{COPY_SQL} WHERE c.id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    back = url_for("cssd.index", tab="washed")
    ver = current_version(db, c["set_id"])
    expected = json.loads(ver["items_json"]) if ver else []
    items = checklist(db, "Inspection")
    if request.method == "POST":
        require("cssd_process", "edit")
        if c["status"] != "Washed":
            raise RuleError("Only a washed set is inspected.", back=back)
        f = request.form
        ticked = {int(x) for x in f.getlist("check") if x.isdigit()}
        if any(i["id"] not in ticked for i in items):
            raise RuleError("Tick every item of the inspection checklist; send the set back to washing if it fails.",
                            back=url_for("cssd.inspect", cid=cid))
        lines, short = [], []
        for n, e in enumerate(expected):
            found = f.get(f"found_{n}", type=int)
            damaged = f.get(f"damaged_{n}", type=int) or 0
            if found is None or not 0 <= found <= 99 or not 0 <= damaged <= found:
                raise RuleError(f"Enter how many {e['name']} were found (and damaged).", back=url_for("cssd.inspect", cid=cid))
            lines.append((e, found, damaged))
            if found - damaged < e["qty"]:
                short.append(f"{e['name']}: {found - damaged}/{e['qty']}")
        note = " ".join((f.get("note") or "").split())[:300] or None
        result = "Discrepancy" if short else "Complete"
        if short:
            note = "; ".join(short) + (f" – {note}" if note else "")
        iid = db.execute("""INSERT INTO cssd_inspections (copy_id, version_id, wash_id, result, dry, note, inspected_by)
                            VALUES (?, ?, ?, ?, 1, ?, ?)""",
                         (cid, ver["id"] if ver else None, c["last_wash_id"], result, note, g.user["id"])).lastrowid
        for e, found, damaged in lines:
            db.execute("""INSERT INTO cssd_inspection_lines (inspection_id, name, item_id, expected, found, damaged)
                          VALUES (?, ?, ?, ?, ?, ?)""", (iid, e["name"], e.get("item_id"), e["qty"], found, damaged))
        from .qc import open_repairs
        open_repairs(db, iid, cid, c["set_id"], lines, g.user["id"])
        log(db, cid, "Inspected", note=f"{result}" + (f": {note}" if note else ""), user_id=g.user["id"])
        audit("cssd_inspect", "cssd_inspection", iid, result)
        db.commit()
        flash("Inspection complete: the set can be packed." if result == "Complete" else
              "Discrepancy recorded: the set is packed as incomplete unless the instruments are replaced.",
              "success" if result == "Complete" else "error")
        return redirect(back)
    return render_template("cssd/inspect.html", c=c, ver=ver, expected=expected, items=items)


@bp.route("/pack/<int:cid>", methods=("POST",))
@requires("cssd_process", "edit")
def pack(cid):
    db = get_db()
    back = url_for("cssd.index", tab="washed")
    c = db.execute(f"{COPY_SQL} WHERE c.id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    if c["status"] != "Washed":
        raise RuleError("Only a washed set can be packed.", back=back)
    f = request.form
    insp = db.execute("SELECT * FROM cssd_inspections WHERE copy_id = ? AND wash_id IS NOT DISTINCT FROM ? ORDER BY id DESC LIMIT 1",
                      (cid, c["last_wash_id"])).fetchone()
    if insp is None:
        raise RuleError("Inspect the set against its instrument list before packing.", back=back)
    items = checklist(db, "Packing")
    ticked = {int(x) for x in f.getlist("check") if x.isdigit()}
    if any(i["id"] not in ticked for i in items):
        raise RuleError("Tick every item of the packing checklist.", back=back)
    count_ok = insp["result"] == "Complete"
    note = insp["note"] if not count_ok else None
    checker = db.execute("SELECT id FROM users WHERE id = ? AND active = 1", (f.get("checked_by", type=int),)).fetchone()
    if checker is None or checker["id"] == g.user["id"]:
        raise RuleError("Choose the second person who checked the count (not yourself).", back=back)
    pkg = f.get("packaging_id", type=int) or c["packaging_id"]
    pkg_row = db.execute("SELECT * FROM cssd_packaging WHERE id = ? AND active = 1", (pkg,)).fetchone() if pkg else None
    if pkg_row is None:
        raise RuleError("Choose the packaging.", back=back)
    store = _store(db, back)
    pack_no = next_pack_no(db)
    import json
    pid = db.execute("""INSERT INTO cssd_packs (pack_no, copy_id, set_id, wash_id, packaging_id, store_id, count_ok,
                                                count_note, packed_by, checked_by, inspection_id, version_id, checklist_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (pack_no, cid, c["set_id"], c["last_wash_id"], pkg, store["id"], 1 if count_ok else 0,
                      note, g.user["id"], checker["id"], insp["id"], insp["version_id"],
                      json.dumps([i["text"] for i in items]))).lastrowid
    take_stock(db, store["id"], pkg_row["item_id"], pkg_row["item_qty"], "CSSD packing", pack_no, pid, back)
    set_copy(db, cid, "Packed", pid)
    log(db, cid, "Packed", pid, note=None if count_ok else note, user_id=g.user["id"])
    audit("cssd_pack", "cssd_pack", pid)
    db.commit()
    flash(f"Set {c['barcode']} packed.", "success")
    return redirect(back)


@bp.route("/load", methods=("POST",))
@requires("cssd_process", "edit")
def new_load():
    db = get_db()
    back = url_for("cssd.index", tab="packed")
    f = request.form
    m = db.execute("SELECT * FROM cssd_machines WHERE id = ? AND active = 1", (f.get("machine_id", type=int),)).fetchone()
    if m is None or m["kind"] not in STERILIZERS:
        raise RuleError("Choose the sterilizer.", back=back)
    cycle = " ".join((f.get("cycle_no") or "").split())[:30]
    if not cycle:
        raise RuleError("Enter the sterilizer's cycle number.", back=back)
    from .qc import load_problem
    why = load_problem(db, m)
    if why:
        raise RuleError(why, back=back)
    program = f.get("program") or None
    if program and program not in (m["programs"] or "").split("|"):
        raise RuleError("Choose one of the sterilizer's programs.", back=back)
    ids = [int(x) for x in f.getlist("pack_id") if x.isdigit()]
    packs = [db.execute("""SELECT k.*, s.implant FROM cssd_packs k JOIN cssd_sets s ON s.id = k.set_id
                           WHERE k.id = ? AND k.status = 'Packed'""", (i,)).fetchone() for i in ids]
    if not ids or None in packs:
        raise RuleError("Tick the packed sets in this load.", back=back)
    implant = 1 if any(p["implant"] for p in packs) else 0
    bi_used = 1 if f.get("bi_used") == "1" else 0
    bi_lot = " ".join((f.get("bi_lot") or "").split())[:40] or None
    if implant and not bi_used:
        raise RuleError("A load with implants needs a biological indicator (it is released only after a negative BI).",
                        back=back)
    if bi_used and not bi_lot:
        raise RuleError("Enter the biological indicator lot.", back=back)
    store = _store(db, back) if bi_used and m["bi_item_id"] else None
    load_no = next_load_no(db)
    lid = db.execute("""INSERT INTO cssd_loads (load_no, machine_id, program, cycle_no, implant, bi_used, bi_lot, bi_result,
                                                store_id, started_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (load_no, m["id"], program, cycle, implant, bi_used, bi_lot,
                      "Pending" if bi_used else None, store["id"] if store else None, g.user["id"])).lastrowid
    if store:
        take_stock(db, store["id"], m["bi_item_id"], 1, "CSSD indicator", load_no, lid, back)
    for p in packs:
        db.execute("UPDATE cssd_packs SET status = 'In load', load_id = ? WHERE id = ?", (lid, p["id"]))
        set_copy(db, p["copy_id"], "In load")
        log(db, p["copy_id"], "Loaded", p["id"], note=f"{m['name']} · {cycle}", user_id=g.user["id"])
    audit("cssd_load", "cssd_load", lid, f"{len(packs)} packs")
    db.commit()
    flash(f"Load started with {len(packs)} packs.", "success")
    return redirect(url_for("cssd.load", lid=lid))


def _load(db, lid):
    l = db.execute("""SELECT l.*, m.name AS machine_name, m.kind, su.full_name AS started_name, cu.full_name AS checked_name,
                             ru.full_name AS released_name, bu.full_name AS bi_read_name
                      FROM cssd_loads l JOIN cssd_machines m ON m.id = l.machine_id LEFT JOIN users su ON su.id = l.started_by
                      LEFT JOIN users cu ON cu.id = l.checked_by LEFT JOIN users ru ON ru.id = l.released_by
                      LEFT JOIN users bu ON bu.id = l.bi_read_by WHERE l.id = ?""", (lid,)).fetchone()
    if l is None:
        abort(404)
    return l


def _load_packs(db, lid):
    return db.execute("""SELECT k.*, c.barcode, s.name AS set_name, s.implant, p.full_name AS patient_name, p.mrn
                         FROM cssd_packs k JOIN cssd_copies c ON c.id = k.copy_id JOIN cssd_sets s ON s.id = k.set_id
                         LEFT JOIN patients p ON p.id = k.patient_id WHERE k.load_id = ? ORDER BY k.id""", (lid,)).fetchall()


@bp.route("/load/<int:lid>")
@requires("cssd_process", "view")
def load(lid):
    db = get_db()
    return render_template("cssd/load.html", l=_load(db, lid), packs=_load_packs(db, lid), pass_fail=PASS_FAIL,
                           bi_results=BI_RESULTS, now=now_str(),
                           recall=db.execute("SELECT id, recall_no, status FROM cssd_recalls WHERE load_id = ?", (lid,)).fetchone())


def _fail_packs(db, lid, status, why, event):
    """Packs of a failed / recalled load: not yet used ones go back to reprocessing."""
    for k in _load_packs(db, lid):
        if k["status"] in ("Used", "Returned unused", "Failed", "Recalled", "Expired"):
            continue
        db.execute("UPDATE cssd_packs SET status = ? WHERE id = ?", (status, k["id"]))
        leave_store(db, k["id"])
        if k["status"] != "Issued":
            set_copy(db, k["copy_id"], "Dirty", None)
        log(db, k["copy_id"], event, k["id"], note=why, user_id=g.user["id"])


@bp.route("/load/<int:lid>/result", methods=("POST",))
@requires("cssd_process", "edit")
def load_result(lid):
    db = get_db()
    l = _load(db, lid)
    back = url_for("cssd.load", lid=lid)
    if l["status"] != "Running" or l["checked_at"]:
        raise RuleError("The load result is already recorded.", back=back)
    vals = {k: request.form.get(k) for k in ("physical_ok", "external_ci_ok", "internal_ci_ok", "pcd_ok")}
    if any(v not in PASS_FAIL for v in vals.values()):
        raise RuleError("Record every check: physical parameters, external and internal indicators, PCD.", back=back)
    ok = all(v == "Pass" for v in vals.values())
    note = " ".join((request.form.get("result_note") or "").split())[:300] or None
    if not ok and not note:
        raise RuleError("Describe the failure.", back=back)
    status = "Running" if ok and not l["implant"] else ("Quarantine" if ok else "Failed")
    db.execute(f"""UPDATE cssd_loads SET {', '.join(k + ' = ?' for k in vals)}, result_note = ?, checked_at = ?, checked_by = ?,
                   status = ? WHERE id = ?""",
               [1 if v == "Pass" else 0 for v in vals.values()] + [note, now_str(), g.user["id"], status, lid])
    if not ok:
        _fail_packs(db, lid, "Failed", note, "Load failed")
    elif status == "Quarantine":
        for k in _load_packs(db, lid):
            db.execute("UPDATE cssd_packs SET status = 'Quarantine' WHERE id = ?", (k["id"],))
            set_copy(db, k["copy_id"], "Quarantine")
    audit("cssd_load_result", "cssd_load", lid, "pass" if ok else f"fail: {note}")
    db.commit()
    flash("Load failed: its sets go back to reprocessing." if not ok else
          ("Implant load quarantined until the biological indicator reads negative." if status == "Quarantine" else
           "Checks passed. Another person releases the load."), "error" if not ok else "success")
    return redirect(back)


def _release(db, l, early=False, reason=None):
    now = now_str()
    db.execute("""UPDATE cssd_loads SET status = 'Released', released_at = ?, released_by = ?, early_release = ?,
                  early_reason = ? WHERE id = ?""", (now, g.user["id"], 1 if early else 0, reason, l["id"]))
    for k in _load_packs(db, l["id"]):
        pkg = db.execute("SELECT * FROM cssd_packaging WHERE id = ?", (k["packaging_id"],)).fetchone()
        db.execute("UPDATE cssd_packs SET status = 'Sterile', sterilized_at = ?, expires_at = ? WHERE id = ?",
                   (now, pack_expiry(now, pkg), k["id"]))
        set_copy(db, k["copy_id"], "Sterile")
        log(db, k["copy_id"], "Early release" if early else "Released sterile", k["id"], note=reason, user_id=g.user["id"])


@bp.route("/load/<int:lid>/release", methods=("POST",))
@requires("cssd_process", "release")
def release(lid):
    db = get_db()
    l = _load(db, lid)
    back = url_for("cssd.load", lid=lid)
    if not l["checked_at"] or l["status"] not in ("Running", "Quarantine"):
        raise RuleError("Record the load checks first.", back=back)
    if l["status"] == "Quarantine" and l["bi_result"] != "Negative":
        raise RuleError("This implant load waits for a negative biological indicator.", back=back)
    if g.user["id"] in (l["started_by"], l["checked_by"]):
        raise RuleError("The load is released by someone other than the operator who ran or checked it.", back=back)
    from . import licence_problem
    problem = licence_problem(db, g.user["id"])
    if problem:
        raise RuleError(problem, back=back)
    _release(db, l)
    audit("cssd_release", "cssd_load", lid)
    db.commit()
    flash("Load released: the packs are in the sterile store.", "success")
    return redirect(back)


@bp.route("/load/<int:lid>/early", methods=("POST",))
@requires("cssd_process", "override")
def early_release(lid):
    db = get_db()
    l = _load(db, lid)
    back = url_for("cssd.load", lid=lid)
    if l["status"] != "Quarantine" or l["bi_result"] != "Pending":
        raise RuleError("Early release is only for an implant load waiting for its biological indicator.", back=back)
    reason = " ".join((request.form.get("reason") or "").split())[:300]
    if len(reason) < 5:
        raise RuleError("Give the clinical reason for releasing before the biological indicator result.", back=back)
    if g.user["id"] in (l["started_by"], l["checked_by"]):
        raise RuleError("The load is released by someone other than the operator who ran or checked it.", back=back)
    from . import licence_problem
    problem = licence_problem(db, g.user["id"])
    if problem:
        raise RuleError(problem, back=back)
    _release(db, l, True, reason)
    audit("cssd_early_release", "cssd_load", lid, reason)
    db.commit()
    flash("Load released early. Record the biological indicator result when it is read.", "error")
    return redirect(back)


@bp.route("/load/<int:lid>/bi", methods=("POST",))
@requires("cssd_process", "edit")
def bi(lid):
    db = get_db()
    l = _load(db, lid)
    back = url_for("cssd.load", lid=lid)
    if not l["bi_used"] or l["bi_result"] != "Pending":
        raise RuleError("No biological indicator is waiting to be read.", back=back)
    result = request.form.get("bi_result")
    if result not in ("Negative", "Positive"):
        raise RuleError("Choose Negative or Positive.", back=back)
    db.execute("UPDATE cssd_loads SET bi_result = ?, bi_read_at = ?, bi_read_by = ? WHERE id = ?",
               (result, now_str(), g.user["id"], lid))
    if result == "Positive":
        if l["status"] == "Released":
            from .quality import recall_load
            recall_load(db, l, "Positive biological indicator")
        else:
            db.execute("UPDATE cssd_loads SET status = 'Failed' WHERE id = ?", (lid,))
            _fail_packs(db, lid, "Failed", "Positive biological indicator", "Load failed")
    audit("cssd_bi", "cssd_load", lid, result)
    db.commit()
    flash("Biological indicator negative." if result == "Negative" else
          "POSITIVE biological indicator: the load is failed / recalled. Check the packs already used on patients.",
          "success" if result == "Negative" else "error")
    return redirect(back)


def case_target(db, ot_request_id=None, order_id=None):
    """The surgery or procedure a pack is issued for: patient, visit, location hint and the mapped sets."""
    if ot_request_id:
        r = db.execute("""SELECT r.id, r.request_no AS ref, r.patient_id, r.encounter_id, r.theatre_id, r.scheduled_start,
                                 p.full_name AS patient_name, p.mrn
                          FROM ot_requests r JOIN patients p ON p.id = r.patient_id
                          WHERE r.id = ? AND r.status NOT IN ('Cancelled', 'Completed')""", (ot_request_id,)).fetchone()
        services = [x["service_id"] for x in db.execute("SELECT service_id FROM ot_request_procedures WHERE request_id = ?",
                                                         (ot_request_id,))]
    elif order_id:
        r = db.execute("""SELECT o.id, o.order_no AS ref, o.patient_id, o.encounter_id, NULL AS theatre_id,
                                 NULL AS scheduled_start, p.full_name AS patient_name, p.mrn, o.service_id
                          FROM service_orders o JOIN patients p ON p.id = o.patient_id
                          WHERE o.id = ? AND o.status != 'Cancelled'""", (order_id,)).fetchone()
        services = [r["service_id"]] if r and r["service_id"] else []
    else:
        return None
    if r is None:
        return None
    need = db.execute(f"""SELECT s.id, s.code, s.name, SUM(m.qty) AS qty,
                                 (SELECT COUNT(*) FROM cssd_copies c JOIN cssd_packs k ON k.id = c.pack_id
                                  WHERE c.set_id = s.id AND c.status = 'Sterile' AND k.expires_at >= ?) AS sterile
                          FROM cssd_service_sets m JOIN cssd_sets s ON s.id = m.set_id
                          WHERE m.service_id IN ({','.join('?' * len(services)) or 'NULL'}) AND s.active = 1
                          GROUP BY s.id ORDER BY s.name""", [now_str(), *services]).fetchall()
    if ot_request_id:  # loaner (vendor) sets received for this surgery (59c-3)
        have = {n["id"] for n in need}
        need = list(need) + [x for x in db.execute(
            """SELECT s.id, s.code, s.name, 1 AS qty,
                      (SELECT COUNT(*) FROM cssd_copies c JOIN cssd_packs k ON k.id = c.pack_id
                       WHERE c.set_id = s.id AND c.status = 'Sterile' AND k.expires_at >= ?) AS sterile
               FROM cssd_loaners l JOIN cssd_sets s ON s.id = l.set_id
               WHERE l.ot_request_id = ? AND l.status = 'Received'""", (now_str(), ot_request_id)) if x["id"] not in have]
    return {"row": r, "need": need, "kind": "ot" if ot_request_id else "order"}


@bp.route("/issue", methods=("GET", "POST"))
@requires("cssd_process", "issue")
def issue():
    db = get_db()
    release_stale_reservations(db, g.user["id"])
    ot_id = request.values.get("ot_request_id", type=int)
    order_id = request.values.get("service_order_id", type=int)
    target = case_target(db, ot_id, order_id)
    if (ot_id or order_id) and target is None:
        abort(404)
    back = url_for("cssd.issue", ot_request_id=ot_id, service_order_id=order_id) if target else url_for("cssd.index", tab="store")
    locations = db.execute("SELECT * FROM cssd_locations WHERE active = 1 ORDER BY kind, name").fetchall()
    if request.method == "GET":
        sterile = db.execute(f"{COPY_SQL} WHERE c.status = 'Sterile' AND k.expires_at >= ? ORDER BY s.name, c.barcode",
                             (now_str(),)).fetchall()
        default_loc = None
        if target and target["row"]["theatre_id"]:
            loc = db.execute("SELECT id FROM cssd_locations WHERE theatre_id = ? AND active = 1",
                             (target["row"]["theatre_id"],)).fetchone()
            default_loc = loc["id"] if loc else None
        cases = db.execute("""SELECT r.id, r.request_no, r.scheduled_start, p.full_name AS patient_name, p.mrn, t.name AS theatre_name
                              FROM ot_requests r JOIN patients p ON p.id = r.patient_id LEFT JOIN ot_theatres t ON t.id = r.theatre_id
                              WHERE r.status IN ('Scheduled', 'In OT') AND r.scheduled_start IS NOT NULL
                              ORDER BY r.scheduled_start LIMIT 50""").fetchall()
        orders = db.execute("""SELECT o.id, o.order_no, o.service_name, o.ordered_at, p.full_name AS patient_name, p.mrn
                               FROM service_orders o JOIN patients p ON p.id = o.patient_id
                               WHERE o.status != 'Cancelled' AND o.ordered_at >= datetime('now', 'localtime', '-2 days')
                                 AND o.service_id IN (SELECT service_id FROM cssd_service_sets)
                               ORDER BY o.ordered_at DESC LIMIT 50""").fetchall()
        return render_template("cssd/issue.html", target=target, sterile=sterile, locations=locations, cases=cases,
                               orders=orders, reserved={c["barcode"] for c in sterile
                                                        if ot_id and c["reserved_ot_request_id"] == ot_id},
                               default_loc=default_loc, ot_id=ot_id, order_id=order_id,
                               need_ids={n["id"] for n in target["need"]} if target else set())
    loc = db.execute("SELECT * FROM cssd_locations WHERE id = ? AND active = 1", (request.form.get("location_id", type=int),)).fetchone()
    if loc is None:
        raise RuleError("Choose where the packs go.", back=back)
    who = " ".join((request.form.get("received_by_name") or "").split())[:80]
    if not who:
        raise RuleError("Enter who collects the sets.", back=back)
    codes = list(dict.fromkeys(x.upper() for x in _codes(request.form.get("codes")) + request.form.getlist("copy_code") if x))
    if not codes:
        raise RuleError("Scan the packs to issue.", back=back)
    case = target["row"] if target else None
    n = issue_packs(db, codes, loc, who, back, case=case, ot_id=ot_id, order_id=order_id)
    audit("cssd_issue", "cssd_pack", None, f"{n} packs → {loc['name']}" + (f" ({case['ref']})" if case else ""))
    db.commit()
    flash(f"{n} packs issued.", "success")
    return redirect(url_for("cssd.index", tab="issued"))


def issue_packs(db, codes, loc, who, back, case=None, ot_id=None, order_id=None, request_row=None):
    """Issue sterile packs to a location – for a surgery / procedure case or a department request; returns the count."""
    now, n = now_str(), 0
    dept = loc["department_id"]
    if dept is None and loc["clinic_id"]:
        dept = db.execute("SELECT department_id FROM clinics WHERE id = ?", (loc["clinic_id"],)).fetchone()[0]
    for code in codes:
        c = _copy_by_code(db, code)
        if c is None or c["status"] != "Sterile" or c["pack_status"] != "Sterile":
            raise RuleError(f"{code} is not a sterile pack in the store.", back=back)
        if c["expires_at"] and c["expires_at"] < now:
            raise RuleError(f"{code} has expired: send it for reprocessing.", back=back)
        if c["reserved_ot_request_id"] and c["reserved_ot_request_id"] != (ot_id if case else None):
            raise RuleError(f"{code} is reserved for surgery {c['reserved_no']}: issue it for that case or release "
                            "the reservation first.", back=back)
        leave_store(db, c["pack_id"])
        db.execute("""UPDATE cssd_packs SET status = 'Issued', issued_to = ?, location_id = ?, issued_at = ?, issued_by = ?,
                             received_by_name = ?, ot_request_id = ?, service_order_id = ?, patient_id = ?, encounter_id = ?,
                             request_id = ?, ack_at = NULL, ack_by = NULL
                      WHERE id = ?""",
                   (dept, loc["id"], now, g.user["id"], who, ot_id if case else None, order_id if case else None,
                    case["patient_id"] if case else None, case["encounter_id"] if case else None,
                    request_row["id"] if request_row else None, c["pack_id"]))
        set_copy(db, c["id"], "Issued")
        log(db, c["id"], "Issued", c["pack_id"], dept,
            f"{loc['name']} · {who}" + (f" · {case['ref']} · {case['mrn']}" if case else "")
            + (f" · {request_row['request_no']}" if request_row else ""), g.user["id"])
        n += 1
    return n


@bp.route("/pack/<int:pid>/use", methods=("POST",))
@requires("cssd_process", "issue")
def use(pid):
    db = get_db()
    k = db.execute("SELECT * FROM cssd_packs WHERE id = ?", (pid,)).fetchone()
    if k is None:
        abort(404)
    back = url_for("cssd.copy", cid=k["copy_id"])
    if k["status"] != "Issued":
        raise RuleError("Only an issued pack can be recorded as used.", back=back)
    mrn = "".join((request.form.get("mrn") or "").split())
    p = db.execute("SELECT id FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0", (mrn,)).fetchone()
    if p is None:
        raise RuleError(f"No patient with MRN {mrn}.", back=back)
    if k["patient_id"] and k["patient_id"] != p["id"]:
        raise RuleError("This pack was issued for another patient's case.", back=back)
    db.execute("""UPDATE cssd_packs SET status = 'Used', used_at = ?, used_by = ?, patient_id = ? WHERE id = ?""",
               (now_str(), g.user["id"], p["id"], pid))
    log(db, k["copy_id"], "Used", pid, note=mrn, user_id=g.user["id"])
    audit("cssd_use", "cssd_pack", pid, mrn)
    db.commit()
    flash("Use recorded: the pack is traceable to the patient.", "success")
    return redirect(back)


@bp.route("/expired", methods=("POST",))
@requires("cssd_process", "edit")
def reprocess_expired():
    db = get_db()
    rows = db.execute("SELECT * FROM cssd_packs WHERE status = 'Sterile' AND expires_at < ?", (now_str(),)).fetchall()
    for k in rows:
        db.execute("UPDATE cssd_packs SET status = 'Expired' WHERE id = ?", (k["id"],))
        leave_store(db, k["id"])
        set_copy(db, k["copy_id"], "Dirty", None)
        log(db, k["copy_id"], "Expired", k["id"], user_id=g.user["id"])
    audit("cssd_expired", "cssd_pack", None, f"{len(rows)} packs")
    db.commit()
    flash(f"{len(rows)} expired packs sent for reprocessing.", "success")
    return redirect(url_for("cssd.index", tab="dirty"))


@bp.route("/copy/<int:cid>")
@requires("cssd_process", "view")
def copy(cid):
    db = get_db()
    c = db.execute(f"{COPY_SQL} WHERE c.id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    events = db.execute("""SELECT e.*, u.full_name AS user_name, d.name AS department_name, k.pack_no FROM cssd_events e
                           LEFT JOIN users u ON u.id = e.by_user LEFT JOIN departments d ON d.id = e.department_id
                           LEFT JOIN cssd_packs k ON k.id = e.pack_id WHERE e.copy_id = ? ORDER BY e.id DESC""", (cid,)).fetchall()
    items = db.execute("SELECT * FROM cssd_set_items WHERE set_id = ? ORDER BY sort, id", (c["set_id"],)).fetchall()
    pk = db.execute("SELECT * FROM cssd_packs WHERE id = ?", (c["pack_id"],)).fetchone() if c["pack_id"] else None
    return render_template("cssd/copy.html", c=c, events=events, items=items, pk=pk, now=now_str())


@bp.route("/pack/<int:pid>/label")
@requires("cssd_process", "view")
def label(pid):
    from ..barcode import code128_svg
    db = get_db()
    k = db.execute("""SELECT k.*, c.barcode, s.name AS set_name, s.implant, l.load_no, m.name AS machine_name, l.cycle_no,
                             u.full_name AS packed_name
                      FROM cssd_packs k JOIN cssd_copies c ON c.id = k.copy_id JOIN cssd_sets s ON s.id = k.set_id
                      LEFT JOIN cssd_loads l ON l.id = k.load_id LEFT JOIN cssd_machines m ON m.id = l.machine_id
                      LEFT JOIN users u ON u.id = k.packed_by WHERE k.id = ?""", (pid,)).fetchone()
    if k is None:
        abort(404)
    audit("print_label", "cssd_pack", pid)
    db.commit()
    return render_template("cssd/pack_label.html", k=k, bar=code128_svg(k["barcode"], height=40, module=1.0),
                           autoprint=not request.args.get("preview"))


@bp.route("/put-away", methods=("POST",))
@requires("cssd_process", "edit")
def put_away():
    """Place released packs in a store bin (scan the bin, then the packs); a pack already in a bin is moved."""
    db = get_db()
    back = url_for("cssd.index", tab="store")
    code = "".join((request.form.get("bin_code") or "").split())
    b = db.execute("SELECT * FROM cssd_bins WHERE code = ? COLLATE NOCASE AND active = 1", (code,)).fetchone()
    if b is None:
        raise RuleError(f"No storage bin with code {code}." if code else "Scan the storage bin first.", back=back)
    codes = list(dict.fromkeys(x.upper() for x in _codes(request.form.get("codes")) + request.form.getlist("copy_code") if x))
    if not codes:
        raise RuleError("Scan the packs to put in this bin.", back=back)
    n = 0
    for x in codes:
        c = _copy_by_code(db, x)
        if c is None or c["status"] != "Sterile" or c["pack_status"] != "Sterile":
            raise RuleError(f"{x} is not a sterile pack in the store.", back=back)
        if c["bin_id"] == b["id"]:
            continue
        db.execute("UPDATE cssd_packs SET bin_id = ? WHERE id = ?", (b["id"], c["pack_id"]))
        if c["bin_id"]:
            log(db, c["id"], "Moved", c["pack_id"], note=f"{c['bin_code']} → {b['code']}", user_id=g.user["id"])
        else:
            log(db, c["id"], "Put away", c["pack_id"], note=b["code"], user_id=g.user["id"])
        n += 1
    if not n:
        raise RuleError("These packs are already in this bin.", back=back)
    audit("cssd_put_away", "cssd_bin", b["id"], f"{n} packs")
    db.commit()
    flash(f"{n} packs placed in bin {b['code']}.", "success")
    return redirect(back)


def _upcoming(db):
    """Scheduled surgeries (from yesterday on) with the sets their services need, reserved and free counts."""
    now = now_str()
    rows = db.execute("""SELECT r.id, r.request_no, r.status, r.scheduled_start, p.full_name AS patient_name, p.mrn,
                                t.name AS theatre_name
                         FROM ot_requests r JOIN patients p ON p.id = r.patient_id LEFT JOIN ot_theatres t ON t.id = r.theatre_id
                         WHERE r.status IN ('Scheduled', 'In OT') AND r.scheduled_start IS NOT NULL
                           AND r.scheduled_start >= datetime('now', 'localtime', '-1 day')
                         ORDER BY r.scheduled_start LIMIT 60""").fetchall()
    out = []
    for r in rows:
        target = case_target(db, r["id"])
        if not target or not target["need"]:
            continue
        valid_from = max(now, r["scheduled_start"])
        sets = []
        for n in target["need"]:
            reserved = db.execute("""SELECT COUNT(*) FROM cssd_packs WHERE reserved_ot_request_id = ? AND set_id = ?
                                     AND status = 'Sterile'""", (r["id"], n["id"])).fetchone()[0]
            free = db.execute("""SELECT COUNT(*) FROM cssd_packs k JOIN cssd_copies c ON c.pack_id = k.id
                                 WHERE k.set_id = ? AND k.status = 'Sterile' AND c.status = 'Sterile'
                                   AND k.reserved_ot_request_id IS NULL AND k.expires_at >= ?""",
                              (n["id"], valid_from)).fetchone()[0]
            sets.append({"id": n["id"], "code": n["code"], "name": n["name"], "qty": n["qty"], "reserved": reserved,
                         "free": free})
        out.append({"r": r, "sets": sets, "complete": all(x["reserved"] >= x["qty"] for x in sets)})
    return out


@bp.route("/reservations")
@requires("cssd_process", "view")
def reservations():
    db = get_db()
    release_stale_reservations(db, g.user["id"])
    return render_template("cssd/reservations.html", cases=_upcoming(db))


@bp.route("/reservations/<int:rid>/reserve", methods=("POST",))
@requires("cssd_process", "issue")
def reserve(rid):
    """Reserve free sterile packs, first expiry first and still valid at the surgery's start, for the sets it needs."""
    db = get_db()
    back = url_for("cssd.reservations")
    release_stale_reservations(db, g.user["id"])
    r = db.execute("SELECT * FROM ot_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    if r["status"] not in ("Scheduled", "In OT") or not r["scheduled_start"]:
        raise RuleError("Only a scheduled surgery can have packs reserved.", back=back)
    target = case_target(db, rid)
    if not target or not target["need"]:
        raise RuleError("No sets are mapped to this case's services (CSSD Setup → Instrument sets).", back=back)
    valid_from, now, got, short = max(now_str(), r["scheduled_start"]), now_str(), 0, []
    for n in target["need"]:
        have = db.execute("""SELECT COUNT(*) FROM cssd_packs WHERE reserved_ot_request_id = ? AND set_id = ?
                             AND status = 'Sterile'""", (rid, n["id"])).fetchone()[0]
        missing = n["qty"] - have
        if missing <= 0:
            continue
        packs = db.execute("""SELECT k.id, k.copy_id FROM cssd_packs k JOIN cssd_copies c ON c.pack_id = k.id
                              WHERE k.set_id = ? AND k.status = 'Sterile' AND c.status = 'Sterile'
                                AND k.reserved_ot_request_id IS NULL AND k.expires_at >= ?
                              ORDER BY k.expires_at, k.id LIMIT ?""", (n["id"], valid_from, missing)).fetchall()
        for k in packs:
            db.execute("""UPDATE cssd_packs SET reserved_ot_request_id = ?, reserved_at = ?, reserved_by = ?
                          WHERE id = ? AND reserved_ot_request_id IS NULL""", (rid, now, g.user["id"], k["id"]))
            log(db, k["copy_id"], "Reserved", k["id"], note=r["request_no"], user_id=g.user["id"])
            got += 1
        if len(packs) < missing:
            short.append(f"{n['name']} ({missing - len(packs)})")
    audit("cssd_reserve", "ot_request", rid, f"{got} packs")
    db.commit()
    if short:
        flash(f"{got} packs reserved for {r['request_no']}. Not enough sterile packs: {', '.join(short)}.", "error")
    else:
        flash(f"{got} packs reserved for {r['request_no']}." if got else "The sets for this surgery are already reserved.",
              "success")
    return redirect(back)


@bp.route("/reservations/<int:rid>/release", methods=("POST",))
@requires("cssd_process", "issue")
def unreserve(rid):
    db = get_db()
    r = db.execute("SELECT * FROM ot_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    rows = db.execute("SELECT id, copy_id FROM cssd_packs WHERE reserved_ot_request_id = ?", (rid,)).fetchall()
    for k in rows:
        db.execute("UPDATE cssd_packs SET reserved_ot_request_id = NULL, reserved_at = NULL, reserved_by = NULL WHERE id = ?",
                   (k["id"],))
        log(db, k["copy_id"], "Reservation released", k["id"], note=r["request_no"], user_id=g.user["id"])
    audit("cssd_unreserve", "ot_request", rid, f"{len(rows)} packs")
    db.commit()
    flash(f"{len(rows)} reserved packs released.", "success")
    return redirect(url_for("cssd.reservations"))


@bp.route("/return-unused", methods=("POST",))
@requires("cssd_process", "edit")
def return_unused():
    """Issued packs that come back unopened: with the seal, indicator and wrapping intact, dry and in date they return
    to the sterile store (expiry kept, put away again); anything else is received as dirty instead."""
    db = get_db()
    back = url_for("cssd.index", tab="issued")
    codes = list(dict.fromkeys(x.upper() for x in _codes(request.form.get("codes")) if x))
    if not codes:
        raise RuleError("Scan the packs that came back unused.", back=back)
    if not request.form.get("intact"):
        raise RuleError("Confirm the pack is intact (seal, indicator, wrapping, dry, in date); an opened or damaged pack "
                        "is received as dirty instead.", back=back)
    now, n = now_str(), 0
    for code in codes:
        c = _copy_by_code(db, code)
        if c is None or c["status"] != "Issued" or c["pack_status"] != "Issued":
            raise RuleError(f"{code} is not an issued pack.", back=back)
        if c["expires_at"] and c["expires_at"] < now:
            raise RuleError(f"{code} has expired: receive it as dirty for reprocessing.", back=back)
        db.execute("""UPDATE cssd_packs SET status = 'Sterile', issued_to = NULL, location_id = NULL, issued_at = NULL,
                             issued_by = NULL, received_by_name = NULL, ot_request_id = NULL, service_order_id = NULL,
                             patient_id = NULL, encounter_id = NULL, ack_at = NULL, ack_by = NULL, bin_id = NULL
                      WHERE id = ?""", (c["pack_id"],))
        set_copy(db, c["id"], "Sterile")
        log(db, c["id"], "Returned to store", c["pack_id"], note=c["issued_to_name"], user_id=g.user["id"])
        n += 1
    audit("cssd_return_unused", "cssd_pack", None, f"{n} packs")
    db.commit()
    flash(f"{n} unused packs returned to the sterile store.", "success")
    return redirect(back)
