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
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g

from ..db import finite_float, get_db
from ..master import departments_here

ipsetup = Blueprint("ipsetup", __name__, url_prefix="/master/ip")
adt = Blueprint("adt", __name__, url_prefix="/adt")
ipemr = Blueprint("ipemr", __name__, url_prefix="/emr/ip")
ipbill = Blueprint("ipbilling", __name__, url_prefix="/ip-billing")

BASES = ["Per day", "Per hour"]
PRIORITIES = ["Routine", "Urgent", "Emergency"]
# Permanent: moves bed and charges. Hold: moves, the old bed is kept (Held stay) and both are charged.
# Temporary: OT / procedure bed, the patient keeps (and is charged for) their own bed.
TRANSFER_TYPES = ["Permanent", "Hold", "Temporary"]
EXTRA = ("Held", "Temporary")  # stays beside the patient's current bed
MAIN_STAY = "COALESCE(transfer_type, '') NOT IN ('Held', 'Temporary')"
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
        wid = db.execute("INSERT INTO ip_wards (name, station_id, gender) VALUES (?, ?, ?)",
                         (ward, st[station], {"Male Ward": "Male", "Female Ward": "Female"}.get(ward, "Any"))).lastrowid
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
            "COALESCE(w.gender, rm.gender, 'Any') AS unit_gender, "
            "fl.name AS floor, bl.name AS building")
BED_ORDER = "bl.name, fl.sort_order, s.name, w.id IS NULL, COALESCE(w.name, rm.room_no), b.bed_no"

BED_SQL = f"""SELECT b.*, {LOC_COLS}, s.id AS station_id, COALESCE(w.active, rm.active) AS ward_active,
                    s.active AS station_active, s.name AS station, c.name AS category,
                    c.charge_basis, c.rate, c.min_hours, c.deposit_required, c.deposit_amount,
                    st.admission_id, a.status AS occ_status, p.full_name AS occ_patient, p.mrn AS occ_mrn, p.id AS occ_patient_id,
                    p.gender AS occ_gender, en.encounter_no AS occ_ip_no, st.from_at AS occ_from, st.transfer_type AS occ_type,
                    cl.id AS cleaning_id, cl.status AS cleaning_status, cl.reason AS cleaning_reason,
                    cl.requested_at AS cleaning_requested_at, cl.started_at AS cleaning_started_at
             FROM ip_beds b {loc_join()}
             JOIN ip_bed_categories c ON c.id = b.category_id
             LEFT JOIN bed_stays st ON st.bed_id = b.id AND st.to_at IS NULL
             LEFT JOIN admissions a ON a.id = st.admission_id LEFT JOIN patients p ON p.id = a.patient_id
             LEFT JOIN encounters en ON en.id = a.encounter_id
             LEFT JOIN bed_cleaning cl ON cl.bed_id = b.id AND cl.status != 'Done'"""

BED_STATES = ["Available", "Occupied", "Cleaning", "Blocked", "Inactive"]


def bed_state(b):
    """Occupied, Inactive, Cleaning (left by a patient, housekeeping not done), Blocked or Available."""
    if b["admission_id"]:
        return "Occupied"
    if not b["active"] or not b["ward_active"] or not b["station_active"]:
        return "Inactive"
    if b["cleaning_id"]:
        return "Cleaning"
    return "Blocked" if b["blocked_reason"] else "Available"


def open_cleaning(db, bed_id, admission_id, reason):
    """A patient left the bed: housekeeping must clean it before it is offered again. One open job per bed
    (a second request for the same bed keeps the first). Part of the caller's transaction."""
    from ..infection import terminal_note
    iso = terminal_note(db, admission_id)  # a patient in isolation: terminal clean (phase 54b)
    db.execute("""INSERT INTO bed_cleaning (bed_id, admission_id, reason, terminal, note) SELECT ?, ?, ?, ?, ?
                  WHERE NOT EXISTS (SELECT 1 FROM bed_cleaning WHERE bed_id = ? AND status != 'Done')""",
               (bed_id, admission_id, reason, 1 if iso else 0, f"Terminal clean – isolation: {iso}" if iso else None, bed_id))


def available_beds(db):
    return [b for b in db.execute(f"{BED_SQL} ORDER BY {BED_ORDER}") if bed_state(b) == "Available"]


GENDERS = ("Any", "Male", "Female")


def gender_problem(db, bed, gender, admission_id=None):
    """Why this bed can't take a patient of `gender` (None when it can): its unit / room is set to Male only or Female
    only. Patients recorded as neither male nor female (or not recorded) are not refused."""
    if gender not in ("Male", "Female"):
        return None
    if bed["unit_gender"] in ("Male", "Female") and bed["unit_gender"] != gender:
        return f"{bed_label(bed)} takes {bed['unit_gender'].lower()} patients only (Master → Bed Master)."
    return None


def gender_note(db, bed, gender, admission_id=None):
    """A preference, not a rule: the bed is in a shared room (set to Any) where a patient of the other gender is
    staying. Such beds are offered after the others and can still be chosen when nothing else is free."""
    if gender not in ("Male", "Female"):
        return None
    if bed["room_id"]:
        other = db.execute("""SELECT p.full_name, b.bed_no FROM bed_stays st JOIN ip_beds b ON b.id = st.bed_id
                              JOIN admissions a ON a.id = st.admission_id JOIN patients p ON p.id = a.patient_id
                              WHERE b.room_id = ? AND st.to_at IS NULL AND b.id != ? AND a.id != ?
                              AND p.gender IN ('Male', 'Female') AND p.gender != ?""",
                           (bed["room_id"], bed["id"], admission_id or -1, gender)).fetchone()
        if other:
            return f"Room {bed['room']} is shared with a {'female' if gender == 'Male' else 'male'} patient ({other['bed_no']})."
    return None


def beds_for(db, beds, gender, admission_id=None):
    """The free beds with `why` (can't be chosen: unit for the other gender) and `note` (can, but a shared room has
    the other gender): preferred beds first, then noted ones, then the ones that can't be chosen."""
    out = [{**dict(b), "why": gender_problem(db, b, gender, admission_id),
            "note": gender_note(db, b, gender, admission_id)} for b in beds]
    return sorted(out, key=lambda b: (b["why"] is not None, b["note"] is not None))


def bed_label(r):
    if r["room"]:
        return f"Room {r['room']}" + (f" · bed {r['bed_no']}" if r["bed_no"] != r["room"] else "")
    return f"{r['ward']} · {r['bed_no']}"


ADM_SQL = f"""SELECT a.*, e.encounter_no, e.emr_completed_at, e.doctor_id, e.department_id, e.payer_type, e.insurance_id, e.status AS enc_status,
                    p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.phone, p.allergies, p.blood_group,
                    d.full_name AS doctor_name, dep.name AS department,
                    st.id AS stay_id, st.bed_id, st.category, st.charge_basis, st.rate, bd.bed_no, {LOC_COLS},
                    sn.id AS station_id, sn.name AS station, b.bill_no, b.net AS bill_net, b.paid AS bill_paid
             FROM admissions a JOIN encounters e ON e.id = a.encounter_id JOIN patients p ON p.id = a.patient_id
             JOIN doctors d ON d.id = e.doctor_id LEFT JOIN departments dep ON dep.id = e.department_id
             LEFT JOIN bed_stays st ON st.id = (SELECT MAX(id) FROM bed_stays WHERE admission_id = a.id AND {MAIN_STAY})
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
    """Bed stays of an admission; a transfer done for a ward request shows who asked (`asked_by`)."""
    return db.execute(f"""SELECT st.*, b.bed_no, {LOC_COLS}, bc.sbs_code AS sbs_code, u.full_name AS by_name,
                                 ru.full_name AS asked_by, tr.requested_at AS asked_at FROM bed_stays st
                         JOIN ip_beds b ON b.id = st.bed_id {loc_join()}
                         LEFT JOIN ip_bed_categories bc ON bc.name = st.category
                         LEFT JOIN users u ON u.id = st.created_by
                         LEFT JOIN transfer_requests tr ON tr.bed_stay_id = st.id LEFT JOIN users ru ON ru.id = tr.requested_by
                         WHERE st.admission_id = ? ORDER BY st.id""", (aid,)).fetchall()


def extra_stays(db, aid):
    """Open stays beside the patient's current bed: the Held bed of a Hold transfer, the Temporary (OT / procedure) bed."""
    return db.execute(f"""SELECT st.*, b.bed_no, {LOC_COLS}, s.name AS station FROM bed_stays st
                          JOIN ip_beds b ON b.id = st.bed_id {loc_join()}
                          WHERE st.admission_id = ? AND st.to_at IS NULL AND st.transfer_type IN ('Held', 'Temporary')
                          ORDER BY st.id""", (aid,)).fetchall()


def new_stay(db, aid, bed, at, reason, transfer_type=None):
    """Open a bed stay with the bed category's charge basis and rate copied (`bed`: a BED_SQL or bed_stays row)."""
    return db.execute("""INSERT INTO bed_stays (admission_id, bed_id, category, charge_basis, rate, min_hours, from_at, reason,
                             created_by, transfer_type) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (aid, bed["bed_id"] if "bed_id" in bed.keys() else bed["id"], bed["category"], bed["charge_basis"],
                       bed["rate"], bed["min_hours"], at, reason, g.user["id"], transfer_type)).lastrowid


def bed_charges(db, a, until=None):
    """Bed charge lines up to `until` (default now): [{description, qty, unit, rate, amount}]."""
    end = parse(until) if until else datetime.now()
    rows = stays(db, a["id"])
    # the patient's own beds: one bed a day (the bed at the end of the day); a Held bed is charged on its own;
    # a Temporary (OT / procedure) bed is not charged
    segs = [(r, parse(r["from_at"]), min(parse(r["to_at"]), end) if r["to_at"] else end)
            for r in rows if r["transfer_type"] not in EXTRA]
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
    for r in rows:
        if r["transfer_type"] != "Held":
            continue
        s, t = parse(r["from_at"]), min(parse(r["to_at"]), end) if r["to_at"] else end
        if r["charge_basis"] == "Per hour":
            qty[r["id"]] = max(math.ceil(max((t - s).total_seconds(), 0) / 3600), r["min_hours"] or 1)
        else:  # same rule as the patient's own bed: days begun, the last day only when it is the first
            qty[r["id"]] = max((t.date() - s.date()).days, 1)
    out = []
    from ..price_lists import bed_rate, for_encounter
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (a["encounter_id"],)).fetchone() if a["encounter_id"] else None
    pl = for_encounter(db, e) if e else None
    for r in rows:
        n = qty[r["id"]]
        if n:
            unit = "hour" if r["charge_basis"] == "Per hour" else "day"
            rate = r["rate"]
            listed = bed_rate(db, pl, r["category"]) if unit == "day" else None
            if listed is not None:
                rate = listed
            out.append({"stay_id": r["id"], "qty": n, "unit": unit, "rate": rate, "amount": round(n * rate, 2),
                        "sbs_code": r["sbs_code"],
                        "description": f"Bed charges{' (held)' if r['transfer_type'] == 'Held' else ''} – "
                                       f"{r['category']}, {r['ward']} {r['bed_no']} "
                                       f"({n} {unit}{'s' if n != 1 else ''} × {rate:.2f}"
                                       f"{', payer price' if listed is not None else ''})"})
    return out


def open_account(db, a):
    """Running totals of the IP account: posted charges, bed charges (estimate until the final bill), payments."""
    from ..billing import bill_lines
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
    from ..price_lists import for_bill
    from ..er import kept_bills
    pl = for_bill(db, b["id"])
    er_bills = kept_bills(db, a)  # ER bills left as issued (paid / discounted): still counted in clearance
    return {"bill": b, "services": services, "bed_posted": bed_posted, "estimate": estimate, "payments": pays,
            "price_list": pl["name"] if pl else None,
            "service_total": round(service_total, 2), "bed_total": round(bed_total, 2), "total": total,
            "paid": round(b["paid"], 2), "balance": round(total - b["paid"], 2), "others": others, "er_bills": er_bills,
            "others_due": round(sum(o["net"] - o["paid"] for o in list(others) + list(er_bills)), 2)}


def post_orders(db, e, order_ids):
    """Services ordered for an inpatient go straight onto the running IP account."""
    from ..billing import recalc
    a = admission_of(db, e["id"])
    for oid in order_ids:
        o = db.execute("""SELECT o.*, s.sbs_code FROM service_orders o LEFT JOIN services s ON s.id = o.service_id
                          WHERE o.id = ?""", (oid,)).fetchone()
        sbs = o["sbs_code"]
        db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id, code_system, item_code)
                      VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?)""",
                   (a["bill_id"], f"{o['category_name']} – {o['service_name']} ({o['service_code']})",
                    o["qty"], o["rate"], o["amount"], oid, "SBS" if sbs else None, sbs))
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
    from ..billing import recalc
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
    """Every active department, for wards and lists; a request for admission offers this location's (`departments_here`)."""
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
    from .transfers import last_request, ward_context
    req = pending_request(db, p["id"])
    adm = admission_of(db, e["id"]) if e and e["encounter_type"] == "IP" else None
    from .summary import get_summary
    return {"admission": adm, "transfer_req": last_request(db, adm["id"]) if adm else None, **ward_context(db),
            "dsummary": get_summary(db, adm["id"]) if adm else None,
            "verbal_pending": db.execute("SELECT COUNT(*) FROM verbal_orders WHERE admission_id = ? AND status = 'Pending'",
                                         (adm["id"],)).fetchone()[0] if adm else 0,
            "adm_request": req, "adm_current": current_admission(db, p["id"]),
            "adm_request_counts": order_counts(db, [req["id"]]).get(req["id"], (0, 0)) if req else (0, 0),
            "ip_doctors": doctors(db), "ip_departments": departments_here(db), "ip_categories": categories(db),
            "adm_priorities": PRIORITIES, "discharge_types": DISCHARGE_TYPES}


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
                                AND COALESCE(st.transfer_type, '') NOT IN ('Held', 'Temporary')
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
        k = beds_.setdefault(b["station_id"], {"beds": 0, "available": 0, "blocked": 0, "cleaning": 0})
        k["beds"] += 1
        st_ = bed_state(b)
        if st_ == "Available":
            k["available"] += 1
        elif st_ == "Blocked":
            k["blocked"] += 1
        elif st_ == "Cleaning":
            k["cleaning"] += 1
    out = []
    for s_ in db.execute("""SELECT s.*, f.name AS floor, bl.name AS building FROM ip_stations s
                            LEFT JOIN ip_floors f ON f.id = s.floor_id LEFT JOIN ip_buildings bl ON bl.id = f.building_id
                            ORDER BY bl.name, f.sort_order, s.name"""):
        c, b = per.get(s_["id"], dict(blank)), beds_.get(s_["id"], {"beds": 0, "available": 0, "blocked": 0, "cleaning": 0})
        if not s_["active"] and not any(c.values()):
            continue
        out.append({"station": s_, **c, **b, "occupancy": round(100 * c["closing"] / b["beds"]) if b["beds"] else None})
    totals = {k: sum(x[k] for x in out) for k in (*blank, "beds", "available", "blocked", "cleaning")}
    totals["occupancy"] = round(100 * totals["closing"] / totals["beds"]) if totals["beds"] else None
    for k in events:
        events[k].sort(key=lambda r: r["at"] if k == "transfers" else (r["from_at"] if k == "admissions" else r["to_at"]))
    return out, events, totals


def _flash_errors(errors):
    for m in errors:
        flash(m, "error")
    return bool(errors)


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


REQ_SQL = """SELECT r.*, e.encounter_type AS from_type, ack.full_name AS ack_name,
                    p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.phone, d.full_name AS doctor_name,
                    dep.name AS department, c.name AS category, e.encounter_no, u.full_name AS by_name
             FROM admission_requests r JOIN patients p ON p.id = r.patient_id JOIN doctors d ON d.id = r.doctor_id
             LEFT JOIN departments dep ON dep.id = r.department_id LEFT JOIN ip_bed_categories c ON c.id = r.category_id
             LEFT JOIN encounters e ON e.id = r.encounter_id LEFT JOIN users u ON u.id = r.requested_by
             LEFT JOIN users ack ON ack.id = r.acknowledged_by"""


# The pages live in submodules (one per blueprint). Importing them here registers their routes on the blueprints
# above and keeps every name other modules use reachable as hms.ipd.<name>.
from .emr import (apply_request_orders, emr_inpatients, execute_admission_orders,  # noqa: E402,F401
                  mark_arrived, nursing_inpatients)
from . import adt_views, billing, housekeeping, setup, summary, transfers  # noqa: E402,F401
