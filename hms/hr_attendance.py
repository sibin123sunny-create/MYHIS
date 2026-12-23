"""HR attendance and rosters (HRA): shift types, rosters, clock-in / clock-out, overtime approval, payroll feed.

Saudi Labour Law rules applied:
- Art. 98: ordinary hours ≤ 8 a day and 48 a week; in Ramadan ≤ 6 a day and 36 a week for Muslim workers. A rostered
  shift longer than the limit is allowed but shown as planned overtime; a week above the limit is flagged.
- Art. 101: no more than 5 consecutive hours without a break of at least 30 minutes – a shift type spanning more than
  5 hours needs a break of ≥ 30 minutes.
- Art. 104: a weekly rest day – a roster that makes 7 working days in a row is refused unless an approver gives the
  reason (the rest day is then owed in lieu).
- Art. 107: overtime is paid as hourly wage + 50 % of the hourly basic – the existing payroll formula; the hours now come
  from approved attendance overtime.
Attendance: one record per employee and day; late = clock-in after the shift start beyond the grace minutes; worked =
out − in − the break (when more than 5 hours were worked); overtime = worked beyond the shift (≥ the minimum minutes),
all of it on a rest day; overtime is approved by the line manager or an `hr_attendance:approve` holder, never by the
employee. Corrections by HR need a reason and are never made on one's own record. Payroll: for an employee with a
roster in the month, overtime hours = approved overtime, and every past rostered working day with no clock-in, no
approved leave and no public holiday is an unpaid absence.
Holidays (`hr_holidays`, Labour Law art. 112 / MHRSD: Eid al-Fitr, Eid al-Adha, Founding Day 22 Feb, National Day
23 Sep): never an absence; every minute worked on a holiday is overtime; "close outpatient clinics" adds a hospital-wide
`schedule_blocks` row so the front desk can't book that day.
Nursing (`nursing_shift.assign_save`): a nurse on approved leave, or not rostered on the current shift in a week that has
a roster for her, can't be given patients (`assign_problem`).
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import can, requires

bp = Blueprint("hratt", __name__, url_prefix="/hr/attendance")

DAY_LIMIT, WEEK_LIMIT = 8 * 60, 48 * 60
RAMADAN_DAY, RAMADAN_WEEK = 6 * 60, 36 * 60
RELIGIONS = ("Muslim", "Non-Muslim")
OT_STATUSES = ("Pending", "Approved", "Rejected")
FMT = "%Y-%m-%d %H:%M"


def settings(db):
    return db.execute("SELECT * FROM hr_attendance_settings WHERE id = 1").fetchone()


def _t(day, hm):
    return datetime.strptime(f"{day} {hm}", FMT)


def shift_window(day, st):
    """(start, end) datetimes of a shift type on a day; an end at or before the start is the next day."""
    s, e = _t(day, st["start_time"]), _t(day, st["end_time"])
    if e <= s:
        e += timedelta(days=1)
    return s, e


def shift_minutes(st):
    s, e = shift_window("2000-01-01", st)
    span = int((e - s).total_seconds() // 60)
    return span - (st["break_minutes"] if span > 300 else 0)


def shift_problem(name, start, end, brk):
    try:
        st = {"start_time": datetime.strptime(start, "%H:%M").strftime("%H:%M"),
              "end_time": datetime.strptime(end, "%H:%M").strftime("%H:%M"), "break_minutes": brk}
    except (TypeError, ValueError):
        return "Enter the shift name, start and end times (HH:MM)."
    if not name or brk is None or brk < 0:
        return "Enter the shift name, start and end times (HH:MM)."
    s, e = shift_window("2000-01-01", st)
    if (e - s).total_seconds() > 300 * 60 and brk < 30:
        return "A shift longer than 5 hours needs a break of at least 30 minutes (Labour Law art. 101)."
    if brk >= (e - s).total_seconds() / 60:
        return "The break must be shorter than the shift."
    return None


def ramadan(db, day, uid):
    s = settings(db)
    if not (s["ramadan_start"] and s["ramadan_end"] and s["ramadan_start"] <= day <= s["ramadan_end"]):
        return False
    p = db.execute("SELECT religion FROM hr_profiles WHERE user_id = ?", (uid,)).fetchone()
    return bool(p and p["religion"] == "Muslim")


def holiday_on(db, day):
    return db.execute("SELECT * FROM hr_holidays WHERE day = ?", (day,)).fetchone()


def on_leave(db, uid, day):
    return bool(db.execute("""SELECT 1 FROM hr_leaves WHERE user_id = ? AND status = 'Approved' AND ? BETWEEN start_date AND end_date""",
                           (uid, day)).fetchone())


def assign_problem(db, uid, day, shift_start, shift_end):
    """Nursing link: why this nurse can't take patients on the nursing shift (minutes after midnight), or None.
    Rosters are checked only in a week where the nurse has a roster."""
    if on_leave(db, uid, day):
        return "The nurse is on approved leave today."
    d = date.fromisoformat(day)
    sun = d - timedelta(days=(d.weekday() + 1) % 7)
    if not db.execute("SELECT 1 FROM hr_rosters WHERE user_id = ? AND day BETWEEN ? AND ?",
                      (uid, sun.isoformat(), (sun + timedelta(days=6)).isoformat())).fetchone():
        return None
    r = roster_of(db, uid, day)
    if not r or r["is_rest"] or not r["shift_type_id"]:
        return "The nurse isn't rostered today (HR roster)."
    if shift_start is None:
        return None
    ns = datetime.strptime(day, "%Y-%m-%d") + timedelta(minutes=shift_start)
    ne = datetime.strptime(day, "%Y-%m-%d") + timedelta(minutes=shift_end + (1440 if shift_end <= shift_start else 0))
    rs, re_ = shift_window(day, r)
    overlap = (min(ne, re_) - max(ns, rs)).total_seconds() / 60
    return None if overlap >= 60 else "The nurse isn't rostered on this shift (HR roster)."


def roster_of(db, uid, day):
    return db.execute("""SELECT r.*, s.code, s.name AS shift_name, s.start_time, s.end_time, s.break_minutes FROM hr_rosters r
                         LEFT JOIN hr_shift_types s ON s.id = r.shift_type_id WHERE r.user_id = ? AND r.day = ?""", (uid, day)).fetchone()


def working_run(db, uid, day, assume):
    """Longest run of consecutive working days through `day`, if `day` is set to `assume` (True = working)."""
    def works(d):
        if d == day:
            return assume
        r = db.execute("SELECT is_rest FROM hr_rosters WHERE user_id = ? AND day = ?", (uid, d)).fetchone()
        return bool(r and not r["is_rest"])
    d0 = date.fromisoformat(day)
    back = fwd = 0
    while back < 14 and works((d0 - timedelta(days=back + 1)).isoformat()):
        back += 1
    while fwd < 14 and works((d0 + timedelta(days=fwd + 1)).isoformat()):
        fwd += 1
    return back + 1 + fwd if assume else 0


def week_minutes(db, uid, day):
    """Rostered minutes in the Sunday–Saturday week of `day`."""
    d = date.fromisoformat(day)
    sun = d - timedelta(days=(d.weekday() + 1) % 7)
    total = 0
    for r in db.execute("""SELECT r.day, s.* FROM hr_rosters r JOIN hr_shift_types s ON s.id = r.shift_type_id
                           WHERE r.user_id = ? AND r.is_rest = 0 AND r.day BETWEEN ? AND ?""",
                        (uid, sun.isoformat(), (sun + timedelta(days=6)).isoformat())):
        total += shift_minutes(r)
    return total


def roster_warnings(db, uid, day):
    """Planned overtime against art. 98 for an existing roster day (information, shown on the grid)."""
    r = roster_of(db, uid, day)
    if not r or r["is_rest"]:
        return []
    ram = ramadan(db, day, uid)
    out = []
    if shift_minutes(r) > (RAMADAN_DAY if ram else DAY_LIMIT):
        out.append("Ramadan day above 6 hours" if ram else "Day above 8 hours")
    if week_minutes(db, uid, day) > (RAMADAN_WEEK if ram else WEEK_LIMIT):
        out.append("Ramadan week above 36 hours" if ram else "Week above 48 hours")
    return out


@bp.route("/", methods=("GET", "POST"))
@requires("hr_attendance", "view")
def index():
    db = get_db()
    if request.method == "POST":
        from .modules import require
        require("hr_attendance", "edit")
        f = request.form
        uids = [int(x) for x in f.getlist("user_id") if x.isdigit()]
        try:
            d1, d2 = date.fromisoformat(f.get("from") or ""), date.fromisoformat(f.get("to") or "")
        except ValueError:
            d1 = d2 = None
        rest = f.get("shift") == "rest"
        sid = None if rest else f.get("shift", type=int)
        st = None if rest else db.execute("SELECT * FROM hr_shift_types WHERE id = ? AND active = 1", (sid,)).fetchone()
        weekdays = {int(x) for x in f.getlist("weekday") if x.isdigit()} or set(range(7))
        override = " ".join((f.get("override_reason") or "").split())[:300]
        back = redirect(url_for("hratt.index", start=f.get("from")))
        if not uids or d1 is None or d2 < d1 or (d2 - d1).days > 62 or (not rest and st is None):
            flash("Choose the staff, the dates (up to 62 days) and the shift or rest day.", "error")
            return back
        if override and not can("hr_attendance", "approve"):
            flash("Only an attendance approver can schedule a seventh day in a row.", "error")
            return back
        done, refused = 0, []
        for uid in uids:
            d = d1
            while d <= d2:
                day = d.isoformat()
                if (d.weekday() + 1) % 7 in weekdays:  # 0 = Sunday
                    if db.execute("SELECT 1 FROM hr_attendance WHERE user_id = ? AND day = ? AND clock_in IS NOT NULL", (uid, day)).fetchone():
                        refused.append((uid, day, "already worked"))
                    elif not rest and working_run(db, uid, day, True) >= 7 and not override:
                        refused.append((uid, day, "seventh day in a row"))
                    else:
                        db.execute("""INSERT INTO hr_rosters (user_id, day, shift_type_id, is_rest, override_reason, created_by)
                                      VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (user_id, day) DO UPDATE SET shift_type_id = excluded.shift_type_id,
                                      is_rest = excluded.is_rest, override_reason = excluded.override_reason, created_by = excluded.created_by""",
                                   (uid, day, sid, 1 if rest else 0, override or None, g.user["id"]))
                        done += 1
                d += timedelta(days=1)
        audit("roster", "hr_rosters", None, f"{len(uids)} staff {d1}..{d2} {'rest' if rest else st['code']}")
        db.commit()
        if done:
            flash("Roster saved.", "success")
        sev = [r for r in refused if r[2] == "seventh day in a row"]
        if sev:
            flash("Some days were not rostered: they would make seven working days in a row (Labour Law art. 104 – a weekly rest "
                  "day). An approver can schedule them with a reason.", "error")
        if any(r[2] == "already worked" for r in refused):
            flash("Days already worked were left as they are.", "warning")
        return back
    try:
        start = date.fromisoformat(request.args.get("start") or "")
    except ValueError:
        start = date.today()
    start -= timedelta(days=(start.weekday() + 1) % 7)  # Sunday
    days = [(start + timedelta(days=i)).isoformat() for i in range(7)]
    dep = request.args.get("department_id", type=int)
    staff = db.execute(f"""SELECT u.id, u.full_name, p.department_id FROM hr_profiles p JOIN users u ON u.id = p.user_id
                           WHERE p.status = 'Active' {'AND p.department_id = ?' if dep else ''} ORDER BY u.full_name""",
                       (dep,) if dep else ()).fetchall()
    grid = {}
    for r in db.execute(f"""SELECT r.*, s.code FROM hr_rosters r LEFT JOIN hr_shift_types s ON s.id = r.shift_type_id
                            WHERE r.day BETWEEN ? AND ?""", (days[0], days[-1])):
        grid[(r["user_id"], r["day"])] = r
    warn = {(s["id"], d): roster_warnings(db, s["id"], d) for s in staff for d in days if (s["id"], d) in grid}
    hols = {r["day"]: r["name"] for r in db.execute("SELECT * FROM hr_holidays WHERE day BETWEEN ? AND ?", (days[0], days[-1]))}
    leaves = {(r["user_id"], d) for r in db.execute("""SELECT user_id, start_date, end_date FROM hr_leaves WHERE status = 'Approved'
                                                       AND start_date <= ? AND end_date >= ?""", (days[-1], days[0])) for d in days
              if r["start_date"] <= d <= r["end_date"]}
    return render_template("hr/roster.html", days=days, staff=staff, grid=grid, warn=warn, start=start.isoformat(), hols=hols, leaves=leaves,
                           prev=(start - timedelta(days=7)).isoformat(), next=(start + timedelta(days=7)).isoformat(),
                           shifts=db.execute("SELECT * FROM hr_shift_types WHERE active = 1 ORDER BY start_time").fetchall(),
                           departments=db.execute("SELECT id, name FROM departments ORDER BY name").fetchall(), dep=dep)


@bp.route("/shifts", methods=("GET", "POST"))
@requires("hr_attendance", "view")
def shifts():
    db = get_db()
    if request.method == "POST":
        from .modules import require
        require("hr_attendance", "edit")
        f = request.form
        if f.get("settings"):
            grace, otmin = f.get("grace_minutes", type=int), f.get("ot_min_minutes", type=int)
            rs, re_ = (f.get("ramadan_start") or "").strip() or None, (f.get("ramadan_end") or "").strip() or None
            try:
                ok = (rs is None) == (re_ is None) and (rs is None or date.fromisoformat(rs) <= date.fromisoformat(re_))
            except ValueError:
                ok = False
            if grace is None or otmin is None or not 0 <= grace <= 60 or not 0 <= otmin <= 240 or not ok:
                flash("Enter the grace and overtime minutes, and Ramadan's first and last day (or neither).", "error")
            else:
                db.execute("""UPDATE hr_attendance_settings SET grace_minutes = ?, ot_min_minutes = ?, ramadan_start = ?, ramadan_end = ?
                              WHERE id = 1""", (grace, otmin, rs, re_))
                audit("edit", "hr_attendance_settings", 1)
                db.commit()
                flash("Attendance settings saved.", "success")
            return redirect(url_for("hratt.shifts"))
        code = " ".join((f.get("code") or "").split()).upper()[:10]
        name = " ".join((f.get("name") or "").split())[:60]
        brk = f.get("break_minutes", type=int)
        problem = shift_problem(name and code, f.get("start_time"), f.get("end_time"), brk)
        if not problem and db.execute("SELECT 1 FROM hr_shift_types WHERE code = ?", (code,)).fetchone():
            problem = "That shift code is in use."
        if problem:
            flash(problem, "error")
        else:
            sid = db.execute("INSERT INTO hr_shift_types (code, name, start_time, end_time, break_minutes) VALUES (?, ?, ?, ?, ?)",
                             (code, name, f.get("start_time"), f.get("end_time"), brk)).lastrowid
            audit("create", "hr_shift_type", sid, code)
            db.commit()
            flash("Shift saved.", "success")
        return redirect(url_for("hratt.shifts"))
    rows = db.execute("SELECT * FROM hr_shift_types ORDER BY active DESC, start_time").fetchall()
    return render_template("hr/shifts.html", rows=[{"s": s, "minutes": shift_minutes(s)} for s in rows], st=settings(db))


@bp.route("/holidays", methods=("GET", "POST"))
@requires("hr_attendance", "view")
def holidays():
    db = get_db()
    if request.method == "POST":
        from .modules import require
        require("hr_attendance", "edit")
        f = request.form
        name = " ".join((f.get("name") or "").split())[:80]
        try:
            d1 = date.fromisoformat(f.get("from") or "")
            d2 = date.fromisoformat(f.get("to") or f.get("from") or "")
        except ValueError:
            d1 = d2 = None
        if not name or d1 is None or d2 < d1 or (d2 - d1).days > 14:
            flash("Enter the holiday name and its first and last day (up to 15 days).", "error")
            return redirect(url_for("hratt.holidays"))
        d = d1
        while d <= d2:
            db.execute("INSERT INTO hr_holidays (day, name, created_by) VALUES (?, ?, ?) ON CONFLICT (day) DO UPDATE SET name = excluded.name",
                       (d.isoformat(), name, g.user["id"]))
            d += timedelta(days=1)
        if f.get("close_clinics"):
            db.execute("""INSERT INTO schedule_blocks (doctor_id, starts_at, ends_at, reason, note, created_by)
                          VALUES (NULL, ?, ?, 'Public holiday', ?, ?)""", (f"{d1} 00:00", f"{d2} 23:59", name, g.user["id"]))
        audit("holiday", "hr_holidays", None, f"{name} {d1}..{d2}{' clinics closed' if f.get('close_clinics') else ''}")
        db.commit()
        flash("Holiday saved.", "success")
        if f.get("close_clinics"):
            flash("Outpatient clinics are closed for booking on those days.", "success")
        return redirect(url_for("hratt.holidays"))
    rows = db.execute("SELECT * FROM hr_holidays WHERE day >= date('now', 'localtime', '-1 year') ORDER BY day").fetchall()
    return render_template("hr/holidays.html", rows=rows)


@bp.route("/holidays/<day>/delete", methods=("POST",))
@requires("hr_attendance", "edit")
def holiday_delete(day):
    db = get_db()
    if db.execute("DELETE FROM hr_holidays WHERE day = ?", (day,)).rowcount:
        audit("delete", "hr_holidays", None, day)
        db.commit()
        flash("Holiday removed. Unblock the clinics on the front-desk blocks page if they were closed.", "success")
    return redirect(url_for("hratt.holidays"))


def seed_holidays(db):
    """Fixed-date official holidays (Founding Day, National Day) for this and next year; Eid dates are entered by HR."""
    y = date.today().year
    for yr in (y, y + 1):
        for md, name in (("02-22", "Founding Day"), ("09-23", "National Day")):
            db.execute("INSERT OR IGNORE INTO hr_holidays (day, name) VALUES (?, ?)", (f"{yr}-{md}", name))


# ---------------- attendance ----------------

def compute(db, uid, day, cin, cout):
    """Figures of a day's attendance from the clock times (datetime) and the roster."""
    r = roster_of(db, uid, day)
    s = settings(db)
    late = early = worked = ot = 0
    if cin and cout:
        span = int((cout - cin).total_seconds() // 60)
        brk = 0
        if r and not r["is_rest"] and r["shift_type_id"]:
            brk = r["break_minutes"] if span > 300 else 0
        elif span > 300:
            brk = 30
        worked = max(span - brk, 0)
    if holiday_on(db, day) and cin and cout:
        ot = worked if worked >= s["ot_min_minutes"] else 0
    elif r and not r["is_rest"] and r["shift_type_id"]:
        ss, se = shift_window(day, r)
        if cin:
            late = max(int((cin - ss).total_seconds() // 60) - s["grace_minutes"], 0)
            late = late + s["grace_minutes"] if late else 0
        if cout:
            early = max(int((se - cout).total_seconds() // 60), 0)
        planned = shift_minutes(r)
        extra = worked - planned
        ot = extra if extra >= s["ot_min_minutes"] else 0
    elif cin and cout:  # rest day or no roster: every worked minute is overtime
        ot = worked if worked >= s["ot_min_minutes"] else 0
    return {"late_minutes": late, "early_minutes": early, "worked_minutes": worked, "overtime_minutes": ot,
            "ot_status": "Pending" if ot else None}


def _save(db, uid, day, cin, cout, source, reason=None):
    fig = compute(db, uid, day, cin, cout)
    r = roster_of(db, uid, day)
    db.execute(f"""INSERT INTO hr_attendance (user_id, day, roster_id, clock_in, clock_out, source, correction_reason, corrected_by,
                   late_minutes, early_minutes, worked_minutes, overtime_minutes, ot_status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (user_id, day) DO UPDATE SET roster_id = excluded.roster_id, clock_in = excluded.clock_in,
                   clock_out = excluded.clock_out, source = excluded.source, correction_reason = excluded.correction_reason,
                   corrected_by = excluded.corrected_by, late_minutes = excluded.late_minutes, early_minutes = excluded.early_minutes,
                   worked_minutes = excluded.worked_minutes, overtime_minutes = excluded.overtime_minutes,
                   ot_status = excluded.ot_status, ot_decided_by = NULL, ot_decided_at = NULL, ot_note = NULL""",
               (uid, day, r["id"] if r else None, cin.strftime("%Y-%m-%d %H:%M:%S") if cin else None,
                cout.strftime("%Y-%m-%d %H:%M:%S") if cout else None, source, reason, g.user["id"] if source == "Manual" else None,
                fig["late_minutes"], fig["early_minutes"], fig["worked_minutes"], fig["overtime_minutes"], fig["ot_status"]))
    return fig


def _open_record(db, uid):
    """Today's (or a night shift's yesterday's) record waiting for the clock-out."""
    return db.execute("""SELECT * FROM hr_attendance WHERE user_id = ? AND clock_in IS NOT NULL AND clock_out IS NULL
                         AND day >= date('now', 'localtime', '-1 day') ORDER BY day DESC LIMIT 1""", (uid,)).fetchone()


@bp.route("/my", methods=("GET", "POST"))
def my():
    """Every staff member: this week's roster, clock in / out, own records."""
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    db = get_db()
    uid = g.user["id"]
    if not db.execute("SELECT 1 FROM hr_profiles WHERE user_id = ? AND status = 'Active'", (uid,)).fetchone():
        flash("You have no active HR file: ask HR to add you.", "error")
        return redirect(url_for("dashboard.index"))
    now = datetime.now().replace(second=0, microsecond=0)
    if request.method == "POST":
        action = request.form.get("action")
        open_rec = _open_record(db, uid)
        if action == "in":
            day = now.date().isoformat()
            r = roster_of(db, uid, day)
            if open_rec:
                flash("You are already clocked in: clock out first.", "error")
            elif db.execute("SELECT 1 FROM hr_attendance WHERE user_id = ? AND day = ? AND clock_in IS NOT NULL", (uid, day)).fetchone():
                flash("Today's attendance is already recorded; HR can correct it.", "error")
            elif r and not r["is_rest"] and r["shift_type_id"] and now < shift_window(day, r)[0] - timedelta(hours=2):
                flash("Clock-in opens 2 hours before the shift starts.", "error")
            else:
                _save(db, uid, day, now, None, "Self")
                audit("clock_in", "hr_attendance", None, day)
                db.commit()
                flash("Clocked in.", "success")
        elif action == "out":
            if not open_rec:
                flash("You are not clocked in.", "error")
            else:
                fig = _save(db, uid, open_rec["day"], datetime.strptime(open_rec["clock_in"][:16], FMT), now, "Self")
                audit("clock_out", "hr_attendance", open_rec["id"], open_rec["day"])
                db.commit()
                flash("Clocked out.", "success")
                if fig["overtime_minutes"]:
                    flash("Overtime is waiting for your manager's approval.", "success")
        return redirect(url_for("hratt.my"))
    today = now.date()
    sun = today - timedelta(days=(today.weekday() + 1) % 7)
    week = [roster_of(db, uid, (sun + timedelta(days=i)).isoformat()) for i in range(7)]
    rows = db.execute("SELECT * FROM hr_attendance WHERE user_id = ? ORDER BY day DESC LIMIT 31", (uid,)).fetchall()
    return render_template("hr/my_attendance.html", week=week, days=[(sun + timedelta(days=i)).isoformat() for i in range(7)],
                           rows=rows, open_rec=_open_record(db, uid))


@bp.route("/records")
@requires("hr_attendance", "view")
def records():
    db = get_db()
    try:
        day = date.fromisoformat(request.args.get("day") or "").isoformat()
    except ValueError:
        day = date.today().isoformat()
    rows = db.execute("""SELECT u.id AS uid, u.full_name, r.is_rest, s.code, s.start_time, s.end_time, a.*
                         FROM hr_profiles p JOIN users u ON u.id = p.user_id
                         LEFT JOIN hr_rosters r ON r.user_id = u.id AND r.day = ?
                         LEFT JOIN hr_shift_types s ON s.id = r.shift_type_id
                         LEFT JOIN hr_attendance a ON a.user_id = u.id AND a.day = ?
                         WHERE p.status = 'Active' AND (r.id IS NOT NULL OR a.id IS NOT NULL) ORDER BY u.full_name""", (day, day)).fetchall()
    leave = {r["user_id"] for r in db.execute("""SELECT user_id FROM hr_leaves WHERE status = 'Approved' AND ? BETWEEN start_date AND end_date""", (day,))}
    pending = db.execute("""SELECT a.*, u.full_name FROM hr_attendance a JOIN users u ON u.id = a.user_id
                            WHERE a.ot_status = 'Pending' ORDER BY a.day""").fetchall()
    return render_template("hr/attendance.html", rows=rows, day=day, leave=leave, pending=pending,
                           past=day < date.today().isoformat())


@bp.route("/correct", methods=("POST",))
@requires("hr_attendance", "edit")
def correct():
    db = get_db()
    f = request.form
    uid = f.get("user_id", type=int)
    day = f.get("day") or ""
    reason = " ".join((f.get("reason") or "").split())[:300]
    back = redirect(url_for("hratt.records", day=day))
    try:
        date.fromisoformat(day)
        cin = datetime.strptime((f.get("clock_in") or "").replace("T", " ")[:16], FMT)
        cout = datetime.strptime((f.get("clock_out") or "").replace("T", " ")[:16], FMT)
    except ValueError:
        flash("Enter the clock-in and clock-out times.", "error")
        return back
    if uid == g.user["id"]:
        flash("Your own attendance is corrected by someone else.", "error")
    elif not db.execute("SELECT 1 FROM hr_profiles WHERE user_id = ?", (uid,)).fetchone():
        abort(404)
    elif not reason:
        flash("Give the reason for the correction.", "error")
    elif cout <= cin or (cout - cin) > timedelta(hours=24) or cin.date().isoformat() not in (day, (date.fromisoformat(day) - timedelta(days=1)).isoformat()) \
            and cin.date().isoformat() != day:
        flash("Clock-out must be after clock-in, within 24 hours, on the record's day.", "error")
    elif cout > datetime.now() + timedelta(minutes=5):
        flash("Attendance can't be recorded in the future.", "error")
    else:
        _save(db, uid, day, cin, cout, "Manual", reason)
        audit("correct", "hr_attendance", None, f"user {uid} {day}: {reason}")
        db.commit()
        flash("Attendance corrected.", "success")
    return back


def may_decide(db, a):
    if a["user_id"] == g.user["id"]:
        return False
    if can("hr_attendance", "approve"):
        return True
    p = db.execute("SELECT manager_id FROM hr_profiles WHERE user_id = ?", (a["user_id"],)).fetchone()
    return bool(p and p["manager_id"] == g.user["id"])


@bp.route("/overtime/<int:aid>", methods=("POST",))
def overtime(aid):
    """The line manager (or an attendance approver) approves or rejects overtime; never one's own."""
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    db = get_db()
    a = db.execute("SELECT * FROM hr_attendance WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    if not may_decide(db, a):
        abort(403)
    decision = request.form.get("decision")
    note = " ".join((request.form.get("note") or "").split())[:300]
    back = redirect(request.form.get("next") if (request.form.get("next") or "").startswith("/hr/") else url_for("hratt.team"))
    if a["ot_status"] != "Pending":
        flash("This overtime is already decided.", "error")
    elif decision not in ("Approved", "Rejected") or (decision == "Rejected" and not note):
        flash("Approve the overtime, or reject it with a reason.", "error")
    else:
        db.execute("UPDATE hr_attendance SET ot_status = ?, ot_decided_by = ?, ot_decided_at = datetime('now', 'localtime'), ot_note = ? WHERE id = ?",
                   (decision, g.user["id"], note or None, aid))
        audit("overtime", "hr_attendance", aid, decision)
        db.commit()
        flash("Overtime approved." if decision == "Approved" else "Overtime rejected.", "success")
    return back


@bp.route("/team")
def team():
    """A line manager's reports: overtime waiting for a decision."""
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    db = get_db()
    rows = db.execute("""SELECT a.*, u.full_name FROM hr_attendance a JOIN users u ON u.id = a.user_id
                         JOIN hr_profiles p ON p.user_id = a.user_id
                         WHERE a.ot_status = 'Pending' AND p.manager_id = ? AND a.user_id != ? ORDER BY a.day""",
                      (g.user["id"], g.user["id"])).fetchall()
    return render_template("hr/team_overtime.html", rows=rows)


# ---------------- payroll feed ----------------

def month_attendance(db, uid, start, end, from_day):
    """For payroll: (rostered?, approved overtime hours, unpaid absent days) between from_day and end."""
    rostered = db.execute("SELECT 1 FROM hr_rosters WHERE user_id = ? AND day BETWEEN ? AND ?", (uid, start, end)).fetchone()
    if not rostered:
        return {"rostered": False, "ot_hours": 0, "absent_days": 0}
    ot = db.execute("""SELECT COALESCE(SUM(overtime_minutes), 0) FROM hr_attendance WHERE user_id = ? AND day BETWEEN ? AND ?
                       AND ot_status = 'Approved'""", (uid, start, end)).fetchone()[0]
    today = date.today().isoformat()
    absent = db.execute("""SELECT COUNT(*) FROM hr_rosters r WHERE r.user_id = ? AND r.is_rest = 0 AND r.day BETWEEN ? AND ? AND r.day < ?
                           AND NOT EXISTS (SELECT 1 FROM hr_attendance a WHERE a.user_id = r.user_id AND a.day = r.day AND a.clock_in IS NOT NULL)
                           AND NOT EXISTS (SELECT 1 FROM hr_leaves l WHERE l.user_id = r.user_id AND l.status = 'Approved'
                                           AND r.day BETWEEN l.start_date AND l.end_date)
                           AND NOT EXISTS (SELECT 1 FROM hr_holidays h WHERE h.day = r.day)""", (uid, from_day, end, today)).fetchone()[0]
    return {"rostered": True, "ot_hours": round(ot / 60, 2), "absent_days": absent}


@bp.app_context_processor
def helpers():
    def attendance_team_count():
        u = g.get("user")
        if not u:
            return 0
        return get_db().execute("""SELECT COUNT(*) FROM hr_attendance a JOIN hr_profiles p ON p.user_id = a.user_id
                                   WHERE a.ot_status = 'Pending' AND p.manager_id = ? AND a.user_id != ?""", (u["id"], u["id"])).fetchone()[0]
    return {"attendance_team_count": attendance_team_count}
