"""OT scheduling and the ward pre-op checklist.

*OT Schedule* (menu `ot_schedule` view / edit, blueprint `otsched` /ot/schedule): book a ready request (pre-anaesthesia
check-up fit, consents signed – `ot_pac.readiness`; an Emergency may be booked without them, with a recorded reason)
into a theatre at a start time for its planned duration, with the anaesthetist, scrub nurse and team. A booking
overlapping another operation in the same theatre or of the same surgeon is refused, and so is one overlapping an IVF
procedure-room booking of a room with the theatre's name (OT 1 is shared with the IVF Lab). Status → Scheduled;
reschedule while Scheduled; postpone with a reason (Postponed, booking cleared). The day's OT list per theatre.

*Pre-op Checklist* (Nursing, menu `ot_preop` view / edit, blueprint `otpreop` /nursing/preop): the ward nurse checks
the scheduled patient (identity band, consents, site marking, fasting, jewellery / dentures removed, investigations,
blood, premedication, bladder, pre-op vitals) and sends the patient to OT (`ot_preop.sent_at`). Consents and blood
are confirmed from the records, not just ticked.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import can, require, requires

bp = Blueprint("otsched", __name__, url_prefix="/ot/schedule")
ward = Blueprint("otpreop", __name__, url_prefix="/nursing/preop")

TS = "%Y-%m-%d %H:%M:%S"
CHECKS = [("id_band", "Identity band on, details checked with the patient"),
          ("site_marked", "Operation site marked (or not applicable)"),
          ("npo", "Fasting confirmed as ordered"),
          ("jewellery", "Jewellery, dentures, prostheses, nail polish removed"),
          ("investigations", "Investigation reports and imaging sent with the patient"),
          ("premedication", "Premedication given as ordered (or none ordered)"),
          ("bladder", "Bladder emptied / catheter in place"),
          ("gown", "Theatre gown, skin prepared as ordered")]


def clashes(db, theatre, start, end, surgeon_id, rid):
    """Why the slot can't be booked (None when free)."""
    s, e = start.strftime(TS), end.strftime(TS)
    hit = db.execute("""SELECT r.request_no, r.scheduled_start, r.scheduled_end, p.full_name FROM ot_requests r
                        JOIN patients p ON p.id = r.patient_id
                        WHERE r.theatre_id = ? AND r.status IN ('Scheduled', 'In OT') AND r.id != ?
                        AND r.scheduled_start < ? AND r.scheduled_end > ?""", (theatre["id"], rid, e, s)).fetchone()
    if hit:
        return (f"{theatre['name']} is booked {hit['scheduled_start'][11:16]}–{hit['scheduled_end'][11:16]} "
                f"({hit['request_no']}, {hit['full_name']}).")
    hit = db.execute("""SELECT r.request_no, r.scheduled_start, r.scheduled_end, t.name AS theatre FROM ot_requests r
                        JOIN ot_theatres t ON t.id = r.theatre_id
                        WHERE r.surgeon_id = ? AND r.status IN ('Scheduled', 'In OT') AND r.id != ?
                        AND r.scheduled_start < ? AND r.scheduled_end > ?""", (surgeon_id, rid, e, s)).fetchone()
    if hit:
        return (f"The surgeon is operating {hit['scheduled_start'][11:16]}–{hit['scheduled_end'][11:16]} in "
                f"{hit['theatre']} ({hit['request_no']}).")
    hit = db.execute("""SELECT b.start_at, b.end_at, b.kind FROM ivf_room_bookings b WHERE b.room = ? COLLATE NOCASE
                        AND b.status = 'Booked' AND b.start_at < ? AND b.end_at > ?""", (theatre["name"], e, s)).fetchone()
    if hit:
        return f"{theatre['name']} is booked by the IVF Lab {hit['start_at'][11:16]}–{hit['end_at'][11:16]} ({hit['kind']})."
    return None


@bp.route("/", methods=("GET",))
@requires("ot_schedule", "view")
def index():
    """The OT list of a day per theatre, and the requests waiting to be booked."""
    from .ot import OPEN, REQ_SQL, procedures
    from .ot_pac import readiness
    from .ot_tariff import theatres
    db = get_db()
    day = request.args.get("date") or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    booked = db.execute(f"""{REQ_SQL} WHERE r.status IN ('Scheduled', 'In OT', 'Recovery', 'Completed')
                            AND date(r.scheduled_start) = ? ORDER BY r.scheduled_start""", (day,)).fetchall()
    by_theatre = {t["name"]: [b for b in booked if b["theatre_id"] == t["id"]] for t in theatres(db)}
    waiting = db.execute(f"""{REQ_SQL} WHERE r.status IN ('Requested', 'PAC done', 'Postponed')
                             ORDER BY CASE r.urgency WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                             r.planned_date""").fetchall()
    procs = {r["id"]: procedures(db, r["id"]) for r in list(booked) + list(waiting)}
    preop = {x["request_id"]: x for x in db.execute("SELECT * FROM ot_preop")}
    return render_template("ot/schedule.html", day=day, by_theatre=by_theatre, waiting=waiting, procs=procs,
                           missing={r["id"]: readiness(db, r) for r in waiting}, preop=preop,
                           prev=(date.fromisoformat(day) - timedelta(days=1)).isoformat(),
                           next=(date.fromisoformat(day) + timedelta(days=1)).isoformat())


@bp.route("/request/<int:rid>", methods=("GET", "POST"))
@requires("ot_schedule", "view")
def book(rid):
    from .ot import get_request, procedures
    from .ot_pac import latest_pac, readiness
    from .ot_tariff import theatres
    db = get_db()
    r = get_request(rid)
    back = url_for("otsched.book", rid=rid)
    if request.method == "POST":
        require("ot_schedule", "edit")
        f = request.form
        if r["status"] not in ("Requested", "PAC done", "Postponed", "Scheduled"):
            raise RuleError(f"{r['request_no']} is {r['status'].lower()}: it can't be booked.", back=back)
        missing = readiness(db, r)
        override = f.get("override_reason", "").strip()[:300]
        if missing:
            if r["urgency"] != "Emergency":
                raise RuleError("Not ready to schedule: " + "; ".join(missing) + ".", back=back)
            if not override:
                raise RuleError("Emergency without " + "; ".join(missing).lower() + ": record why it can't wait.", back=back)
        t = db.execute("SELECT * FROM ot_theatres WHERE id = ? AND active = 1", (f.get("theatre_id", type=int),)).fetchone()
        if t is None:
            raise RuleError("Choose the theatre.", back=back)
        try:
            start = datetime.fromisoformat((f.get("start") or "").strip())
        except ValueError:
            raise RuleError("Enter the start date and time.", back=back)
        if start < datetime.now() - timedelta(minutes=30):
            raise RuleError("The start time is in the past.", back=back)
        minutes = f.get("minutes", type=int) or r["planned_minutes"]
        if not 10 <= minutes <= 1440:
            raise RuleError("Duration: 10 to 1440 minutes.", back=back)
        end = start + timedelta(minutes=minutes)
        why = clashes(db, t, start, end, r["surgeon_id"], rid)
        if why:
            raise RuleError(why + " Choose another time or theatre.", back=back)
        an = f.get("anaesthetist_id", type=int)
        if not db.execute("SELECT 1 FROM doctors WHERE id = ? AND active = 1", (an,)).fetchone():
            raise RuleError("Choose the anaesthetist.", back=back)
        db.execute("""UPDATE ot_requests SET status = 'Scheduled', theatre_id = ?, scheduled_start = ?, scheduled_end = ?,
                      anaesthetist_id = ?, scrub_nurse = ?, team_note = ?, schedule_override = ?, scheduled_by = ?,
                      scheduled_at = datetime('now', 'localtime'), postpone_reason = NULL WHERE id = ?""",
                   (t["id"], start.strftime(TS), end.strftime(TS), an, f.get("scrub_nurse", "").strip()[:100] or None,
                    f.get("team_note", "").strip()[:300] or None, override or None, g.user["id"], rid))
        audit("schedule", "ot_request", rid)
        db.commit()
        flash(f"{r['request_no']} booked in {t['name']} {start.strftime('%d %b %H:%M')}–{end.strftime('%H:%M')}.", "success")
        return redirect(url_for("otsched.index", date=start.date().isoformat()))
    pac = latest_pac(db, rid)
    return render_template("ot/book.html", r=r, procs=procedures(db, rid), missing=readiness(db, r), pac=pac,
                           theatres=theatres(db),
                           doctors=db.execute("SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall(),
                           default_start=(r["scheduled_start"] or f"{max(r['planned_date'], date.today().isoformat())} 09:00:00")[:16].replace(" ", "T"))


@bp.route("/request/<int:rid>/postpone", methods=("POST",))
@requires("ot_schedule", "edit")
def postpone(rid):
    from .ot import get_request
    db = get_db()
    r = get_request(rid)
    back = url_for("otsched.book", rid=rid)
    if r["status"] not in ("Scheduled", "PAC done", "Requested"):
        raise RuleError(f"{r['request_no']} is {r['status'].lower()}: it can't be postponed.", back=back)
    reason = request.form.get("reason", "").strip()[:300]
    if not reason:
        raise RuleError("Give the reason for postponing (e.g. emergency case, patient not fasting, no bed in ICU).", back=back)
    db.execute("""UPDATE ot_requests SET status = 'Postponed', postpone_reason = ?, scheduled_start = NULL,
                  scheduled_end = NULL WHERE id = ?""", (reason, rid))
    db.execute("DELETE FROM ot_preop WHERE request_id = ? AND sent_at IS NULL", (rid,))
    audit("postpone", "ot_request", rid)
    db.commit()
    flash(f"{r['request_no']} postponed: book it again when it can go ahead.", "success")
    return redirect(url_for("otsched.index"))


# ---------------------------------------------------------------- ward pre-op checklist

def _checklist_facts(db, r):
    """What the records say: consents, blood, fasting order (from the pre-anaesthesia check)."""
    from .ot_pac import KINDS, latest_pac, needed_kinds, signed
    pac = latest_pac(db, r["id"])
    return {"consents": [(KINDS[k], bool(signed(db, r["id"], k))) for k in needed_kinds(db, r)],
            "npo": pac["npo"] if pac else None, "premedication": pac["premedication"] if pac else None,
            "blood_units": r["blood_units"],
            # units reserved and ready (cross-match authorised compatible) on this operation's blood requests (58c)
            "blood_ready": db.execute("""SELECT COUNT(*) FROM bb_crossmatches x JOIN bb_requests q ON q.id = x.request_id
                                         JOIN bb_units u ON u.id = x.unit_id
                                         WHERE q.ot_request_id = ? AND q.status = 'Open' AND x.status = 'Authorised'
                                           AND x.result = 'Compatible' AND u.status IN ('Reserved', 'Issued')""",
                                      (r["id"],)).fetchone()[0],
            # instrument sets mapped to the operation's procedures and packs CSSD issued for it (59a)
            "sets_needed": db.execute("""SELECT COALESCE(SUM(m.qty), 0) FROM cssd_service_sets m
                                         JOIN ot_request_procedures p ON p.service_id = m.service_id WHERE p.request_id = ?""",
                                      (r["id"],)).fetchone()[0],
            "sets_issued": db.execute("SELECT COUNT(*) FROM cssd_packs WHERE ot_request_id = ? AND status IN ('Issued', 'Used')",
                                      (r["id"],)).fetchone()[0]}


@ward.route("/")
@requires("ot_preop", "view")
def index():
    from .ot import REQ_SQL
    db = get_db()
    day = request.args.get("date") or date.today().isoformat()
    rows = db.execute(f"""{REQ_SQL} WHERE r.status IN ('Scheduled', 'In OT') AND date(r.scheduled_start) BETWEEN ? AND date(?, '+1 day')
                          ORDER BY r.scheduled_start""", (day, day)).fetchall()
    preop = {x["request_id"]: x for x in db.execute("SELECT * FROM ot_preop")}
    from .ipd import current_admission
    beds = {r["id"]: current_admission(db, r["patient_id"]) for r in rows}
    return render_template("ot/preop_list.html", rows=rows, preop=preop, beds=beds, day=day)


@ward.route("/request/<int:rid>", methods=("GET", "POST"))
@requires("ot_preop", "view")
def checklist(rid):
    from .ot import get_request, procedures
    db = get_db()
    r = get_request(rid)
    back = url_for("otpreop.checklist", rid=rid)
    cur = db.execute("SELECT * FROM ot_preop WHERE request_id = ?", (rid,)).fetchone()
    facts = _checklist_facts(db, r)
    if request.method == "POST":
        require("ot_preop", "edit")
        if r["status"] != "Scheduled":
            raise RuleError(f"{r['request_no']} is {r['status'].lower()}: the pre-op checklist is for a scheduled operation.",
                            back=back)
        if cur and cur["sent_at"]:
            raise RuleError("The patient was already sent to OT.", back=back)
        f = request.form
        ticked = {k: 1 if f.get(k) else 0 for k, _ in CHECKS}
        vitals = f.get("vitals", "").strip()[:200]
        send = f.get("send") == "1"
        if send:
            missing = [label for k, label in CHECKS if not ticked[k]]
            if not vitals:
                missing.append("Pre-op vitals")
            missing += [f"{name} not signed" for name, ok in facts["consents"] if not ok]
            if missing and not r["schedule_override"]:
                raise RuleError("Before sending to OT: " + "; ".join(missing) + ".", back=back)
            if missing and not f.get("note", "").strip():
                raise RuleError("Booked as an emergency without everything: note what is missing and who was told.", back=back)
        cols = {**ticked, "vitals": vitals or None, "note": f.get("note", "").strip()[:300] or None,
                "checked_by": g.user["id"], "checked_at": datetime.now().strftime(TS)}
        if send:
            cols.update(sent_at=datetime.now().strftime(TS), sent_by=g.user["id"])
        if cur:
            db.execute(f"UPDATE ot_preop SET {', '.join(k + ' = ?' for k in cols)} WHERE id = ?", [*cols.values(), cur["id"]])
        else:
            db.execute(f"INSERT INTO ot_preop (request_id, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})",
                       [rid, *cols.values()])
        audit("preop_sent" if send else "preop", "ot_request", rid)
        db.commit()
        flash("Patient sent to OT." if send else "Pre-op checklist saved.", "success")
        return redirect(url_for("otpreop.index") if send else back)
    return render_template("ot/preop.html", r=r, procs=procedures(db, rid), cur=cur, checks=CHECKS, facts=facts)
