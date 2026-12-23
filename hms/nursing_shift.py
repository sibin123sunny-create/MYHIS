"""IP nursing (blueprint `wardnursing`, /nursing): admitted patients assigned to staff nurses, shift notes and
handover between nurses.

- Patient Assignment (menu `nursing_assign`): a charge nurse assigns a station's admitted patients to staff nurses
  (active users of type Nurse); one current nurse per admission (`nurse_assignments`, ended on reassignment,
  handover, discharge or cancellation).
- My Patients (menu `nursing_my`): the nurse's assigned patients (her landing page at sign-in), a shift note per
  patient (`nursing_shift_notes`: condition this shift, to watch / do next) and *Hand over* to another nurse
  (`nursing_handovers`): every patient handed over needs this shift's note; the incoming nurse acknowledges.
- Shift Handover (menu `nursing_handover`): one page per nursing station, printable.

Shifts are the `nursing_shift` dropdown list ("Morning (07:00-14:00)"): the times pick the current shift; a night
shift after midnight belongs to the day it began.
"""
import re
from datetime import datetime, timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import requires

bp = Blueprint("wardnursing", __name__, url_prefix="/nursing")

SHIFT_RE = re.compile(r"^\s*(.*?)\s*\(\s*(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})\s*\)\s*$")


def shifts(db):
    """[{name, start, end}] from the `nursing_shift` list; start / end in minutes after midnight (None: no times)."""
    out = []
    for (value,) in db.execute("""SELECT value FROM lookups WHERE category = 'nursing_shift' AND active = 1
                                  ORDER BY sort, id"""):
        m = SHIFT_RE.match(value)
        if m:
            out.append({"name": m[1], "label": value, "start": int(m[2]) * 60 + int(m[3]), "end": int(m[4]) * 60 + int(m[5])})
        else:
            out.append({"name": value.strip(), "label": value, "start": None, "end": None})
    return out or [{"name": "Shift", "label": "Shift", "start": None, "end": None}]


def current_shift(db, at=None):
    """(shift name, shift date YYYY-MM-DD) for `at` (default now)."""
    at = at or datetime.now()
    minute = at.hour * 60 + at.minute
    for s in shifts(db):
        if s["start"] is None:
            continue
        if s["start"] <= s["end"] and s["start"] <= minute < s["end"]:
            return s["name"], at.date().isoformat()
        if s["start"] > s["end"]:  # crosses midnight
            if minute >= s["start"]:
                return s["name"], at.date().isoformat()
            if minute < s["end"]:
                return s["name"], (at.date() - timedelta(days=1)).isoformat()
    return shifts(db)[0]["name"], at.date().isoformat()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def nurses(db):
    return db.execute("""SELECT id, full_name, designation FROM users WHERE user_type = 'Nurse' AND active = 1
                         AND can_login = 1 AND username IS NOT NULL ORDER BY full_name""").fetchall()


def _marks(ids):
    return ",".join("?" * len(ids))


def assignments(db, aids):
    """{admission id: current assignment with the nurse's name}."""
    if not aids:
        return {}
    return {r["admission_id"]: r for r in db.execute(
        f"""SELECT na.*, u.full_name AS nurse_name FROM nurse_assignments na JOIN users u ON u.id = na.nurse_id
            WHERE na.ended_at IS NULL AND na.admission_id IN ({_marks(aids)})""", list(aids))}


def latest_notes(db, aids):
    """{admission id: latest shift note (any nurse)}."""
    if not aids:
        return {}
    out = {}
    for r in db.execute(f"""SELECT n.*, u.full_name AS by_name FROM nursing_shift_notes n JOIN users u ON u.id = n.written_by
                            WHERE n.deleted = 0 AND n.admission_id IN ({_marks(aids)})
                            ORDER BY COALESCE(n.updated_at, n.written_at), n.id""", list(aids)):
        out[r["admission_id"]] = r
    return out


def my_notes(db, uid, aids, shift, day):
    if not aids:
        return {}
    return {r["admission_id"]: r for r in db.execute(
        f"""SELECT * FROM nursing_shift_notes WHERE deleted = 0 AND written_by = ? AND shift = ? AND shift_date = ?
            AND admission_id IN ({_marks(aids)})""", [uid, shift, day, *aids])}


def my_patients_of(db, uid):
    from .ipd import inpatients
    return inpatients(db, """AND a.id IN (SELECT admission_id FROM nurse_assignments
                                         WHERE nurse_id = ? AND ended_at IS NULL)""", [uid])


def has_patients(db, uid):
    from .ipd import CURRENT
    return db.execute(f"""SELECT 1 FROM nurse_assignments na JOIN admissions a ON a.id = na.admission_id
                          WHERE na.nurse_id = ? AND na.ended_at IS NULL AND a.status IN ({_marks(CURRENT)})""",
                      [uid, *CURRENT]).fetchone() is not None


def end_assignments(db, aid, reason):
    """ADT: the admission ended (Discharged / Cancelled)."""
    db.execute("""UPDATE nurse_assignments SET ended_at = ?, ended_by = ?, end_reason = ?
                  WHERE admission_id = ? AND ended_at IS NULL""", (now(), g.user["id"], reason, aid))


def _assign(db, aid, nurse_id, reason, handover_id=None):
    db.execute("""UPDATE nurse_assignments SET ended_at = ?, ended_by = ?, end_reason = ?
                  WHERE admission_id = ? AND ended_at IS NULL""", (now(), g.user["id"], reason, aid))
    if nurse_id:
        db.execute("""INSERT INTO nurse_assignments (admission_id, nurse_id, assigned_at, assigned_by, handover_id)
                      VALUES (?, ?, ?, ?, ?)""", (aid, nurse_id, now(), g.user["id"], handover_id))


def _station(db):
    """The nursing station chosen for the session (shared with the Nursing IP lists)."""
    if request.args.get("station_id"):
        sid = request.args.get("station_id", type=int)
        if db.execute("SELECT 1 FROM ip_stations WHERE id = ? AND active = 1", (sid,)).fetchone():
            session["nursing_station"] = sid
    sid = session.get("nursing_station")
    return db.execute("SELECT * FROM ip_stations WHERE id = ? AND active = 1", (sid,)).fetchone() if sid else None


def _context(db, rows):
    from .nursing import latest_vitals
    aids = [r["id"] for r in rows]
    return {"vit": latest_vitals(db, [r["encounter_id"] for r in rows]), "assigned": assignments(db, aids),
            "last_note": latest_notes(db, aids)}


# ---------------- My Patients ----------------
@bp.route("/my-patients")
@requires("nursing_my", "view")
def my_patients():
    from .ipd import stay_days
    db = get_db()
    uid = g.user["id"]
    shift, day = current_shift(db)
    rows = my_patients_of(db, uid)
    aids = [r["id"] for r in rows]
    incoming = db.execute("""SELECT h.*, u.full_name AS from_name,
                                    (SELECT COUNT(*) FROM nurse_assignments x WHERE x.handover_id = h.id) AS patients
                             FROM nursing_handovers h JOIN users u ON u.id = h.from_nurse_id
                             WHERE h.to_nurse_id = ? AND h.received_at IS NULL ORDER BY h.handed_at""", (uid,)).fetchall()
    return render_template("nursing/my_patients.html", rows=rows, shift=shift, shift_day=day, days=stay_days,
                           mine=my_notes(db, uid, aids, shift, day), incoming=incoming,
                           nurses=[n for n in nurses(db) if n["id"] != uid], **_context(db, rows))


@bp.route("/my-patients/notes", methods=("POST",))
@requires("nursing_my", "create")
def save_notes():
    db = get_db()
    uid = g.user["id"]
    shift, day = current_shift(db)
    rows = my_patients_of(db, uid)
    mine = my_notes(db, uid, [r["id"] for r in rows], shift, day)
    saved = 0
    for r in rows:
        cond = request.form.get(f"condition_{r['id']}", "").strip()[:2000]
        pend = request.form.get(f"pending_{r['id']}", "").strip()[:1000] or None
        old = mine.get(r["id"])
        if not cond:
            continue
        if old:
            if (old["condition"], old["pending"]) != (cond, pend):
                db.execute("UPDATE nursing_shift_notes SET condition = ?, pending = ?, updated_at = ? WHERE id = ?",
                           (cond, pend, now(), old["id"]))
                audit("update", "nursing_shift_note", old["id"])
                saved += 1
        else:
            nid = db.execute("""INSERT INTO nursing_shift_notes (admission_id, shift, shift_date, condition, pending,
                                written_by, written_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                             (r["id"], shift, day, cond, pend, uid, now())).lastrowid
            audit("create", "nursing_shift_note", nid)
            saved += 1
    db.commit()
    flash(f"{shift} shift notes saved for {saved} patient{'s' if saved != 1 else ''}." if saved
          else "Nothing to save: write the condition for at least one patient.", "success" if saved else "error")
    return redirect(url_for("wardnursing.my_patients"))


@bp.route("/my-patients/handover", methods=("POST",))
@requires("nursing_my", "create")
def hand_over():
    db = get_db()
    uid = g.user["id"]
    back = url_for("wardnursing.my_patients")
    shift, day = current_shift(db)
    rows = {r["id"]: r for r in my_patients_of(db, uid)}
    picked = [a for a in request.form.getlist("admission_id", type=int) if a in rows]
    to = request.form.get("to_nurse_id", type=int)
    if not picked:
        raise RuleError("Tick the patients to hand over.", back=back)
    if not to or to == uid or to not in [n["id"] for n in nurses(db)]:
        raise RuleError("Choose the staff nurse who takes over.", back=back)
    done = my_notes(db, uid, picked, shift, day)
    missing = [rows[a]["bed_no"] for a in picked if a not in done]
    if missing:
        raise RuleError(f"Write this shift's note before handing over: bed {', '.join(missing)}.", back=back)
    hid = db.execute("""INSERT INTO nursing_handovers (from_nurse_id, to_nurse_id, shift, shift_date, note, handed_at)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (uid, to, shift, day, request.form.get("note", "").strip()[:500] or None, now())).lastrowid
    for a in picked:
        _assign(db, a, to, "Handover", hid)
    audit("hand_over", "nursing_handover", hid)
    db.commit()
    name = db.execute("SELECT full_name FROM users WHERE id = ?", (to,)).fetchone()[0]
    flash(f"{len(picked)} patient{'s' if len(picked) != 1 else ''} handed over to {name}.", "success")
    return redirect(back)


@bp.route("/handover/<int:hid>/receive", methods=("POST",))
@requires("nursing_my", "view")
def receive(hid):
    db = get_db()
    h = db.execute("SELECT * FROM nursing_handovers WHERE id = ?", (hid,)).fetchone()
    if h is None or h["to_nurse_id"] != g.user["id"]:
        raise RuleError("This handover is not for you.", back=url_for("wardnursing.my_patients"))
    if not h["received_at"]:
        db.execute("UPDATE nursing_handovers SET received_at = ? WHERE id = ?", (now(), hid))
        audit("receive", "nursing_handover", hid)
        db.commit()
        flash("Handover acknowledged.", "success")
    return redirect(url_for("wardnursing.my_patients"))


# ---------------- Patient Assignment ----------------
@bp.route("/assign")
@requires("nursing_assign", "view")
def assign():
    from .ipd import inpatients, stations, stay_days
    db = get_db()
    station = _station(db)
    rows = inpatients(db, "AND sn.id = ?", [station["id"]]) if station else []
    ns = nurses(db)
    load = dict(db.execute(f"""SELECT na.nurse_id, COUNT(*) FROM nurse_assignments na
                               JOIN admissions a ON a.id = na.admission_id
                               WHERE na.ended_at IS NULL AND a.status IN ('Admitted', 'Discharge advised')
                               GROUP BY na.nurse_id""").fetchall())
    from .hr_attendance import assign_problem
    sname, sday = current_shift(db)
    sh = next((s for s in shifts(db) if s["name"] == sname), {"start": None, "end": None})
    off = {n["id"]: assign_problem(db, n["id"], sday, sh["start"], sh["end"]) for n in ns}
    ns = sorted(ns, key=lambda n: (off[n["id"]] is not None, n["full_name"]))
    return render_template("nursing/assign.html", rows=rows, station=station, stations=stations(db), nurses=ns, off=off,
                           load=load, days=stay_days, **_context(db, rows))


@bp.route("/assign", methods=("POST",))
@requires("nursing_assign", "edit")
def assign_save():
    from .ipd import CURRENT
    db = get_db()
    back = url_for("wardnursing.assign")
    picked = request.form.getlist("admission_id", type=int)
    unassign = request.form.get("unassign") == "1"
    nurse = request.form.get("nurse_id", type=int)
    if not picked:
        raise RuleError("Tick the patients to assign.", back=back)
    if not unassign and nurse not in [n["id"] for n in nurses(db)]:
        raise RuleError("Choose the staff nurse.", back=back)
    if not unassign:
        from .hr_attendance import assign_problem
        sname, sday = current_shift(db)
        sh = next((s for s in shifts(db) if s["name"] == sname), {"start": None, "end": None})
        problem = assign_problem(db, nurse, sday, sh["start"], sh["end"])
        if problem:
            raise RuleError(problem, back=back)
    current = assignments(db, picked)
    n = 0
    for aid in picked:
        if not db.execute(f"SELECT 1 FROM admissions WHERE id = ? AND status IN ({_marks(CURRENT)})", [aid, *CURRENT]).fetchone():
            continue
        cur = current.get(aid)
        if unassign:
            if cur:
                _assign(db, aid, None, "Unassigned")
                n += 1
        elif not cur or cur["nurse_id"] != nurse:
            _assign(db, aid, nurse, "Reassigned")
            n += 1
        audit("unassign_nurse" if unassign else "assign_nurse", "admission", aid)
    db.commit()
    if unassign:
        flash(f"{n} patient{'s' if n != 1 else ''} unassigned.", "success")
    else:
        name = db.execute("SELECT full_name FROM users WHERE id = ?", (nurse,)).fetchone()[0]
        flash(f"{n} patient{'s' if n != 1 else ''} assigned to {name}.", "success")
    return redirect(back)


# ---------------- Shift Handover (station) ----------------
def _handover_rows(db):
    from .ipd import inpatients, stations, stay_days
    station = _station(db)
    rows = inpatients(db, "AND sn.id = ?", [station["id"]]) if station else []
    shift, day = current_shift(db)
    return {"rows": rows, "station": station, "stations": stations(db), "days": stay_days, "shift": shift,
            "shift_day": day, **_context(db, rows)}


@bp.route("/handover")
@requires("nursing_handover", "view")
def handover():
    return render_template("nursing/handover.html", **_handover_rows(get_db()))


@bp.route("/handover/print")
@requires("nursing_handover", "print")
def handover_print():
    db = get_db()
    ctx = _handover_rows(db)
    if ctx["station"]:
        audit("print_handover", "ip_station", ctx["station"]["id"])
        db.commit()
    return render_template("nursing/handover_print.html", printed_at=now(), **ctx)
