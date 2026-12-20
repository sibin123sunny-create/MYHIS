"""Postnatal Care (M4): the mother's postnatal visits and the newborn checks after a delivery (M3-2).

The contacts follow WHO's 2022 postnatal-care recommendations (within 24 hours, day 3, days 7–14, 6 weeks); whether
each is done, due or missed is worked out from the visits. Danger signs are computed from each visit / check, never
stored. Babies are the live-born ones of the delivery (`ob_babies`) that have not died.
"""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("postnatal", __name__, url_prefix="/obstetrics/postnatal")

# WHO postnatal contacts: label, from day, to day after the delivery.
CONTACTS = [("Within 24 hours", 0, 1), ("Day 3 (48–72 hours)", 2, 3), ("Days 7–14", 7, 14), ("6 weeks", 35, 49)]
CONTACT_STATUSES = ["Done", "Due now", "Missed", "Upcoming"]
PERIOD_DAYS = 49  # listed until a week after the 6-week contact
UTERUS = ["Involuting normally", "Not involuting", "Tender"]
LOCHIA = ["Normal", "Heavy", "Offensive"]
WOUND = ["Healing well", "Infected", "Breakdown", "Not applicable"]
BREASTFEEDING = ["Exclusive", "Mixed", "Formula", "Not breastfeeding"]
FEEDING = ["Exclusive breastfeeding", "Mixed feeding", "Formula feeding", "Poor feeding"]
JAUNDICE = ["None", "Mild", "Significant"]
CORD = ["Clean and dry", "Red or discharging"]
METABOLIC = ["Not done", "Sample taken", "Result normal", "Result abnormal"]
HEARING = ["Not done", "Pass", "Refer"]
CCHD = ["Not done", "Pass", "Fail"]
MOTHER_FLAGS = ["BP 140/90 or more", "Temperature 38.0 °C or more", "Pulse 120 or more", "Heavy or offensive lochia",
                "Uterus not involuting or tender", "Wound infected or broken down",
                "EPDS 13 or more (probable depression)", "EPDS 10–12 (possible depression)"]
BABY_FLAGS = ["Weight loss more than 10 %", "Temperature below 35.5 or 37.5 °C and over", "Poor feeding",
              "Significant jaundice", "Cord red or discharging", "Abnormal metabolic screen", "Hearing screen: refer",
              "Pulse oximetry screen failed"]


def _ts(s):
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def mother_flags(v):
    out = []
    if (v["bp_systolic"] or 0) >= 140 or (v["bp_diastolic"] or 0) >= 90:
        out.append(MOTHER_FLAGS[0])
    if v["temperature"] is not None and v["temperature"] >= 38.0:
        out.append(MOTHER_FLAGS[1])
    if v["pulse"] is not None and v["pulse"] >= 120:
        out.append(MOTHER_FLAGS[2])
    if v["lochia"] in ("Heavy", "Offensive"):
        out.append(MOTHER_FLAGS[3])
    if v["uterus"] in ("Not involuting", "Tender"):
        out.append(MOTHER_FLAGS[4])
    if v["wound"] in ("Infected", "Breakdown"):
        out.append(MOTHER_FLAGS[5])
    if v["epds"] is not None:
        if v["epds"] >= 13:
            out.append(MOTHER_FLAGS[6])
        elif v["epds"] >= 10:
            out.append(MOTHER_FLAGS[7])
    return out


def baby_flags(c, birth_weight):
    out = []
    if c["weight_g"] and birth_weight and c["weight_g"] < birth_weight * 0.9:
        out.append(BABY_FLAGS[0])
    if c["temperature"] is not None and (c["temperature"] < 35.5 or c["temperature"] >= 37.5):
        out.append(BABY_FLAGS[1])
    if c["feeding"] == "Poor feeding":
        out.append(BABY_FLAGS[2])
    if c["jaundice"] == "Significant":
        out.append(BABY_FLAGS[3])
    if c["cord"] == "Red or discharging":
        out.append(BABY_FLAGS[4])
    if c["metabolic_screen"] == "Result abnormal":
        out.append(BABY_FLAGS[5])
    if c["hearing_screen"] == "Refer":
        out.append(BABY_FLAGS[6])
    if c["cchd_screen"] == "Fail":
        out.append(BABY_FLAGS[7])
    return out


def contacts(delivered_at, visits, now=None):
    """Each WHO contact with its status from the visit times (day 0 = the delivery day)."""
    now = now or datetime.now()
    born = _ts(delivered_at)
    if born is None:
        return []
    days = [(t - born).total_seconds() / 86400 for t in (_ts(v["visit_at"]) for v in visits) if t]
    today = (now - born).total_seconds() / 86400
    out = []
    for label, lo, hi in CONTACTS:
        if any(lo <= d <= hi + 1 for d in days) or (lo == 0 and any(0 <= d <= 1 for d in days)):
            status = "Done"
        elif today > hi + 1:
            status = "Missed"
        elif today >= lo:
            status = "Due now"
        else:
            status = "Upcoming"
        out.append({"label": label, "from": lo, "to": hi, "status": status,
                    "due_from": (born + timedelta(days=lo)).date().isoformat()})
    return out


DELIVERY_SQL = """SELECT d.*, l.pregnancy_id, l.id AS labour_id, pt.id AS patient_id, pt.full_name AS patient_name, pt.mrn
                  FROM ob_deliveries d JOIN ob_labours l ON l.id = d.labour_id
                  JOIN ob_pregnancies p ON p.id = l.pregnancy_id JOIN patients pt ON pt.id = p.patient_id
                  WHERE pt.deleted = 0"""


def _delivery(db, did):
    d = db.execute(f"{DELIVERY_SQL} AND d.id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    return d


def _visits(db, did):
    return db.execute("""SELECT v.*, u.full_name AS recorded_by_name FROM ob_postnatal_visits v
                         LEFT JOIN users u ON u.id = v.recorded_by WHERE v.delivery_id = ?
                         ORDER BY v.visit_at, v.id""", (did,)).fetchall()


def _babies(db, did):
    """The delivery's babies with their checks; only babies born alive and not died can get new checks."""
    out = []
    for b in db.execute("""SELECT b.*, p.full_name AS baby_name, p.mrn AS baby_mrn FROM ob_babies b
                           LEFT JOIN patients p ON p.id = b.baby_patient_id WHERE b.delivery_id = ?
                           ORDER BY b.birth_order""", (did,)):
        checks = db.execute("""SELECT c.*, u.full_name AS recorded_by_name FROM ob_newborn_checks c
                               LEFT JOIN users u ON u.id = c.recorded_by WHERE c.baby_id = ?
                               ORDER BY c.check_at, c.id""", (b["id"],)).fetchall()
        rows = [{"c": c, "flags": baby_flags(c, b["weight_g"])} for c in checks]
        last = {k: next((c[k] for c in reversed(checks) if c[k] and c[k] != "Not done"), None)
                for k in ("metabolic_screen", "hearing_screen", "cchd_screen")}
        from .labour import cradle_of_baby
        out.append({"b": b, "checks": rows, "screen": last, "cradle": cradle_of_baby(db, b["id"]),
                    "bcg": any(c["bcg"] for c in checks), "hepb": any(c["hepb"] for c in checks),
                    "open": b["outcome"] == "Live birth"})
    return out


@bp.route("/")
@requires("postnatal", "view")
def index():
    """Mothers delivered in the last 49 days, the next contact due or missed, and danger signs at the last visit."""
    db = get_db()
    since = (datetime.now() - timedelta(days=PERIOD_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
    rows = []
    for d in db.execute(f"{DELIVERY_SQL} AND d.delivered_at >= ? ORDER BY d.delivered_at DESC", (since,)).fetchall():
        visits = _visits(db, d["id"])
        cs = contacts(d["delivered_at"], visits)
        nxt = next((c for c in cs if c["status"] in ("Missed", "Due now")), None) or \
            next((c for c in cs if c["status"] == "Upcoming"), None)
        rows.append({"d": d, "next": nxt, "missed": sum(c["status"] == "Missed" for c in cs),
                     "flags": mother_flags(visits[-1]) if visits else []})
    return render_template("postnatal/index.html", rows=rows)


@bp.route("/delivery/<int:did>")
@requires("postnatal", "view")
def view(did):
    db = get_db()
    d = _delivery(db, did)
    visits = _visits(db, did)
    return render_template("postnatal/view.html", d=d, contacts=contacts(d["delivered_at"], visits),
                           visits=[{"v": v, "flags": mother_flags(v)} for v in visits], babies=_babies(db, did),
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"), lists=_lists())


def _lists():
    return {"uterus": UTERUS, "lochia": LOCHIA, "wound": WOUND, "breastfeeding": BREASTFEEDING, "feeding": FEEDING,
            "jaundice": JAUNDICE, "cord": CORD, "metabolic": METABOLIC, "hearing": HEARING, "cchd": CCHD}


def _int(f, name, lo, hi, label, errors):
    v = (f.get(name) or "").strip()
    if not v:
        return None
    if not v.isdigit() or not lo <= int(v) <= hi:
        errors.append(f"{label}: enter a whole number from {lo} to {hi}.")
        return None
    return int(v)


def _temp(f, errors):
    v = (f.get("temperature") or "").strip()
    if not v:
        return None
    try:
        t = round(float(v), 1)
        if not 30 <= t <= 45:
            raise ValueError
        return t
    except ValueError:
        errors.append("Temperature: enter a number from 30 to 45.")
        return None


def _when(f, name, after, errors):
    """The visit / check time: not in the future and not before the delivery."""
    raw = (f.get(name) or "").strip().replace("T", " ")
    try:
        at = datetime.strptime(raw[:16], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:00")
    except ValueError:
        errors.append("Enter the date and time.")
        return None
    if at > datetime.now().strftime("%Y-%m-%d %H:%M:59"):
        errors.append("The time can't be in the future.")
    elif at < after:
        errors.append("The time can't be before the delivery.")
    return at


def _choice(f, name, options, errors):
    v = f.get(name) or None
    if v and v not in options:
        errors.append("Choose a value from the list.")
        return None
    return v


@bp.route("/delivery/<int:did>/visit", methods=("POST",))
@requires("postnatal", "create")
def add_visit(did):
    """Record a postnatal visit of the mother."""
    db = get_db()
    d = _delivery(db, did)
    f = request.form
    errors = []
    at = _when(f, "visit_at", d["delivered_at"], errors)
    vals = {"bp_systolic": _int(f, "bp_systolic", 40, 300, "Systolic BP", errors),
            "bp_diastolic": _int(f, "bp_diastolic", 20, 200, "Diastolic BP", errors),
            "pulse": _int(f, "pulse", 20, 250, "Pulse", errors), "temperature": _temp(f, errors),
            "uterus": _choice(f, "uterus", UTERUS, errors), "lochia": _choice(f, "lochia", LOCHIA, errors),
            "wound": _choice(f, "wound", WOUND, errors), "breastfeeding": _choice(f, "breastfeeding", BREASTFEEDING, errors),
            "breast_problem": (f.get("breast_problem") or "").strip()[:200] or None,
            "epds": _int(f, "epds", 0, 30, "EPDS score", errors),
            "contraception": (f.get("contraception") or "").strip()[:200] or None,
            "notes": (f.get("notes") or "").strip()[:1000] or None}
    if (vals["bp_systolic"] is None) != (vals["bp_diastolic"] is None):
        errors.append("Enter both systolic and diastolic BP.")
    nxt = (f.get("next_visit_date") or "").strip()
    try:
        nxt = date.fromisoformat(nxt).isoformat() if nxt else None
        if nxt and nxt < date.today().isoformat():
            errors.append("The next visit can't be in the past.")
    except ValueError:
        errors.append("Enter a valid date.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("postnatal.view", did=did) + "#mother")
    cols = list(vals)
    vid = db.execute(f"""INSERT INTO ob_postnatal_visits (delivery_id, visit_at, {', '.join(cols)}, next_visit_date,
                                                         recorded_by)
                         VALUES (?, ?, {', '.join('?' * len(cols))}, ?, ?)""",
                     (did, at, *[vals[c] for c in cols], nxt, g.user["id"])).lastrowid
    audit("create", "ob_postnatal_visit", vid)
    db.commit()
    flags = mother_flags(vals)
    flash("Postnatal visit recorded." + (" Check the danger signs." if flags else ""), "error" if flags else "success")
    return redirect(url_for("postnatal.view", did=did) + "#mother")


@bp.route("/delivery/<int:did>/baby/<int:bid>/check", methods=("POST",))
@requires("postnatal", "create")
def add_check(did, bid):
    """Record a newborn check (weight, temperature, feeding, jaundice, cord, screening, birth vaccines)."""
    db = get_db()
    d = _delivery(db, did)
    b = db.execute("SELECT * FROM ob_babies WHERE id = ? AND delivery_id = ?", (bid, did)).fetchone()
    if b is None:
        abort(404)
    back = redirect(url_for("postnatal.view", did=did) + f"#baby{bid}")
    if b["outcome"] != "Live birth":
        flash("Checks are recorded only for a live-born baby who has not died.", "error")
        return back
    f = request.form
    errors = []
    at = _when(f, "check_at", d["delivered_at"], errors)
    vals = {"weight_g": _int(f, "weight_g", 200, 9000, "Weight (g)", errors), "temperature": _temp(f, errors),
            "feeding": _choice(f, "feeding", FEEDING, errors), "jaundice": _choice(f, "jaundice", JAUNDICE, errors),
            "cord": _choice(f, "cord", CORD, errors),
            "metabolic_screen": _choice(f, "metabolic_screen", METABOLIC, errors),
            "hearing_screen": _choice(f, "hearing_screen", HEARING, errors),
            "cchd_screen": _choice(f, "cchd_screen", CCHD, errors),
            "bcg": 1 if f.get("bcg") else 0, "hepb": 1 if f.get("hepb") else 0,
            "notes": (f.get("notes") or "").strip()[:1000] or None}
    if errors:
        for m in errors:
            flash(m, "error")
        return back
    cols = list(vals)
    cid = db.execute(f"""INSERT INTO ob_newborn_checks (baby_id, check_at, {', '.join(cols)}, recorded_by)
                         VALUES (?, ?, {', '.join('?' * len(cols))}, ?)""",
                     (bid, at, *[vals[c] for c in cols], g.user["id"])).lastrowid
    audit("create", "ob_newborn_check", cid)
    db.commit()
    flags = baby_flags(vals, b["weight_g"])
    flash("Newborn check recorded." + (" Check the danger signs." if flags else ""), "error" if flags else "success")
    return back


@bp.route("/delivery/<int:did>/print")
@requires("postnatal", "print")
def print_record(did):
    """The postnatal record: contacts, the mother's visits, each baby's checks, screening and vaccines (audited)."""
    db = get_db()
    d = _delivery(db, did)
    visits = _visits(db, did)
    audit("print", "ob_postnatal", did)
    db.commit()
    return render_template("postnatal/print.html", d=d, contacts=contacts(d["delivered_at"], visits),
                           visits=[{"v": v, "flags": mother_flags(v)} for v in visits], babies=_babies(db, did))
