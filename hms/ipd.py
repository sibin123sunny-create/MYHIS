"""Inpatients (IPD): IP setup, admission requests, ADT (admission, beds, transfer, discharge) and IP billing.

- Master → IP Setup: bed categories (charge basis per day or per hour, rate, deposit), nursing stations,
  wards (each belongs to a nursing station) and beds.
- EMR: the doctor requests an admission from an OP / ER visit; on an IP chart the doctor advises discharge.
- ADT: admits a requested (or walk-in / emergency) patient into an available bed. An admission is an
  encounter of type IP (IP2026000001), so the EMR chart, orders, medicines, vitals and notes work on it,
  plus an `admissions` row and its bed history (`bed_stays`, rates copied when the bed is allocated).
- The running IP account: a bill of type IP (IPB2026000001) opened at admission. Services ordered for the
  inpatient are posted to it at once (so the lab and imaging can work on them); deposits are payments on it.
- IP Billing: once discharge is advised the final bill posts the bed charges, then payments / refunds and
  billing clearance; ADT discharges a cleared patient and frees the bed.

Bed charges, per stay (bed): a Per hour category charges the started hours in that bed (at least its minimum
hours). A Per day category charges calendar days: the admission day counts, the discharge day does not
(unless the whole stay is within one day), and each day is charged at the bed the patient is in at the end
of that day (so a transfer day is charged at the new bed; a day ending in a per-hour bed is not charged daily).
"""
import math
from datetime import date, datetime, timedelta

from .db import finite_float
from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from .db import audit, get_db
from .modules import can, require, requires

ipsetup = Blueprint("ipsetup", __name__, url_prefix="/master/ip")
adt = Blueprint("adt", __name__, url_prefix="/adt")
ipemr = Blueprint("ipemr", __name__, url_prefix="/emr/ip")
ipbill = Blueprint("ipbilling", __name__, url_prefix="/ip-billing")

BASES = ["Per day", "Per hour"]
PRIORITIES = ["Routine", "Urgent", "Emergency"]
ADM_TYPES = ["Planned", "Emergency", "Day care"]
DISCHARGE_TYPES = ["Normal", "LAMA (left against medical advice)", "Referred to another hospital", "Death", "Absconded"]
CURRENT = ("Admitted", "Discharge advised")
TS = "%Y-%m-%d %H:%M:%S"


def now():
    return datetime.now().strftime(TS)


def parse(ts):
    return datetime.strptime(ts[:19], TS)


def money(v):
    try:
        return round(finite_float(v), 2)
    except (TypeError, ValueError):
        return None


# ---------------- seed ----------------

def seed_ipd(db):
    if db.execute("SELECT 1 FROM ip_bed_categories LIMIT 1").fetchone() is not None:
        return
    cats = {}
    for name, basis, rate, minh, dep_req, dep in (("General Ward", "Per day", 1500, 1, 0, 0),
                                                  ("Semi-private Room", "Per day", 2500, 1, 1, 5000),
                                                  ("Private Room", "Per day", 4000, 1, 1, 10000),
                                                  ("ICU", "Per hour", 500, 6, 1, 25000)):
        cats[name] = db.execute("""INSERT INTO ip_bed_categories (name, charge_basis, rate, min_hours, deposit_required,
                                   deposit_amount) VALUES (?, ?, ?, ?, ?, ?)""", (name, basis, rate, minh, dep_req, dep)).lastrowid
    bld = db.execute("INSERT INTO ip_buildings (name, code) VALUES ('Main Building', 'MB')").lastrowid
    fl = {name: db.execute("INSERT INTO ip_floors (building_id, name, sort_order) VALUES (?, ?, ?)",
                           (bld, name, n)).lastrowid for n, name in enumerate(("Ground floor", "1st floor", "2nd floor"))}
    st = {}
    for name, code, floor in (("Nursing Station 1 – Wards", "NS1", "1st floor"), ("Nursing Station 2 – ICU", "NS2", "Ground floor"),
                              ("Nursing Station 3 – Rooms", "NS3", "2nd floor")):
        st[code] = db.execute("INSERT INTO ip_stations (name, code, floor_id) VALUES (?, ?, ?)", (name, code, fl[floor])).lastrowid
    # units / wards: beds straight in the unit
    for ward, station, beds in (("Male Ward", "NS1", [f"M-{i:02d}" for i in range(1, 7)]),
                                ("Female Ward", "NS1", [f"F-{i:02d}" for i in range(1, 5)]),
                                ("ICU", "NS2", [f"ICU-{i}" for i in range(1, 5)])):
        wid = db.execute("INSERT INTO ip_wards (name, station_id) VALUES (?, ?)", (ward, st[station])).lastrowid
        for bed_no in beds:
            db.execute("INSERT INTO ip_beds (ward_id, bed_no, category_id) VALUES (?, ?, ?)",
                       (wid, bed_no, cats["ICU" if ward == "ICU" else "General Ward"]))
    # rooms of a station: the beds are the room's occupancy
    for room, occ, cat in (("201", "Dual", "Semi-private Room"), ("202", "Single", "Private Room"),
                           ("203", "Single", "Private Room")):
        rid = db.execute("INSERT INTO ip_rooms (station_id, room_no, occupancy, capacity) VALUES (?, ?, ?, ?)",
                         (st["NS3"], room, occ, OCCUPANCY[occ])).lastrowid
        for bed_no in room_bed_numbers(room, OCCUPANCY[occ]):
            db.execute("INSERT INTO ip_beds (room_id, bed_no, category_id) VALUES (?, ?, ?)", (rid, bed_no, cats[cat]))


OCCUPANCY = {"Single": 1, "Dual": 2, "Triple": 3, "Multi": 4}


def room_bed_numbers(room_no, n):
    """Bed numbers of a new room: the room number itself for a single room, else 201-A, 201-B, ..."""
    return [room_no] if n == 1 else [f"{room_no}-{chr(65 + i)}" for i in range(n)]


def upgrade_bed_hierarchy(db):
    """Beds set up before the hierarchy: one building, floors from the wards' floor text (each station on the floor of
    its first ward), and beds that had a room number moved into rooms of their ward's station."""
    if db.execute("SELECT 1 FROM ip_buildings").fetchone() or not db.execute("SELECT 1 FROM ip_stations").fetchone():
        return
    bld = db.execute("INSERT INTO ip_buildings (name, code) VALUES ('Main Building', 'MB')").lastrowid
    floors = {}
    for s_ in db.execute("SELECT * FROM ip_stations ORDER BY id").fetchall():
        w = db.execute("SELECT floor FROM ip_wards WHERE station_id = ? ORDER BY id", (s_["id"],)).fetchone()
        name = (w["floor"] if w else None) or "Ground floor"
        if name not in floors:
            floors[name] = db.execute("INSERT INTO ip_floors (building_id, name, sort_order) VALUES (?, ?, ?)",
                                      (bld, name, len(floors))).lastrowid
        db.execute("UPDATE ip_stations SET floor_id = ? WHERE id = ?", (floors[name], s_["id"]))
    rows = db.execute("""SELECT b.id, b.room_no, b.ward_id, w.station_id FROM ip_beds b JOIN ip_wards w ON w.id = b.ward_id
                         WHERE b.room_no IS NOT NULL AND b.room_id IS NULL ORDER BY b.id""").fetchall()
    rooms, emptied = {}, set()
    for b in rows:
        key = (b["station_id"], b["room_no"])
        if key not in rooms:
            n = sum(1 for x in rows if (x["station_id"], x["room_no"]) == key)
            occ = {1: "Single", 2: "Dual", 3: "Triple"}.get(n, "Multi")
            rooms[key] = db.execute("INSERT INTO ip_rooms (station_id, room_no, occupancy, capacity) VALUES (?, ?, ?, ?)",
                                    (*key, occ, n)).lastrowid
        db.execute("UPDATE ip_beds SET room_id = ?, ward_id = NULL, room_no = NULL WHERE id = ?", (rooms[key], b["id"]))
        emptied.add(b["ward_id"])
    for wid in emptied:
        if not db.execute("SELECT 1 FROM ip_beds WHERE ward_id = ?", (wid,)).fetchone():
            db.execute("UPDATE ip_wards SET active = 0 WHERE id = ?", (wid,))


# ---------------- beds and admissions ----------------

def loc_join(bed="b", station="s"):
    """Joins from a bed (alias `bed`) up the hierarchy: unit / ward or room → station (alias `station`) → floor → building."""
    return (f"LEFT JOIN ip_wards w ON w.id = {bed}.ward_id LEFT JOIN ip_rooms rm ON rm.id = {bed}.room_id "
            f"LEFT JOIN ip_stations {station} ON {station}.id = COALESCE(w.station_id, rm.station_id) "
            f"LEFT JOIN ip_floors fl ON fl.id = {station}.floor_id LEFT JOIN ip_buildings bl ON bl.id = fl.building_id")


# `ward` is where the bed is: the unit / ward name, or "Room 201" for a room's bed.
LOC_COLS = ("COALESCE(w.name, 'Room ' || rm.room_no) AS ward, rm.room_no AS room, rm.occupancy, "
            "fl.name AS floor, bl.name AS building")
BED_ORDER = "bl.name, fl.sort_order, s.name, w.id IS NULL, COALESCE(w.name, rm.room_no), b.bed_no"

BED_SQL = f"""SELECT b.*, {LOC_COLS}, s.id AS station_id, COALESCE(w.active, rm.active) AS ward_active,
                    s.active AS station_active, s.name AS station, c.name AS category,
                    c.charge_basis, c.rate, c.min_hours, c.deposit_required, c.deposit_amount,
                    st.admission_id, a.status AS occ_status, p.full_name AS occ_patient, p.mrn AS occ_mrn,
                    p.gender AS occ_gender, en.encounter_no AS occ_ip_no, st.from_at AS occ_from
             FROM ip_beds b {loc_join()}
             JOIN ip_bed_categories c ON c.id = b.category_id
             LEFT JOIN bed_stays st ON st.bed_id = b.id AND st.to_at IS NULL
             LEFT JOIN admissions a ON a.id = st.admission_id LEFT JOIN patients p ON p.id = a.patient_id
             LEFT JOIN encounters en ON en.id = a.encounter_id"""


def bed_state(b):
    if b["admission_id"]:
        return "Occupied"
    if not b["active"] or not b["ward_active"] or not b["station_active"]:
        return "Inactive"
    return "Blocked" if b["blocked_reason"] else "Available"


def available_beds(db):
    return [b for b in db.execute(f"{BED_SQL} ORDER BY {BED_ORDER}") if bed_state(b) == "Available"]


def bed_label(r):
    if r["room"]:
        return f"Room {r['room']}" + (f" · bed {r['bed_no']}" if r["bed_no"] != r["room"] else "")
    return f"{r['ward']} · {r['bed_no']}"


ADM_SQL = f"""SELECT a.*, e.encounter_no, e.emr_completed_at, e.doctor_id, e.department_id, e.payer_type, e.insurance_id, e.status AS enc_status,
                    p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.phone, p.allergies, p.blood_group,
                    d.full_name AS doctor_name, dep.name AS department,
                    st.bed_id, st.category, st.charge_basis, st.rate, bd.bed_no, {LOC_COLS},
                    sn.id AS station_id, sn.name AS station, b.bill_no, b.net AS bill_net, b.paid AS bill_paid
             FROM admissions a JOIN encounters e ON e.id = a.encounter_id JOIN patients p ON p.id = a.patient_id
             JOIN doctors d ON d.id = e.doctor_id LEFT JOIN departments dep ON dep.id = e.department_id
             LEFT JOIN bed_stays st ON st.id = (SELECT MAX(id) FROM bed_stays WHERE admission_id = a.id)
             LEFT JOIN ip_beds bd ON bd.id = st.bed_id {loc_join("bd", "sn")} LEFT JOIN bills b ON b.id = a.bill_id"""


def get_admission(aid):
    a = get_db().execute(f"{ADM_SQL} WHERE a.id = ? AND p.deleted = 0", (aid,)).fetchone()
    if a is None:
        abort(404)
    return a


def admission_of(db, eid):
    return db.execute(f"{ADM_SQL} WHERE a.encounter_id = ?", (eid,)).fetchone() if eid else None


def current_admission(db, pid):
    return db.execute(f"{ADM_SQL} WHERE a.patient_id = ? AND a.status IN {CURRENT}", (pid,)).fetchone()


def inpatients(db, where="", params=(), statuses=CURRENT):
    marks = ",".join("?" * len(statuses))
    return db.execute(f"""{ADM_SQL} WHERE a.status IN ({marks}) AND p.deleted = 0 {where}
                          ORDER BY sn.name, w.id IS NULL, COALESCE(w.name, rm.room_no), bd.bed_no, a.admitted_at""", [*statuses, *params]).fetchall()


def stay_days(a):
    end = parse(a["discharged_at"]) if a["discharged_at"] else datetime.now()
    return (end.date() - parse(a["admitted_at"]).date()).days + 1


def stays(db, aid):
    return db.execute(f"""SELECT st.*, b.bed_no, {LOC_COLS}, u.full_name AS by_name FROM bed_stays st
                         JOIN ip_beds b ON b.id = st.bed_id {loc_join()}
                         LEFT JOIN users u ON u.id = st.created_by WHERE st.admission_id = ? ORDER BY st.id""", (aid,)).fetchall()


def bed_charges(db, a, until=None):
    """Bed charge lines up to `until` (default now): [{description, qty, unit, rate, amount}]."""
    end = parse(until) if until else datetime.now()
    rows = stays(db, a["id"])
    segs = [(r, parse(r["from_at"]), min(parse(r["to_at"]), end) if r["to_at"] else end) for r in rows]
    qty = {r["id"]: 0 for r in rows}
    for r, s, t in segs:
        if r["charge_basis"] == "Per hour":
            hours = math.ceil(max((t - s).total_seconds(), 0) / 3600)
            qty[r["id"]] = max(hours, r["min_hours"] or 1)
    if segs:
        first = segs[0][1].date()
        last = end.date() - timedelta(days=1) if end.date() > first else first
        d = first
        while d <= last:
            point = min(datetime.combine(d, datetime.max.time()).replace(microsecond=0), end)
            seg = None
            for r, s, t in segs:  # the bed at the end of the day (latest stay that covers that moment)
                if s <= point and (point <= t):
                    seg = r
            if seg is None:
                seg = segs[-1][0]
            if seg["charge_basis"] == "Per day":
                qty[seg["id"]] += 1
            d += timedelta(days=1)
    out = []
    for r in rows:
        n = qty[r["id"]]
        if n:
            unit = "hour" if r["charge_basis"] == "Per hour" else "day"
            out.append({"stay_id": r["id"], "qty": n, "unit": unit, "rate": r["rate"], "amount": round(n * r["rate"], 2),
                        "description": f"Bed charges – {r['category']}, {r['ward']} {r['bed_no']} "
                                       f"({n} {unit}{'s' if n != 1 else ''} × {r['rate']:.2f})"})
    return out


def open_account(db, a):
    """Running totals of the IP account: posted charges, bed charges (estimate until the final bill), payments."""
    from .billing import bill_lines
    items, pays = bill_lines(a["bill_id"])
    services = [i for i in items if i["service"] != "bed"]
    bed_posted = [i for i in items if i["service"] == "bed"]
    estimate = [] if a["final_at"] else bed_charges(db, a)
    b = db.execute("SELECT * FROM bills WHERE id = ?", (a["bill_id"],)).fetchone()
    bed_total = sum(i["amount"] for i in bed_posted) if a["final_at"] else sum(x["amount"] for x in estimate)
    service_total = sum(i["amount"] for i in services)
    total = round(service_total + bed_total - b["discount"], 2)
    others = db.execute("""SELECT * FROM bills WHERE encounter_id = ? AND id != ? AND status != 'Cancelled'
                           ORDER BY id""", (a["encounter_id"], a["bill_id"])).fetchall()
    return {"bill": b, "services": services, "bed_posted": bed_posted, "estimate": estimate, "payments": pays,
            "service_total": round(service_total, 2), "bed_total": round(bed_total, 2), "total": total,
            "paid": round(b["paid"], 2), "balance": round(total - b["paid"], 2), "others": others,
            "others_due": round(sum(o["net"] - o["paid"] for o in others), 2)}


def post_orders(db, e, order_ids):
    """Services ordered for an inpatient go straight onto the running IP account."""
    from .billing import recalc
    a = admission_of(db, e["id"])
    for oid in order_ids:
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (oid,)).fetchone()
        db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id)
                      VALUES (?, 'order', ?, ?, ?, ?, ?)""",
                   (a["bill_id"], f"{o['category_name']} – {o['service_name']} ({o['service_code']})",
                    o["qty"], o["rate"], o["amount"], oid))
        db.execute("UPDATE service_orders SET bill_id = ? WHERE id = ?", (a["bill_id"], oid))
    recalc(db, a["bill_id"])


def can_order(db, e):
    """(ok, message) for ordering services on an encounter: an IP account with a final bill takes no charges."""
    if e["encounter_type"] != "IP":
        return True, None
    a = admission_of(db, e["id"])
    if a is None or a["status"] not in CURRENT:
        return False, "The patient is not admitted."
    if a["final_at"]:
        return False, "The final bill is prepared: IP Billing must reopen it before more services are charged."
    return True, None


def unpost_order(db, o):
    """Cancelling an inpatient's order takes it off the IP account (before the final bill)."""
    from .billing import recalc
    a = db.execute("SELECT * FROM admissions WHERE bill_id = ?", (o["bill_id"],)).fetchone()
    if a is None:
        return False, "Not an inpatient account."
    if a["final_at"]:
        return False, "The final bill is prepared: IP Billing must reopen it first."
    db.execute("DELETE FROM bill_items WHERE bill_id = ? AND order_id = ?", (o["bill_id"], o["id"]))
    db.execute("UPDATE service_orders SET bill_id = NULL WHERE id = ?", (o["id"],))
    recalc(db, o["bill_id"])
    return True, None


def doctors(db):
    return db.execute("""SELECT d.id, d.full_name, d.department_id, dep.name AS department FROM doctors d
                         LEFT JOIN departments dep ON dep.id = d.department_id WHERE d.active = 1
                         ORDER BY d.full_name""").fetchall()


def departments(db):
    return db.execute("SELECT id, name FROM departments WHERE active = 1 ORDER BY name").fetchall()


def categories(db, active_only=True):
    return db.execute(f"SELECT * FROM ip_bed_categories {'WHERE active = 1' if active_only else ''} ORDER BY rate, name").fetchall()


def stations(db, active_only=True):
    return db.execute(f"SELECT * FROM ip_stations {'WHERE active = 1' if active_only else ''} ORDER BY name").fetchall()


def pending_request(db, pid):
    return db.execute("""SELECT r.*, d.full_name AS doctor_name, c.name AS category, u.full_name AS by_name
                         FROM admission_requests r JOIN doctors d ON d.id = r.doctor_id
                         LEFT JOIN ip_bed_categories c ON c.id = r.category_id LEFT JOIN users u ON u.id = r.requested_by
                         WHERE r.patient_id = ? AND r.status = 'Requested' ORDER BY r.id DESC LIMIT 1""", (pid,)).fetchone()


def chart_context(db, p, e):
    """For the EMR chart: the admission of an IP visit, or the admission request panel of an OP / ER visit."""
    req = pending_request(db, p["id"])
    return {"admission": admission_of(db, e["id"]) if e and e["encounter_type"] == "IP" else None,
            "adm_request": req, "adm_current": current_admission(db, p["id"]),
            "adm_request_counts": order_counts(db, [req["id"]]).get(req["id"], (0, 0)) if req else (0, 0),
            "ip_doctors": doctors(db), "ip_departments": departments(db), "ip_categories": categories(db),
            "adm_priorities": PRIORITIES, "discharge_types": DISCHARGE_TYPES}


# ---------------- Master → IP Setup ----------------

def _flash_errors(errors):
    for m in errors:
        flash(m, "error")
    return bool(errors)


def _setup_page(kind, **kw):
    return render_template("ip/setup.html", kind=kind, **kw)


def _save(db, table, key, d, audit_name):
    """Insert or update a master row; returns its id."""
    if key:
        db.execute(f"UPDATE {table} SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), key])
        audit("update", audit_name, key)
        return key
    key = db.execute(f"INSERT INTO {table} ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})", list(d.values())).lastrowid
    audit("create", audit_name, key)
    return key


def _occupied(db, where, params):
    return db.execute(f"""SELECT 1 FROM bed_stays st JOIN ip_beds b ON b.id = st.bed_id
                          WHERE st.to_at IS NULL AND {where}""", params).fetchone() is not None


def floors(db, active_only=True):
    return db.execute(f"""SELECT f.*, bl.name AS building, bl.active AS building_active FROM ip_floors f
                          JOIN ip_buildings bl ON bl.id = f.building_id
                          {'WHERE f.active = 1 AND bl.active = 1' if active_only else ''}
                          ORDER BY bl.name, f.sort_order, f.name""").fetchall()


def locations(db):
    """Where beds go: active units / wards and rooms, as (value, label) – value 'w<id>' or 'r<id>'."""
    out = [(f"w{r['id']}", f"{r['station']} · {r['name']} (unit / ward)") for r in db.execute(
        """SELECT w.id, w.name, s.name AS station FROM ip_wards w JOIN ip_stations s ON s.id = w.station_id
           WHERE w.active = 1 AND s.active = 1 ORDER BY s.name, w.name""")]
    out += [(f"r{r['id']}", f"{r['station']} · Room {r['room_no']} ({r['occupancy'].lower()}, {r['capacity']} bed"
             f"{'s' if r['capacity'] != 1 else ''})") for r in db.execute(
        """SELECT r.*, s.name AS station FROM ip_rooms r JOIN ip_stations s ON s.id = r.station_id
           WHERE r.active = 1 AND s.active = 1 ORDER BY s.name, r.room_no""")]
    return out


@ipsetup.route("/", endpoint="hierarchy")
@ipsetup.route("/hierarchy", endpoint="hierarchy")
@requires("ip_setup", "view")
def hierarchy_view():
    """Bed Master: Building → Floor → Nursing Station → Unit / Ward or Room → Bed."""
    db = get_db()
    beds_ = db.execute(f"{BED_SQL} ORDER BY {BED_ORDER}").fetchall()
    by_ward, by_room = {}, {}
    for b in beds_:
        (by_ward.setdefault(b["ward_id"], []) if b["ward_id"] else by_room.setdefault(b["room_id"], [])).append(b)
    wards_ = db.execute("SELECT * FROM ip_wards ORDER BY active DESC, name").fetchall()
    rooms_ = db.execute("SELECT * FROM ip_rooms ORDER BY active DESC, room_no").fetchall()
    stations_ = db.execute("SELECT * FROM ip_stations ORDER BY active DESC, name").fetchall()
    tree = []
    for bld in db.execute("SELECT * FROM ip_buildings ORDER BY active DESC, name").fetchall():
        fls = []
        for f in db.execute("SELECT * FROM ip_floors WHERE building_id = ? ORDER BY sort_order, name", (bld["id"],)):
            sts = [{"station": s_, "wards": [(w, by_ward.get(w["id"], [])) for w in wards_ if w["station_id"] == s_["id"]],
                    "rooms": [(r, by_room.get(r["id"], [])) for r in rooms_ if r["station_id"] == s_["id"]]}
                   for s_ in stations_ if s_["floor_id"] == f["id"]]
            fls.append((f, sts))
        tree.append((bld, fls))
    loose = [{"station": s_, "wards": [(w, by_ward.get(w["id"], [])) for w in wards_ if w["station_id"] == s_["id"]],
              "rooms": [(r, by_room.get(r["id"], [])) for r in rooms_ if r["station_id"] == s_["id"]]}
             for s_ in stations_ if not s_["floor_id"]]
    summary = {}
    for b in beds_:
        summary[bed_state(b)] = summary.get(bed_state(b), 0) + 1
    return _setup_page("hierarchy", tree=tree, loose=loose, state=bed_state, summary=summary, total=len(beds_), rid=None)


@ipsetup.route("/categories", methods=("GET", "POST"), endpoint="categories")
@ipsetup.route("/categories/<int:cid>", methods=("GET", "POST"), endpoint="categories")
@requires("ip_setup", "view")
def categories_view(cid=None):
    db = get_db()
    current = db.execute("SELECT * FROM ip_bed_categories WHERE id = ?", (cid,)).fetchone() if cid else None
    if cid and current is None:
        abort(404)
    if request.method == "POST":
        require("ip_setup", "edit" if cid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:80], "charge_basis": f.get("charge_basis"),
             "rate": money(f.get("rate")), "min_hours": f.get("min_hours", type=int) or 1,
             "deposit_required": 1 if f.get("deposit_required") else 0, "deposit_amount": money(f.get("deposit_amount")) or 0,
             "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM ip_bed_categories WHERE name = ? COLLATE NOCASE AND id != ?", (d["name"], cid or 0)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if d["charge_basis"] not in BASES:
            errors.append("Choose the charge basis.")
        if d["rate"] is None or d["rate"] < 0:
            errors.append("Enter the rate (0 or more).")
        if not 1 <= d["min_hours"] <= 72:
            errors.append("Minimum hours must be 1 to 72.")
        if d["deposit_required"] and d["deposit_amount"] <= 0:
            errors.append("Enter the deposit amount, or untick 'Deposit required'.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            _save(db, "ip_bed_categories", cid, d, "ip_bed_category")
            db.commit()
            flash(f"Bed category {d['name']} saved. Beds admitted from now on use these charges.", "success")
            return redirect(url_for("ipsetup.categories"))
    rows = db.execute("""SELECT c.*, (SELECT COUNT(*) FROM ip_beds b WHERE b.category_id = c.id AND b.active = 1) AS beds
                         FROM ip_bed_categories c ORDER BY c.active DESC, c.rate, c.name""").fetchall()
    return _setup_page("categories", rows=rows, rid=cid, bases=BASES,
                       current=current or {"active": 1, "charge_basis": "Per day", "min_hours": 1})


@ipsetup.route("/buildings", methods=("GET", "POST"), endpoint="buildings")
@ipsetup.route("/buildings/<int:bid>", methods=("GET", "POST"), endpoint="buildings")
@requires("ip_setup", "view")
def buildings_view(bid=None):
    """Buildings and their floors (one page: a building form and a floor form)."""
    db = get_db()
    current = db.execute("SELECT * FROM ip_buildings WHERE id = ?", (bid,)).fetchone() if bid else None
    if bid and current is None:
        abort(404)
    fid = request.values.get("floor_id", type=int)
    floor = db.execute("SELECT * FROM ip_floors WHERE id = ?", (fid,)).fetchone() if fid else None
    if fid and floor is None:
        abort(404)
    if request.method == "POST" and request.form.get("what") == "floor":
        require("ip_setup", "edit" if fid else "create")
        f = request.form
        d = {"building_id": f.get("building_id", type=int), "name": " ".join(f.get("name", "").split())[:40],
             "sort_order": f.get("sort_order", type=int) or 0, "active": 1 if f.get("active") else 0}
        errors = []
        if not db.execute("SELECT 1 FROM ip_buildings WHERE id = ? AND active = 1", (d["building_id"],)).fetchone():
            errors.append("Choose the building.")
        if not d["name"]:
            errors.append("Enter the floor name (e.g. Ground floor, 1st floor).")
        elif db.execute("SELECT 1 FROM ip_floors WHERE building_id = ? AND name = ? COLLATE NOCASE AND id != ?",
                        (d["building_id"], d["name"], fid or 0)).fetchone():
            errors.append(f"{d['name']} is already a floor of this building.")
        if fid and not d["active"] and _occupied(db, """(b.ward_id IN (SELECT w.id FROM ip_wards w JOIN ip_stations s ON s.id = w.station_id
                       WHERE s.floor_id = ?) OR b.room_id IN (SELECT r.id FROM ip_rooms r JOIN ip_stations s ON s.id = r.station_id
                       WHERE s.floor_id = ?))""", (fid, fid)):
            errors.append("Patients are admitted on this floor: transfer them before making it inactive.")
        if _flash_errors(errors):
            floor = {**(dict(floor) if floor else {}), **d}
        else:
            _save(db, "ip_floors", fid, d, "ip_floor")
            db.commit()
            flash(f"Floor {d['name']} saved.", "success")
            return redirect(url_for("ipsetup.buildings"))
    elif request.method == "POST":
        require("ip_setup", "edit" if bid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:80], "code": f.get("code", "").strip().upper()[:12] or None,
             "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM ip_buildings WHERE name = ? COLLATE NOCASE AND id != ?", (d["name"], bid or 0)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if bid and not d["active"] and db.execute("""SELECT 1 FROM ip_stations s JOIN ip_floors f ON f.id = s.floor_id
                                                     WHERE f.building_id = ? AND s.active = 1""", (bid,)).fetchone():
            errors.append("The building has active nursing stations: make them inactive (or move them) first.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            _save(db, "ip_buildings", bid, d, "ip_building")
            db.commit()
            flash(f"Building {d['name']} saved.", "success")
            return redirect(url_for("ipsetup.buildings"))
    rows = db.execute("""SELECT bl.*, (SELECT COUNT(*) FROM ip_floors f WHERE f.building_id = bl.id) AS n_floors
                         FROM ip_buildings bl ORDER BY bl.active DESC, bl.name""").fetchall()
    floor_rows = db.execute("""SELECT f.*, bl.name AS building,
                                      (SELECT COUNT(*) FROM ip_stations s WHERE s.floor_id = f.id AND s.active = 1) AS stations
                               FROM ip_floors f JOIN ip_buildings bl ON bl.id = f.building_id
                               ORDER BY bl.name, f.sort_order, f.name""").fetchall()
    return _setup_page("buildings", rows=rows, floor_rows=floor_rows, rid=bid, fid=fid,
                       current=current or {"active": 1}, floor=floor or {"active": 1, "building_id": bid},
                       buildings=db.execute("SELECT * FROM ip_buildings WHERE active = 1 ORDER BY name").fetchall())


@ipsetup.route("/stations", methods=("GET", "POST"), endpoint="stations")
@ipsetup.route("/stations/<int:sid>", methods=("GET", "POST"), endpoint="stations")
@requires("ip_setup", "view")
def stations_view(sid=None):
    db = get_db()
    current = db.execute("SELECT * FROM ip_stations WHERE id = ?", (sid,)).fetchone() if sid else None
    if sid and current is None:
        abort(404)
    if request.method == "POST":
        require("ip_setup", "edit" if sid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:80], "code": f.get("code", "").strip().upper()[:12] or None,
             "floor_id": f.get("floor_id", type=int), "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM ip_stations WHERE name = ? COLLATE NOCASE AND id != ?", (d["name"], sid or 0)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if not any(fl["id"] == d["floor_id"] for fl in floors(db)):
            errors.append("Choose the building and floor of the nursing station.")
        if sid and not d["active"] and _occupied(db, """(b.ward_id IN (SELECT id FROM ip_wards WHERE station_id = ?)
                                                         OR b.room_id IN (SELECT id FROM ip_rooms WHERE station_id = ?))""",
                                                  (sid, sid)):
            errors.append("Patients are admitted in this station: transfer them before making it inactive.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            _save(db, "ip_stations", sid, d, "ip_station")
            db.commit()
            flash(f"Nursing station {d['name']} saved.", "success")
            return redirect(url_for("ipsetup.stations"))
    rows = db.execute("""SELECT s.*, f.name AS floor, bl.name AS building,
                                (SELECT COUNT(*) FROM ip_wards w WHERE w.station_id = s.id AND w.active = 1) AS wards,
                                (SELECT COUNT(*) FROM ip_rooms r WHERE r.station_id = s.id AND r.active = 1) AS rooms,
                                (SELECT COUNT(*) FROM ip_beds b LEFT JOIN ip_wards w ON w.id = b.ward_id
                                 LEFT JOIN ip_rooms r ON r.id = b.room_id
                                 WHERE COALESCE(w.station_id, r.station_id) = s.id AND b.active = 1) AS beds
                         FROM ip_stations s LEFT JOIN ip_floors f ON f.id = s.floor_id
                         LEFT JOIN ip_buildings bl ON bl.id = f.building_id
                         ORDER BY s.active DESC, bl.name, f.sort_order, s.name""").fetchall()
    return _setup_page("stations", rows=rows, rid=sid, current=current or {"active": 1}, floors=floors(db))


@ipsetup.route("/wards", methods=("GET", "POST"))
@ipsetup.route("/wards/<int:wid>", methods=("GET", "POST"))
@requires("ip_setup", "view")
def wards(wid=None):
    """Units / wards (ICU, general wards): beds straight in the unit, no rooms."""
    db = get_db()
    current = db.execute("SELECT * FROM ip_wards WHERE id = ?", (wid,)).fetchone() if wid else None
    if wid and current is None:
        abort(404)
    if request.method == "POST":
        require("ip_setup", "edit" if wid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:80], "station_id": f.get("station_id", type=int),
             "department_id": f.get("department_id", type=int), "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM ip_wards WHERE name = ? COLLATE NOCASE AND id != ?", (d["name"], wid or 0)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if not db.execute("SELECT 1 FROM ip_stations WHERE id = ? AND active = 1", (d["station_id"],)).fetchone():
            errors.append("Choose the nursing station.")
        if wid and not d["active"] and _occupied(db, "b.ward_id = ?", (wid,)):
            errors.append("Patients are admitted in this unit: transfer them before making it inactive.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            _save(db, "ip_wards", wid, d, "ip_ward")
            db.commit()
            flash(f"Unit / ward {d['name']} saved.", "success")
            return redirect(url_for("ipsetup.wards"))
    rows = db.execute("""SELECT w.*, s.name AS station, dep.name AS department, f.name AS floor_name,
                                (SELECT COUNT(*) FROM ip_beds b WHERE b.ward_id = w.id AND b.active = 1) AS beds
                         FROM ip_wards w JOIN ip_stations s ON s.id = w.station_id
                         LEFT JOIN ip_floors f ON f.id = s.floor_id LEFT JOIN departments dep ON dep.id = w.department_id
                         ORDER BY w.active DESC, s.name, w.name""").fetchall()
    return _setup_page("wards", rows=rows, rid=wid, current=current or {"active": 1}, stations=stations(db),
                       departments=departments(db))


@ipsetup.route("/rooms", methods=("GET", "POST"))
@ipsetup.route("/rooms/<int:rid>", methods=("GET", "POST"))
@requires("ip_setup", "view")
def rooms(rid=None):
    """Rooms of a nursing station (no unit / ward): single, dual, triple or multi occupancy – the room's beds."""
    db = get_db()
    current = db.execute("SELECT * FROM ip_rooms WHERE id = ?", (rid,)).fetchone() if rid else None
    if rid and current is None:
        abort(404)
    if request.method == "POST":
        require("ip_setup", "edit" if rid else "create")
        f = request.form
        occ = f.get("occupancy")
        d = {"station_id": f.get("station_id", type=int), "room_no": f.get("room_no", "").strip().upper()[:20],
             "occupancy": occ, "capacity": OCCUPANCY.get(occ, 0) if occ != "Multi" else (f.get("capacity", type=int) or 0),
             "department_id": f.get("department_id", type=int), "active": 1 if f.get("active") else 0}
        cat = f.get("category_id", type=int)
        errors = []
        if not db.execute("SELECT 1 FROM ip_stations WHERE id = ? AND active = 1", (d["station_id"],)).fetchone():
            errors.append("Choose the nursing station.")
        if not d["room_no"]:
            errors.append("Enter the room number.")
        elif db.execute("SELECT 1 FROM ip_rooms WHERE station_id = ? AND room_no = ? COLLATE NOCASE AND id != ?",
                        (d["station_id"], d["room_no"], rid or 0)).fetchone():
            errors.append(f"Room {d['room_no']} is already in this nursing station.")
        if occ not in OCCUPANCY:
            errors.append("Choose the occupancy.")
        elif occ == "Multi" and not 4 <= d["capacity"] <= 12:
            errors.append("A multi-occupancy room has 4 to 12 beds.")
        if rid:
            n = db.execute("SELECT COUNT(*) FROM ip_beds WHERE room_id = ? AND active = 1", (rid,)).fetchone()[0]
            if d["capacity"] and n > d["capacity"]:
                errors.append(f"The room has {n} active beds: make some inactive before lowering the occupancy.")
            if not d["active"] and _occupied(db, "b.room_id = ?", (rid,)):
                errors.append("Patients are admitted in this room: transfer them before making it inactive.")
        elif not db.execute("SELECT 1 FROM ip_bed_categories WHERE id = ? AND active = 1", (cat,)).fetchone():
            errors.append("Choose the bed category of the room's beds.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d, "category_id": cat}
        else:
            new = rid is None
            rid = _save(db, "ip_rooms", rid, d, "ip_room")
            numbers = room_bed_numbers(d["room_no"], d["capacity"]) if new else []
            for n_ in numbers:  # the room's beds are created with it
                bed = db.execute("INSERT INTO ip_beds (room_id, bed_no, category_id) VALUES (?, ?, ?)", (rid, n_, cat)).lastrowid
                audit("create", "ip_bed", bed)
            db.commit()
            flash(f"Room {d['room_no']} saved" + (f" with bed{'s' if len(numbers) > 1 else ''} {', '.join(numbers)}." if numbers
                                                 else "."), "success")
            return redirect(url_for("ipsetup.rooms"))
    rows = db.execute("""SELECT r.*, s.name AS station, f.name AS floor_name, dep.name AS department,
                                (SELECT COUNT(*) FROM ip_beds b WHERE b.room_id = r.id AND b.active = 1) AS beds
                         FROM ip_rooms r JOIN ip_stations s ON s.id = r.station_id
                         LEFT JOIN ip_floors f ON f.id = s.floor_id LEFT JOIN departments dep ON dep.id = r.department_id
                         ORDER BY r.active DESC, s.name, r.room_no""").fetchall()
    return _setup_page("rooms", rows=rows, rid=rid, current=current or {"active": 1, "occupancy": "Single"},
                       stations=stations(db), departments=departments(db), cats=categories(db), occupancies=OCCUPANCY)


@ipsetup.route("/beds", methods=("GET", "POST"))
@ipsetup.route("/beds/<int:bid>", methods=("GET", "POST"))
@requires("ip_setup", "view")
def beds(bid=None):
    db = get_db()
    current = db.execute("SELECT * FROM ip_beds WHERE id = ?", (bid,)).fetchone() if bid else None
    if bid and current is None:
        abort(404)
    loc_filter = request.args.get("loc", "")
    if request.method == "POST":
        require("ip_setup", "edit" if bid else "create")
        f = request.form
        loc = f.get("loc", "")
        ward_id = int(loc[1:]) if loc[:1] == "w" and loc[1:].isdigit() else None
        room_id = int(loc[1:]) if loc[:1] == "r" and loc[1:].isdigit() else None
        d = {"ward_id": ward_id, "room_id": room_id, "category_id": f.get("category_id", type=int),
             "active": 1 if f.get("active") else 0}
        numbers = [n.strip().upper()[:20] for n in f.get("bed_no", "").replace("\n", ",").split(",") if n.strip()]
        errors = []
        room = db.execute("SELECT * FROM ip_rooms WHERE id = ? AND active = 1", (room_id,)).fetchone() if room_id else None
        station = None
        if ward_id:
            station = db.execute("SELECT station_id FROM ip_wards WHERE id = ? AND active = 1", (ward_id,)).fetchone()
        elif room:
            station = room
        if station is None:
            errors.append("Choose the unit / ward or room.")
        if not db.execute("SELECT 1 FROM ip_bed_categories WHERE id = ? AND active = 1", (d["category_id"],)).fetchone():
            errors.append("Choose the bed category.")
        if not numbers:
            errors.append("Enter the bed number" + ("" if bid else " (several separated by commas)") + ".")
        elif bid and len(numbers) > 1:
            errors.append("One bed number when editing a bed.")
        elif len(set(numbers)) != len(numbers):
            errors.append("A bed number is repeated.")
        elif station is not None:
            for n in numbers:  # bed numbers are unique within the nursing station
                if db.execute("""SELECT 1 FROM ip_beds b LEFT JOIN ip_wards w ON w.id = b.ward_id
                                 LEFT JOIN ip_rooms r ON r.id = b.room_id
                                 WHERE COALESCE(w.station_id, r.station_id) = ? AND b.bed_no = ? COLLATE NOCASE AND b.id != ?""",
                              (station["station_id"], n, bid or 0)).fetchone():
                    errors.append(f"Bed {n} is already in this nursing station.")
        if room and d["active"]:
            n = db.execute("SELECT COUNT(*) FROM ip_beds WHERE room_id = ? AND active = 1 AND id != ?",
                           (room["id"], bid or 0)).fetchone()[0]
            if n + len(numbers) > room["capacity"]:
                errors.append(f"Room {room['room_no']} is {room['occupancy'].lower()} occupancy ({room['capacity']} bed"
                              f"{'s' if room['capacity'] != 1 else ''}) and has {n} already.")
        moved = bid and (current["ward_id"], current["room_id"]) != (ward_id, room_id)
        if (moved or bid and not d["active"]) and _occupied(db, "b.id = ?", (bid,)):
            errors.append("A patient is in this bed: transfer the patient first.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d, "bed_no": f.get("bed_no", "")}
            loc_filter = loc_filter or loc
        else:
            if bid:
                _save(db, "ip_beds", bid, {**d, "bed_no": numbers[0]}, "ip_bed")
            else:
                for n in numbers:
                    _save(db, "ip_beds", None, {**d, "bed_no": n}, "ip_bed")
            db.commit()
            flash(f"Bed{'s' if len(numbers) > 1 else ''} {', '.join(numbers)} saved.", "success")
            return redirect(url_for("ipsetup.beds", loc=loc))
    where, params = "", []
    if loc_filter[:1] in ("w", "r") and loc_filter[1:].isdigit():
        where, params = f"WHERE b.{'ward_id' if loc_filter[0] == 'w' else 'room_id'} = ?", [int(loc_filter[1:])]
    rows = db.execute(f"{BED_SQL} {where} ORDER BY {BED_ORDER}", params).fetchall()
    cur = dict(current) if current else {}
    cur_loc = f"w{cur['ward_id']}" if cur.get("ward_id") else (f"r{cur['room_id']}" if cur.get("room_id") else "")
    return _setup_page("beds", rows=rows, rid=bid, loc_filter=loc_filter, locs=locations(db), cats=categories(db),
                       state=bed_state, current=current or {"active": 1}, cur_loc=cur_loc or loc_filter)


# ---------------- EMR: admission request, discharge advice ----------------

def _chart_back(pid, eid):
    return redirect(url_for("emr.chart", pid=pid, eid=eid))


@ipemr.route("/encounter/<int:eid>/request", methods=("POST",))
@requires("emr_patients", "consult")
def request_admission(eid):
    from .encounters import get_encounter
    e = get_encounter(eid)
    db = get_db()
    f = request.form
    d = {"doctor_id": f.get("doctor_id", type=int), "department_id": f.get("department_id", type=int),
         "category_id": f.get("category_id", type=int), "priority": f.get("priority"),
         "expected_date": f.get("expected_date") or date.today().isoformat(),
         "reason": f.get("reason", "").strip()[:300], "notes": f.get("notes", "").strip()[:500] or None}
    errors = []
    if e["encounter_type"] == "IP" or e["status"] == "Cancelled":
        errors.append("Admission is requested from an outpatient or emergency visit.")
    if current_admission(db, e["patient_id"]):
        errors.append("The patient is already admitted.")
    if pending_request(db, e["patient_id"]):
        errors.append("An admission request is already waiting for ADT.")
    if not db.execute("SELECT 1 FROM doctors WHERE id = ? AND active = 1", (d["doctor_id"],)).fetchone():
        errors.append("Choose the admitting doctor.")
    if d["category_id"] and not db.execute("SELECT 1 FROM ip_bed_categories WHERE id = ? AND active = 1",
                                           (d["category_id"],)).fetchone():
        errors.append("Choose a valid bed category.")
    if d["priority"] not in PRIORITIES:
        errors.append("Choose the priority.")
    if d["expected_date"] < date.today().isoformat():
        errors.append("The expected admission date can't be in the past.")
    if not d["reason"]:
        errors.append("Enter the reason for admission / provisional diagnosis.")
    if not _flash_errors(errors):
        rid = db.execute("""INSERT INTO admission_requests (patient_id, encounter_id, doctor_id, department_id, category_id,
                            priority, expected_date, reason, notes, requested_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (e["patient_id"], eid, *d.values(), g.user["id"])).lastrowid
        audit("create", "admission_request", rid)
        db.commit()
        flash("Admission requested: ADT will allocate the bed. Add the admission orders now (optional).", "success")
        return redirect(url_for("ipemr.request_orders", rid=rid))
    return _chart_back(e["patient_id"], eid)


# ---------------- admission orders (written with the request, placed on admission) ----------------

def request_orders_of(db, rid, status="Pending"):
    return db.execute("""SELECT o.*, u.full_name AS by_name FROM admission_request_orders o
                         LEFT JOIN users u ON u.id = o.created_by
                         WHERE o.request_id = ? AND o.status = ? ORDER BY o.kind DESC, o.id""", (rid, status)).fetchall()


def order_counts(db, rids):
    """{request id: (services, medicines)} still waiting to be placed."""
    out = {}
    if rids:
        for r in db.execute(f"""SELECT request_id, SUM(kind = 'service'), SUM(kind = 'medicine')
                                FROM admission_request_orders WHERE status = 'Pending'
                                AND request_id IN ({','.join('?' * len(rids))}) GROUP BY request_id""", list(rids)):
            out[r[0]] = (r[1] or 0, r[2] or 0)
    return out


def _open_request(rid):
    """The waiting request, for writing its admission orders (the doctor's patients only)."""
    from .emr import chart_patient
    db = get_db()
    r = db.execute(f"{REQ_SQL} WHERE r.id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    chart_patient(r["patient_id"])
    return db, r


@ipemr.route("/request/<int:rid>/orders")
@requires("emr_patients", "view")
def request_orders(rid):
    from .fields import lookups
    from .orders import PRIORITIES as ORDER_PRIORITIES, categories_list
    db, r = _open_request(rid)
    lk = lookups()
    p = db.execute("SELECT * FROM patients WHERE id = ?", (r["patient_id"],)).fetchone()
    placed = request_orders_of(db, rid, "Placed") + request_orders_of(db, rid, "Not placed")
    return render_template("ip/request_orders.html", r=r, p=p, orders=request_orders_of(db, rid), placed=placed,
                           editable=r["status"] == "Requested" and can("emr_patients", "consult"),
                           order_categories=categories_list(db, active_only=True), priorities=ORDER_PRIORITIES,
                           routes=lk["med_route"], frequencies=lk["med_frequency"])


def _editable_request(rid):
    db, r = _open_request(rid)
    if r["status"] != "Requested":
        flash("The request is no longer waiting: admission orders can't be changed.", "error")
        return db, None
    return db, r


@ipemr.route("/request/<int:rid>/services", methods=("POST",))
@requires("emr_patients", "consult")
def request_services(rid):
    from .orders import service_lines
    db, r = _editable_request(rid)
    if r:
        f = request.form
        already = {x["service_id"] for x in request_orders_of(db, rid) if x["kind"] == "service"}
        lines, errors = service_lines(db, zip(f.getlist("svc_id"), f.getlist("svc_qty"), f.getlist("svc_priority"),
                                              f.getlist("svc_note")), already)
        errors = [m.replace("in this visit", "for admission") for m in errors]
        if not _flash_errors(errors or ([] if lines else ["Choose at least one service."])):
            for sv, qty, prio, note in lines:
                db.execute("""INSERT INTO admission_request_orders (request_id, kind, service_id, service_code, service_name,
                                  category_name, qty, priority, note, created_by) VALUES (?, 'service', ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (rid, sv["id"], sv["code"], sv["name"], sv["category"], qty, prio, note, g.user["id"]))
            audit("admission_orders", "admission_request", rid)
            db.commit()
            flash(f"{len(lines)} service{'s' if len(lines) != 1 else ''} added to the admission orders.", "success")
    return redirect(url_for("ipemr.request_orders", rid=rid))


@ipemr.route("/request/<int:rid>/medicine", methods=("POST",))
@requires("emr_patients", "consult")
def request_medicine(rid):
    from .emr import check_prescription
    db, r = _editable_request(rid)
    if r:
        f = request.form
        data, found, rx_alerts, error = check_prescription(db, r["patient_id"], f)
        if error:
            flash(error, "error")
        else:
            db.execute("""INSERT INTO admission_request_orders (request_id, kind, generic_id, dose_id, item_id, drug, dose,
                              route, frequency, duration, instructions, allergy_reason, interaction_reason, created_by)
                          VALUES (?, 'medicine', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (rid, data.get("generic_id"), data.get("dose_id"), data.get("item_id"), data["drug"], data["dose"],
                        data["route"], data["frequency"], data["duration"], data["instructions"],
                        f.get("allergy_reason", "").strip()[:300] if found else None,
                        f.get("interaction_reason", "").strip()[:300] if rx_alerts else None, g.user["id"]))
            audit("admission_orders", "admission_request", rid)
            db.commit()
            flash(f"{data['drug']} added to the admission orders.", "success")
    return redirect(url_for("ipemr.request_orders", rid=rid))


@ipemr.route("/request/order/<int:oid>/remove", methods=("POST",))
@requires("emr_patients", "consult")
def remove_request_order(oid):
    db = get_db()
    o = db.execute("SELECT * FROM admission_request_orders WHERE id = ?", (oid,)).fetchone()
    if o is None:
        abort(404)
    db, r = _editable_request(o["request_id"])
    if r and o["status"] == "Pending":
        db.execute("UPDATE admission_request_orders SET status = 'Removed' WHERE id = ?", (oid,))
        audit("admission_orders", "admission_request", r["id"])
        db.commit()
        flash(f"{o['service_name'] or o['drug']} removed from the admission orders.", "success")
    return redirect(url_for("ipemr.request_orders", rid=o["request_id"]))


def apply_request_orders(db, rid, e, ids):
    """The ward nurse executes admission orders (ids) after the patient arrived in the bed: services are placed on
    the IP visit and its account (so the lab collects the sample and imaging acknowledges them), medicines go to the
    Inpatient Panel. Returns (services placed, medicines placed, [names not placed])."""
    from .allergies import matches, record_overrides
    from . import interactions as ix
    from .orders import place_services
    rows = [o for o in request_orders_of(db, rid) if o["id"] in set(ids)]
    by, at = g.user["id"], now()
    skipped = []
    svc = [o for o in rows if o["kind"] == "service"]
    placed_ids = []
    for o in svc:  # one at a time, so a service that is no longer available doesn't hold up the others
        _no, placed, errors = place_services(db, e, [(o["service_id"], o["qty"], o["priority"], o["note"])])
        if placed:
            db.execute("""UPDATE admission_request_orders SET status = 'Placed', order_id = ?, executed_at = ?, executed_by = ?
                          WHERE id = ?""", (placed[0], at, by, o["id"]))
            placed_ids += placed
        else:
            db.execute("""UPDATE admission_request_orders SET status = 'Not placed', status_note = ?, executed_at = ?,
                          executed_by = ? WHERE id = ?""", ("; ".join(errors)[:200] or "Not available", at, by, o["id"]))
            skipped.append(o["service_name"])
    if placed_ids:
        post_orders(db, e, placed_ids)
    meds = 0
    for o in (x for x in rows if x["kind"] == "medicine"):
        cols = {"patient_id": e["patient_id"], "encounter_id": e["id"], "drug": o["drug"], "dose": o["dose"],
                "route": o["route"], "frequency": o["frequency"], "duration": o["duration"],
                "instructions": o["instructions"], "generic_id": o["generic_id"], "dose_id": o["dose_id"],
                "item_id": o["item_id"], "start_date": date.today().isoformat(), "created_by": o["created_by"],
                "dispense_status": "Pending"}
        mid = db.execute(f"INSERT INTO medications ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         list(cols.values())).lastrowid
        found = matches(db, e["patient_id"], o["generic_id"], None if o["generic_id"] else o["drug"])
        if found:
            record_overrides(db, e["patient_id"], found, "Prescribe", o["drug"],
                             o["allergy_reason"] or "Admission order (written before admission)", medication_id=mid)
        alerts = [a for a in ix.check(db, e["patient_id"], o["generic_id"], None if o["generic_id"] else o["drug"],
                                      exclude_id=mid) if a["reason"]] if o["interaction_reason"] else []
        if alerts:
            ix.record_overrides(db, e["patient_id"], alerts, o["drug"], o["interaction_reason"], mid)
        audit("create", "medication", mid)
        db.execute("""UPDATE admission_request_orders SET status = 'Placed', medication_id = ?, executed_at = ?, executed_by = ?
                      WHERE id = ?""", (mid, at, by, o["id"]))
        meds += 1
    return len(placed_ids), meds, skipped


def admission_orders_pending(db, aids):
    """{admission id: [admission orders still to be executed by the nurse]}."""
    out = {}
    if aids:
        for o in db.execute(f"""SELECT o.*, a.id AS admission_id, u.full_name AS by_name FROM admissions a
                                JOIN admission_request_orders o ON o.request_id = a.request_id AND o.status = 'Pending'
                                LEFT JOIN users u ON u.id = o.created_by
                                WHERE a.id IN ({','.join('?' * len(aids))}) ORDER BY o.kind DESC, o.id""", list(aids)):
            out.setdefault(o["admission_id"], []).append(o)
    return out


def mark_arrived(aid):
    """Nursing: the patient arrived in the bed. Returns where to go next (the admission orders pop up)."""
    db = get_db()
    a = get_admission(aid)
    if a["status"] not in CURRENT:
        flash("The patient is not admitted.", "error")
    elif a["arrived_at"]:
        flash(f"{a['patient_name']} already arrived in the bed.", "error")
    else:
        db.execute("UPDATE admissions SET arrived_at = ?, arrived_by = ? WHERE id = ?", (now(), g.user["id"], aid))
        audit("arrived", "admission", aid)
        db.commit()
        flash(f"{a['patient_name']} arrived in bed {a['bed_no']}.", "success")
        if admission_orders_pending(db, [aid]):
            return url_for("nursing.index", view="ip", orders=aid)
    return url_for("nursing.index", view="ip")


def execute_admission_orders(aid, ids):
    """Nursing: execute the chosen admission orders of an arrived patient."""
    from .encounters import get_encounter
    db = get_db()
    a = get_admission(aid)
    e = get_encounter(a["encounter_id"])
    ok, msg = can_order(db, e)
    pending = {o["id"] for o in admission_orders_pending(db, [aid]).get(aid, [])}
    ids = [i for i in ids if i in pending]
    if not a["arrived_at"]:
        flash("Mark the patient arrived in the bed first.", "error")
    elif not ok:
        flash(msg, "error")
    elif not ids:
        flash("Choose the admission orders to mark executed.", "error")
        return url_for("nursing.index", view="ip", orders=aid) if pending else url_for("nursing.index", view="ip")
    else:
        n_svc, n_med, skipped = apply_request_orders(db, a["request_id"], e, ids)
        audit("execute_orders", "admission", aid)
        db.commit()
        parts = ([f"{n_svc} service{'s' if n_svc != 1 else ''} placed (lab samples to collection, imaging to "
                  "acknowledge)"] if n_svc else []) +                 ([f"{n_med} medicine{'s' if n_med != 1 else ''} to the Inpatient Pharmacy panel"] if n_med else [])
        if parts:
            flash("Admission orders executed: " + ", ".join(parts) + ".", "success")
        if skipped:
            flash("Not placed (no longer available): " + ", ".join(skipped) + ".", "error")
    return url_for("nursing.index", view="ip")


@ipemr.route("/request/<int:rid>/cancel", methods=("POST",))
@requires("emr_patients", "consult")
def cancel_request_emr(rid):
    db = get_db()
    r = db.execute("SELECT * FROM admission_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    _cancel_request(db, r)
    return _chart_back(r["patient_id"], request.form.get("eid", type=int) or r["encounter_id"])


def _cancel_request(db, r):
    reason = request.form.get("reason", "").strip()[:200]
    if r["status"] != "Requested":
        flash("This request is no longer waiting.", "error")
    elif not reason:
        flash("Enter the reason for cancelling the request.", "error")
    else:
        db.execute("UPDATE admission_requests SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, r["id"]))
        audit("cancel", "admission_request", r["id"])
        db.commit()
        flash("Admission request cancelled.", "success")


def _advise(db, a, back):
    dtype = request.form.get("discharge_type")
    note = request.form.get("discharge_note", "").strip()[:500] or None
    if a["status"] != "Admitted":
        flash("Discharge is already advised." if a["status"] == "Discharge advised" else "The patient is not admitted.", "error")
    elif dtype not in DISCHARGE_TYPES:
        flash("Choose the discharge type.", "error")
    else:
        db.execute("""UPDATE admissions SET status = 'Discharge advised', advised_at = ?, advised_by = ?, discharge_type = ?,
                      discharge_note = ? WHERE id = ?""", (now(), g.user["id"], dtype, note, a["id"]))
        audit("advise_discharge", "admission", a["id"])
        db.commit()
        flash(f"Discharge advised for {a['patient_name']}: IP Billing can prepare the final bill.", "success")
    return redirect(back)


def _withdraw(db, a, back):
    if a["status"] != "Discharge advised":
        flash("Discharge is not advised.", "error")
    elif a["final_at"]:
        flash("The final bill is prepared: IP Billing must reopen it before discharge advice is withdrawn.", "error")
    else:
        db.execute("""UPDATE admissions SET status = 'Admitted', advised_at = NULL, advised_by = NULL, discharge_type = NULL,
                      discharge_note = NULL WHERE id = ?""", (a["id"],))
        audit("withdraw_discharge", "admission", a["id"])
        db.commit()
        flash("Discharge advice withdrawn: the patient stays admitted.", "success")
    return redirect(back)


@ipemr.route("/admission/<int:aid>/advise", methods=("POST",))
@requires("emr_patients", "consult")
def advise_emr(aid):
    from .encounters import get_encounter
    a = get_admission(aid)
    get_encounter(a["encounter_id"])  # a doctor only for their own patients
    return _advise(get_db(), a, url_for("emr.chart", pid=a["patient_id"], eid=a["encounter_id"]))


@ipemr.route("/admission/<int:aid>/withdraw", methods=("POST",))
@requires("emr_patients", "consult")
def withdraw_emr(aid):
    from .encounters import get_encounter
    a = get_admission(aid)
    get_encounter(a["encounter_id"])
    return _withdraw(get_db(), a, url_for("emr.chart", pid=a["patient_id"], eid=a["encounter_id"]))


def emr_inpatients():
    """EMR → Patient List → IP patients: the doctor's admitted patients."""
    from .emr import scoped_doctor
    from .nursing import latest_vitals
    db = get_db()
    doctor_id = scoped_doctor()
    where, params = "", []
    if doctor_id:
        where, params = "AND e.doctor_id = ?", [doctor_id]
    rows = inpatients(db, where, params)
    return render_template("ip/emr_list.html", rows=rows, doctor_id=doctor_id, doctors=doctors(db), days=stay_days,
                           vit=latest_vitals(db, [r["encounter_id"] for r in rows]), op_count=None)


def nursing_inpatients(endpoint, title):
    """Nursing → IP patients of the chosen nursing station (kept for the session)."""
    from .nursing import latest_vitals
    from .clinical_notes import encounter_note_counts
    db = get_db()
    if request.args.get("station_id"):
        sid = request.args.get("station_id", type=int)
        if db.execute("SELECT 1 FROM ip_stations WHERE id = ? AND active = 1", (sid,)).fetchone():
            session["nursing_station"] = sid
        else:
            session.pop("nursing_station", None)
    sid = session.get("nursing_station")
    station = db.execute("SELECT * FROM ip_stations WHERE id = ? AND active = 1", (sid,)).fetchone() if sid else None
    rows = inpatients(db, "AND sn.id = ?", [station["id"]]) if station else []
    counts = {s["id"]: n for s, n in ((s, len(inpatients(db, "AND sn.id = ?", [s["id"]]))) for s in stations(db))}
    return render_template("ip/nursing_list.html", rows=rows, station=station, stations=stations(db), counts=counts,
                           endpoint=endpoint, title=title, days=stay_days,
                           vit=latest_vitals(db, [r["encounter_id"] for r in rows]),
                           adm_orders=admission_orders_pending(db, [r["id"] for r in rows]),
                           open_orders=request.args.get("orders", type=int),
                           notes=encounter_note_counts(db, [r["encounter_id"] for r in rows]))


# ---------------- ADT ----------------

REQ_SQL = """SELECT r.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.phone, d.full_name AS doctor_name,
                    dep.name AS department, c.name AS category, e.encounter_no, u.full_name AS by_name
             FROM admission_requests r JOIN patients p ON p.id = r.patient_id JOIN doctors d ON d.id = r.doctor_id
             LEFT JOIN departments dep ON dep.id = r.department_id LEFT JOIN ip_bed_categories c ON c.id = r.category_id
             LEFT JOIN encounters e ON e.id = r.encounter_id LEFT JOIN users u ON u.id = r.requested_by"""


@adt.route("/requests")
@requires("adt_requests", "view")
def requests():
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in ("waiting", "done") else "waiting"
    if tab == "waiting":
        rows = db.execute(f"""{REQ_SQL} WHERE r.status = 'Requested' AND p.deleted = 0
                              ORDER BY CASE r.priority WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                              r.expected_date, r.requested_at""").fetchall()
    else:
        rows = db.execute(f"""{REQ_SQL} WHERE r.status != 'Requested' AND p.deleted = 0
                              ORDER BY r.requested_at DESC LIMIT 100""").fetchall()
    free = {}
    for b in available_beds(db):
        free[b["category_id"]] = free.get(b["category_id"], 0) + 1
    return render_template("ip/requests.html", rows=rows, tab=tab, free=free, cats=categories(db),
                           counts=order_counts(db, [r["id"] for r in rows]),
                           waiting=db.execute("SELECT COUNT(*) FROM admission_requests WHERE status = 'Requested'").fetchone()[0])


@adt.route("/requests/<int:rid>/cancel", methods=("POST",))
@requires("adt_requests", "cancel")
def cancel_request(rid):
    db = get_db()
    r = db.execute("SELECT * FROM admission_requests WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    _cancel_request(db, r)
    return redirect(url_for("adt.requests"))


@adt.route("/admit", methods=("GET", "POST"))
@requires("adt_requests", "create")
def admit():
    from .encounters import next_encounter_no, patient_insurance
    from .billing import new_bill, recalc
    from .fields import lookups
    db = get_db()
    rid = request.values.get("request_id", type=int)
    req = db.execute(f"{REQ_SQL} WHERE r.id = ?", (rid,)).fetchone() if rid else None
    if rid and (req is None or req["status"] != "Requested"):
        flash("This admission request is no longer waiting.", "error")
        return redirect(url_for("adt.requests"))
    pid = req["patient_id"] if req else request.values.get("pid", type=int)
    if req is None and pid:  # admitted directly: a waiting request of the patient is taken up with its orders
        waiting = pending_request(db, pid)
        if waiting:
            rid = waiting["id"]
            req = db.execute(f"{REQ_SQL} WHERE r.id = ?", (rid,)).fetchone()
    patient = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None
    if pid and patient is None:
        abort(404)
    lk = lookups()
    form = {"doctor_id": req["doctor_id"] if req else None, "department_id": req["department_id"] if req else None,
            "admission_type": "Emergency" if req and req["priority"] == "Emergency" else "Planned",
            "reason": req["reason"] if req else "", "payer_type": "Self pay", "category_id": req["category_id"] if req else None,
            "mode": "Cash"}
    ins = patient_insurance(db, pid) if patient else []
    if ins:
        form.update(payer_type="Insurance", insurance_id=ins[0]["id"])
    if patient is not None and current_admission(db, pid):
        a = current_admission(db, pid)
        flash(f"{patient['full_name']} is already admitted ({a['encounter_no']}, {a['ward']} {a['bed_no']}).", "error")
        return redirect(url_for("adt.view", aid=a["id"]))
    if request.method == "POST" and patient is not None:
        f = request.form
        form = f.to_dict()
        d = {"doctor_id": f.get("doctor_id", type=int), "department_id": f.get("department_id", type=int),
             "admission_type": f.get("admission_type"), "reason": f.get("reason", "").strip()[:300],
             "payer_type": f.get("payer_type"), "insurance_id": f.get("insurance_id", type=int),
             "bed_id": f.get("bed_id", type=int)}
        deposit = money(f.get("deposit")) or 0
        mode = f.get("mode")
        errors = []
        doc = db.execute("SELECT * FROM doctors WHERE id = ? AND active = 1", (d["doctor_id"],)).fetchone()
        if doc is None:
            errors.append("Choose the attending doctor.")
        if d["admission_type"] not in ADM_TYPES:
            errors.append("Choose the admission type.")
        if not d["reason"]:
            errors.append("Enter the reason for admission.")
        if d["payer_type"] not in lk["payer_type"]:
            errors.append("Choose the payer.")
        elif d["payer_type"] == "Insurance" and not any(i["id"] == d["insurance_id"] for i in ins):
            errors.append("Choose the patient's valid insurance.")
        if d["payer_type"] != "Insurance":
            d["insurance_id"] = None
        bed = db.execute(f"{BED_SQL} WHERE b.id = ?", (d["bed_id"],)).fetchone() if d["bed_id"] else None
        if bed is None or bed_state(bed) != "Available":
            errors.append("Choose an available bed (it may have been taken meanwhile).")
        elif bed["deposit_required"] and d["payer_type"] == "Self pay" and deposit < bed["deposit_amount"] - 0.005:
            errors.append(f"{bed['category']} needs a deposit of at least {bed['deposit_amount']:.2f} for self-pay patients.")
        if deposit < 0:
            errors.append("The deposit can't be negative.")
        elif deposit and mode not in lk["payment_mode"]:
            errors.append("Choose the payment mode of the deposit.")
        if not _flash_errors(errors):
            at = now()
            eid = db.execute("""INSERT INTO encounters (encounter_no, encounter_type, patient_id, doctor_id, department_id,
                                    visit_type, payer_type, insurance_id, chief_complaint, encounter_at, created_by)
                                VALUES (?, 'IP', ?, ?, ?, 'New', ?, ?, ?, ?, ?)""",
                             (next_encounter_no(db, "IP"), pid, d["doctor_id"], d["department_id"] or doc["department_id"],
                              d["payer_type"], d["insurance_id"], d["reason"], at, g.user["id"])).lastrowid
            e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
            bill_id = new_bill(db, pid, e, "IP")
            aid = db.execute("""INSERT INTO admissions (encounter_id, patient_id, request_id, bill_id, admission_type, reason,
                                    admitted_at, admitted_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (eid, pid, rid, bill_id, d["admission_type"], d["reason"], at, g.user["id"])).lastrowid
            db.execute("""INSERT INTO bed_stays (admission_id, bed_id, category, charge_basis, rate, min_hours, from_at, reason,
                              created_by) VALUES (?, ?, ?, ?, ?, ?, ?, 'Admission', ?)""",
                       (aid, bed["id"], bed["category"], bed["charge_basis"], bed["rate"], bed["min_hours"], at, g.user["id"]))
            if deposit:
                db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)",
                           (bill_id, deposit, mode, ("Deposit " + f.get("reference", "").strip())[:100], g.user["id"]))
            recalc(db, bill_id)
            waiting = 0
            if rid:
                db.execute("UPDATE admission_requests SET status = 'Admitted', admission_id = ? WHERE id = ?", (aid, rid))
                waiting = len(request_orders_of(db, rid))
            audit("create", "admission", aid)
            db.commit()
            flash(f"{patient['full_name']} admitted: {e['encounter_no']}, {bed_label(bed)}" +
                  (f", deposit {deposit:.2f} received." if deposit else "."), "success")
            if waiting:
                flash(f"{waiting} admission order{'s' if waiting != 1 else ''} wait for the ward nurse: they are executed "
                      "when the patient arrives in the bed.", "success")
            return redirect(url_for("adt.view", aid=aid))
    patients = []
    q = request.args.get("q", "").strip()
    if patient is None and q:
        patients = db.execute("""SELECT * FROM patients WHERE deleted = 0 AND (mrn LIKE ? OR full_name LIKE ? OR phone LIKE ?)
                                 ORDER BY full_name LIMIT 30""", [f"%{q}%"] * 3).fetchall()
    return render_template("ip/admit.html", req=req, patient=patient, patients=patients, q=q, form=form, ins=ins,
                           adm_orders=request_orders_of(db, rid) if rid else [],
                           beds=available_beds(db), doctors=doctors(db), departments=departments(db),
                           adm_types=ADM_TYPES, payers=lk["payer_type"], modes=lk["payment_mode"], cats=categories(db))


@adt.route("/inpatients", endpoint="inpatients")
@requires("adt_inpatients", "view")
def inpatients_view():
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in ("current", "discharged") else "current"
    station_id = request.args.get("station_id", type=int)
    q = request.args.get("q", "").strip()
    where, params = [], []
    if station_id:
        where.append("AND sn.id = ?")
        params.append(station_id)
    if q:
        where.append("AND (p.full_name LIKE ? OR p.mrn LIKE ? OR e.encounter_no LIKE ?)")
        params += [f"%{q}%"] * 3
    if tab == "current":
        rows = inpatients(db, " ".join(where), params)
    else:
        rows = inpatients(db, " ".join(where) + " AND a.discharged_at >= datetime('now', 'localtime', '-30 days')", params,
                          statuses=("Discharged",))
    return render_template("ip/inpatients.html", rows=rows, tab=tab, station_id=station_id, q=q, stations=stations(db),
                           days=stay_days)


@adt.route("/admission/<int:aid>")
@requires("adt_inpatients", "view")
def view(aid):
    db = get_db()
    a = get_admission(aid)
    return render_template("ip/admission.html", a=a, stays=stays(db, aid), acct=open_account(db, a), days=stay_days(a),
                           beds=available_beds(db) if a["status"] in CURRENT else [], doctors=doctors(db),
                           discharge_types=DISCHARGE_TYPES, req=db.execute(f"{REQ_SQL} WHERE r.id = ?",
                                                                            (a["request_id"],)).fetchone() if a["request_id"] else None)


def _print_context(db, aid):
    """What the admission slip and the patient band show."""
    from .allergies import describe, patient_allergies
    a = get_admission(aid)
    p = db.execute("SELECT * FROM patients WHERE id = ?", (a["patient_id"],)).fetchone()
    ins = db.execute("SELECT * FROM patient_insurance WHERE id = ?", (a["insurance_id"],)).fetchone() if a["insurance_id"] else None
    deposit = db.execute("""SELECT COALESCE(SUM(amount), 0) FROM payments WHERE bill_id = ? AND reference LIKE 'Deposit%'""",
                         (a["bill_id"],)).fetchone()[0] if a["bill_id"] else 0
    first = db.execute(f"""SELECT st.*, b.bed_no, {LOC_COLS}, s.name AS station FROM bed_stays st
                           JOIN ip_beds b ON b.id = st.bed_id {loc_join()} WHERE st.admission_id = ? ORDER BY st.id""",
                       (aid,)).fetchone()
    by = db.execute("SELECT full_name FROM users WHERE id = ?", (a["admitted_by"],)).fetchone()
    al = patient_allergies(db, a["patient_id"])
    allergies = [describe(x) for x in al]
    return {"a": a, "p": p, "ins": ins, "deposit": deposit, "first": first, "admitted_by": by["full_name"] if by else "",
            "allergy_list": allergies, "allergy_names": [x["allergen"] for x in al], "nka": p["allergy_status"] == "NKA",
            "req": db.execute(f"{REQ_SQL} WHERE r.id = ?", (a["request_id"],)).fetchone() if a["request_id"] else None}


@adt.route("/admission/<int:aid>/slip")
@requires("adt_inpatients", "print")
def admission_slip(aid):
    db = get_db()
    ctx = _print_context(db, aid)
    audit("print_slip", "admission", aid)
    db.commit()
    return render_template("ip/slip_print.html", **ctx)


@adt.route("/admission/<int:aid>/band")
@requires("adt_inpatients", "print")
def patient_band(aid):
    """Patient identification wristband (adult or infant size), with the MRN as a barcode."""
    from .barcode import code128_svg
    db = get_db()
    ctx = _print_context(db, aid)
    size = "infant" if request.args.get("size") == "infant" else "adult"
    copies = max(1, min(request.args.get("copies", 1, type=int), 4))
    audit("print_band", "admission", aid)
    db.commit()
    return render_template("ip/band_print.html", size=size, copies=copies,
                           barcode=code128_svg(ctx["p"]["mrn"], height=34 if size == "adult" else 26,
                                               module=1.0 if size == "adult" else 0.8), **ctx)


def _back(aid):
    return redirect(url_for("adt.view", aid=aid))


@adt.route("/admission/<int:aid>/transfer", methods=("POST",))
@requires("adt_inpatients", "edit")
def transfer(aid):
    db = get_db()
    a = get_admission(aid)
    bed = db.execute(f"{BED_SQL} WHERE b.id = ?", (request.form.get("bed_id", type=int),)).fetchone()
    reason = request.form.get("reason", "").strip()[:200]
    if a["status"] not in CURRENT:
        flash("The patient is not admitted.", "error")
    elif a["final_at"]:
        flash("The final bill is prepared: IP Billing must reopen it before a transfer.", "error")
    elif bed is None or bed_state(bed) != "Available":
        flash("Choose an available bed.", "error")
    elif not reason:
        flash("Enter the reason for the transfer.", "error")
    else:
        at = now()
        db.execute("UPDATE bed_stays SET to_at = ? WHERE admission_id = ? AND to_at IS NULL", (at, aid))
        db.execute("""INSERT INTO bed_stays (admission_id, bed_id, category, charge_basis, rate, min_hours, from_at, reason,
                          created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                   (aid, bed["id"], bed["category"], bed["charge_basis"], bed["rate"], bed["min_hours"], at,
                    "Transfer: " + reason, g.user["id"]))
        audit("transfer", "admission", aid)
        db.commit()
        flash(f"{a['patient_name']} transferred from {bed_label(a)} to {bed_label(bed)}.", "success")
    return _back(aid)


@adt.route("/admission/<int:aid>/doctor", methods=("POST",))
@requires("adt_inpatients", "edit")
def change_doctor(aid):
    db = get_db()
    a = get_admission(aid)
    did = request.form.get("doctor_id", type=int)
    if a["status"] not in CURRENT:
        flash("The patient is not admitted.", "error")
    elif not db.execute("SELECT 1 FROM doctors WHERE id = ? AND active = 1", (did,)).fetchone():
        flash("Choose the doctor.", "error")
    elif did != a["doctor_id"]:
        db.execute("UPDATE encounters SET doctor_id = ? WHERE id = ?", (did, a["encounter_id"]))
        audit("change_doctor", "admission", aid)
        db.commit()
        flash("Attending doctor changed.", "success")
    return _back(aid)


@adt.route("/admission/<int:aid>/advise", methods=("POST",))
@requires("adt_inpatients", "discharge")
def advise(aid):
    return _advise(get_db(), get_admission(aid), url_for("adt.view", aid=aid))


@adt.route("/admission/<int:aid>/withdraw", methods=("POST",))
@requires("adt_inpatients", "discharge")
def withdraw(aid):
    return _withdraw(get_db(), get_admission(aid), url_for("adt.view", aid=aid))


@adt.route("/admission/<int:aid>/discharge", methods=("POST",))
@requires("adt_inpatients", "discharge")
def discharge(aid):
    db = get_db()
    a = get_admission(aid)
    if a["status"] != "Discharge advised":
        flash("Discharge must be advised first.", "error")
    elif not a["cleared_at"]:
        flash("Billing clearance is pending: IP Billing must prepare the final bill and clear the account.", "error")
    else:
        at = now()
        db.execute("UPDATE bed_stays SET to_at = ? WHERE admission_id = ? AND to_at IS NULL", (at, aid))
        db.execute("UPDATE admissions SET status = 'Discharged', discharged_at = ?, discharged_by = ? WHERE id = ?",
                   (at, g.user["id"], aid))
        db.execute("UPDATE encounters SET status = 'Closed', closed_at = ? WHERE id = ?", (at, a["encounter_id"]))
        audit("discharge", "admission", aid)
        db.commit()
        flash(f"{a['patient_name']} discharged; {bed_label(a)} is free.", "success")
    return _back(aid)


@adt.route("/admission/<int:aid>/cancel", methods=("POST",))
@requires("adt_inpatients", "cancel")
def cancel_admission(aid):
    from .billing import recalc
    db = get_db()
    a = get_admission(aid)
    reason = request.form.get("reason", "").strip()[:200]
    acct = open_account(db, a)
    started = db.execute("""SELECT 1 FROM service_orders WHERE encounter_id = ? AND status != 'Cancelled'""",
                         (a["encounter_id"],)).fetchone()
    if a["status"] not in CURRENT:
        flash("Only a current admission can be cancelled.", "error")
    elif not reason:
        flash("Enter the reason (admitted in error).", "error")
    elif started or acct["services"] or acct["others"]:
        flash("Services or other invoices are already charged: discharge the patient instead.", "error")
    elif acct["paid"] > 0.005:
        flash(f"Refund the deposit ({acct['paid']:.2f}) in IP Billing first.", "error")
    else:
        at = now()
        db.execute("UPDATE bed_stays SET to_at = ? WHERE admission_id = ? AND to_at IS NULL", (at, aid))
        db.execute("UPDATE admissions SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, aid))
        db.execute("UPDATE encounters SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, a["encounter_id"]))
        db.execute("UPDATE bills SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, a["bill_id"]))
        recalc(db, a["bill_id"])
        if a["request_id"]:
            db.execute("UPDATE admission_requests SET status = 'Requested', admission_id = NULL WHERE id = ?", (a["request_id"],))
        audit("cancel", "admission", aid)
        db.commit()
        flash(f"Admission {a['encounter_no']} cancelled; the bed is free" +
              (" and the request is back in the waiting list." if a["request_id"] else "."), "success")
    return _back(aid)


@adt.route("/beds", endpoint="beds")
@requires("adt_beds", "view")
def beds_board():
    db = get_db()
    station_id = request.args.get("station_id", type=int)
    where, params = "WHERE b.active = 1 AND COALESCE(w.active, rm.active) = 1 AND s.active = 1", []
    if station_id:
        where += " AND s.id = ?"
        params.append(station_id)
    rows = db.execute(f"{BED_SQL} {where} ORDER BY {BED_ORDER}", params).fetchall()
    wards_map = {}  # {(building, floor, station): {unit / room label: [beds]}}
    for b in rows:
        wards_map.setdefault((b["building"], b["floor"], b["station"]), {}).setdefault(
            (b["ward"], b["occupancy"]), []).append(b)
    summary = {}
    for b in rows:
        summary[bed_state(b)] = summary.get(bed_state(b), 0) + 1
    return render_template("ip/beds.html", wards=wards_map, state=bed_state, stations=stations(db), station_id=station_id,
                           summary=summary, total=len(rows))


@adt.route("/beds/<int:bid>/block", methods=("POST",))
@requires("adt_beds", "edit")
def block_bed(bid):
    db = get_db()
    b = db.execute(f"{BED_SQL} WHERE b.id = ?", (bid,)).fetchone()
    if b is None:
        abort(404)
    reason = request.form.get("reason", "").strip()[:100]
    if request.form.get("unblock"):
        db.execute("UPDATE ip_beds SET blocked_reason = NULL WHERE id = ?", (bid,))
        audit("unblock", "ip_bed", bid)
        db.commit()
        flash(f"Bed {b['bed_no']} is available again.", "success")
    elif b["admission_id"]:
        flash("The bed is occupied.", "error")
    elif not reason:
        flash("Enter why the bed is not available (e.g. Cleaning, Maintenance).", "error")
    else:
        db.execute("UPDATE ip_beds SET blocked_reason = ? WHERE id = ?", (reason, bid))
        audit("block", "ip_bed", bid)
        db.commit()
        flash(f"Bed {b['bed_no']} blocked: {reason}.", "success")
    return redirect(url_for("adt.beds", station_id=request.form.get("station_id") or None))


# ---------------- ADT dashboard and daily census ----------------

def census(db, day):
    """Daily census per nursing station for `day` (YYYY-MM-DD), from the bed stays of admissions that were not
    cancelled. Returns (stations [{station, beds, opening, admissions, transfers_in, transfers_out, internal,
    discharges, closing, occupancy}], events {kind: [rows]}, totals)."""
    start = f"{day} 00:00:00"
    end = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d 00:00:00")
    rows = db.execute(f"""SELECT st.id, st.admission_id, st.from_at, st.to_at, st.reason, b.bed_no, {LOC_COLS},
                                 s.id AS station_id, s.name AS station, a.status AS adm_status, a.discharged_at,
                                 a.discharge_type, p.full_name AS patient_name, p.mrn, e.encounter_no,
                                 (SELECT MIN(id) FROM bed_stays x WHERE x.admission_id = st.admission_id) AS first_id
                          FROM bed_stays st JOIN ip_beds b ON b.id = st.bed_id {loc_join()}
                          JOIN admissions a ON a.id = st.admission_id JOIN patients p ON p.id = a.patient_id
                          JOIN encounters e ON e.id = a.encounter_id
                          WHERE a.status != 'Cancelled' AND st.from_at < ? AND (st.to_at IS NULL OR st.to_at >= ?)
                          ORDER BY st.admission_id, st.id""", (end, start)).fetchall()
    by_adm = {}
    for r in rows:
        by_adm.setdefault(r["admission_id"], []).append(r)
    blank = dict(opening=0, admissions=0, transfers_in=0, transfers_out=0, internal=0, discharges=0, closing=0)
    per = {}
    events = {"admissions": [], "discharges": [], "transfers": []}
    in_day = lambda t: t is not None and start <= t < end
    for stays_ in by_adm.values():
        for i, r in enumerate(stays_):
            c = per.setdefault(r["station_id"], dict(blank))
            prev = stays_[i - 1] if i and r["id"] != r["first_id"] else None
            nxt = stays_[i + 1] if i + 1 < len(stays_) else None
            if r["from_at"] < start and (r["to_at"] is None or r["to_at"] >= start):
                c["opening"] += 1
            if r["to_at"] is None or r["to_at"] >= end:
                c["closing"] += 1
            if in_day(r["from_at"]):
                if r["id"] == r["first_id"]:
                    c["admissions"] += 1
                    events["admissions"].append(r)
                elif prev is not None and prev["station_id"] == r["station_id"]:
                    c["internal"] += 1
                elif prev is not None:
                    c["transfers_in"] += 1
                if prev is not None:
                    events["transfers"].append({"at": r["from_at"], "patient_name": r["patient_name"], "mrn": r["mrn"],
                                                "encounter_no": r["encounter_no"], "from": prev, "to": r,
                                                "reason": r["reason"]})
            if in_day(r["to_at"]):
                if nxt is not None and nxt["station_id"] != r["station_id"]:
                    c["transfers_out"] += 1
                elif nxt is None and r["adm_status"] == "Discharged":
                    c["discharges"] += 1
                    events["discharges"].append(r)
    beds_ = {}
    for b in db.execute(f"{BED_SQL} WHERE b.active = 1 AND COALESCE(w.active, rm.active) = 1 AND s.active = 1"):
        k = beds_.setdefault(b["station_id"], {"beds": 0, "available": 0, "blocked": 0})
        k["beds"] += 1
        st_ = bed_state(b)
        if st_ == "Available":
            k["available"] += 1
        elif st_ == "Blocked":
            k["blocked"] += 1
    out = []
    for s_ in db.execute("""SELECT s.*, f.name AS floor, bl.name AS building FROM ip_stations s
                            LEFT JOIN ip_floors f ON f.id = s.floor_id LEFT JOIN ip_buildings bl ON bl.id = f.building_id
                            ORDER BY bl.name, f.sort_order, s.name"""):
        c, b = per.get(s_["id"], dict(blank)), beds_.get(s_["id"], {"beds": 0, "available": 0, "blocked": 0})
        if not s_["active"] and not any(c.values()):
            continue
        out.append({"station": s_, **c, **b, "occupancy": round(100 * c["closing"] / b["beds"]) if b["beds"] else None})
    totals = {k: sum(x[k] for x in out) for k in (*blank, "beds", "available", "blocked")}
    totals["occupancy"] = round(100 * totals["closing"] / totals["beds"]) if totals["beds"] else None
    for k in events:
        events[k].sort(key=lambda r: r["at"] if k == "transfers" else (r["from_at"] if k == "admissions" else r["to_at"]))
    return out, events, totals


def _census_day():
    day = request.args.get("date") or date.today().isoformat()
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        day = date.today().isoformat()
    return min(day, date.today().isoformat())


@adt.route("/census")
@requires("adt_census", "view")
def census_view():
    db = get_db()
    day = _census_day()
    rows, events, totals = census(db, day)
    station_id = request.args.get("station_id", type=int)
    if station_id:
        keep = lambda r: r["station_id"] == station_id
        events = {"admissions": [r for r in events["admissions"] if keep(r)],
                  "discharges": [r for r in events["discharges"] if keep(r)],
                  "transfers": [t for t in events["transfers"] if keep(t["from"]) or keep(t["to"])]}
    printing = request.args.get("print") == "1"
    if printing:
        require("adt_census", "print")
        audit("print_census", "ip_census", None)
        db.commit()
    prev_day = (datetime.strptime(day, "%Y-%m-%d") - timedelta(days=1)).date().isoformat()
    next_day = (datetime.strptime(day, "%Y-%m-%d") + timedelta(days=1)).date().isoformat()
    return render_template("ip/census_print.html" if printing else "ip/census.html", rows=rows, events=events, totals=totals,
                           day=day, is_today=day == date.today().isoformat(), station_id=station_id,
                           stations=stations(db, active_only=False), prev_day=prev_day,
                           next_day=next_day if next_day <= date.today().isoformat() else None, bed_label=bed_label)


@adt.route("/")
@adt.route("/dashboard")
@requires("adt_dashboard", "view")
def dashboard():
    """ADT landing page: beds, today's movement, and what is waiting for ADT."""
    db = get_db()
    today = date.today().isoformat()
    rows, events, totals = census(db, today)
    waiting = db.execute(f"""{REQ_SQL} WHERE r.status = 'Requested' AND p.deleted = 0
                             ORDER BY CASE r.priority WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                             r.expected_date, r.requested_at""").fetchall()
    current = inpatients(db)
    advised = [a for a in current if a["status"] == "Discharge advised"]
    return render_template("ip/dashboard.html", rows=rows, events=events, totals=totals, today=today, waiting=waiting,
                           advised=advised, arriving=[a for a in current if not a["arrived_at"]],
                           to_clear=[a for a in advised if a["final_at"] and not a["cleared_at"]],
                           ready=[a for a in advised if a["cleared_at"]], days=stay_days, bed_label=bed_label,
                           counts=order_counts(db, [r["id"] for r in waiting]))


# ---------------- IP Billing ----------------

@ipbill.route("/")
@requires("ip_billing", "view")
def index():
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in ("current", "advised", "cleared") else "advised"
    q = request.args.get("q", "").strip()
    where, params = "", []
    if q:
        where, params = "AND (p.full_name LIKE ? OR p.mrn LIKE ? OR e.encounter_no LIKE ? OR b.bill_no LIKE ?)", [f"%{q}%"] * 4
    if tab == "advised":
        rows = inpatients(db, where, params, statuses=("Discharge advised",))
    elif tab == "current":
        rows = inpatients(db, where, params)
    else:
        rows = inpatients(db, where + " AND a.cleared_at >= datetime('now', 'localtime', '-30 days')", params,
                          statuses=("Discharge advised", "Discharged"))
    accounts = {r["id"]: open_account(db, r) for r in rows}
    counts = {"advised": len(inpatients(db, statuses=("Discharge advised",))), "current": len(inpatients(db))}
    return render_template("ip/billing_list.html", rows=rows, accounts=accounts, tab=tab, q=q, counts=counts, days=stay_days)


@ipbill.route("/<int:aid>")
@requires("ip_billing", "view")
def account(aid):
    from .fields import lookups
    db = get_db()
    a = get_admission(aid)
    return render_template("ip/account.html", a=a, acct=open_account(db, a), stays=stays(db, aid), days=stay_days(a),
                           modes=lookups()["payment_mode"])


def _acct_back(aid):
    return redirect(url_for("ipbilling.account", aid=aid))


@ipbill.route("/<int:aid>/payment", methods=("POST",))
@requires("ip_billing", "create")
def payment(aid):
    from .billing import recalc
    from .fields import lookups
    db = get_db()
    a = get_admission(aid)
    acct = open_account(db, a)
    kind = request.form.get("kind")
    amount = money(request.form.get("amount"))
    mode = request.form.get("mode")
    if a["status"] == "Cancelled":
        flash("This admission is cancelled.", "error")
    elif a["cleared_at"]:
        flash("The account is cleared.", "error")
    elif kind not in ("Deposit", "Payment", "Refund"):
        abort(400)
    elif not amount or amount <= 0:
        flash("Enter the amount.", "error")
    elif mode not in lookups()["payment_mode"]:
        flash("Choose the payment mode.", "error")
    elif kind == "Refund" and amount > acct["paid"] + 0.005:
        flash(f"The refund is more than what was paid ({acct['paid']:.2f}).", "error")
    elif kind == "Refund" and a["final_at"] and amount > -acct["balance"] + 0.005:
        flash(f"Only the excess ({max(-acct['balance'], 0):.2f}) can be refunded after the final bill.", "error")
    elif kind == "Payment" and a["final_at"] and amount > acct["balance"] + 0.005:
        flash(f"The amount is more than the balance ({acct['balance']:.2f}).", "error")
    else:
        ref = (kind + " " + request.form.get("reference", "").strip()).strip()[:100]
        db.execute("INSERT INTO payments (bill_id, amount, mode, reference, received_by) VALUES (?, ?, ?, ?, ?)",
                   (a["bill_id"], -amount if kind == "Refund" else amount, mode, ref, g.user["id"]))
        recalc(db, a["bill_id"])
        audit("refund" if kind == "Refund" else "payment", "bill", a["bill_id"])
        db.commit()
        flash(f"{kind} of {amount:.2f} recorded.", "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/finalise", methods=("POST",))
@requires("ip_billing", "edit")
def finalise(aid):
    from .billing import recalc
    db = get_db()
    a = get_admission(aid)
    if a["status"] != "Discharge advised":
        flash("The final bill is prepared after the doctor (or ADT) advises discharge.", "error")
    elif a["final_at"]:
        flash("The final bill is already prepared.", "error")
    else:
        at = now()
        db.execute("DELETE FROM bill_items WHERE bill_id = ? AND service = 'bed'", (a["bill_id"],))
        for line in bed_charges(db, a, at):
            db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount)
                          VALUES (?, 'bed', ?, ?, ?, ?)""", (a["bill_id"], line["description"], line["qty"], line["rate"],
                                                           line["amount"]))
        db.execute("UPDATE admissions SET final_at = ?, final_by = ? WHERE id = ?", (at, g.user["id"], aid))
        recalc(db, a["bill_id"])
        audit("finalise", "admission", aid)
        db.commit()
        flash("Final bill prepared: bed charges posted up to now. Collect the balance (or refund the excess) and clear the account.",
              "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/reopen", methods=("POST",))
@requires("ip_billing", "edit")
def reopen(aid):
    from .billing import recalc
    db = get_db()
    a = get_admission(aid)
    if not a["final_at"] or a["status"] == "Discharged":
        flash("Only a final bill of a patient not yet discharged can be reopened.", "error")
    else:
        db.execute("DELETE FROM bill_items WHERE bill_id = ? AND service = 'bed'", (a["bill_id"],))
        db.execute("UPDATE admissions SET final_at = NULL, final_by = NULL, cleared_at = NULL, cleared_by = NULL, "
                   "clearance_note = NULL WHERE id = ?", (aid,))
        recalc(db, a["bill_id"])
        audit("reopen", "admission", aid)
        db.commit()
        flash("Final bill reopened: charges can be added; bed charges are estimated again.", "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/discount", methods=("POST",))
@requires("ip_billing", "edit")
def discount(aid):
    from .billing import recalc
    db = get_db()
    a = get_admission(aid)
    acct = open_account(db, a)
    value = money(request.form.get("discount"))
    reason = request.form.get("reason", "").strip()[:200]
    gross = acct["service_total"] + acct["bed_total"]
    if not a["final_at"] or a["cleared_at"]:
        flash("A discount is given on the final bill, before clearance.", "error")
    elif value is None or value < 0 or value > gross:
        flash("The discount must be between 0 and the bill total.", "error")
    elif value and not reason:
        flash("Enter the reason for the discount.", "error")
    else:
        db.execute("UPDATE bills SET discount = ? WHERE id = ?", (value, a["bill_id"]))
        recalc(db, a["bill_id"])
        audit("discount", "bill", a["bill_id"])
        db.commit()
        flash(f"Discount {value:.2f} applied" + (f" ({reason})." if reason else "."), "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/clear", methods=("POST",))
@requires("ip_billing", "approve")
def clear(aid):
    db = get_db()
    a = get_admission(aid)
    acct = open_account(db, a)
    note = request.form.get("note", "").strip()[:200] or None
    credit = a["payer_type"] in ("Insurance", "Corporate")
    if not a["final_at"]:
        flash("Prepare the final bill first.", "error")
    elif a["cleared_at"]:
        flash("The account is already cleared.", "error")
    elif acct["balance"] < -0.005:
        flash(f"Refund the excess of {-acct['balance']:.2f} first.", "error")
    elif (acct["balance"] > 0.005 or acct["others_due"] > 0.005) and not credit:
        flash(f"Balance due: {acct['balance'] + acct['others_due']:.2f}. Collect it before clearance.", "error")
    elif (acct["balance"] > 0.005 or acct["others_due"] > 0.005) and not note:
        flash("The balance goes to the payer's credit: enter a note (e.g. claim / approval number).", "error")
    else:
        db.execute("UPDATE admissions SET cleared_at = ?, cleared_by = ?, clearance_note = ? WHERE id = ?",
                   (now(), g.user["id"], note, aid))
        audit("clear", "admission", aid)
        db.commit()
        flash(f"Billing clearance given for {a['patient_name']}: ADT can discharge the patient.", "success")
    return _acct_back(aid)


@ipbill.route("/<int:aid>/print")
@requires("ip_billing", "print")
def print_bill(aid):
    db = get_db()
    a = get_admission(aid)
    return render_template("ip/account_print.html", a=a, acct=open_account(db, a), days=stay_days(a))
