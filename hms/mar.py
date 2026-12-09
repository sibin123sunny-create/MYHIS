"""Medication administration record (MAR): nurses record each dose of an inpatient's medicines.

Blueprints: `mar` (/nursing/mar, menu `nursing_mar`) and `martimes` (/master/dose-times, menu `mar_times`).

The schedule is computed, not stored: each IP medication (prescribed on the admission's encounter) gives dose times
from its frequency (`med_frequency_times`: Scheduled times / PRN / STAT, every N days), from when it was prescribed
until its duration ("5 days"), stop or the end of the admission. A dose is stored only when the nurse records it
(`med_administrations`: Given / Held / Refused / Missed, one per medication and time); PRN doses are recorded when
given. Before *Given* the patient's allergies are checked again (going ahead needs a reason, kept in
`allergy_note`); a medicine the IP pharmacy has not issued yet gives a warning only.
"""
import re
from datetime import date, datetime, time, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import requires

bp = Blueprint("mar", __name__, url_prefix="/nursing/mar")
times_bp = Blueprint("martimes", __name__, url_prefix="/master/dose-times")

TS = "%Y-%m-%d %H:%M:%S"
STATUSES = ["Given", "Held", "Refused", "Missed"]
KINDS = ["Scheduled", "PRN", "STAT"]
GRACE = timedelta(minutes=30)      # a dose time up to 30 min before prescribing still counts (first dose now)
OVERDUE = timedelta(minutes=60)    # a dose not recorded 1 h after its time is overdue
AHEAD = timedelta(hours=2)         # doses can be recorded up to 2 h before their time
DEFAULT_TIMES = {
    "OD (once daily)": ("Scheduled", "08:00", 1), "BD (twice daily)": ("Scheduled", "08:00|20:00", 1),
    "TDS (three times daily)": ("Scheduled", "08:00|14:00|20:00", 1),
    "QID (four times daily)": ("Scheduled", "06:00|12:00|18:00|22:00", 1), "HS (at bedtime)": ("Scheduled", "21:00", 1),
    "SOS (as needed)": ("PRN", None, 1), "Stat (once now)": ("STAT", None, 1), "Weekly": ("Scheduled", "08:00", 7),
}
DUR_RE = re.compile(r"(\d+)\s*(d|day|days|w|wk|wks|week|weeks|m|month|months)\b", re.I)
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def seed_times(db):
    if db.execute("SELECT COUNT(*) FROM med_frequency_times").fetchone()[0] == 0:
        db.executemany("INSERT OR IGNORE INTO med_frequency_times (frequency, kind, times, every_days) VALUES (?, ?, ?, ?)",
                       [(f, k, t, n) for f, (k, t, n) in DEFAULT_TIMES.items()])


def parse(ts):
    return datetime.strptime(ts[:19], TS)


def fmt(dt):
    return dt.strftime(TS)


def duration_days(text):
    """"5 days" → 5, "2 weeks" → 14, "1 month" → 30; None when it can't be read (until stopped)."""
    m = DUR_RE.search(text or "")
    if not m:
        return None
    unit = m[2].lower()[0]
    return int(m[1]) * (7 if unit == "w" else 30 if unit == "m" else 1)


def frequency_specs(db):
    return {r["frequency"]: r for r in db.execute("SELECT * FROM med_frequency_times WHERE active = 1")}


def spec_for(specs, frequency):
    """The dose times of a medication's frequency: exact value, else the same code ("TDS" in "TDS (…)")."""
    if not frequency:
        return None
    if frequency in specs:
        return specs[frequency]
    code = frequency.split()[0].upper()
    for f, s in specs.items():
        if f.split()[0].upper() == code:
            return s
    return None


def med_window(m, a):
    """(start, end) of a medication on this admission: prescribing time → duration / stop / end of admission."""
    start = parse(m["created_at"])
    ends = []
    days = duration_days(m["duration"])
    if days:
        ends.append(datetime.combine(start.date() + timedelta(days=days), time()))
    if m["status"] == "Stopped" and m["stopped_at"]:
        ends.append(parse(m["stopped_at"]))
    if a["discharged_at"]:
        ends.append(parse(a["discharged_at"]))
    return start, min(ends) if ends else None


def slots(m, spec, a, frm, to):
    """Scheduled dose times of medication `m` within [frm, to)."""
    if spec is None or spec["kind"] == "PRN":
        return []
    start, end = med_window(m, a)
    if spec["kind"] == "STAT":
        return [start] if frm <= start < to and (end is None or start < end) else []
    out = []
    times = [time(int(h), int(mi)) for h, mi in (t.split(":") for t in (spec["times"] or "").split("|") if TIME_RE.match(t))]
    every = max(spec["every_days"] or 1, 1)
    d = max(frm.date(), start.date())
    while d <= to.date():
        if (d - start.date()).days % every == 0:
            for t in times:
                at = datetime.combine(d, t)
                if frm <= at < to and at >= start - GRACE and (end is None or at < end):
                    out.append(at)
        d += timedelta(days=1)
    return sorted(out)


def ip_medications(db, a):
    return db.execute("""SELECT m.*, u.full_name AS by_name FROM medications m LEFT JOIN users u ON u.id = m.created_by
                         WHERE m.encounter_id = ? AND m.deleted = 0
                         ORDER BY m.status = 'Stopped', m.created_at, m.id""", (a["encounter_id"],)).fetchall()


def records(db, aid, frm, to):
    return db.execute("""SELECT x.*, u.full_name AS by_name FROM med_administrations x LEFT JOIN users u ON u.id = x.recorded_by
                         WHERE x.admission_id = ? AND x.deleted = 0 AND x.scheduled_at >= ? AND x.scheduled_at < ?
                         ORDER BY x.scheduled_at""", (aid, fmt(frm), fmt(to))).fetchall()


def state(at, rec, now_):
    if rec:
        return rec["status"]
    if at < now_ - OVERDUE:
        return "Overdue"
    return "Due" if at <= now_ + AHEAD else "Later"


def chart(db, a, frm, to):
    """[{med, spec, kind, doses: [{at, rec, state}], prn: [records]}] for [frm, to)."""
    specs = frequency_specs(db)
    recs = {}
    for r in records(db, a["id"], frm, to):
        recs.setdefault(r["medication_id"], []).append(r)
    now_ = datetime.now()
    out = []
    for m in ip_medications(db, a):
        spec = spec_for(specs, m["frequency"])
        kind = spec["kind"] if spec else "PRN"
        mine = recs.get(m["id"], [])
        by_time = {r["scheduled_at"]: r for r in mine}
        doses = [{"at": at, "rec": by_time.pop(fmt(at), None)} for at in slots(m, spec, a, frm, to)]
        for d in doses:
            d["state"] = state(d["at"], d["rec"], now_)
        extra = sorted(by_time.values(), key=lambda r: r["scheduled_at"])  # PRN doses (and any off-schedule record)
        start, end = med_window(m, a)
        active = m["status"] == "Active" and (end is None or end > now_)
        if doses or extra or active:
            out.append({"med": m, "spec": spec, "kind": kind, "doses": doses, "prn": extra, "active": active,
                        "ends": end})
    return out


def _admission(aid):
    from .ipd import get_admission
    return get_admission(aid)


def _day(value):
    try:
        return date.fromisoformat(value) if value else date.today()
    except ValueError:
        return date.today()


# ---------------- patient MAR ----------------
@bp.route("/<int:aid>")
@requires("nursing_mar", "view")
def patient(aid):
    from .allergies import allergy_check, patient_allergies
    from .ipd import stay_days
    db = get_db()
    a = _admission(aid)
    day = _day(request.args.get("date"))
    frm = datetime.combine(day, time())
    rows = chart(db, a, frm, frm + timedelta(days=1))
    routes = [r[0] for r in db.execute("SELECT value FROM lookups WHERE category = 'med_route' AND active = 1 ORDER BY sort, id")]
    return render_template("mar/patient.html", a=a, rows=rows, day=day, prev=day - timedelta(days=1),
                           next=day + timedelta(days=1), today=date.today(), days=stay_days, statuses=STATUSES,
                           routes=routes, allergies=patient_allergies(db, a["patient_id"]),
                           allergy_nka=allergy_check(db, a["patient_id"]),
                           allergy_meds=_allergy_meds(db, a, rows), now_hm=datetime.now().strftime("%H:%M"))


def _allergy_meds(db, a, rows):
    """{medication id: [matching allergies described]} for the chart's medicines."""
    from .allergies import describe, matches, patient_allergies
    al = patient_allergies(db, a["patient_id"])
    out = {}
    for r in rows:
        found = matches(db, a["patient_id"], r["med"]["generic_id"], r["med"]["drug"], allergies=al)
        if found:
            out[r["med"]["id"]] = [describe(x) for x in found]
    return out


@bp.route("/<int:aid>/record", methods=("POST",))
@requires("nursing_mar", "create")
def record(aid):
    from .allergies import describe, matches
    from .ipd import CURRENT
    db = get_db()
    a = _admission(aid)
    f = request.form
    day = (f.get("scheduled_at") or f.get("day") or "")[:10]
    back = url_for("mar.patient", aid=aid, date=day or None)
    m = db.execute("SELECT * FROM medications WHERE id = ? AND encounter_id = ? AND deleted = 0",
                   (f.get("medication_id", type=int), a["encounter_id"])).fetchone()
    status = f.get("status")
    if a["status"] not in CURRENT:
        raise RuleError("The patient is not admitted.", back=back)
    if m is None:
        raise RuleError("Choose a medicine of this admission.", back=back)
    if status not in STATUSES:
        raise RuleError("Choose what happened: given, held, refused or missed.", back=back)
    now_ = datetime.now()
    spec = spec_for(frequency_specs(db), m["frequency"])
    given_time = (f.get("given_time") or "").strip()
    if f.get("scheduled_at"):  # a scheduled dose: it must be one of the medicine's dose times
        try:
            at = parse(f["scheduled_at"])
        except ValueError:
            raise RuleError("Unknown dose time.", back=back)
        if at not in slots(m, spec, a, at - timedelta(minutes=1), at + timedelta(minutes=1)):
            raise RuleError(f"{m['drug']} has no dose at {at:%d %b %H:%M} (stopped, or not scheduled then).", back=back)
        if at > now_ + AHEAD:
            raise RuleError(f"The {at:%H:%M} dose is not due yet.", back=back)
    else:  # PRN / off-schedule: the dose is when it was given
        if status != "Given":
            raise RuleError("An as-needed dose is recorded when it is given.", back=back)
        if m["status"] != "Active":
            raise RuleError(f"{m['drug']} is stopped.", back=back)
        if not TIME_RE.match(given_time):
            raise RuleError("Enter the time it was given (HH:MM).", back=back)
        at = datetime.combine(_day(f.get("day")), time(*map(int, given_time.split(":"))))
        if at > now_ + timedelta(minutes=5):
            raise RuleError("The time given is in the future.", back=back)
    given_at = None
    if status == "Given":
        t = given_time or now_.strftime("%H:%M")
        if not TIME_RE.match(t):
            raise RuleError("Enter the time it was given (HH:MM).", back=back)
        given_at = datetime.combine(at.date() if f.get("scheduled_at") else at.date(), time(*map(int, t.split(":"))))
        if f.get("scheduled_at") and abs(given_at - at) > timedelta(hours=12):
            given_at = datetime.combine(now_.date(), given_at.time())
        if given_at > now_ + timedelta(minutes=5):
            raise RuleError("The time given is in the future.", back=back)
    reason = f.get("reason", "").strip()[:300] or None
    if status in ("Held", "Refused") and not reason:
        raise RuleError(f"Enter why the dose was {status.lower()}.", back=back)
    allergy_note = None
    if status == "Given":
        found = matches(db, a["patient_id"], m["generic_id"], m["drug"])
        if found:
            why = f.get("allergy_reason", "").strip()
            if not why:
                raise RuleError(f"{m['drug']} matches the patient's allergy ({'; '.join(describe(x) for x in found)}): "
                                "enter the reason to give it anyway.", back=back)
            allergy_note = f"{'; '.join(describe(x) for x in found)} – given because: {why[:300]}"
    if db.execute("SELECT 1 FROM med_administrations WHERE medication_id = ? AND scheduled_at = ? AND deleted = 0",
                  (m["id"], fmt(at))).fetchone():
        raise RuleError(f"The {at:%H:%M} dose of {m['drug']} is already recorded.", back=back)
    xid = db.execute("""INSERT INTO med_administrations (medication_id, admission_id, scheduled_at, status, given_at, dose,
                        route, reason, allergy_note, recorded_by, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (m["id"], aid, fmt(at), status, fmt(given_at) if given_at else None,
                      ((f.get("dose") or m["dose"] or "").strip()[:60] or None) if given_at else None,
                      ((f.get("route") or m["route"] or "").strip()[:40] or None) if given_at else None,
                      reason, allergy_note, g.user["id"], fmt(now_))).lastrowid
    audit("record", "med_administration", xid)
    db.commit()
    msg = f"{m['drug']} {at:%H:%M}: {status.lower()}."
    if status == "Given" and m["dispense_status"] != "Dispensed":
        flash(msg + " Note: the IP pharmacy has not issued this medicine yet.", "warning")
    else:
        flash(msg, "success")
    return redirect(back)


@bp.route("/entry/<int:xid>/delete", methods=("POST",))
@requires("nursing_mar", "delete")
def delete(xid):
    from .recycle import soft_delete
    db = get_db()
    x = db.execute("SELECT * FROM med_administrations WHERE id = ? AND deleted = 0", (xid,)).fetchone()
    if x is None:
        abort(404)
    soft_delete(db, "med_administration", xid)
    db.commit()
    flash("Dose entry removed (entered in error). It can be restored from Master → Deleted Records.", "success")
    return redirect(url_for("mar.patient", aid=x["admission_id"], date=x["scheduled_at"][:10]))


@bp.route("/<int:aid>/print")
@requires("nursing_mar", "print")
def print_day(aid):
    from .allergies import describe, patient_allergies
    from .ipd import stay_days
    db = get_db()
    a = _admission(aid)
    day = _day(request.args.get("date"))
    frm = datetime.combine(day, time())
    audit("print_mar", "admission", aid)
    db.commit()
    return render_template("mar/print.html", a=a, rows=chart(db, a, frm, frm + timedelta(days=1)), day=day,
                           days=stay_days, allergies=[describe(x) for x in patient_allergies(db, a["patient_id"])],
                           printed_at=fmt(datetime.now()))


# ---------------- station: doses due now ----------------
@bp.route("/")
@requires("nursing_mar", "view")
def station():
    from .ipd import inpatients, stations
    from .nursing_shift import _station, assignments
    db = get_db()
    st = _station(db)
    now_ = datetime.now()
    frm, to = now_ - timedelta(hours=12), now_ + timedelta(hours=4)
    rows = inpatients(db, "AND sn.id = ?", [st["id"]]) if st else []
    assigned = assignments(db, [r["id"] for r in rows])
    out = []
    for a in rows:
        doses = [(r, d) for r in chart(db, a, frm, to) for d in r["doses"] if d["state"] in ("Overdue", "Due")]
        out.append({"a": a, "doses": doses, "nurse": assigned.get(a["id"])})
    out.sort(key=lambda x: (x["nurse"] is None or x["nurse"]["nurse_id"] != g.user["id"], x["a"]["bed_no"]))
    return render_template("mar/station.html", rows=out, station=st, stations=stations(db), now=now_,
                           overdue=sum(1 for x in out for _r, d in x["doses"] if d["state"] == "Overdue"),
                           due=sum(1 for x in out for _r, d in x["doses"] if d["state"] == "Due"))


# ---------------- Master → Dose Times ----------------
@times_bp.route("/")
@requires("mar_times", "view")
def index():
    db = get_db()
    freqs = [r[0] for r in db.execute("""SELECT value FROM lookups WHERE category = 'med_frequency' AND active = 1
                                         ORDER BY sort, id""")]
    specs = {r["frequency"]: r for r in db.execute("SELECT * FROM med_frequency_times")}
    for f_ in specs:
        if f_ not in freqs:
            freqs.append(f_)
    return render_template("mar/times.html", freqs=freqs, specs=specs, kinds=KINDS)


@times_bp.route("/", methods=("POST",))
@requires("mar_times", "edit")
def save():
    db = get_db()
    back = url_for("martimes.index")
    n = 0
    for i, freq in enumerate(request.form.getlist("frequency")):
        freq = freq.strip()[:80]
        kind = request.form.get(f"kind_{i}", "Scheduled")
        raw = [t.strip() for t in re.split(r"[|,; ]+", request.form.get(f"times_{i}", "")) if t.strip()]
        every = request.form.get(f"every_{i}", type=int) or 1
        if not freq or kind not in KINDS:
            continue
        bad = [t for t in raw if not TIME_RE.match(t)]
        if bad:
            raise RuleError(f"{freq}: write times as HH:MM (not {', '.join(bad)}).", back=back)
        if kind == "Scheduled" and not raw:
            raise RuleError(f"{freq}: enter at least one time, or make it PRN.", back=back)
        times = "|".join(sorted({f"{int(t.split(':')[0]):02d}:{t.split(':')[1]}" for t in raw})) if kind == "Scheduled" else None
        db.execute("""INSERT INTO med_frequency_times (frequency, kind, times, every_days, active) VALUES (?, ?, ?, ?, 1)
                      ON CONFLICT (frequency) DO UPDATE SET kind = excluded.kind, times = excluded.times,
                      every_days = excluded.every_days, active = 1""", (freq, kind, times, max(min(every, 31), 1)))
        n += 1
    audit("update", "med_frequency_times")
    db.commit()
    flash(f"Dose times saved ({n} frequencies).", "success")
    return redirect(back)
