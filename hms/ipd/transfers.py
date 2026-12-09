"""Transfer requests: the ward (doctor from the IP chart, nurse from the Nursing IP list) asks for a bed move; ADT
does it with the existing transfer form (`adt.transfer` closes the request with the new bed stay) or rejects it.

At most one open request per admission. Discharge and a cancelled admission cancel an open request.
"""
from flask import flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..modules import requires

from . import CURRENT, LOC_COLS, PRIORITIES, TRANSFER_TYPES, adt, available_beds, categories, get_admission, ipemr, loc_join, now, stations

TR_SQL = f"""SELECT t.*, a.patient_id, a.encounter_id, a.status AS admission_status, p.full_name AS patient_name, p.mrn,
                    e.encounter_no, d.full_name AS doctor_name, b.bed_no, {LOC_COLS}, s.name AS station,
                    c.name AS to_category, ts.name AS to_station, u.full_name AS by_name, du.full_name AS decided_by_name
             FROM transfer_requests t JOIN admissions a ON a.id = t.admission_id JOIN patients p ON p.id = a.patient_id
             JOIN encounters e ON e.id = a.encounter_id LEFT JOIN doctors d ON d.id = e.doctor_id
             JOIN ip_beds b ON b.id = t.from_bed_id {loc_join()}
             LEFT JOIN ip_bed_categories c ON c.id = t.to_category_id LEFT JOIN ip_stations ts ON ts.id = t.to_station_id
             LEFT JOIN users u ON u.id = t.requested_by LEFT JOIN users du ON du.id = t.decided_by"""
PRIORITY_ORDER = "CASE t.priority WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END"


def open_request(db, aid):
    return db.execute(f"{TR_SQL} WHERE t.admission_id = ? AND t.status = 'Requested'", (aid,)).fetchone()


def last_request(db, aid):
    """The open request, else the last one ADT rejected in the past day (so the ward sees why)."""
    return db.execute(f"""{TR_SQL} WHERE t.admission_id = ? AND (t.status = 'Requested' OR (t.status = 'Rejected'
                          AND t.decided_at >= datetime('now', 'localtime', '-1 day'))) ORDER BY t.id DESC LIMIT 1""",
                      (aid,)).fetchone()


def open_requests(db, aids):
    """{admission id: open request} for a list of admissions (Nursing IP list)."""
    if not aids:
        return {}
    marks = ",".join("?" * len(aids))
    return {r["admission_id"]: r for r in db.execute(
        f"{TR_SQL} WHERE t.status = 'Requested' AND t.admission_id IN ({marks})", list(aids))}


def waiting_count(db):
    return db.execute("SELECT COUNT(*) FROM transfer_requests WHERE status = 'Requested'").fetchone()[0]


def close_open(db, aid, status, note=None, stay_id=None):
    """Close the admission's open request: Done by a transfer (with its bed stay), or Cancelled by discharge.
    Returns True when there was one."""
    cur = db.execute("""UPDATE transfer_requests SET status = ?, decided_at = ?, decided_by = ?, decision_note = ?,
                        bed_stay_id = ? WHERE admission_id = ? AND status = 'Requested'""",
                     (status, now(), g.user["id"], note, stay_id, aid))
    return cur.rowcount > 0


def matching_first(beds, req):
    """The admission page's transfer form: beds that fit the request (category, station) come first, marked."""
    if req is None:
        return beds, set()

    def fits(b):
        return ((not req["to_category_id"] or b["category_id"] == req["to_category_id"])
                and (not req["to_station_id"] or b["station_id"] == req["to_station_id"]))
    match = [b for b in beds if fits(b)]
    return match + [b for b in beds if not fits(b)], {b["id"] for b in match}


# ---------------- ward side ----------------
def _create(db, a, back):
    reason = request.form.get("reason", "").strip()[:300]
    priority = request.form.get("priority", "Routine")
    ttype = request.form.get("transfer_type") or "Permanent"
    cat = request.form.get("to_category_id", type=int)
    sid = request.form.get("to_station_id", type=int)
    if a["status"] not in CURRENT:
        flash("The patient is not admitted.", "error")
    elif a["final_at"]:
        flash("The final bill is prepared: no transfer now.", "error")
    elif open_request(db, a["id"]):
        flash("A transfer request is already waiting for ADT: cancel it to ask again.", "error")
    elif not reason:
        flash("Enter the reason for the transfer.", "error")
    elif priority not in PRIORITIES:
        flash("Choose the priority.", "error")
    elif ttype not in TRANSFER_TYPES:
        flash("Choose the transfer type.", "error")
    elif cat and not db.execute("SELECT 1 FROM ip_bed_categories WHERE id = ? AND active = 1", (cat,)).fetchone():
        flash("Choose a bed category from the list.", "error")
    elif sid and not db.execute("SELECT 1 FROM ip_stations WHERE id = ? AND active = 1", (sid,)).fetchone():
        flash("Choose a nursing station from the list.", "error")
    else:
        cur = db.execute("""INSERT INTO transfer_requests (admission_id, from_bed_id, to_category_id, to_station_id, reason,
                            transfer_type, priority, requested_at, requested_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (a["id"], a["bed_id"], cat or None, sid or None, reason, ttype, priority, now(), g.user["id"]))
        audit("request", "transfer_request", cur.lastrowid)
        db.commit()
        flash(f"Transfer requested for {a['patient_name']}: waiting for ADT.", "success")
    return redirect(back)


def _cancel(db, tid, back):
    t = db.execute("SELECT * FROM transfer_requests WHERE id = ?", (tid,)).fetchone()
    if t is None or t["status"] != "Requested":
        flash("This transfer request is no longer open.", "error")
    else:
        db.execute("""UPDATE transfer_requests SET status = 'Cancelled', decided_at = ?, decided_by = ?,
                      decision_note = 'Cancelled by the ward' WHERE id = ?""", (now(), g.user["id"], tid))
        audit("cancel", "transfer_request", tid)
        db.commit()
        flash("Transfer request cancelled.", "success")
    return redirect(back)


def _chart(a):
    return url_for("emr.chart", pid=a["patient_id"], eid=a["encounter_id"])


@ipemr.route("/admission/<int:aid>/transfer-request", methods=("POST",))
@requires("emr_patients", "consult")
def transfer_request_emr(aid):
    from ..encounters import get_encounter
    a = get_admission(aid)
    get_encounter(a["encounter_id"])  # a doctor only for their own patients
    return _create(get_db(), a, _chart(a))


@ipemr.route("/transfer-request/<int:tid>/cancel", methods=("POST",))
@requires("emr_patients", "consult")
def cancel_transfer_emr(tid):
    from ..encounters import get_encounter
    db = get_db()
    t = db.execute("SELECT admission_id FROM transfer_requests WHERE id = ?", (tid,)).fetchone()
    a = get_admission(t["admission_id"] if t else 0)
    get_encounter(a["encounter_id"])
    return _cancel(db, tid, _chart(a))


def create_from_nursing(aid):
    return _create(get_db(), get_admission(aid), url_for("nursing.index", view="ip"))


def cancel_from_nursing(tid):
    return _cancel(get_db(), tid, url_for("nursing.index", view="ip"))


def ward_context(db):
    """What the request form needs (IP chart panel, Nursing IP list)."""
    return {"tr_categories": categories(db), "tr_stations": stations(db), "tr_priorities": PRIORITIES}


# ---------------- ADT side ----------------
@adt.route("/transfers")
@requires("adt_transfers", "view")
def transfers():
    db = get_db()
    tab = "done" if request.args.get("tab") == "done" else "open"
    if tab == "open":
        rows = db.execute(f"{TR_SQL} WHERE t.status = 'Requested' ORDER BY {PRIORITY_ORDER}, t.requested_at").fetchall()
    else:
        rows = db.execute(f"""{TR_SQL} WHERE t.status != 'Requested' AND t.decided_at >= datetime('now', 'localtime', '-7 days')
                              ORDER BY t.decided_at DESC""").fetchall()
    free = {}
    for b in available_beds(db):
        free[b["category_id"]] = free.get(b["category_id"], 0) + 1
    return render_template("ip/transfers.html", rows=rows, tab=tab, waiting=waiting_count(db), free=free,
                           cats=categories(db))


@adt.route("/transfers/<int:tid>/reject", methods=("POST",))
@requires("adt_transfers", "edit")
def reject_transfer(tid):
    db = get_db()
    t = db.execute(f"{TR_SQL} WHERE t.id = ?", (tid,)).fetchone()
    note = request.form.get("note", "").strip()[:300]
    if t is None or t["status"] != "Requested":
        flash("This transfer request is no longer open.", "error")
    elif not note:
        flash("Enter why the transfer is rejected: the ward sees it.", "error")
    else:
        db.execute("""UPDATE transfer_requests SET status = 'Rejected', decided_at = ?, decided_by = ?, decision_note = ?
                      WHERE id = ?""", (now(), g.user["id"], note, tid))
        audit("reject", "transfer_request", tid)
        db.commit()
        flash(f"Transfer request for {t['patient_name']} rejected.", "success")
    return redirect(url_for("adt.transfers"))
