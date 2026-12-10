"""Service Management → IVF Lab: the embryology laboratory's worklist and lab sheet per cycle. The steps, as an IVF
lab runs them:

  1. Sperm collection – the sample is received (fresh ejaculate, partner's frozen sample, surgical retrieval, or a donor
     vial thawed), analysed (volume, concentration, motility, morphology) and prepared (density gradient / swim-up),
     with the post-preparation count and motility.
  2. Egg collection (OPU) – in a procedure room, 34–36 h after the trigger; the embryologist finds the eggs in the
     follicular fluid and grades maturity (MII / MI / GV). Recorded with the cycle's retrieval rules (consents, billing).
  3. Insemination ("mixing") – conventional IVF (sperm added to the eggs) and / or ICSI (one sperm injected into each
     mature egg), from a prepared sperm sample; each inseminated egg becomes an embryo record.
  4. Fertilisation check (16–18 h, Day 1 2PN), culture and grading Day 3 / Day 5, freezing – on the cycle's embryology.
  5. Embryo transfer – in a procedure room; the embryologist loads the catheter, the doctor transfers.

Every step that moves gametes or embryos is double-witnessed: the embryologist doing it (the signed-in user) and a
second person named as witness, who must be someone else. The worklist shows what is due: egg collections (with the
due time from the trigger), sperm samples to prepare, eggs to inseminate, embryos in culture by day, and transfers."""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("ivflab", __name__, url_prefix="/service/ivf-lab")

SPERM_SOURCES = ["Fresh ejaculate", "Partner – frozen sample", "Surgical (TESA / PESA / TESE)", "Donor vial"]
PREP_METHODS = ["Density gradient", "Swim-up", "Wash only"]
OPU_HOURS = 36  # egg collection is due about 34–36 h after the trigger


def next_sample_no(db):
    prefix = f"SPM{date.today().year}"
    row = db.execute("SELECT sample_no FROM ivf_sperm_samples WHERE sample_no LIKE ? ORDER BY sample_no DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    return f"{prefix}{(int(row['sample_no'][len(prefix):]) + 1 if row else 1):06d}"


def staff(db):
    return db.execute("""SELECT id, full_name FROM users WHERE active = 1 AND username IS NOT NULL
                         ORDER BY full_name""").fetchall()


def witness(db, f):
    """The second person who witnessed the step (not the person doing it)."""
    wid = f.get("witness_id", type=int)
    w = db.execute("SELECT id, full_name FROM users WHERE id = ? AND active = 1", (wid,)).fetchone() if wid else None
    if w is None:
        raise RuleError("Choose the witness: a second person checks the patient's identity and labels at this step.")
    if w["id"] == g.user["id"]:
        raise RuleError("The witness must be someone other than the person doing the step.")
    return w["id"]


def room(f, required=True):
    from .fields import lookups
    r = f.get("room") or None
    if (required and not r) or (r and r not in lookups()["ivf_procedure_room"]):
        raise RuleError("Choose the procedure room.")
    return r


def _num(f, key, lo, hi, label, integer=False):
    raw = (f.get(key) or "").strip()
    if not raw:
        return None
    v = finite_float(raw)
    if v is None or not lo <= v <= hi or (integer and v != int(v)):
        raise RuleError(f"{label}: enter a number from {lo:g} to {hi:g}.")
    return int(v) if integer else round(v, 2)


def _when(f, key, label):
    try:
        at = datetime.fromisoformat((f.get(key) or "").strip())
    except ValueError:
        raise RuleError(f"Enter the {label} (date and time).")
    if at > datetime.now() + timedelta(minutes=5):
        raise RuleError(f"The {label} cannot be in the future.")
    return at.strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- worklist

@bp.route("/")
@requires("ivflab", "view")
def worklist():
    from .ivf_cycles import CYCLE_SQL, RETRIEVAL_TYPES
    db = get_db()
    now = datetime.now()
    types = ",".join(f"'{t}'" for t in RETRIEVAL_TYPES)
    sampled = "EXISTS (SELECT 1 FROM ivf_sperm_samples s WHERE s.cycle_id = c.id AND s.status != 'Discarded')"
    collections = []
    for c in db.execute(CYCLE_SQL + f""" WHERE c.status = 'Stimulation' AND c.cycle_type IN ({types})
                                        AND c.trigger_at IS NOT NULL ORDER BY c.trigger_at""").fetchall():
        due = datetime.fromisoformat(c["trigger_at"]) + timedelta(hours=OPU_HOURS)
        collections.append({"c": c, "due": due, "late": now > due + timedelta(hours=2)})
    sperm = db.execute(CYCLE_SQL + f""" WHERE NOT {sampled}
                       AND NOT EXISTS (SELECT 1 FROM ivf_embryos e WHERE e.cycle_id = c.id) AND (
                           (c.cycle_type IN ({types}) AND (c.status = 'Culture' OR (c.status = 'Stimulation' AND c.trigger_at IS NOT NULL)))
                           OR (c.cycle_type = 'IUI' AND c.status = 'Stimulation' AND c.trigger_at IS NOT NULL))
                       ORDER BY c.trigger_at""").fetchall()
    inseminate = db.execute(CYCLE_SQL + f""" WHERE c.status = 'Culture' AND c.cycle_type IN ({types}) AND c.oocytes > 0
                                AND NOT EXISTS (SELECT 1 FROM ivf_embryos e WHERE e.cycle_id = c.id) ORDER BY c.opu_at""").fetchall()
    culture = []
    for c in db.execute(CYCLE_SQL + """ WHERE c.status = 'Culture' AND EXISTS (SELECT 1 FROM ivf_embryos e
                                         WHERE e.current_cycle_id = c.id AND e.status = 'Culture') ORDER BY c.id""").fetchall():
        start = db.execute("""SELECT MIN(COALESCE(i.inseminated_at, e.thawed_at, e.created_at)) FROM ivf_embryos e
                              LEFT JOIN ivf_inseminations i ON i.id = e.insemination_id
                              WHERE e.current_cycle_id = ? AND e.status = 'Culture'""", (c["id"],)).fetchone()[0]
        n = db.execute("SELECT COUNT(*) FROM ivf_embryos WHERE current_cycle_id = ? AND status = 'Culture'",
                       (c["id"],)).fetchone()[0]
        day = (now.date() - date.fromisoformat(start[:10])).days if start else 0
        culture.append({"c": c, "day": day, "n": n, "thawed": c["cycle_type"] == "FET"})
    return render_template("ivf/lab_worklist.html", collections=collections, sperm=sperm, inseminate=inseminate,
                           culture=culture, now=now, today_bookings=bookings(db, day=now.date().isoformat()))


# ---------------------------------------------------------------- lab sheet

@bp.route("/<int:cid>")
@requires("ivflab", "view")
def sheet(cid):
    from .fields import lookups
    from .ivf_cycles import embryos, get_cycle, RETRIEVAL_TYPES
    from .ivf_donors import frozen_samples
    db = get_db()
    c = get_cycle(cid)
    samples = db.execute("""SELECT s.*, u.full_name AS embryologist, w.full_name AS witness, v.label AS vial
                            FROM ivf_sperm_samples s LEFT JOIN users u ON u.id = s.embryologist_id
                            LEFT JOIN users w ON w.id = s.witness_id LEFT JOIN ivf_donor_samples v ON v.id = s.donor_sample_id
                            WHERE s.cycle_id = ? ORDER BY s.id""", (cid,)).fetchall()
    insems = db.execute("""SELECT i.*, u.full_name AS embryologist, w.full_name AS witness, s.sample_no
                           FROM ivf_inseminations i LEFT JOIN users u ON u.id = i.embryologist_id
                           LEFT JOIN users w ON w.id = i.witness_id LEFT JOIN ivf_sperm_samples s ON s.id = i.sperm_sample_id
                           WHERE i.cycle_id = ? ORDER BY i.id""", (cid,)).fetchall()
    people = {r["id"]: r["full_name"] for r in staff(db)}
    return render_template(
        "ivf/lab_sheet.html", c=c, samples=samples, insems=insems, embryos=embryos(db, cid), staff=staff(db),
        people=people, rooms=lookups()["ivf_procedure_room"], sources=SPERM_SOURCES, methods=PREP_METHODS,
        bookings=bookings(db, cycle_id=cid), kinds=[k for k, t in BOOKING_KINDS.items() if c["cycle_type"] in t],
        opu_room=booked_room(db, cid, "Egg collection"),
        et_room=booked_room(db, cid, "IUI" if c["cycle_type"] == "IUI" else "Embryo transfer"),
        retrieval=c["cycle_type"] in RETRIEVAL_TYPES, vials=frozen_samples(db, c["sperm_donor_id"]) if c["sperm_donor_id"] else [],
        now=datetime.now().strftime("%Y-%m-%dT%H:%M"),
        opu_due=(datetime.fromisoformat(c["trigger_at"]) + timedelta(hours=OPU_HOURS)) if c["trigger_at"] else None)


def _cycle(cid):
    from .ivf_cycles import get_cycle
    return get_cycle(cid)


def _done(cid, msg, anchor=""):
    flash(msg, "success")
    return redirect(url_for("ivflab.sheet", cid=cid) + anchor)


@bp.route("/<int:cid>/sperm", methods=("POST",))
@requires("ivflab", "edit")
def sperm(cid):
    db = get_db()
    c = _cycle(cid)
    if c["status"] in ("Completed", "Cancelled", "Transferred") or c["cycle_type"] == "FET":
        raise RuleError(f"{c['cycle_no']} needs no sperm sample now.")
    f = request.form
    source = f.get("source", "")
    if source not in SPERM_SOURCES:
        raise RuleError("Choose where the sample comes from.")
    vial = None
    if c["sperm_donor_id"] and source != "Donor vial":
        raise RuleError(f"This cycle uses donor sperm ({c['sperm_donor_code']}): thaw a donor vial.")
    if source == "Donor vial":
        if not c["sperm_donor_id"]:
            raise RuleError("Choose the sperm donor on the cycle before thawing a donor vial.")
        if c["sperm_sample_id"]:
            vial = c["sperm_sample_id"]
        else:
            from .ivf_donors import use_sample
            vial = use_sample(db, c, f.get("donor_sample_id", type=int))
            db.execute("UPDATE ivf_cycles SET sperm_sample_id = ? WHERE id = ?", (vial, cid))
    method = f.get("prep_method") or None
    if method and method not in PREP_METHODS:
        raise RuleError("Choose the preparation method.")
    cols = {"cycle_id": cid, "sample_no": next_sample_no(db), "source": source, "donor_sample_id": vial,
            "collected_at": _when(f, "collected_at", "collection time"),
            "abstinence_days": _num(f, "abstinence_days", 0, 30, "Abstinence days", integer=True),
            "volume_ml": _num(f, "volume_ml", 0, 20, "Volume"), "conc_m": _num(f, "conc_m", 0, 500, "Concentration"),
            "motility_pre": _num(f, "motility_pre", 0, 100, "Motility"),
            "morphology_pct": _num(f, "morphology_pct", 0, 100, "Normal forms"),
            "prep_method": method, "conc_post": _num(f, "conc_post", 0, 500, "Post-preparation concentration"),
            "motility_post": _num(f, "motility_post", 0, 100, "Post-preparation motility"),
            "notes": f.get("notes", "").strip()[:300] or None, "embryologist_id": g.user["id"], "witness_id": witness(db, f)}
    sid = db.execute(f"INSERT INTO ivf_sperm_samples ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values())).lastrowid
    audit("create", "ivf_sperm_sample", sid)
    db.commit()
    return _done(cid, f"Sperm sample {cols['sample_no']} recorded" + (" and prepared." if method else "."), "#sperm")


@bp.route("/<int:cid>/collection", methods=("POST",))
@requires("ivflab", "edit")
def collection(cid):
    """Egg collection in a procedure room: the cycle's retrieval, with room, embryologist and witness."""
    from .ivf_cycles import record_retrieval
    db = get_db()
    c = _cycle(cid)
    f = request.form
    msg = record_retrieval(db, c, f, opu_room=room(f), opu_embryologist_id=g.user["id"], opu_witness_id=witness(db, f))
    close_booking(db, cid, "Egg collection")
    db.commit()
    return _done(cid, msg, "#insemination")


@bp.route("/<int:cid>/insemination", methods=("POST",))
@requires("ivflab", "edit")
def insemination(cid):
    from .ivf_cycles import make_embryos, RETRIEVAL_TYPES
    db = get_db()
    c = _cycle(cid)
    if c["cycle_type"] not in RETRIEVAL_TYPES or c["status"] != "Culture":
        raise RuleError("Eggs are inseminated after the egg collection.")
    f = request.form
    s = db.execute("SELECT * FROM ivf_sperm_samples WHERE id = ? AND cycle_id = ? AND status != 'Discarded'",
                   (f.get("sperm_sample_id", type=int), cid)).fetchone()
    if s is None:
        raise RuleError("Choose the prepared sperm sample used.")
    n_ivf = _num(f, "ivf_count", 0, 60, "Eggs for IVF", integer=True) or 0
    n_icsi = _num(f, "icsi_count", 0, 60, "Eggs for ICSI", integer=True) or 0
    if not n_ivf and not n_icsi:
        raise RuleError("Enter how many eggs were inseminated by IVF and / or ICSI.")
    at = _when(f, "inseminated_at", "insemination time")
    if c["opu_at"] and at < c["opu_at"]:
        raise RuleError("Insemination cannot be before the egg collection.")
    iid = db.execute("""INSERT INTO ivf_inseminations (cycle_id, inseminated_at, ivf_count, icsi_count, sperm_sample_id,
                                                      embryologist_id, witness_id, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                     (cid, at, n_ivf, n_icsi, s["id"], g.user["id"], witness(db, f),
                      f.get("notes", "").strip()[:300] or None)).lastrowid
    if n_ivf:
        make_embryos(db, c, n_ivf, "IVF", insemination_id=iid)
    if n_icsi:
        make_embryos(db, c, n_icsi, "ICSI", insemination_id=iid)
    db.execute("UPDATE ivf_sperm_samples SET status = 'Used' WHERE id = ?", (s["id"],))
    audit("insemination", "ivf_cycle", cid)
    db.commit()
    check = (datetime.fromisoformat(at) + timedelta(hours=17)).strftime("%d %b %H:%M")
    return _done(cid, f"{n_ivf + n_icsi} egg(s) inseminated ({n_ivf} IVF, {n_icsi} ICSI). Fertilisation check due "
                      f"about {check} (Day 1, 2PN).", "#embryos")


@bp.route("/<int:cid>/transfer", methods=("POST",))
@requires("ivflab", "edit")
def transfer(cid):
    """Embryo transfer / IUI in a procedure room: the embryologist loads the catheter, a witness checks."""
    from .ivf_cycles import record_transfer
    db = get_db()
    c = _cycle(cid)
    f = request.form
    msg = record_transfer(db, c, f, et_room=room(f), et_embryologist_id=g.user["id"], et_witness_id=witness(db, f))
    close_booking(db, cid, "IUI" if c["cycle_type"] == "IUI" else "Embryo transfer")
    db.commit()
    return _done(cid, msg, "#transfer")


# ---------------------------------------------------------------- procedure-room bookings

BOOKING_KINDS = {"Egg collection": ("IVF", "ICSI", "IVF + ICSI"), "Embryo transfer": ("IVF", "ICSI", "IVF + ICSI", "FET"),
                 "IUI": ("IUI",)}


def bookings(db, cycle_id=None, day=None, status=None):
    where, params = [], []
    if cycle_id:
        where.append("b.cycle_id = ?")
        params.append(cycle_id)
    if day:
        where.append("date(b.start_at) = ?")
        params.append(day)
    if status:
        where.append("b.status = ?")
        params.append(status)
    return db.execute(f"""SELECT b.*, c.cycle_no, c.cycle_type, f.full_name AS female_name, f.mrn AS female_mrn,
                                 u.full_name AS booked_by
                          FROM ivf_room_bookings b JOIN ivf_cycles c ON c.id = b.cycle_id
                          JOIN patients f ON f.id = c.female_id LEFT JOIN users u ON u.id = b.created_by
                          {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY b.start_at, b.room""", params).fetchall()


def booked_room(db, cycle_id, kind):
    """The room of the cycle's open booking for this step (to prefill the form), or None."""
    r = db.execute("""SELECT room FROM ivf_room_bookings WHERE cycle_id = ? AND kind = ? AND status = 'Booked'
                      ORDER BY start_at LIMIT 1""", (cycle_id, kind)).fetchone()
    return r["room"] if r else None


def close_booking(db, cycle_id, kind):
    """The step was recorded: its booking is done."""
    db.execute("UPDATE ivf_room_bookings SET status = 'Done' WHERE cycle_id = ? AND kind = ? AND status = 'Booked'",
               (cycle_id, kind))


@bp.route("/<int:cid>/book", methods=("POST",))
@requires("ivflab", "edit")
def book(cid):
    db = get_db()
    c = _cycle(cid)
    f = request.form
    kind = f.get("kind", "")
    if kind not in BOOKING_KINDS or c["cycle_type"] not in BOOKING_KINDS[kind]:
        raise RuleError(f"Choose a procedure this {c['cycle_type']} cycle needs.")
    if c["status"] in ("Completed", "Cancelled", "Transferred"):
        raise RuleError(f"{c['cycle_no']} is {c['status'].lower()}: nothing to book.")
    r = room(f)
    try:
        start = datetime.fromisoformat((f.get("start_at") or "").strip())
    except ValueError:
        raise RuleError("Enter the date and time of the procedure.")
    if start.date() < date.today():
        raise RuleError("The booking cannot be in the past.")
    minutes = f.get("minutes", type=int)
    if not minutes or not 10 <= minutes <= 240:
        raise RuleError("Duration: 10 to 240 minutes.")
    end = start + timedelta(minutes=minutes)
    s, e = start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")
    clash = db.execute("""SELECT b.*, c.cycle_no FROM ivf_room_bookings b JOIN ivf_cycles c ON c.id = b.cycle_id
                          WHERE b.room = ? AND b.status = 'Booked' AND b.start_at < ? AND b.end_at > ?""",
                       (r, e, s)).fetchone()
    if clash:
        raise RuleError(f"{r} is booked {clash['start_at'][11:16]}–{clash['end_at'][11:16]} ({clash['kind']}, "
                        f"{clash['cycle_no']}): choose another time or room.")
    if db.execute("SELECT 1 FROM ivf_room_bookings WHERE cycle_id = ? AND kind = ? AND status = 'Booked'",
                  (cid, kind)).fetchone():
        raise RuleError(f"{kind} is already booked for this cycle: cancel that booking first.")
    bid = db.execute("""INSERT INTO ivf_room_bookings (cycle_id, room, kind, start_at, end_at, notes, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (cid, r, kind, s, e, f.get("notes", "").strip()[:200] or None, g.user["id"])).lastrowid
    audit("book", "ivf_room_booking", bid)
    db.commit()
    return _done(cid, f"{kind} booked in {r}, {start.strftime('%d %b %H:%M')}–{end.strftime('%H:%M')}.", "#bookings")


@bp.route("/booking/<int:bid>/cancel", methods=("POST",))
@requires("ivflab", "edit")
def cancel_booking(bid):
    db = get_db()
    b = db.execute("SELECT * FROM ivf_room_bookings WHERE id = ?", (bid,)).fetchone()
    if b is None:
        abort(404)
    if b["status"] != "Booked":
        raise RuleError("Only an open booking can be cancelled.")
    reason = request.form.get("reason", "").strip()[:200]
    if not reason:
        raise RuleError("Give the reason for cancelling the booking.")
    db.execute("UPDATE ivf_room_bookings SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, bid))
    audit("cancel", "ivf_room_booking", bid)
    db.commit()
    return _done(b["cycle_id"], "Booking cancelled.", "#bookings")


@bp.route("/rooms")
@requires("ivflab", "view")
def rooms():
    """Procedure-room schedule for a day: each room's bookings."""
    from .fields import lookups
    db = get_db()
    day = request.args.get("date") or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    rows = bookings(db, day=day)
    by_room = {r: [b for b in rows if b["room"] == r] for r in lookups()["ivf_procedure_room"]}
    for b in rows:  # a room taken off the list still shows its bookings
        by_room.setdefault(b["room"], [x for x in rows if x["room"] == b["room"]])
    return render_template("ivf/lab_rooms.html", day=day, by_room=by_room)
