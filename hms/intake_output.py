"""Nursing → Intake / Output: the fluid balance chart of an inpatient.

Blueprint `io` (/nursing/io, menu `nursing_io` view / create / delete / print). Nurses record each measured intake
(oral, IV fluids, feeds… – the `io_intake` dropdown list) or output (urine, drains… – `io_output`) in mL at the time
it was measured (`io_entries`). Totals are computed, not stored: per nursing shift (`nursing_shift.current_shift`)
and per fluid day, which starts when the first timed nursing shift starts (07:00 by default) and runs 24 hours;
the balance is intake − output, also cumulative since admission. Entries are recorded while the patient is
admitted and in bed (after arrival); an entry made in error is soft-deleted (`recycle`).
"""
from datetime import date, datetime, time, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .fields import lookups
from .holds import saves_for
from .modules import requires

bp = Blueprint("io", __name__, url_prefix="/nursing/io")

TS = "%Y-%m-%d %H:%M:%S"
DIRECTIONS = ("Intake", "Output")
MAX_ML = 10000          # one entry; a larger figure is a typing error
LIST = {"Intake": "io_intake", "Output": "io_output"}


def parse(ts):
    return datetime.strptime(ts[:19], TS)


def day_start(db):
    """Minutes after midnight when the fluid day starts: the first timed nursing shift (else 07:00)."""
    from .nursing_shift import shifts
    timed = [s["start"] for s in shifts(db) if s["start"] is not None]
    return timed[0] if timed else 7 * 60


def fluid_day(db, at=None):
    """The fluid day (a date) that the moment `at` belongs to."""
    at = at or datetime.now()
    start = day_start(db)
    return (at - timedelta(minutes=start)).date()


def bounds(db, day):
    frm = datetime.combine(day, time()) + timedelta(minutes=day_start(db))
    return frm, frm + timedelta(days=1)


def entries(db, aid, frm=None, to=None):
    return db.execute("""SELECT x.*, u.full_name AS by_name FROM io_entries x LEFT JOIN users u ON u.id = x.recorded_by
                         WHERE x.admission_id = ? AND x.deleted = 0 AND (? IS NULL OR x.measured_at >= ?)
                         AND (? IS NULL OR x.measured_at < ?) ORDER BY x.measured_at, x.id""",
                      (aid, frm and frm.strftime(TS), frm and frm.strftime(TS), to and to.strftime(TS),
                       to and to.strftime(TS))).fetchall()


def totals(rows):
    i = sum(r["volume_ml"] for r in rows if r["direction"] == "Intake")
    o = sum(r["volume_ml"] for r in rows if r["direction"] == "Output")
    return {"intake": i, "output": o, "balance": i - o, "count": len(rows)}


def by_category(rows):
    out = {"Intake": {}, "Output": {}}
    for r in rows:
        out[r["direction"]][r["category"]] = out[r["direction"]].get(r["category"], 0) + r["volume_ml"]
    return out


def by_shift(db, rows):
    """[(shift name, totals, rows)] in shift order; a shift without entries is shown with zero."""
    from .nursing_shift import current_shift, shifts
    names = [s["name"] for s in shifts(db)]
    groups = {n: [] for n in names}
    for r in rows:
        groups.setdefault(current_shift(db, parse(r["measured_at"]))[0], []).append(r)
    return [(n, totals(rs), rs) for n, rs in groups.items()]


def balances(db, aids, day):
    """{admission id: totals of the fluid day} plus the cumulative balance and last entry, for the station list."""
    if not aids:
        return {}
    frm, to = bounds(db, day)
    marks = ",".join("?" * len(aids))
    out = {a: {"intake": 0, "output": 0, "balance": 0, "count": 0, "cumulative": 0, "last": None} for a in aids}
    for r in db.execute(f"""SELECT admission_id,
                                   SUM(CASE WHEN direction = 'Intake' AND measured_at >= ? AND measured_at < ? THEN volume_ml ELSE 0 END) AS i,
                                   SUM(CASE WHEN direction = 'Output' AND measured_at >= ? AND measured_at < ? THEN volume_ml ELSE 0 END) AS o,
                                   SUM(CASE WHEN measured_at >= ? AND measured_at < ? THEN 1 ELSE 0 END) AS n,
                                   SUM(CASE WHEN direction = 'Intake' THEN volume_ml ELSE -volume_ml END) AS cum,
                                   MAX(measured_at) AS last
                            FROM io_entries WHERE deleted = 0 AND admission_id IN ({marks}) GROUP BY admission_id""",
                         [frm.strftime(TS), to.strftime(TS)] * 3 + list(aids)):
        out[r["admission_id"]] = {"intake": r["i"], "output": r["o"], "balance": r["i"] - r["o"], "count": r["n"],
                                  "cumulative": r["cum"], "last": r["last"]}
    return out


def cumulative(db, aid, until=None):
    r = db.execute("""SELECT COALESCE(SUM(CASE WHEN direction = 'Intake' THEN volume_ml ELSE -volume_ml END), 0)
                      FROM io_entries WHERE admission_id = ? AND deleted = 0 AND (? IS NULL OR measured_at < ?)""",
                   (aid, until and until.strftime(TS), until and until.strftime(TS))).fetchone()
    return r[0]


def _day(db, value):
    try:
        return date.fromisoformat(value) if value else fluid_day(db)
    except ValueError:
        return fluid_day(db)


def _chart(db, a, day):
    frm, to = bounds(db, day)
    rows = entries(db, a["id"], frm, to)
    return {"rows": rows, "tot": totals(rows), "cats": by_category(rows), "shifts": by_shift(db, rows),
            "frm": frm, "to": to, "cum": cumulative(db, a["id"], to)}


# ---------------- patient chart ----------------
@bp.route("/<int:aid>")
@requires("nursing_io", "view")
def patient(aid):
    from .ipd import get_admission, stay_days
    db = get_db()
    a = get_admission(aid)
    day = _day(db, request.args.get("date"))
    today = fluid_day(db)
    return render_template("io/patient.html", a=a, day=day, prev=day - timedelta(days=1), next=day + timedelta(days=1),
                           today=today, days=stay_days, lists={d: lookups()[LIST[d]] for d in DIRECTIONS},
                           now_hm=datetime.now().strftime("%H:%M"), now_day=date.today().isoformat(), **_chart(db, a, day))


@bp.route("/<int:aid>/record", methods=("POST",))
@saves_for("admission")
@requires("nursing_io", "create")
def record(aid):
    from .ipd import CURRENT, get_admission
    db = get_db()
    a = get_admission(aid)
    f = request.form
    back = url_for("io.patient", aid=aid, date=f.get("chart_day") or None)
    direction = f.get("direction")
    category = (f.get("category") or "").strip()
    detail = (f.get("detail") or "").strip()[:80] or None
    note = (f.get("note") or "").strip()[:300] or None
    if a["status"] not in CURRENT:
        raise RuleError("The patient is not admitted.", back=back)
    if not a["arrived_at"]:
        raise RuleError("Mark the patient arrived in bed before charting intake and output.", back=back)
    if direction not in DIRECTIONS:
        raise RuleError("Choose intake or output.", back=back)
    if category not in lookups()[LIST[direction]]:
        raise RuleError(f"Choose the kind of {direction.lower()}.", back=back)
    if category == "Other" and not detail:
        raise RuleError("Other: describe it in Detail.", back=back)
    try:
        vol = float(f.get("volume_ml") or "")
    except ValueError:
        vol = None
    if vol is None or vol != vol or vol < 0 or vol > MAX_ML:
        raise RuleError(f"Enter the volume in mL (0 to {MAX_ML}).", back=back)
    try:
        at = datetime.combine(date.fromisoformat(f.get("measured_day") or ""),
                              time.fromisoformat((f.get("measured_time") or "").strip()[:5]))
    except ValueError:
        raise RuleError("Enter the date and time it was measured.", back=back)
    now_ = datetime.now()
    if at > now_ + timedelta(minutes=5):
        raise RuleError("The time measured is in the future.", back=back)
    if at < parse(a["arrived_at"]) - timedelta(minutes=5):
        raise RuleError("The time measured is before the patient arrived in bed.", back=back)
    xid = db.execute("""INSERT INTO io_entries (admission_id, measured_at, direction, category, detail, volume_ml, note,
                        recorded_by, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (aid, at.strftime(TS), direction, category, detail, round(vol, 1), note, g.user["id"],
                      now_.strftime(TS))).lastrowid
    audit("record", "io_entry", xid)
    db.commit()
    flash(f"{direction} {category} {vol:g} mL at {at:%H:%M} recorded.", "success")
    return redirect(url_for("io.patient", aid=aid, date=fluid_day(db, at).isoformat()))


@bp.route("/entry/<int:xid>/delete", methods=("POST",))
@requires("nursing_io", "delete")
def delete(xid):
    from .recycle import soft_delete
    db = get_db()
    x = db.execute("SELECT * FROM io_entries WHERE id = ? AND deleted = 0", (xid,)).fetchone()
    if x is None:
        abort(404)
    soft_delete(db, "io_entry", xid)
    db.commit()
    flash("Entry removed (entered in error). It can be restored from Master → Deleted Records.", "success")
    return redirect(url_for("io.patient", aid=x["admission_id"], date=fluid_day(db, parse(x["measured_at"])).isoformat()))


@bp.route("/<int:aid>/print")
@requires("nursing_io", "print")
def print_day(aid):
    from .ipd import get_admission, stay_days
    db = get_db()
    a = get_admission(aid)
    day = _day(db, request.args.get("date"))
    audit("print_io", "admission", aid)
    db.commit()
    return render_template("io/print.html", a=a, day=day, days=stay_days, printed_at=datetime.now().strftime(TS),
                           **_chart(db, a, day))


# ---------------- station: today's balance per patient ----------------
@bp.route("/")
@requires("nursing_io", "view")
def station():
    from .ipd import inpatients, stations
    from .nursing_shift import _station, assignments
    db = get_db()
    st = _station(db)
    day = fluid_day(db)
    rows = inpatients(db, "AND sn.id = ?", [st["id"]]) if st else []
    bal = balances(db, [r["id"] for r in rows], day)
    assigned = assignments(db, [r["id"] for r in rows])
    out = [{"a": r, "b": bal.get(r["id"]), "nurse": assigned.get(r["id"])} for r in rows]
    out.sort(key=lambda x: (x["nurse"] is None or x["nurse"]["nurse_id"] != g.user["id"], x["a"]["bed_no"] or ""))
    frm, to = bounds(db, day)
    return render_template("io/station.html", rows=out, station=st, stations=stations(db), day=day, frm=frm, to=to)
