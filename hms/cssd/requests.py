"""CSSD department requests (phase 59c-2).

A ward, OPD clinic, procedure room or OT asks the CSSD for instrument sets for one of its locations (`cssd_requests`
CRQ… + `cssd_request_lines`): Requested → Approved / Rejected (reason) by the CSSD → packs allocated first expiry
first (packs reserved for a surgery are skipped) and issued through the same issue code as any other issue
(`process.issue_packs`, the pack keeps `request_id`) → Partly issued / Issued → the destination acknowledges each pack
it received by scan (`cssd_packs.ack_at` / `ack_by`; a request whose packs are all acknowledged is Received). The
requester can cancel while nothing has been issued.

Blueprints: `cssdreq` (/cssd/requests, menu `cssd_requests` view / create / acknowledge – the departments) and
`cssdalloc` (/cssd/allocation, on menu `cssd_process` – the CSSD: approve / reject / issue need `issue`).
"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..diagnostics import next_no
from ..errors import RuleError
from ..modules import requires
from . import log, now_str

bp = Blueprint("cssdreq", __name__, url_prefix="/cssd/requests")
alloc = Blueprint("cssdalloc", __name__, url_prefix="/cssd/allocation")

REQUEST_STATUSES = ["Requested", "Approved", "Partly issued", "Issued", "Received", "Rejected", "Cancelled"]
OPEN_STATUSES = ("Requested", "Approved", "Partly issued", "Issued")
PRIORITIES = ["Routine", "Urgent"]
MAX_LINES = 12

REQ_SQL = """SELECT q.*, l.name AS location_name, u.full_name AS requested_name, d.full_name AS decided_name,
                    a.full_name AS received_name
             FROM cssd_requests q JOIN cssd_locations l ON l.id = q.location_id
             LEFT JOIN users u ON u.id = q.requested_by LEFT JOIN users d ON d.id = q.decided_by
             LEFT JOIN users a ON a.id = q.received_by"""


def _request(db, rid):
    q = db.execute(f"{REQ_SQL} WHERE q.id = ?", (rid,)).fetchone()
    if q is None:
        abort(404)
    return q


def _lines(db, rid):
    return db.execute("""SELECT n.*, s.code, s.name AS set_name FROM cssd_request_lines n JOIN cssd_sets s ON s.id = n.set_id
                         WHERE n.request_id = ? ORDER BY n.id""", (rid,)).fetchall()


def _packs(db, rid):
    return db.execute("""SELECT k.*, c.barcode, s.name AS set_name, u.full_name AS ack_name FROM cssd_packs k
                         JOIN cssd_copies c ON c.id = k.copy_id JOIN cssd_sets s ON s.id = k.set_id
                         LEFT JOIN users u ON u.id = k.ack_by WHERE k.request_id = ? ORDER BY k.issued_at, k.id""",
                      (rid,)).fetchall()


def allocation(db, rid):
    """Free sterile packs per open line, first expiry first; packs reserved for a surgery are skipped."""
    out = []
    for n in _lines(db, rid):
        need = n["qty"] - n["issued_qty"]
        packs = db.execute("""SELECT c.barcode, k.pack_no, k.expires_at, b.code AS bin_code FROM cssd_packs k
                              JOIN cssd_copies c ON c.pack_id = k.id LEFT JOIN cssd_bins b ON b.id = k.bin_id
                              WHERE k.set_id = ? AND k.status = 'Sterile' AND c.status = 'Sterile'
                                AND k.reserved_ot_request_id IS NULL AND k.expires_at >= ?
                              ORDER BY k.expires_at, k.id LIMIT ?""", (n["set_id"], now_str(), max(need, 0))).fetchall()
        out.append({"line": n, "need": need, "packs": packs})
    return out


def refresh_status(db, rid):
    """Issued quantities from the packs issued for the request; status Partly issued / Issued / Received."""
    q = db.execute("SELECT * FROM cssd_requests WHERE id = ?", (rid,)).fetchone()
    for n in db.execute("SELECT * FROM cssd_request_lines WHERE request_id = ?", (rid,)).fetchall():
        got = db.execute("SELECT COUNT(*) FROM cssd_packs WHERE request_id = ? AND set_id = ?", (rid, n["set_id"])).fetchone()[0]
        db.execute("UPDATE cssd_request_lines SET issued_qty = ? WHERE id = ?", (got, n["id"]))
    lines = db.execute("SELECT qty, issued_qty FROM cssd_request_lines WHERE request_id = ?", (rid,)).fetchall()
    issued = sum(x["issued_qty"] for x in lines)
    if q["status"] in ("Rejected", "Cancelled") or not issued:
        return
    status = "Issued" if all(x["issued_qty"] >= x["qty"] for x in lines) else "Partly issued"
    waiting = db.execute("SELECT COUNT(*) FROM cssd_packs WHERE request_id = ? AND ack_at IS NULL", (rid,)).fetchone()[0]
    if status == "Issued" and not waiting:
        status = "Received"
    if status != q["status"]:
        db.execute("UPDATE cssd_requests SET status = ?, received_at = CASE WHEN ? = 'Received' THEN ? END,"
                   " received_by = CASE WHEN ? = 'Received' THEN ? END WHERE id = ?",
                   (status, status, now_str(), status, g.user["id"], rid))


# ---------------------------------------------------------------- departments (menu cssd_requests)

@bp.route("/")
@requires("cssd_requests", "view")
def index():
    db = get_db()
    show = request.args.get("show") if request.args.get("show") in ("open", "all") else "open"
    loc = request.args.get("location_id", type=int)
    where, args = [], []
    if show == "open":
        where.append(f"q.status IN ({','.join('?' * len(OPEN_STATUSES))})")
        args += OPEN_STATUSES
    if loc:
        where.append("q.location_id = ?")
        args.append(loc)
    rows = db.execute(f"""{REQ_SQL} {'WHERE ' + ' AND '.join(where) if where else ''}
                          ORDER BY CASE q.priority WHEN 'Urgent' THEN 0 ELSE 1 END, q.needed_by, q.id DESC LIMIT 200""",
                      args).fetchall()
    return render_template("cssd/requests.html", rows=rows, show=show, location_id=loc, side="dept",
                           locations=db.execute("SELECT * FROM cssd_locations WHERE active = 1 ORDER BY kind, name").fetchall())


@bp.route("/new", methods=("GET", "POST"))
@requires("cssd_requests", "create")
def new():
    db = get_db()
    sets = db.execute("SELECT id, code, name FROM cssd_sets WHERE active = 1 ORDER BY name").fetchall()
    locations = db.execute("SELECT * FROM cssd_locations WHERE active = 1 ORDER BY kind, name").fetchall()
    form = request.form
    if request.method == "POST":
        errors = []
        loc = next((x for x in locations if x["id"] == form.get("location_id", type=int)), None)
        if loc is None:
            errors.append("Choose the location the sets are for.")
        priority = form.get("priority") or "Routine"
        if priority not in PRIORITIES:
            errors.append("Choose the priority.")
        needed_by = (form.get("needed_by") or "").replace("T", " ")[:16] or None
        if needed_by and needed_by < now_str()[:16]:
            errors.append("The needed-by time is in the past.")
        valid = {s["id"] for s in sets}
        lines = {}
        for set_id, qty in zip(form.getlist("set_id"), form.getlist("qty")):
            if not set_id:
                continue
            sid = int(set_id) if set_id.isdigit() else None
            q = int(qty) if (qty or "").isdigit() else 0
            if sid not in valid:
                errors.append("Choose sets from the list.")
            elif not 1 <= q <= 50:
                errors.append("Each quantity must be between 1 and 50.")
            else:
                lines[sid] = lines.get(sid, 0) + q
        if not lines and not errors:
            errors.append("Add at least one set.")
        if errors:
            for m in dict.fromkeys(errors):
                flash(m, "error")
        else:
            no = next_no(db, "cssd_requests", "request_no", "CRQ")
            note = " ".join((form.get("note") or "").split())[:300] or None
            rid = db.execute("""INSERT INTO cssd_requests (request_no, location_id, department_id, priority, needed_by, note,
                                                           requested_by) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                             (no, loc["id"], loc["department_id"], priority, needed_by, note, g.user["id"])).lastrowid
            for sid, q in lines.items():
                db.execute("INSERT INTO cssd_request_lines (request_id, set_id, qty) VALUES (?, ?, ?)", (rid, sid, q))
            audit("create", "cssd_request", rid, no)
            db.commit()
            flash(f"Request {no} sent to the CSSD.", "success")
            return redirect(url_for("cssdreq.view", rid=rid))
    return render_template("cssd/request_new.html", sets=sets, locations=locations, priorities=PRIORITIES,
                           max_lines=MAX_LINES, form=form)


@bp.route("/<int:rid>")
@requires("cssd_requests", "view")
def view(rid):
    db = get_db()
    return render_template("cssd/request_view.html", q=_request(db, rid), lines=_lines(db, rid), packs=_packs(db, rid),
                           side="dept", alloc=None, now=now_str())


@bp.route("/<int:rid>/cancel", methods=("POST",))
@requires("cssd_requests", "create")
def cancel(rid):
    db = get_db()
    q = _request(db, rid)
    back = url_for("cssdreq.view", rid=rid)
    if q["status"] not in ("Requested", "Approved"):
        raise RuleError("Only a request with nothing issued yet can be cancelled.", back=back)
    db.execute("UPDATE cssd_requests SET status = 'Cancelled', decided_at = COALESCE(decided_at, ?) WHERE id = ?",
               (now_str(), rid))
    audit("cancel", "cssd_request", rid, q["request_no"])
    db.commit()
    flash(f"Request {q['request_no']} cancelled.", "success")
    return redirect(back)


@bp.route("/acknowledge", methods=("POST",))
@requires("cssd_requests", "acknowledge")
def acknowledge():
    """The destination confirms each pack it received (scan or tick): issued packs only, once."""
    from .process import _codes, _copy_by_code
    db = get_db()
    from ..auth import safe_path
    back = safe_path(request.form.get("back")) or url_for("cssdreq.index")
    codes = list(dict.fromkeys(x.upper() for x in _codes(request.form.get("codes")) + request.form.getlist("pack_code") if x))
    if not codes:
        raise RuleError("Scan the packs received.", back=back)
    n, touched = 0, set()
    for code in codes:
        c = _copy_by_code(db, code)
        if c is None or not c["pack_id"]:
            raise RuleError(f"No pack with barcode {code}.", back=back)
        k = db.execute("SELECT * FROM cssd_packs WHERE id = ?", (c["pack_id"],)).fetchone()
        if k["status"] != "Issued":
            raise RuleError(f"{code} is not an issued pack.", back=back)
        if k["ack_at"]:
            continue
        db.execute("UPDATE cssd_packs SET ack_at = ?, ack_by = ? WHERE id = ?", (now_str(), g.user["id"], k["id"]))
        log(db, c["id"], "Received at destination", k["id"], k["issued_to"], c["issued_to_name"], g.user["id"])
        if k["request_id"]:
            touched.add(k["request_id"])
        n += 1
    if not n:
        raise RuleError("These packs were already acknowledged.", back=back)
    for rid in touched:
        refresh_status(db, rid)
    audit("cssd_acknowledge", "cssd_pack", None, f"{n} packs")
    db.commit()
    flash(f"{n} packs acknowledged as received.", "success")
    return redirect(back)


# ---------------------------------------------------------------- CSSD side (menu cssd_process)

@alloc.route("/", endpoint="index")
@requires("cssd_process", "view")
def work_list():
    db = get_db()
    show = request.args.get("show") if request.args.get("show") in ("open", "all") else "open"
    where = f"WHERE q.status IN ({','.join('?' * len(OPEN_STATUSES))})" if show == "open" else ""
    rows = db.execute(f"""{REQ_SQL} {where}
                          ORDER BY CASE q.priority WHEN 'Urgent' THEN 0 ELSE 1 END, q.needed_by, q.id DESC LIMIT 200""",
                      OPEN_STATUSES if show == "open" else ()).fetchall()
    return render_template("cssd/requests.html", rows=rows, show=show, location_id=None, side="cssd", locations=[])


@alloc.route("/<int:rid>", endpoint="view")
@requires("cssd_process", "view")
def work_view(rid):
    db = get_db()
    q = _request(db, rid)
    return render_template("cssd/request_view.html", q=q, lines=_lines(db, rid), packs=_packs(db, rid), side="cssd",
                           alloc=allocation(db, rid) if q["status"] in ("Approved", "Partly issued") else None,
                           now=now_str())


@alloc.route("/<int:rid>/decide", methods=("POST",))
@requires("cssd_process", "issue")
def decide(rid):
    db = get_db()
    q = _request(db, rid)
    back = url_for("cssdalloc.view", rid=rid)
    if q["status"] != "Requested":
        raise RuleError("This request has already been decided.", back=back)
    decision = request.form.get("decision")
    reason = " ".join((request.form.get("reason") or "").split())[:300] or None
    if decision not in ("Approved", "Rejected"):
        raise RuleError("Choose Approve or Reject.", back=back)
    if decision == "Rejected" and not reason:
        raise RuleError("Give the reason for rejecting the request.", back=back)
    db.execute("UPDATE cssd_requests SET status = ?, decided_at = ?, decided_by = ?, reject_reason = ? WHERE id = ?",
               (decision, now_str(), g.user["id"], reason if decision == "Rejected" else None, rid))
    audit("approve" if decision == "Approved" else "reject", "cssd_request", rid, reason)
    db.commit()
    flash(f"Request {q['request_no']} approved." if decision == "Approved" else f"Request {q['request_no']} rejected.",
          "success")
    return redirect(back)


@alloc.route("/<int:rid>/issue", methods=("POST",), endpoint="issue")
@requires("cssd_process", "issue")
def issue_request(rid):
    """Issue the allocated (or scanned) packs to the request's location; only sets on the request, up to its quantity."""
    from .process import _codes, _copy_by_code, issue_packs
    db = get_db()
    q = _request(db, rid)
    back = url_for("cssdalloc.view", rid=rid)
    if q["status"] not in ("Approved", "Partly issued"):
        raise RuleError("Approve the request before issuing.", back=back)
    who = " ".join((request.form.get("received_by_name") or "").split())[:80]
    if not who:
        raise RuleError("Enter who collects the sets.", back=back)
    codes = list(dict.fromkeys(x.upper() for x in _codes(request.form.get("codes")) + request.form.getlist("copy_code") if x))
    if not codes:
        raise RuleError("Scan the packs to issue.", back=back)
    open_qty = {n["set_id"]: n["qty"] - n["issued_qty"] for n in _lines(db, rid)}
    for code in codes:
        c = _copy_by_code(db, code)
        if c is None:
            raise RuleError(f"{code} is not a sterile pack in the store.", back=back)
        if open_qty.get(c["set_id"], 0) <= 0:
            raise RuleError(f"{code}: this set is not requested, or its quantity is already issued.", back=back)
        open_qty[c["set_id"]] -= 1
    loc = db.execute("SELECT * FROM cssd_locations WHERE id = ?", (q["location_id"],)).fetchone()
    n = issue_packs(db, codes, loc, who, back, request_row=q)
    refresh_status(db, rid)
    audit("cssd_issue", "cssd_request", rid, f"{n} packs → {loc['name']}")
    db.commit()
    flash(f"{n} packs issued for request {q['request_no']}.", "success")
    return redirect(back)

