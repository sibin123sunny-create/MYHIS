"""IVF Management → Treatment Cycles and Embryology. A treatment cycle belongs to a linked couple (`ivf.py`) and runs

  Planned → Stimulation (monitoring scans, trigger) → Culture (egg retrieval / thaw; embryos graded Day 1 / 3 / 5)
          → Transferred (embryo transfer; IUI: insemination) → Completed (pregnancy test and scan outcome)

with Cancelled before retrieval and *Close without transfer* (freeze-all, no embryos, poor response) afterwards.
Cycle types: IVF, ICSI, IVF + ICSI (egg retrieval and embryos), FET (frozen embryo transfer: thaws the couple's frozen
embryos), IUI (no embryos). One open cycle per couple.

Embryos (`ivf_embryos`) are numbered per cycle (IVF2026000001-E3). The embryologist (menu `ivf_embryology`) adds them
after retrieval (at most the eggs retrieved, the mature MII eggs for ICSI), grades them, and ends each one as
Transferred, Frozen (device label, tank, canister, position: the Cryo Storage list), Discarded (reason) or Arrested.
A frozen embryo stays with the couple: an FET cycle thaws it (`current_cycle_id` = the FET cycle) and it is graded
and transferred there. A cycle can only finish when none of its embryos is still in culture."""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, require, requires

bp = Blueprint("ivfcycle", __name__, url_prefix="/ivf/cycles")
lab = Blueprint("embryology", __name__, url_prefix="/ivf/embryology")

CYCLE_TYPES = ["IVF", "ICSI", "IVF + ICSI", "FET", "IUI"]
RETRIEVAL_TYPES = ("IVF", "ICSI", "IVF + ICSI")
OPEN = ("Planned", "Stimulation", "Culture", "Transferred")
STATUS_LABEL = {"Planned": "Planned", "Stimulation": "Stimulation", "Culture": "Embryo culture",
                "Transferred": "Transferred – awaiting outcome", "Completed": "Completed", "Cancelled": "Cancelled"}
SPERM_SOURCES = ["Partner – fresh", "Partner – frozen", "Partner – surgical (TESA / PESA)", "Donor"]
DIFFICULTY = ["Easy", "Moderate", "Difficult"]
DAY1 = ["2PN", "1PN", "3PN", "0PN", "Not checked"]
END_STATES = {"Frozen": "Freeze", "Discarded": "Discard", "Arrested": "Arrested"}


def next_cycle_no(db):
    prefix = f"IVF{date.today().year}"
    row = db.execute("SELECT cycle_no FROM ivf_cycles WHERE cycle_no LIKE ? ORDER BY cycle_no DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    return f"{prefix}{(int(row['cycle_no'][len(prefix):]) + 1 if row else 1):06d}"


CYCLE_SQL = """SELECT c.*, cp.couple_no, cp.status AS couple_status, f.full_name AS female_name, f.mrn AS female_mrn,
                      f.date_of_birth AS female_dob, m.full_name AS male_name, m.mrn AS male_mrn,
                      m.date_of_birth AS male_dob, d.full_name AS doctor_name, od.full_name AS opu_doctor_name,
                      ed.full_name AS et_doctor_name, u.full_name AS created_by_name,
                      egg.donor_code AS egg_donor_code, spd.donor_code AS sperm_donor_code, vs.label AS sperm_sample_label
               FROM ivf_cycles c JOIN ivf_couples cp ON cp.id = c.couple_id
               JOIN patients f ON f.id = c.female_id JOIN patients m ON m.id = c.male_id
               JOIN doctors d ON d.id = c.doctor_id LEFT JOIN doctors od ON od.id = c.opu_doctor_id
               LEFT JOIN doctors ed ON ed.id = c.et_doctor_id LEFT JOIN users u ON u.id = c.created_by
               LEFT JOIN ivf_donors egg ON egg.id = c.egg_donor_id LEFT JOIN ivf_donors spd ON spd.id = c.sperm_donor_id
               LEFT JOIN ivf_donor_samples vs ON vs.id = c.sperm_sample_id"""


def get_cycle(cid):
    c = get_db().execute(CYCLE_SQL + " WHERE c.id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


def open_cycle(db, couple_id):
    return db.execute(f"SELECT * FROM ivf_cycles WHERE couple_id = ? AND status IN ({','.join('?' * len(OPEN))})",
                      (couple_id, *OPEN)).fetchone()


def couple_cycles(db, couple_id):
    """Jinja (couple page): the couple's cycles, newest first."""
    return db.execute("""SELECT c.*, d.full_name AS doctor_name,
                                (SELECT COUNT(*) FROM ivf_embryos e WHERE e.cycle_id = c.id) AS embryos
                         FROM ivf_cycles c JOIN doctors d ON d.id = c.doctor_id
                         WHERE c.couple_id = ? ORDER BY c.id DESC""", (couple_id,)).fetchall()


def embryos(db, cid):
    """The cycle's embryos: made in it or thawed into it (FET)."""
    return db.execute("""SELECT e.*, c.cycle_no, u.full_name AS updated_by_name, fw.full_name AS frozen_witness,
                                fb.full_name AS frozen_by_name, tw.full_name AS thaw_witness
                         FROM ivf_embryos e
                         JOIN ivf_cycles c ON c.id = e.cycle_id LEFT JOIN users u ON u.id = e.updated_by
                         LEFT JOIN users fw ON fw.id = e.frozen_witness_id LEFT JOIN users fb ON fb.id = e.frozen_by
                         LEFT JOIN users tw ON tw.id = e.thaw_witness_id
                         WHERE e.cycle_id = ? OR e.current_cycle_id = ?
                         ORDER BY e.cycle_id = ? DESC, e.cycle_id, e.embryo_no""", (cid, cid, cid)).fetchall()


def in_culture(db, cid):
    return db.execute("SELECT COUNT(*) FROM ivf_embryos WHERE current_cycle_id = ? AND status = 'Culture'",
                      (cid,)).fetchone()[0]


def follicles(text):
    """'18, 16,14' → [18.0, 16.0, 14.0]; raises ValueError for anything else."""
    out = []
    for part in (text or "").replace(";", ",").split(","):
        part = part.strip()
        if part:
            v = float(part)
            if not 0 < v <= 50:
                raise ValueError(part)
            out.append(v)
    return out


def scan_rows(db, cid):
    rows = []
    for s in db.execute("""SELECT s.*, u.full_name AS by_name FROM ivf_scans s LEFT JOIN users u ON u.id = s.recorded_by
                           WHERE s.cycle_id = ? AND s.deleted = 0 ORDER BY s.scan_date, s.id""", (cid,)):
        sizes = follicles(s["follicles_right"]) + follicles(s["follicles_left"])
        rows.append({**dict(s), "count": len(sizes), "lead": max(sizes) if sizes else None,
                     "mature": sum(1 for x in sizes if x >= 17)})
    return rows


def _num(f, key, lo=0, hi=None, integer=False, label=None):
    """Optional number from the form; RuleError when out of range."""
    raw = (f.get(key) or "").strip()
    if not raw:
        return None
    v = finite_float(raw)
    if v is None or v < lo or (hi is not None and v > hi) or (integer and v != int(v)):
        raise RuleError(f"{label or key}: enter a {'whole ' if integer else ''}number"
                        f"{f' from {lo:g} to {hi:g}' if hi is not None else f' of {lo:g} or more'}.")
    return int(v) if integer else round(v, 2)


def _day(f, key, label, required=False, future_ok=False):
    raw = (f.get(key) or "").strip()
    if not raw:
        if required:
            raise RuleError(f"Enter the {label}.")
        return None
    try:
        d = date.fromisoformat(raw[:10])
    except ValueError:
        raise RuleError(f"Enter a valid {label}.")
    if not future_ok and d > date.today():
        raise RuleError(f"The {label} cannot be in the future.")
    return raw[:10]


def _when(f, key, label):
    """Date-time from a datetime-local input; required, not in the future."""
    raw = (f.get(key) or "").strip()
    try:
        at = datetime.fromisoformat(raw)
    except ValueError:
        raise RuleError(f"Enter the {label} (date and time).")
    if at > datetime.now():
        raise RuleError(f"The {label} cannot be in the future.")
    return at.strftime("%Y-%m-%d %H:%M:%S")


def _doctor(db, did, label="doctor"):
    d = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (did,)).fetchone() if did else None
    if d is None:
        raise RuleError(f"Choose the {label}.")
    return d["id"]


def _touch(db, cid, **cols):
    cols.update(updated_by=g.user["id"])
    db.execute(f"""UPDATE ivf_cycles SET {', '.join(k + ' = ?' for k in cols)}, updated_at = datetime('now', 'localtime')
                   WHERE id = ?""", [*cols.values(), cid])


def _need(c, *statuses, what):
    if c["status"] not in statuses:
        raise RuleError(f"{c['cycle_no']} is {STATUS_LABEL[c['status']].lower()}: {what}.",
                        back=url_for("ivfcycle.view", cid=c["id"]))


def _done(cid, msg, anchor=""):
    flash(msg, "success")
    return redirect(url_for("ivfcycle.view", cid=cid) + anchor)


def doctors(db):
    return db.execute("SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall()


def _charge(db, cid):
    """Post the package charges the step made due; the text to add to the message."""
    from .ivf_billing import post_due
    amount = post_due(db, cid)
    return f" {amount:.2f} charged on the IVF bill." if amount else ""


# ---------------------------------------------------------------- cycles

@bp.route("/")
@requires("ivf_cycles", "view")
def index():
    db = get_db()
    status = request.args.get("status", "open")
    q = request.args.get("q", "").strip()
    where, params = [], []
    if status == "open":
        where.append(f"c.status IN ({','.join('?' * len(OPEN))})")
        params += OPEN
    elif status in STATUS_LABEL:
        where.append("c.status = ?")
        params.append(status)
    if q:
        where.append("(c.cycle_no LIKE ? OR cp.couple_no LIKE ? OR f.full_name LIKE ? OR m.full_name LIKE ? "
                     "OR f.mrn LIKE ? OR m.mrn LIKE ?)")
        params += [f"%{q}%"] * 6
    rows = db.execute(CYCLE_SQL + (" WHERE " + " AND ".join(where) if where else "") +
                      " ORDER BY c.id DESC LIMIT 300", params).fetchall()
    return render_template("ivf/cycles.html", rows=rows, status=status, q=q, labels=STATUS_LABEL)


@bp.route("/new", methods=("GET", "POST"))
@requires("ivf_cycles", "create")
def create():
    from .fields import lookups
    from .ivf import get_couple
    db = get_db()
    couple = get_couple(request.values.get("couple_id", type=int) or 0)
    f = request.form
    if request.method == "POST":
        if couple["status"] != "Active":
            raise RuleError(f"Couple {couple['couple_no']} is unlinked: link the couple again to start a cycle.")
        other = open_cycle(db, couple["id"])
        if other:
            raise RuleError(f"Couple {couple['couple_no']} already has an open cycle ({other['cycle_no']}): complete or "
                            "cancel it first.", back=url_for("ivfcycle.view", cid=other["id"]))
        ctype = f.get("cycle_type", "")
        if ctype not in CYCLE_TYPES:
            raise RuleError("Choose the cycle type.")
        if ctype == "FET" and not db.execute("SELECT 1 FROM ivf_embryos WHERE couple_id = ? AND status = 'Frozen'",
                                             (couple["id"],)).fetchone():
            raise RuleError(f"Couple {couple['couple_no']} has no frozen embryos for a frozen embryo transfer.")
        protocol = f.get("protocol") or None
        if protocol and protocol not in lookups()["ivf_protocol"]:
            raise RuleError("Choose a valid protocol.")
        cols = {"cycle_no": next_cycle_no(db), "couple_id": couple["id"], "female_id": couple["female_id"],
                "male_id": couple["male_id"], "doctor_id": _doctor(db, f.get("doctor_id", type=int)),
                "cycle_type": ctype, "protocol": protocol, "lmp_date": _day(f, "lmp_date", "LMP date"),
                "start_date": _day(f, "start_date", "start date", future_ok=True),
                "plan_notes": f.get("plan_notes", "").strip()[:1000] or None, "created_by": g.user["id"]}
        cols.update(donor_choice(db, f, ctype))
        from .ivf_billing import read_payer
        cols.update(read_payer(db, {"female_id": couple["female_id"]}, f))
        cid = db.execute(f"INSERT INTO ivf_cycles ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
        audit("create", "ivf_cycle", cid)
        charged = 0
        if f.get("package_id", type=int):
            from .ivf_billing import set_package
            charged = set_package(db, get_cycle(cid), f.get("package_id", type=int))
        db.commit()
        return _done(cid, f"Cycle {cols['cycle_no']} ({ctype}) started for couple {couple['couple_no']}." +
                     (f" {charged:.2f} charged on the IVF bill." if charged else ""))
    frozen = db.execute("SELECT COUNT(*) FROM ivf_embryos WHERE couple_id = ? AND status = 'Frozen'",
                        (couple["id"],)).fetchone()[0]
    from .ivf_billing import packages, default_payer
    from .ivf_donors import eligible
    from .encounters import patient_insurance
    return render_template("ivf/cycle_new.html", couple=couple, doctors=doctors(db), types=CYCLE_TYPES,
                           payer=default_payer(db, couple["female_id"]), payers=lookups()["payer_type"],
                           insurances=patient_insurance(db, couple["female_id"]),
                           packages=packages(db), egg_donors=eligible(db, "Oocyte"), sperm_donors=eligible(db, "Sperm"),
                           protocols=lookups()["ivf_protocol"], frozen=frozen, other=open_cycle(db, couple["id"]))


@bp.route("/<int:cid>")
@requires("ivf_cycles", "view")
def view(cid):
    from .fields import lookups
    db = get_db()
    c = get_cycle(cid)
    frozen = db.execute("""SELECT e.*, x.cycle_no FROM ivf_embryos e JOIN ivf_cycles x ON x.id = e.cycle_id
                           WHERE e.couple_id = ? AND e.status = 'Frozen' ORDER BY e.frozen_at, e.id""",
                        (c["couple_id"],)).fetchall() if c["cycle_type"] == "FET" else []
    from .ivf_billing import billing_summary, packages
    from .ivf_donors import eligible, frozen_samples, traits
    from .ivf_consents import consent_panel, cycle_kinds, SIGNERS
    donor = lambda did: db.execute("SELECT * FROM ivf_donors WHERE id = ?", (did,)).fetchone() if did else None
    return render_template("ivf/cycle.html", c=c, scans=scan_rows(db, cid), embryos=embryos(db, cid),
                           egg_traits=traits(donor(c["egg_donor_id"])), sperm_traits=traits(donor(c["sperm_donor_id"])),
                           egg_donors=eligible(db, "Oocyte"), sperm_donors=eligible(db, "Sperm"),
                           vials=frozen_samples(db, c["sperm_donor_id"]) if c["sperm_donor_id"] else [],
                           billing=billing_summary(db, c), packages=packages(db, c["cycle_type"]),
                           payers=lookups()["payer_type"], insurances=_insurances(db, c["female_id"]),
                           consent_rows=consent_panel(db, cycle_kinds(c), cycle_id=cid), signer_names=SIGNERS,
                           culture=in_culture(db, cid), frozen=frozen, doctors=doctors(db), labels=STATUS_LABEL,
                           protocols=lookups()["ivf_protocol"], retrieval=c["cycle_type"] in RETRIEVAL_TYPES,
                           sperm_sources=SPERM_SOURCES, difficulty=DIFFICULTY, day1=DAY1, types=CYCLE_TYPES,
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"), staff=_staff(db))


def _insurances(db, pid):
    from .encounters import patient_insurance
    return patient_insurance(db, pid)


def _staff(db):
    from .ivf_lab import staff
    return staff(db)


@bp.route("/<int:cid>/plan", methods=("POST",))
@requires("ivf_cycles", "edit")
def plan(cid):
    from .fields import lookups
    db = get_db()
    c = get_cycle(cid)
    _need(c, *OPEN, what="the plan can no longer be changed")
    f = request.form
    protocol = f.get("protocol") or None
    if protocol and protocol not in lookups()["ivf_protocol"]:
        raise RuleError("Choose a valid protocol.")
    _touch(db, cid, doctor_id=_doctor(db, f.get("doctor_id", type=int)), protocol=protocol,
           lmp_date=_day(f, "lmp_date", "LMP date"), start_date=_day(f, "start_date", "start date", future_ok=True),
           plan_notes=f.get("plan_notes", "").strip()[:1000] or None)
    audit("plan", "ivf_cycle", cid)
    db.commit()
    return _done(cid, "Cycle plan saved.")


def donor_choice(db, f, ctype, current=None):
    """egg_donor_id / sperm_donor_id from the form, checked (eligible, screening valid, under the use limit, vials).
    A donor already on the cycle is not checked again."""
    from .ivf_donors import usable_problem
    out = {}
    for key, kind, field in (("egg_donor_id", "Oocyte", "egg_donor_id"), ("sperm_donor_id", "Sperm", "sperm_donor_id")):
        did = f.get(field, type=int) or None
        if did and ctype == "FET":
            raise RuleError("An FET cycle uses embryos already made: donors are recorded on the cycle that made them.")
        if did and kind == "Oocyte" and ctype == "IUI":
            raise RuleError("An IUI cycle has no egg donor.")
        if did and did != (current[key] if current else None):
            problem = usable_problem(db, db.execute("SELECT * FROM ivf_donors WHERE id = ?", (did,)).fetchone(), kind)
            if problem:
                raise RuleError(problem)
        out[key] = did
    return out


@bp.route("/<int:cid>/donors", methods=("POST",))
@requires("ivf_cycles", "edit")
def donors(cid):
    """Choose or change the egg / sperm donor before the retrieval (IUI: the insemination)."""
    db = get_db()
    c = get_cycle(cid)
    _need(c, "Planned", "Stimulation", what="donors are chosen before the retrieval / insemination")
    _touch(db, cid, **donor_choice(db, request.form, c["cycle_type"], current=c))
    audit("donors", "ivf_cycle", cid)
    db.commit()
    return _done(cid, "Donors saved.", "#donors")


@bp.route("/<int:cid>/payer", methods=("POST",))
@requires("ivf_cycles", "edit")
def payer(cid):
    """Change who pays the IVF bill while nothing is charged yet (posted charges keep their prices)."""
    from .ivf_billing import read_payer
    db = get_db()
    c = get_cycle(cid)
    _need(c, *OPEN, what="its payer can no longer be changed")
    if db.execute("SELECT 1 FROM ivf_charges WHERE cycle_id = ?", (cid,)).fetchone():
        raise RuleError("Charges are already on the IVF bill: cancel that bill (Front Office → Billing) before changing "
                        "the payer.")
    _touch(db, cid, **read_payer(db, c, request.form))
    audit("payer", "ivf_cycle", cid)
    db.commit()
    return _done(cid, "Payer saved.", "#billing")


@bp.route("/<int:cid>/package", methods=("POST",))
@requires("ivf_cycles", "edit")
def package(cid):
    """Put a billing package on the cycle, or change it while nothing is charged."""
    from .ivf_billing import set_package
    db = get_db()
    c = get_cycle(cid)
    _need(c, *OPEN, what="its package can no longer be changed")
    charged = set_package(db, c, request.form.get("package_id", type=int))
    audit("package", "ivf_cycle", cid)
    db.commit()
    return _done(cid, "Package saved." + (f" {charged:.2f} charged on the IVF bill." if charged else ""), "#billing")


@bp.route("/<int:cid>/scan", methods=("POST",))
@requires("ivf_cycles", "edit")
def add_scan(cid):
    db = get_db()
    c = get_cycle(cid)
    _need(c, "Planned", "Stimulation", what="monitoring is recorded before retrieval / transfer")
    f = request.form
    day = _day(f, "scan_date", "scan date", required=True)
    try:
        right, left = follicles(f.get("follicles_right")), follicles(f.get("follicles_left"))
    except ValueError:
        raise RuleError("Follicles: enter the sizes in mm separated by commas (e.g. 18, 16, 14).")
    stim_day = _num(f, "stim_day", 1, 60, integer=True, label="Stimulation day")
    if stim_day is None and c["start_date"] and day >= c["start_date"]:
        stim_day = (date.fromisoformat(day) - date.fromisoformat(c["start_date"])).days + 1
    cols = {"cycle_id": cid, "scan_date": day, "stim_day": stim_day,
            "e2": _num(f, "e2", 0, 20000, label="E2"), "lh": _num(f, "lh", 0, 500, label="LH"),
            "p4": _num(f, "p4", 0, 100, label="P4"),
            "endometrium_mm": _num(f, "endometrium_mm", 0, 30, label="Endometrium"),
            "follicles_right": ", ".join(f"{x:g}" for x in right) or None,
            "follicles_left": ", ".join(f"{x:g}" for x in left) or None,
            "medication": f.get("medication", "").strip()[:300] or None,
            "notes": f.get("notes", "").strip()[:500] or None, "recorded_by": g.user["id"]}
    sid = db.execute(f"INSERT INTO ivf_scans ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     list(cols.values())).lastrowid
    if c["status"] == "Planned":
        _touch(db, cid, status="Stimulation")
    audit("create", "ivf_scan", sid)
    db.commit()
    return _done(cid, "Monitoring visit recorded.", "#monitoring")


@bp.route("/<int:cid>/scan/<int:sid>/delete", methods=("POST",))
@requires("ivf_cycles", "edit")
def delete_scan(cid, sid):
    db = get_db()
    c = get_cycle(cid)
    _need(c, "Planned", "Stimulation", what="monitoring can only be removed before retrieval / transfer")
    n = db.execute("""UPDATE ivf_scans SET deleted = 1, deleted_by = ?, deleted_at = datetime('now', 'localtime')
                      WHERE id = ? AND cycle_id = ? AND deleted = 0""", (g.user["id"], sid, cid)).rowcount
    if not n:
        abort(404)
    audit("delete", "ivf_scan", sid)
    db.commit()
    return _done(cid, "Monitoring visit removed (entered in error).", "#monitoring")


@bp.route("/<int:cid>/trigger", methods=("POST",))
@requires("ivf_cycles", "edit")
def trigger(cid):
    db = get_db()
    c = get_cycle(cid)
    _need(c, "Stimulation", what="the trigger is recorded during stimulation (record a monitoring visit first)")
    if c["cycle_type"] == "FET":
        raise RuleError("A frozen embryo transfer has no trigger injection.")
    drug = request.form.get("trigger_drug", "").strip()[:100]
    if not drug:
        raise RuleError("Enter the trigger drug and dose (e.g. hCG 10,000 IU or GnRH agonist).")
    _touch(db, cid, trigger_at=_when(request.form, "trigger_at", "trigger time"), trigger_drug=drug)
    audit("trigger", "ivf_cycle", cid)
    db.commit()
    return _done(cid, "Trigger recorded.", "#monitoring")


@bp.route("/<int:cid>/retrieval", methods=("POST",))
@requires("ivf_cycles", "edit")
def retrieval(cid):
    db = get_db()
    msg = record_retrieval(db, get_cycle(cid), request.form)
    db.commit()
    return _done(cid, msg, "#embryology")


def record_retrieval(db, c, f, **extra):
    """Egg retrieval (cycle page, or IVF Lab with room / embryologist / witness in `extra`). Returns the message;
    the caller commits."""
    cid = c["id"]
    if c["cycle_type"] not in RETRIEVAL_TYPES:
        raise RuleError(f"A {c['cycle_type']} cycle has no egg retrieval.")
    _need(c, "Stimulation", what="egg retrieval follows stimulation")
    from .ivf_consents import require_signed
    require_signed(db, ["treatment", "retrieval"] + (["donor_use"] if c["egg_donor_id"] or c["sperm_donor_id"] else []),
                   cycle_id=cid, back=url_for("ivfcycle.view", cid=cid) + "#consents")
    at = _when(f, "opu_at", "retrieval time")
    if c["trigger_at"] and at < c["trigger_at"]:
        raise RuleError("Egg retrieval cannot be before the trigger.")
    oocytes = _num(f, "oocytes", 0, 100, integer=True, label="Eggs retrieved")
    if oocytes is None:
        raise RuleError("Enter the number of eggs retrieved (0 if none).")
    grades = {k: _num(f, k, 0, 100, integer=True, label=k.upper()) for k in ("mii", "mi", "gv", "degenerated")}
    if sum(v or 0 for v in grades.values()) > oocytes:
        raise RuleError(f"MII + MI + GV + degenerated is more than the {oocytes} eggs retrieved.")
    source = f.get("sperm_source", "")
    if source not in SPERM_SOURCES:
        raise RuleError("Choose the sperm source.")
    sample = c["sperm_sample_id"]
    if c["sperm_donor_id"] or source == "Donor":
        if not c["sperm_donor_id"]:
            raise RuleError("Choose the sperm donor on the cycle (Donors) before recording donor sperm.")
        if source != "Donor":
            raise RuleError(f"This cycle uses donor sperm ({c['sperm_donor_code']}): the sperm source is Donor.")
        if not sample:  # not thawed yet in the IVF Lab
            from .ivf_donors import use_sample
            sample = use_sample(db, c, f.get("sperm_sample_id", type=int))
    _touch(db, cid, status="Culture", opu_at=at, sperm_sample_id=sample, **extra, opu_doctor_id=_doctor(db, f.get("opu_doctor_id", type=int), "doctor"),
           oocytes=oocytes, sperm_source=source, sperm_count=_num(f, "sperm_count", 0, 500, label="Sperm count"),
           sperm_motility=_num(f, "sperm_motility", 0, 100, label="Motility"),
           opu_notes=f.get("opu_notes", "").strip()[:500] or None, **grades)
    audit("retrieval", "ivf_cycle", cid)
    return f"Egg retrieval recorded: {oocytes} eggs. The embryology lab can inseminate them." + _charge(db, cid)


@bp.route("/<int:cid>/transfer", methods=("POST",))
@requires("ivf_cycles", "edit")
def transfer(cid):
    db = get_db()
    msg = record_transfer(db, get_cycle(cid), request.form)
    db.commit()
    return _done(cid, msg, "#transfer")


def record_transfer(db, c, f, **extra):
    """Embryo transfer / IUI insemination (cycle page, or IVF Lab with room / embryologist / witness in `extra`).
    Returns the message; the caller commits."""
    from .ivf_consents import require_signed, signed
    cid = c["id"]
    back = url_for("ivfcycle.view", cid=cid) + "#consents"
    if c["cycle_type"] == "IUI":
        _need(c, "Stimulation", what="the insemination follows monitoring")
        require_signed(db, ["iui"] + (["donor_use"] if c["sperm_donor_id"] else []), cycle_id=cid, back=back)
        ids = []
        if c["sperm_donor_id"] and not c["sperm_sample_id"]:
            from .ivf_donors import use_sample
            db.execute("UPDATE ivf_cycles SET sperm_sample_id = ? WHERE id = ?",
                       (use_sample(db, c, f.get("sperm_sample_id", type=int)), cid))
    else:
        _need(c, "Culture", what="embryos are transferred from culture")
        ids = [int(x) for x in f.getlist("embryo_id") if x.isdigit()]
        if not ids:
            raise RuleError("Tick the embryos transferred.")
        ok = {r[0] for r in db.execute(f"""SELECT id FROM ivf_embryos WHERE current_cycle_id = ? AND status = 'Culture'
                                           AND id IN ({','.join('?' * len(ids))})""", (cid, *ids))}
        if ok != set(ids):
            raise RuleError("Only embryos of this cycle that are in culture can be transferred.")
        if len(ids) > 3:
            raise RuleError("At most 3 embryos can be transferred.")
        require_signed(db, ["transfer"], cycle_id=cid, back=back)
        agreed = signed(db, "transfer", cycle_id=cid)
        if agreed and agreed["embryos_max"] and len(ids) > agreed["embryos_max"]:
            raise RuleError(f"The couple consented to the transfer of at most {agreed['embryos_max']} embryo(s).")
    at = _when(f, "et_at", "transfer time")
    if c["opu_at"] and at < c["opu_at"]:
        raise RuleError("The transfer cannot be before the egg retrieval.")
    difficulty = f.get("et_difficulty") or None
    if difficulty and difficulty not in DIFFICULTY:
        raise RuleError("Choose a valid difficulty.")
    for eid in ids:
        db.execute("""UPDATE ivf_embryos SET status = 'Transferred', updated_at = datetime('now', 'localtime'),
                      updated_by = ? WHERE id = ?""", (g.user["id"], eid))
    _touch(db, cid, status="Transferred", et_at=at, et_doctor_id=_doctor(db, f.get("et_doctor_id", type=int)),
           et_count=len(ids), et_difficulty=difficulty, et_notes=f.get("et_notes", "").strip()[:500] or None, **extra)
    audit("transfer", "ivf_cycle", cid)
    charged = _charge(db, cid)
    left = in_culture(db, cid)
    return (("Insemination recorded." if c["cycle_type"] == "IUI" else f"Transfer of {len(ids)} embryo(s) recorded.")
            + (f" {left} embryo(s) still in culture: freeze or discard them." if left else "") + charged)


@bp.route("/<int:cid>/outcome", methods=("POST",))
@requires("ivf_cycles", "edit")
def outcome(cid):
    db = get_db()
    c = get_cycle(cid)
    _need(c, "Transferred", what="the outcome follows the transfer")
    f = request.form
    result = f.get("beta_result") or None
    if result not in (None, "Positive", "Negative"):
        raise RuleError("Choose the pregnancy test result.")
    clinical = f.get("clinical_pregnancy") or None
    if clinical not in (None, "Yes", "No"):
        raise RuleError("Choose whether the scan showed a clinical pregnancy.")
    if clinical and result != "Positive":
        raise RuleError("A clinical pregnancy is recorded after a positive pregnancy test.")
    beta_date = _day(f, "beta_date", "pregnancy test date")
    if beta_date and c["et_at"] and beta_date < c["et_at"][:10]:
        raise RuleError("The pregnancy test cannot be before the transfer.")
    if result and not beta_date:
        raise RuleError("Enter the pregnancy test date.")
    sacs = _num(f, "sacs", 0, 6, integer=True, label="Gestational sacs")
    finish = bool(f.get("complete"))
    if finish:
        if not result:
            raise RuleError("Enter the pregnancy test result before completing the cycle.")
        if result == "Positive" and not clinical:
            raise RuleError("Enter whether the scan showed a clinical pregnancy before completing the cycle.")
        if in_culture(db, cid):
            raise RuleError("Embryos of this cycle are still in culture: freeze or discard them first.")
    cols = {"beta_date": beta_date, "beta_value": _num(f, "beta_value", 0, 1000000, label="Beta hCG"),
            "beta_result": result, "clinical_pregnancy": clinical, "sacs": sacs,
            "outcome_notes": f.get("outcome_notes", "").strip()[:500] or None}
    if finish:
        cols.update(status="Completed", completed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    _touch(db, cid, **cols)
    audit("complete" if finish else "outcome", "ivf_cycle", cid)
    db.commit()
    return _done(cid, "Cycle completed." if finish else "Outcome saved.", "#outcome")


@bp.route("/<int:cid>/close", methods=("POST",))
@requires("ivf_cycles", "edit")
def close_no_transfer(cid):
    """Freeze-all, no embryos, poor response …: the cycle ends without a transfer."""
    db = get_db()
    c = get_cycle(cid)
    _need(c, "Stimulation", "Culture", what="it cannot be closed without a transfer")
    reason = request.form.get("reason", "").strip()[:300]
    if not reason:
        raise RuleError("Give the reason for closing without a transfer (e.g. freeze-all, no embryos).")
    if in_culture(db, cid):
        raise RuleError("Embryos of this cycle are still in culture: freeze or discard them first.")
    _touch(db, cid, status="Completed", no_transfer_reason=reason,
           completed_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    audit("close", "ivf_cycle", cid)
    db.commit()
    return _done(cid, f"{c['cycle_no']} closed without a transfer.")


@bp.route("/<int:cid>/cancel", methods=("POST",))
@requires("ivf_cycles", "cancel")
def cancel(cid):
    db = get_db()
    c = get_cycle(cid)
    _need(c, "Planned", "Stimulation", what="only a cycle before retrieval / thaw can be cancelled (close it without "
                                            "a transfer instead)")
    reason = request.form.get("reason", "").strip()[:300]
    if not reason:
        raise RuleError("Give the reason for cancelling the cycle.")
    _touch(db, cid, status="Cancelled", cancel_reason=reason, cancelled_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    audit("cancel", "ivf_cycle", cid)
    db.commit()
    return _done(cid, f"{c['cycle_no']} cancelled.")


@bp.route("/<int:cid>/print")
@requires("ivf_cycles", "print")
def print_cycle(cid):
    db = get_db()
    c = get_cycle(cid)
    audit("print", "ivf_cycle", cid)
    db.commit()
    return render_template("ivf/cycle_print.html", c=c, scans=scan_rows(db, cid), embryos=embryos(db, cid),
                           labels=STATUS_LABEL)


# ---------------------------------------------------------------- embryology

def _embryo(db, eid):
    e = db.execute("SELECT * FROM ivf_embryos WHERE id = ?", (eid,)).fetchone()
    if e is None:
        abort(404)
    return e


@lab.route("/")
@requires("ivf_embryology", "view")
def cryo():
    """Cryo storage: every frozen embryo, where it is and since when."""
    db = get_db()
    q, tank = request.args.get("q", "").strip(), request.args.get("tank", "").strip()
    where, params = ["e.status = 'Frozen'"], []
    if tank:
        where.append("e.tank = ?")
        params.append(tank)
    if q:
        where.append("(cp.couple_no LIKE ? OR c.cycle_no LIKE ? OR f.full_name LIKE ? OR m.full_name LIKE ? "
                     "OR e.device_label LIKE ?)")
        params += [f"%{q}%"] * 5
    rows = db.execute(f"""SELECT e.*, c.cycle_no, c.egg_donor_id, c.sperm_donor_id, cp.couple_no, cp.id AS cid_couple, f.full_name AS female_name,
                                 f.mrn AS female_mrn, m.full_name AS male_name
                          FROM ivf_embryos e JOIN ivf_cycles c ON c.id = e.cycle_id JOIN ivf_couples cp ON cp.id = e.couple_id
                          JOIN patients f ON f.id = cp.female_id JOIN patients m ON m.id = cp.male_id
                          WHERE {' AND '.join(where)} ORDER BY e.tank, e.canister, e.position, e.frozen_at""",
                      params).fetchall()
    rows = [{**dict(r), "days": (date.today() - date.fromisoformat(r["frozen_at"][:10])).days if r["frozen_at"] else None}
            for r in rows]
    tanks = [r[0] for r in db.execute("SELECT DISTINCT tank FROM ivf_embryos WHERE status = 'Frozen' AND tank IS NOT NULL ORDER BY tank")]
    return render_template("ivf/cryo.html", rows=rows, q=q, tank=tank, tanks=tanks)


@lab.route("/cycle/<int:cid>/embryos", methods=("POST",))
@requires("ivf_embryology", "edit")
def add_embryos(cid):
    db = get_db()
    c = get_cycle(cid)
    if c["cycle_type"] not in RETRIEVAL_TYPES:
        raise RuleError("Embryos are added after an egg retrieval (an FET cycle thaws frozen embryos instead).")
    _need(c, "Culture", what="embryos are added after the egg retrieval, while in culture")
    f = request.form
    n = _num(f, "count", 1, 40, integer=True, label="Number of embryos")
    if not n:
        raise RuleError("Enter how many embryos to add.")
    method = f.get("insemination", "")
    day1 = f.get("day1") or None
    if day1 and day1 not in DAY1:
        raise RuleError("Choose a valid Day 1 finding.")
    make_embryos(db, c, n, method, day1)
    audit("embryos", "ivf_cycle", cid)
    db.commit()
    return _done(cid, f"{n} embryo(s) added ({method}).", "#embryology")


def make_embryos(db, c, n, method, day1=None, insemination_id=None):
    """Record `n` inseminated eggs (IVF / ICSI) as embryos of the cycle: at most the eggs retrieved, ICSI at most the
    mature (MII) eggs, and only the cycle type's methods."""
    cid = c["id"]
    allowed = {"IVF": ("IVF",), "ICSI": ("ICSI",), "IVF + ICSI": ("IVF", "ICSI")}[c["cycle_type"]]
    if method not in allowed:
        raise RuleError(f"A {c['cycle_type']} cycle inseminates by {' or '.join(allowed)}.")
    made = db.execute("SELECT COUNT(*), COALESCE(MAX(embryo_no), 0) FROM ivf_embryos WHERE cycle_id = ?", (cid,)).fetchone()
    icsi = db.execute("SELECT COUNT(*) FROM ivf_embryos WHERE cycle_id = ? AND insemination = 'ICSI'", (cid,)).fetchone()[0]
    if made[0] + n > (c["oocytes"] or 0):
        raise RuleError(f"{c['oocytes'] or 0} eggs were retrieved and {made[0]} embryo(s) are recorded: at most "
                        f"{max((c['oocytes'] or 0) - made[0], 0)} more.")
    if method == "ICSI" and c["mii"] is not None and icsi + n > c["mii"]:
        raise RuleError(f"ICSI needs mature (MII) eggs: {c['mii']} were mature and {icsi} are already used.")
    for i in range(1, n + 1):
        db.execute("""INSERT INTO ivf_embryos (cycle_id, current_cycle_id, couple_id, embryo_no, insemination, day1,
                                               insemination_id, updated_by, updated_at)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))""",
                   (cid, cid, c["couple_id"], made[1] + i, method, day1, insemination_id, g.user["id"]))


@lab.route("/embryo/<int:eid>", methods=("POST",))
@requires("ivf_embryology", "edit")
def save_embryo(eid):
    """Grades of an embryo in culture, or its end: Frozen (storage), Discarded (reason) or Arrested."""
    db = get_db()
    e = _embryo(db, eid)
    c = get_cycle(e["current_cycle_id"])
    if e["status"] != "Culture":
        raise RuleError(f"Embryo E{e['embryo_no']} is {e['status'].lower()}: only embryos in culture can be changed.",
                        back=url_for("ivfcycle.view", cid=c["id"]))
    _need(c, "Culture", "Transferred", what="its embryos can no longer be changed")
    f = request.form
    day1 = f.get("day1") or None
    if day1 and day1 not in DAY1:
        raise RuleError("Choose a valid Day 1 finding.")
    cols = {"day1": day1, "day3": f.get("day3", "").strip()[:30] or None, "day5": f.get("day5", "").strip()[:30] or None,
            "notes": f.get("notes", "").strip()[:300] or None}
    end = f.get("end") or ""
    msg = f"Embryo E{e['embryo_no']} saved."
    if end == "Frozen":
        from .ivf_consents import require_signed
        require_signed(db, ["cryo"], cycle_id=c["id"], back=url_for("ivfcycle.view", cid=c["id"]) + "#consents")
        place = {k: f.get(k, "").strip()[:40] for k in ("device_label", "tank", "canister", "position")}
        if not all(place.values()):
            raise RuleError("To freeze, enter the device label, tank, canister and position.")
        if db.execute("""SELECT 1 FROM ivf_embryos WHERE status = 'Frozen' AND tank = ? AND canister = ? AND position = ?
                         AND device_label = ?""", (place["tank"], place["canister"], place["position"],
                                                   place["device_label"])).fetchone():
            raise RuleError("Another frozen embryo has this device label at the same tank, canister and position.")
        from .ivf_lab import witness
        cols.update(status="Frozen", frozen_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), frozen_by=g.user["id"],
                    frozen_witness_id=witness(db, f), **place)
        msg = f"Embryo E{e['embryo_no']} frozen (tank {place['tank']}, canister {place['canister']}, {place['position']})."
    elif end in ("Discarded", "Arrested"):
        reason = f.get("discard_reason", "").strip()[:200]
        if end == "Discarded" and not reason:
            raise RuleError("Give the reason for discarding the embryo.")
        cols.update(status=end, discard_reason=reason or None)
        msg = f"Embryo E{e['embryo_no']} marked {end.lower()}."
    elif end:
        raise RuleError("Choose a valid action.")
    db.execute(f"""UPDATE ivf_embryos SET {', '.join(k + ' = ?' for k in cols)}, updated_by = ?,
                   updated_at = datetime('now', 'localtime') WHERE id = ?""", [*cols.values(), g.user["id"], eid])
    audit(end.lower() or "update", "ivf_embryo", eid)
    if end == "Frozen":
        msg += _charge(db, c["id"])
    db.commit()
    return _done(c["id"], msg, "#embryology")


@lab.route("/cycle/<int:cid>/thaw", methods=("POST",))
@requires("ivf_embryology", "edit")
def thaw(cid):
    """FET: thaw the couple's frozen embryos into this cycle (they return to culture here)."""
    db = get_db()
    c = get_cycle(cid)
    if c["cycle_type"] != "FET":
        raise RuleError("Embryos are thawed in a frozen embryo transfer (FET) cycle.")
    _need(c, "Planned", "Stimulation", "Culture", what="embryos are thawed before the transfer")
    from .ivf_consents import require_signed
    require_signed(db, ["fet"], cycle_id=cid, back=url_for("ivfcycle.view", cid=cid) + "#consents")
    ids = [int(x) for x in request.form.getlist("embryo_id") if x.isdigit()]
    if not ids:
        raise RuleError("Tick the frozen embryos to thaw.")
    rows = db.execute(f"""SELECT id FROM ivf_embryos WHERE couple_id = ? AND status = 'Frozen'
                          AND id IN ({','.join('?' * len(ids))})""", (c["couple_id"], *ids)).fetchall()
    if len(rows) != len(set(ids)):
        raise RuleError("Only this couple's frozen embryos can be thawed.")
    from .ivf_lab import witness
    wid = witness(db, request.form)
    for eid in ids:
        db.execute("""UPDATE ivf_embryos SET status = 'Culture', current_cycle_id = ?, thawed_at = datetime('now', 'localtime'),
                      thawed_by = ?, thaw_witness_id = ?, updated_by = ?, updated_at = datetime('now', 'localtime')
                      WHERE id = ?""", (cid, g.user["id"], wid, g.user["id"], eid))
        audit("thaw", "ivf_embryo", eid)
    _touch(db, cid, status="Culture")
    charged = _charge(db, cid)
    db.commit()
    return _done(cid, f"{len(ids)} embryo(s) thawed. Mark any that did not survive as discarded." + charged, "#embryology")



# ---------------------------------------------------------------- expiry reminders

REMIND_DAYS = 30


def expiring(db, days=REMIND_DAYS):
    """What runs out within `days` (or already has): signed consents with an end date that still matter (the cycle is
    open, or – cryo storage – the couple still has embryos frozen from it; donor consents of active donors), donor
    screening of eligible donors, and quarantined donor vials whose retest is due."""
    horizon = (date.today() + timedelta(days=days)).isoformat()
    consents = db.execute(f"""SELECT x.*, c.cycle_no, c.status AS cycle_status, cp.couple_no, f.full_name AS female_name,
                                     d.donor_code
                              FROM ivf_consents x LEFT JOIN ivf_cycles c ON c.id = x.cycle_id
                              LEFT JOIN ivf_couples cp ON cp.id = c.couple_id LEFT JOIN patients f ON f.id = c.female_id
                              LEFT JOIN ivf_donors d ON d.id = x.donor_id
                              WHERE x.status = 'Signed' AND x.valid_until IS NOT NULL AND x.valid_until <= ?
                              AND NOT EXISTS (SELECT 1 FROM ivf_consents n WHERE n.kind = x.kind AND n.id > x.id
                                              AND n.status IN ('Pending', 'Signed')
                                              AND COALESCE(n.cycle_id, -1) = COALESCE(x.cycle_id, -1)
                                              AND COALESCE(n.donor_id, -1) = COALESCE(x.donor_id, -1))
                              AND ((x.kind = 'cryo' AND EXISTS (SELECT 1 FROM ivf_embryos e WHERE e.cycle_id = x.cycle_id
                                                                AND e.status = 'Frozen'))
                                   OR (x.kind != 'cryo' AND x.cycle_id IS NOT NULL
                                       AND c.status NOT IN ('Completed', 'Cancelled'))
                                   OR (x.donor_id IS NOT NULL AND d.status IN ('Screening', 'Eligible')))
                              ORDER BY x.valid_until""", (horizon,)).fetchall()
    donors = db.execute("""SELECT * FROM ivf_donors WHERE status = 'Eligible' AND screening_valid_until IS NOT NULL
                           AND screening_valid_until <= ? ORDER BY screening_valid_until""", (horizon,)).fetchall()
    vials = db.execute("""SELECT s.*, d.donor_code FROM ivf_donor_samples s JOIN ivf_donors d ON d.id = s.donor_id
                          WHERE s.status = 'Frozen' AND s.released_at IS NULL AND s.quarantine_until <= ?
                          ORDER BY s.quarantine_until""", (horizon,)).fetchall()
    return {"consents": consents, "donors": donors, "vials": vials, "horizon": horizon}


def expiring_count():
    """Jinja badge: reminders due within REMIND_DAYS (0 without the Treatment Cycles menu)."""
    if not can("ivf_cycles"):
        return 0
    x = expiring(get_db())
    return len(x["consents"]) + len(x["donors"]) + len(x["vials"])


@bp.route("/expiring")
@requires("ivf_cycles", "view")
def expiring_view():
    days = request.args.get("days", REMIND_DAYS, type=int)
    days = days if days and 1 <= days <= 365 else REMIND_DAYS
    return render_template("ivf/expiring.html", x=expiring(get_db(), days), days=days, today=date.today().isoformat())
