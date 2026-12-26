"""Ambulance & Fleet (AMB-1/AMB-2): vehicle register, shift readiness checks, transport requests and dispatch.

AMB-1: each vehicle has a register entry, active checklist lines, and a signed shift check. Quantities, seal
and lot numbers are recorded as seen; this slice does not move stock or dispatch a vehicle.
AMB-2: transport requests (AMR) and dispatch board (AMT). A request is created from ER/ICU/NICU/IP transfer-out
or discharge, or manually (inbound referral, intra-campus, event standby, home transport). Dispatch assigns an
Available vehicle whose latest shift check is Pass and whose service level covers the request; trip timestamps
move the vehicle On trip / Available. No crew rostering (AMB-3), ePCR/stock/charges (AMB-4/5).
Menu `ambulance` (view / create / edit / print), granted by hand.
"""
import io
import json
import re
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import next_no
from .encounters import open_visit
from .ews import news2
from .identity import staff_licence_problem
from .controlled import is_controlled
from .inventory import issue_fefo, stock_levels, transfer
from .modules import can, require, requires

bp = Blueprint("ambulance", __name__, url_prefix="/ambulance")

VEHICLE_TYPES = ("Ambulance", "Support vehicle")
VEHICLE_STATUSES = ("Available", "On trip", "Out of service", "Decommissioned")
VEHICLE_TABS = ("All",) + VEHICLE_STATUSES
SERVICE_LEVELS = ("BLS", "ALS", "Critical care")
LEVEL_RANK = {v: i for i, v in enumerate(SERVICE_LEVELS)}
EMS_ROLES = ("Driver", "EMT", "Paramedic", "Nurse", "Physician")
CREW_ROLES = EMS_ROLES
CERT_CODES = ("BLS", "ACLS", "PALS", "NRP")
ROLE_CERTS = {
    "Driver": (),
    "EMT": ("BLS",),
    "Paramedic": ("BLS", "ACLS", "PALS"),
    "Nurse": ("BLS", "ACLS"),
    "Physician": ("BLS", "ACLS", "PALS"),
}
ROSTER_STATUSES = ("Active", "Cancelled")
TRANSFER_STATUSES = ("Started", "In transit", "Completed")
# IFCT pre-transfer checklist items. A record is complete when every item is OK or Not applicable.
TRANSFER_CHECKLIST = [
    "Patient stabilised for transfer",
    "Airway secured / suitable for the journey",
    "Breathing support and oxygen sufficiency (flow × time + 30 % reserve)",
    "Circulation: IV access and fluids",
    "Monitoring attached and working",
    "Documents and images sent to the receiving facility",
    "Receiving physician acceptance recorded",
    "Patient / next-of-kin consent obtained",
    "Equipment and medicines appropriate to the transfer level",
    "Receiving facility notified and ready",
]
RSTP_URGENT = ("Life-saving < 24 h", "Urgent")
RSTP_LEVELS = ("BLS", "ALS", "Critical care")
TRANSFER_KINDS = ("Intervention", "Deterioration", "Note")
CONSCIOUSNESS = ("Alert", "New confusion", "Voice", "Pain", "Unresponsive")
OXYGEN_SOURCE = ("Air", "Oxygen")
MAINT_KINDS = ("Preventive", "Repair", "Inspection")
WO_STATUSES = ("Open", "Completed", "Cancelled")
DISINFECTION_METHODS = ("Fogging", "UV + wipe", "Terminal clean", "Other")
SECTIONS = ("Equipment", "Medication", "Safety", "Documentation")
SHIFTS = ("Morning", "Afternoon", "Night")
LINE_RESULTS = ("OK", "Missing", "Damaged", "Expired", "Not applicable")
CHECK_RESULTS = ("Pass", "Fail")
CODE_RE = re.compile(r"[A-Z0-9][A-Z0-9-]{1,19}")

REQUEST_SOURCES = ("ER transfer out", "ICU transfer", "NICU transfer", "IP transfer", "Inpatient discharge",
                   "Inbound referral", "Intra-campus", "Event standby")
URGENCIES = ("Life-saving < 24 h", "Urgent", "Routine")
URGENCY_RANK = {v: i for i, v in enumerate(URGENCIES)}
REQUEST_STATUSES = ("Requested", "Dispatched", "Completed", "Cancelled", "Diverted")
# Transfers to another facility: MOH IFCT – the receiving physician accepts and the patient / relative consents
# before the vehicle is dispatched.
OUTBOUND_SOURCES = ("ER transfer out", "ICU transfer", "NICU transfer", "IP transfer")
EMS_SERVICES = ("Saudi Red Crescent (997)", "Another hospital", "Private EMS")
TRIP_STATUSES = ("Dispatched", "At pick-up", "Patient loaded", "Arrived", "Handover done", "Back in service",
                 "Cancelled", "Diverted")
TRIP_FLOW = ("Dispatched", "At pick-up", "Patient loaded", "Arrived", "Handover done", "Back in service")
TRIP_NEXT = {TRIP_FLOW[i]: TRIP_FLOW[i + 1] for i in range(len(TRIP_FLOW) - 1)}
TRIP_TIME_COL = {
    "Dispatched": "dispatched_at", "At pick-up": "at_pickup_at", "Patient loaded": "loaded_at",
    "Arrived": "arrived_at", "Handover done": "handover_at", "Back in service": "back_in_service_at",
    "Cancelled": "cancelled_at", "Diverted": "diverted_at",
}

# Starter shift-check lines: where hospital policy has a different list, edit it in Checklist Setup.
# Text is master data and stays in English; the section and result labels are translated.
SEED_CHECKLIST = [
    ("Equipment", "Stretcher, mattress and straps", 1),
    ("Equipment", "Oxygen cylinder with regulator", 2),
    ("Equipment", "Suction unit, tubing and cannulae", 1),
    ("Equipment", "Bag-valve-mask (adult and paediatric)", 2),
    ("Equipment", "Airway kit and oropharyngeal airways", 1),
    ("Equipment", "Blood pressure apparatus", 1),
    ("Equipment", "Glucometer with test strips", 1),
    ("Equipment", "Defibrillator / AED with pads", 1),
    ("Equipment", "Spine board and cervical collars", 1),
    ("Medication", "Adrenaline 1 mg ampoules", 2),
    ("Medication", "Atropine 1 mg ampoules", 2),
    ("Medication", "Salbutamol nebuliser solution", 1),
    ("Medication", "Normal saline 500 mL", 2),
    ("Medication", "Glucose 50% ampoule", 1),
    ("Medication", "Paracetamol 1 g", 2),
    ("Safety", "Fire extinguisher", 1),
    ("Safety", "Warning triangles and hi-visibility vests", 2),
    ("Safety", "Sharps container", 1),
    ("Safety", "Seat belts and child restraint", 2),
    ("Documentation", "Patient report / handover forms", 10),
    ("Documentation", "Vehicle trip log book", 1),
    ("Documentation", "Equipment service certificate", 1),
]


def seed_ambulance(db):
    """Fill the starter readiness checklist and the transport services (Service Master) only when missing."""
    if db.execute("SELECT 1 FROM amb_checklist_items LIMIT 1").fetchone() is None:
        db.executemany(
            """INSERT OR IGNORE INTO amb_checklist_items (section, text, expected_qty, sort)
               VALUES (?, ?, ?, ?)""",
            [(section, text, qty, n) for n, (section, text, qty) in enumerate(SEED_CHECKLIST, 1)],
        )
    cat = db.execute("SELECT id FROM service_categories WHERE name = 'Ambulance'").fetchone()
    if cat is None:
        order = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM service_categories").fetchone()[0]
        cid = db.execute("INSERT INTO service_categories (name, code, sort_order) VALUES ('Ambulance', 'AMB', ?)",
                         (order,)).lastrowid
    else:
        cid = cat["id"]
    for code, name, price in (("AMB01", "Basic life support transport (BLS)", 300),
                              ("AMB02", "Advanced life support transport (ALS)", 600),
                              ("AMB03", "Critical care transport", 1200)):
        db.execute("INSERT OR IGNORE INTO services (code, name, category_id, price) VALUES (?, ?, ?, ?)",
                   (code, name, cid, price))


def _ordered(rows):
    """Checklist lines in the same section order on every form, history and print view."""
    def key(row):
        section = SECTIONS.index(row["section"]) if row["section"] in SECTIONS else 99
        # amb_check_lines are snapshots and have no sort column: their insert order is enough.
        order = row["sort"] if "sort" in row.keys() else row["id"]
        return section, order or 0, row["id"]
    return sorted(rows, key=key)


def _vehicle(db, vid):
    row = db.execute("SELECT * FROM amb_vehicles WHERE id = ?", (vid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _check(db, cid):
    row = db.execute("""SELECT c.*, v.code AS vehicle_code, v.plate_no, v.vehicle_type,
                               u.full_name AS checked_by_name
                        FROM amb_checks c JOIN amb_vehicles v ON v.id = c.vehicle_id
                        LEFT JOIN users u ON u.id = c.checked_by WHERE c.id = ?""", (cid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _text(form, name, limit):
    return " ".join((form.get(name) or "").split())[:limit]


def _date(form, name, label, errors):
    value = (form.get(name) or "").strip()
    if not value:
        return ""
    try:
        date.fromisoformat(value)
    except ValueError:
        errors.append(f"Enter a valid {label} date.")
    return value


def _number(raw, label, errors, low, high, default=None):
    raw = (raw or "").strip()
    if not raw:
        return default
    if not raw.lstrip("-").isdigit():
        errors.append(f"{label} must be a whole number from {low} to {high}.")
        return raw
    value = int(raw)
    if not low <= value <= high:
        errors.append(f"{label} must be a whole number from {low} to {high}.")
        return raw
    return value


def _vehicle_form(db, form, vid=None):
    errors = []
    code = _text(form, "code", 20).upper()
    plate = _text(form, "plate_no", 30).upper()
    kind = form.get("vehicle_type")
    status = form.get("status")
    level = form.get("service_level") or "BLS"
    year = _number(form.get("model_year"), "Model year", errors, 1980, date.today().year + 1)
    capacity = _number(form.get("capacity"), "Capacity", errors, 1, 12, default=1)
    reg = _date(form, "registration_expiry", "registration expiry", errors)
    insurance = _date(form, "insurance_expiry", "insurance expiry", errors)
    mvpi = _date(form, "mvpi_expiry", "MVPI inspection expiry", errors)
    permit = _date(form, "operating_permit_expiry", "operating permit expiry", errors)
    odometer = _number(form.get("odometer_km"), "Odometer", errors, 0, 99_999_999)
    current_odo = db.execute("SELECT odometer_km FROM amb_vehicles WHERE id = ?",
                             (vid,)).fetchone()["odometer_km"] if vid else 0
    if odometer is None:
        odometer = current_odo or 0
    elif isinstance(odometer, int) and odometer < (current_odo or 0):
        errors.append(f"The odometer can only increase (recorded: {current_odo} km).")
    data = {
        "code": code, "plate_no": plate, "vehicle_type": kind, "make": _text(form, "make", 60),
        "model": _text(form, "model", 60), "model_year": year, "base": _text(form, "base", 80),
        "capacity": capacity, "service_level": level, "has_incubator": 1 if form.get("has_incubator") else 0,
        "status": status, "registration_expiry": reg or None, "odometer_km": odometer,
        "insurance_expiry": insurance or None, "mvpi_expiry": mvpi or None,
        "operating_permit_expiry": permit or None, "notes": _text(form, "notes", 1000),
        "active": 1 if form.get("active") else 0,
    }
    if not code:
        errors.append("Vehicle code is required.")
    elif not CODE_RE.fullmatch(code):
        errors.append("Vehicle code must be 2 to 20 letters, digits or hyphens.")
    elif db.execute("SELECT 1 FROM amb_vehicles WHERE code = ? AND id != ?", (code, vid or -1)).fetchone():
        errors.append("That vehicle code is already in use.")
    if not plate:
        errors.append("Plate number is required.")
    if kind not in VEHICLE_TYPES:
        errors.append("Choose a valid vehicle type.")
    if status not in VEHICLE_STATUSES:
        errors.append("Choose a valid vehicle status.")
    if level not in SERVICE_LEVELS:
        errors.append("Choose a valid service level.")
    return data, errors


def _checklist_form(db, form, iid=None):
    errors = []
    section = form.get("section")
    text = _text(form, "text", 120)
    qty = _number(form.get("expected_qty"), "Expected quantity", errors, 0, 99, default=1)
    sort = _number(form.get("sort"), "Sort order", errors, 0, 999, default=0)
    item_id = form.get("item_id", type=int)
    if item_id and db.execute("SELECT 1 FROM drug_items WHERE id = ? AND active = 1", (item_id,)).fetchone() is None:
        errors.append("Choose a valid stock item.")
    data = {"section": section, "text": text, "expected_qty": qty, "sort": sort, "item_id": item_id or None,
            "active": 1 if form.get("active") else 0}
    if section not in SECTIONS:
        errors.append("Choose a valid checklist section.")
    if not text:
        errors.append("Checklist item text is required.")
    elif db.execute("SELECT 1 FROM amb_checklist_items WHERE section = ? AND text = ? AND id != ?",
                    (section, text, iid or -1)).fetchone():
        errors.append("That checklist item already exists in this section.")
    return data, errors


def _check_form(form, items):
    """Validate the posted check and return (header, lines, errors); the overall result is derived from the lines."""
    errors = []
    if not items:
        errors.append("Add at least one active checklist item before recording a check.")
    when = (form.get("checked_at") or "").strip().replace("T", " ")
    checked_at = ""
    try:
        checked_at = datetime.strptime(when, "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        errors.append("Enter a valid date and time for the check.")
    shift = form.get("shift")
    if shift not in SHIFTS:
        errors.append("Choose a valid shift.")
    note = _text(form, "note", 1000)
    failed = False
    lines = []
    for item in items:
        iid = item["id"]
        found = _number(form.get(f"qty_{iid}"), "Quantity found", errors, 0, 99)
        result = form.get(f"result_{iid}")
        expiry = _date(form, f"expiry_{iid}", "item expiry", errors)
        if result not in LINE_RESULTS:
            errors.append("Choose a valid result for every checklist item.")
        if result == "Not applicable":
            found = found if isinstance(found, int) else 0
        elif found is None:
            errors.append("Enter the quantity found for every checklist item.")
        if result == "OK" and isinstance(found, int) and found < item["expected_qty"]:
            errors.append("Record a short quantity as Missing or Damaged, not OK.")
        if expiry and result == "OK":
            try:
                if date.fromisoformat(expiry) < date.today():
                    errors.append("An expired item cannot be recorded as OK.")
            except ValueError:
                pass  # _date() has already reported this field
        if result in ("Missing", "Damaged", "Expired"):
            failed = True
        lines.append({
            "item_id": iid, "section": item["section"], "name": item["text"],
            "expected_qty": item["expected_qty"], "found_qty": found if isinstance(found, int) else 0,
            "result": result, "seal_no": _text(form, f"seal_{iid}", 60),
            "lot_no": _text(form, f"lot_{iid}", 60), "expiry_date": expiry or None,
            "note": _text(form, f"line_note_{iid}", 300),
        })
    header = {"checked_at": checked_at, "shift": shift, "result": "Fail" if failed else "Pass", "note": note}
    if failed and not note:
        errors.append("Record the action taken for a failed readiness check.")
    return header, lines, errors


VEHICLE_SQL = """SELECT v.*,
                        (SELECT c.result FROM amb_checks c WHERE c.vehicle_id = v.id
                          ORDER BY c.checked_at DESC, c.id DESC LIMIT 1) AS last_result,
                        (SELECT c.checked_at FROM amb_checks c WHERE c.vehicle_id = v.id
                          ORDER BY c.checked_at DESC, c.id DESC LIMIT 1) AS last_checked_at,
                        (SELECT c.id FROM amb_checks c WHERE c.vehicle_id = v.id
                          ORDER BY c.checked_at DESC, c.id DESC LIMIT 1) AS last_check_id,
                        (SELECT t.status FROM amb_trips t WHERE t.vehicle_id = v.id
                          AND t.status NOT IN ('Back in service', 'Cancelled', 'Diverted')
                          ORDER BY t.dispatched_at DESC, t.id DESC LIMIT 1) AS active_trip_status,
                        (SELECT t.id FROM amb_trips t WHERE t.vehicle_id = v.id
                          AND t.status NOT IN ('Back in service', 'Cancelled', 'Diverted')
                          ORDER BY t.dispatched_at DESC, t.id DESC LIMIT 1) AS active_trip_id
                 FROM amb_vehicles v"""


def _check_due(vehicle):
    """A vehicle with no check, or no check recorded today, is due for the daily readiness check."""
    last = vehicle["last_checked_at"]
    if not last:
        return True
    try:
        return (date.today() - date.fromisoformat(last[:10])).days >= 1
    except ValueError:
        return True


def _level_covers(vehicle_level, needed_level):
    return LEVEL_RANK.get(vehicle_level or "BLS", 0) >= LEVEL_RANK.get(needed_level or "BLS", 0)


def _vehicle_row(db, vid):
    """Vehicle with last-check/active-trip fields for dispatch decisions."""
    row = db.execute(VEHICLE_SQL + " WHERE v.id = ?", (vid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _assignable_reason(db, vehicle, needed_level, need_incubator=0, crew=None):
    keys = set(vehicle.keys())
    if not vehicle["active"]:
        return "Vehicle is inactive."
    if vehicle["status"] != "Available":
        return "Vehicle is not available."
    if "active_trip_id" in keys and vehicle["active_trip_id"]:
        return "Vehicle is already on a trip."
    today = date.today().isoformat()
    for label, col in (("Registration", "registration_expiry"), ("Insurance", "insurance_expiry"),
                       ("MVPI inspection", "mvpi_expiry"), ("Operating permit", "operating_permit_expiry")):
        value = vehicle[col] if col in keys else None
        if value and str(value)[:10] < today:
            return f"{label} expired on {value}."
    if "needs_disinfection" in keys and vehicle["needs_disinfection"]:
        return "Vehicle needs terminal disinfection after an infectious trip."
    if db.execute("SELECT 1 FROM amb_work_orders WHERE vehicle_id = ? AND status = 'Open'",
                  (vehicle["id"],)).fetchone():
        return "Vehicle has an open maintenance work order."
    due = _due_plans(db, vehicle)
    if due:
        return f"Maintenance due: {due[0]['title']}."
    last_result = vehicle["last_result"] if "last_result" in keys else None
    if last_result != "Pass":
        return "Vehicle's latest readiness check is not a Pass."
    level = vehicle["service_level"] if "service_level" in keys else "BLS"
    if not _level_covers(level or "BLS", needed_level):
        return "Vehicle service level does not cover this request."
    if not crew:
        return "Vehicle has no crew rostered for this shift."
    problem = _composition_problem(crew, needed_level, need_incubator, vehicle)
    if problem:
        return problem
    return None


def request_problems(db, r):
    """Why a request can't be dispatched yet (IFCT acceptance / consent, risk-score level), as a list."""
    out = []
    if r["source"] in OUTBOUND_SOURCES:
        if not r["receiving_physician"] or not r["receiving_accepted_at"]:
            out.append("Record the receiving physician and the time they accepted the transfer (MOH IFCT) before dispatch.")
        if not r["consent_by"]:
            out.append("Record who consented to the transfer (patient or relative) before dispatch.")
    _score, suggested = _rstp_score(r)
    if LEVEL_RANK.get(suggested, 0) > LEVEL_RANK.get(r["level_needed"], 0) and not (r["level_reason"] or "").strip():
        out.append(f"The transfer risk score suggests {suggested}: raise the level or record why {r['level_needed']} is enough.")
    return out


def patient_isolated(db, patient_id):
    """The patient's active isolation precautions (infection control), or None."""
    if not patient_id:
        return None
    return db.execute("""SELECT kind FROM patient_isolations WHERE patient_id = ? AND ended_at IS NULL
                         ORDER BY id DESC LIMIT 1""", (patient_id,)).fetchone()


def _request(db, rid):
    row = db.execute("""SELECT r.*, p.full_name AS patient_name, p.mrn, u.full_name AS requested_by_name
                        FROM amb_requests r LEFT JOIN patients p ON p.id = r.patient_id
                        LEFT JOIN users u ON u.id = r.requested_by WHERE r.id = ?""", (rid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _trip(db, tid):
    row = db.execute("""SELECT t.*, v.code AS vehicle_code, v.plate_no, v.service_level, r.request_no,
                               r.level_needed, r.urgency, r.patient_id, p.full_name AS patient_name, p.mrn,
                               r.need_oxygen, r.need_ventilator, r.need_incubator, r.need_isolation,
                               r.unstable_reason
                        FROM amb_trips t JOIN amb_requests r ON r.id = t.request_id
                        JOIN amb_vehicles v ON v.id = t.vehicle_id
                        LEFT JOIN patients p ON p.id = r.patient_id WHERE t.id = ?""", (tid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _active_trip_for_request(db, rid):
    return db.execute("""SELECT * FROM amb_trips WHERE request_id = ? AND status NOT IN ('Back in service', 'Cancelled', 'Diverted')
                         ORDER BY id DESC LIMIT 1""", (rid,)).fetchone()


def _stamp_now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- crew, competence and roster (AMB-3)

def current_shift_window(at=None):
    """(shift, shift_date) for a moment; a night shift after midnight belongs to the day it began."""
    at = at or datetime.now()
    h = at.hour
    if 7 <= h < 15:
        return "Morning", at.date().isoformat()
    if 15 <= h < 23:
        return "Afternoon", at.date().isoformat()
    if h >= 23:
        return "Night", at.date().isoformat()
    return "Night", (at.date() - timedelta(days=1)).isoformat()


STAFF_SQL = """SELECT s.*, u.full_name, u.employee_no, u.designation, u.user_type, u.active AS user_active
               FROM amb_staff s JOIN users u ON u.id = s.user_id"""


def _staff_row(db, sid):
    row = db.execute(STAFF_SQL + " WHERE s.id = ?", (sid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _cert_statuses(db, user_id, day):
    """Latest HR5 training record for each EMS certificate: {code: {held_on, expires_on, expired} or None}."""
    rows = db.execute("""SELECT title, held_on, expires_on FROM hr_training
                         WHERE user_id = ? ORDER BY held_on DESC, id DESC""", (user_id,)).fetchall()
    out = {}
    for code in CERT_CODES:
        rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(code) + r"(?![A-Za-z0-9])", re.I)
        rec = next((r for r in rows if rx.search(r["title"] or "")), None)
        if rec is None:
            out[code] = None
        else:
            exp = rec["expires_on"] or None
            out[code] = {"held_on": rec["held_on"], "expires_on": exp, "expired": bool(exp and exp < day)}
    return out


def _competence_problems(db, staff, day):
    """Reasons this EMS staff member is not rosterable on the day (empty list = competent)."""
    problems = []
    role = staff["ems_role"]
    if role == "Driver":
        exp = staff["driver_licence_expiry"]
        if not exp:
            problems.append("Driver licence expiry is not recorded.")
        elif exp < day:
            problems.append(f"Driver licence expired on {exp}.")
    else:
        lp = staff_licence_problem(db, staff["user_id"], day)
        if lp:
            problems.append(lp)
    required = set(ROLE_CERTS.get(role, ()))
    if role == "Nurse" and staff["nicu_nurse"]:
        required.add("NRP")
    certs = _cert_statuses(db, staff["user_id"], day)
    for code in CERT_CODES:
        info = certs[code]
        if info and info["expired"]:
            problems.append(f"{code} certificate expired on {info['expires_on']}.")
        elif code in required and not info:
            problems.append(f"No {code} certificate recorded in training.")
    return problems


def _composition_problem(crew, level_needed, need_incubator=0, vehicle=None):
    """Why this crew does not cover the transfer level / needs, or None."""
    roles = [m["crew_role"] for m in crew]
    if "Driver" not in roles:
        return "A driver is required for every trip."
    if level_needed == "BLS":
        if not any(r in ("EMT", "Paramedic") for r in roles):
            return "A BLS crew needs a driver and an EMT or paramedic."
    elif level_needed == "ALS":
        if "Paramedic" not in roles:
            return "An ALS crew needs a paramedic."
    elif level_needed == "Critical care":
        if "Paramedic" not in roles:
            return "A critical-care crew needs a paramedic."
        if not any(m["crew_role"] == "Physician" or (m["crew_role"] == "Nurse" and m["icu_nurse"]) for m in crew):
            return "A critical-care crew needs a physician or ICU nurse."
    if need_incubator:
        if not any(m["crew_role"] == "Nurse" and m["nicu_nurse"] for m in crew):
            return "A neonatal transfer needs a NICU nurse on the crew."
        if vehicle is not None and "has_incubator" in vehicle.keys() and not vehicle["has_incubator"]:
            return "This vehicle does not carry an incubator."
    return None


def _crew_roster(db, sid):
    row = db.execute("""SELECT cs.*, v.code AS vehicle_code, v.plate_no, v.service_level, v.has_incubator,
                               u.full_name AS created_by_name
                        FROM amb_crew_shifts cs JOIN amb_vehicles v ON v.id = cs.vehicle_id
                        LEFT JOIN users u ON u.id = cs.created_by WHERE cs.id = ?""", (sid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _crew_members(db, sid):
    return db.execute("""SELECT m.*, u.full_name AS current_name FROM amb_crew_members m
                         LEFT JOIN users u ON u.id = m.user_id WHERE m.shift_id = ?
                         ORDER BY CASE m.crew_role WHEN 'Driver' THEN 0 WHEN 'EMT' THEN 1 WHEN 'Paramedic' THEN 2
                                                   WHEN 'Nurse' THEN 3 ELSE 4 END, m.id""", (sid,)).fetchall()


def _dispatch_crew(db, vehicle_id, at=None):
    """The active roster and members for this vehicle's current shift, or (None, [])."""
    shift, day = current_shift_window(at)
    roster = db.execute("""SELECT * FROM amb_crew_shifts
                           WHERE vehicle_id = ? AND shift_date = ? AND shift = ? AND status = 'Active'""",
                        (vehicle_id, day, shift)).fetchone()
    if roster is None:
        return None, []
    return roster, _crew_members(db, roster["id"])


def _staff_form(db, form, sid=None):
    errors = []
    role = form.get("ems_role")
    user_id = form.get("user_id", type=int)
    licence_expiry = _date(form, "driver_licence_expiry", "driver licence expiry", errors)
    data = {
        "user_id": user_id, "ems_role": role,
        "icu_nurse": 1 if (role == "Nurse" and form.get("icu_nurse")) else 0,
        "nicu_nurse": 1 if (role == "Nurse" and form.get("nicu_nurse")) else 0,
        "driver_licence_no": _text(form, "driver_licence_no", 40) or None,
        "driver_licence_expiry": licence_expiry or None,
        "active": 1 if form.get("active") else 0,
        "notes": _text(form, "notes", 500) or None,
    }
    if role not in EMS_ROLES:
        errors.append("Choose a valid EMS role.")
    if not user_id:
        errors.append("Choose an employee.")
    else:
        emp = db.execute("SELECT id, user_type FROM users WHERE id = ?", (user_id,)).fetchone()
        if emp is None or emp["user_type"] is None:
            errors.append("Choose an employee from Personnel.")
        elif db.execute("SELECT 1 FROM amb_staff WHERE user_id = ? AND id != ?", (user_id, sid or -1)).fetchone():
            errors.append("This employee already has an EMS staff profile.")
    return data, errors


def _roster_form(db, form, sid=None):
    errors = []
    vid = form.get("vehicle_id", type=int)
    vehicle = db.execute("SELECT * FROM amb_vehicles WHERE id = ?", (vid,)).fetchone() if vid else None
    day = (form.get("shift_date") or "").strip()
    try:
        date.fromisoformat(day)
    except ValueError:
        errors.append("Enter a valid shift date.")
    shift = form.get("shift")
    if shift not in SHIFTS:
        errors.append("Choose a valid shift.")
    if vehicle is None:
        errors.append("Choose a vehicle.")
    elif not vehicle["active"] or vehicle["status"] == "Decommissioned":
        errors.append("Choose an active vehicle.")
    elif day and shift in SHIFTS and db.execute(
            """SELECT 1 FROM amb_crew_shifts WHERE vehicle_id = ? AND shift_date = ? AND shift = ?
               AND status = 'Active' AND id != ?""", (vid, day, shift, sid or -1)).fetchone():
        errors.append("This vehicle already has an active roster for that date and shift.")
    raw_ids = form.getlist("staff_id")
    ids = []
    for raw in raw_ids:
        if str(raw).strip().isdigit() and int(raw) not in ids:
            ids.append(int(raw))
    if not ids:
        errors.append("Select at least one crew member.")
    members = []
    for staff_id in ids:
        staff = db.execute(STAFF_SQL + " WHERE s.id = ?", (staff_id,)).fetchone()
        if staff is None:
            errors.append("Choose crew members from the EMS staff list.")
            continue
        if not staff["active"] or not staff["user_active"]:
            errors.append(f"{staff['full_name']} is inactive and cannot be rostered.")
            continue
        problems = _competence_problems(db, staff, day) if day else []
        override_reason = _text(form, f"override_{staff_id}", 300)
        override = None
        if problems:
            if not can("ambulance", "override"):
                errors.append(f"{staff['full_name']} is not rosterable: {' '.join(problems)}")
                continue
            if not override_reason:
                errors.append(f"{staff['full_name']} is not rosterable ({' '.join(problems)}): enter an override reason.")
                continue
            override = override_reason
        members.append({
            "user_id": staff["user_id"], "staff_id": staff["id"], "full_name": staff["full_name"],
            "crew_role": staff["ems_role"], "icu_nurse": staff["icu_nurse"], "nicu_nurse": staff["nicu_nurse"],
            "override_reason": override,
        })
    data = {"vehicle_id": vid, "shift_date": day, "shift": shift, "status": "Active",
            "note": _text(form, "note", 500) or None}
    return data, members, errors


def _request_form(form, patient_id=None):
    errors = []
    source = form.get("source") or "Intra-campus"
    urgency = form.get("urgency") or "Routine"
    level = form.get("level_needed") or "BLS"
    from_loc = _text(form, "from_location", 200)
    to_loc = _text(form, "to_location", 200)
    consent_by = _text(form, "consent_by", 120)
    unstable_reason = _text(form, "unstable_reason", 500)
    data = {
        "source": source, "urgency": urgency, "level_needed": level, "status": "Requested",
        "patient_id": patient_id, "from_location": from_loc or None, "to_location": to_loc or None,
        "mrc_ehala_ref": _text(form, "mrc_ehala_ref", 60) or None,
        "lifeline_1937": _text(form, "lifeline_1937", 60) or None,
        "receiving_physician": _text(form, "receiving_physician", 120) or None,
        "receiving_accepted_at": _text(form, "receiving_accepted_at", 40) or None,
        "consent_by": consent_by or None, "unstable_reason": unstable_reason or None,
        "need_oxygen": 1 if form.get("need_oxygen") else 0,
        "need_ventilator": 1 if form.get("need_ventilator") else 0,
        "need_incubator": 1 if form.get("need_incubator") else 0,
        "need_isolation": 1 if form.get("need_isolation") else 0,
        "note": _text(form, "note", 1000) or None,
    }
    if source not in REQUEST_SOURCES:
        errors.append("Choose a valid request source.")
    if urgency not in URGENCIES:
        errors.append("Choose a valid urgency.")
    if level not in SERVICE_LEVELS:
        errors.append("Choose a valid care level.")
    if not from_loc:
        errors.append("From location is required.")
    if not to_loc:
        errors.append("Destination / to location is required.")
    return data, errors


@bp.route('/')
@requires('ambulance', 'view')
def index():
    db = get_db()
    status = request.args.get('status', 'All')
    if status not in VEHICLE_TABS:
        status = 'All'
    q = (request.args.get('q') or '').strip().lower()
    clauses, params = [], []
    if status != 'All':
        clauses.append('v.status = ?')
        params.append(status)
    if q:
        clauses.append("(LOWER(v.code) LIKE ? OR LOWER(v.plate_no) LIKE ? OR LOWER(v.model) LIKE ?)")
        params.extend([f'%{q}%'] * 3)
    where = (' WHERE ' + ' AND '.join(clauses)) if clauses else ''
    fleet = db.execute(VEHICLE_SQL + where + ' ORDER BY v.active DESC, v.code', params).fetchall()
    all_vehicles = db.execute(VEHICLE_SQL + ' ORDER BY v.code').fetchall()
    stats = {
        'total': len(all_vehicles),
        'available': sum(1 for v in all_vehicles if v['status'] == 'Available' and v['active']),
        'out_of_service': sum(1 for v in all_vehicles if v['status'] == 'Out of service'),
        'due': sum(1 for v in all_vehicles if v['active'] and _check_due(v)),
    }
    return render_template('ambulance/index.html', rows=fleet, stats=stats, status=status, q=q,
                           statuses=VEHICLE_TABS)


@bp.route('/vehicles', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def vehicles():
    db = get_db()
    vid = request.args.get('edit', type=int) or (request.form.get('id', type=int) if request.method == 'POST' else None)
    current = dict(_vehicle(db, vid)) if vid else None
    if request.method == 'POST':
        require('ambulance', 'edit' if current else 'create')
        data, errors = _vehicle_form(db, request.form, vid)
        if errors:
            for message in errors:
                flash(message, 'error')
            current = {**(dict(current) if current else {}), **data, 'id': vid}
        else:
            if current:
                db.execute(f"UPDATE amb_vehicles SET {', '.join(k + ' = ?' for k in data)}, "
                           "updated_at = datetime('now','localtime'), updated_by = ? WHERE id = ?",
                           [*data.values(), g.user['id'], vid])
                audit('update', 'amb_vehicle', vid)
            else:
                data['created_by'] = g.user['id']
                vid = db.execute(f"INSERT INTO amb_vehicles ({', '.join(data)}) "
                                 f"VALUES ({', '.join('?' * len(data))})", list(data.values())).lastrowid
                audit('create', 'amb_vehicle', vid)
            db.commit()
            flash(f"Vehicle {data['code']} saved.", 'success')
            return redirect(url_for('ambulance.vehicles'))
    rows = db.execute('SELECT * FROM amb_vehicles ORDER BY active DESC, code').fetchall()
    return render_template('ambulance/vehicles.html', rows=rows, current=current or {'active': 1, 'service_level': 'BLS'},
                           vehicle_types=VEHICLE_TYPES, statuses=VEHICLE_STATUSES)


@bp.route('/vehicle/<int:vid>')
@requires('ambulance', 'view')
def vehicle(vid):
    db = get_db()
    v = _vehicle(db, vid)
    checks = db.execute("""SELECT c.*, u.full_name AS by_name,
                                  (SELECT COUNT(*) FROM amb_check_lines l WHERE l.check_id = c.id
                                    AND l.result IN ('Missing', 'Damaged', 'Expired')) AS issues
                           FROM amb_checks c LEFT JOIN users u ON u.id = c.checked_by
                           WHERE c.vehicle_id = ? ORDER BY c.checked_at DESC, c.id DESC LIMIT 20""",
                        (vid,)).fetchall()
    last = checks[0] if checks else None
    issues = db.execute("""SELECT COUNT(*) FROM amb_check_lines l JOIN amb_checks c ON c.id = l.check_id
                           WHERE c.id = ? AND l.result IN ('Missing', 'Damaged', 'Expired')""",
                        (last['id'],)).fetchone()[0] if last else 0
    expiring = []
    soon = date.today() + timedelta(days=30)
    for label, col in (('Registration', 'registration_expiry'), ('Insurance', 'insurance_expiry'),
                       ('MVPI inspection', 'mvpi_expiry'), ('Operating permit', 'operating_permit_expiry')):
        value = v[col] if col in v.keys() else None
        if value:
            try:
                if date.fromisoformat(str(value)[:10]) <= soon:
                    expiring.append((label, value))
            except ValueError:
                pass
    plans = db.execute("""SELECT p.*, x.odometer_km FROM amb_maint_plans p
                          JOIN amb_vehicles x ON x.id = p.vehicle_id
                          WHERE p.vehicle_id = ? AND p.active = 1 ORDER BY p.title""", (vid,)).fetchall()
    due = [p for p in plans if _plan_due(p)]
    work_orders = db.execute("""SELECT * FROM amb_work_orders WHERE vehicle_id = ?
                                ORDER BY status = 'Open' DESC, id DESC LIMIT 10""", (vid,)).fetchall()
    disinfections = db.execute("""SELECT d.*, u.full_name AS by_name FROM amb_disinfections d
                                  LEFT JOIN users u ON u.id = d.done_by
                                  WHERE d.vehicle_id = ? ORDER BY d.done_at DESC, d.id DESC LIMIT 10""", (vid,)).fetchall()
    return render_template('ambulance/vehicle.html', vehicle=v, checks=checks, last=last, issues=issues,
                           expiring=expiring, due=due, work_orders=work_orders, disinfections=disinfections,
                           disinfection_methods=DISINFECTION_METHODS)


@bp.route('/vehicle/<int:vid>/checks')
@requires('ambulance', 'view')
def checks(vid):
    db = get_db()
    v = _vehicle(db, vid)
    rows = db.execute("""SELECT c.*, u.full_name AS by_name,
                                (SELECT COUNT(*) FROM amb_check_lines l WHERE l.check_id = c.id
                                  AND l.result IN ('Missing', 'Damaged', 'Expired')) AS issues
                         FROM amb_checks c LEFT JOIN users u ON u.id = c.checked_by
                         WHERE c.vehicle_id = ? ORDER BY c.checked_at DESC, c.id DESC""", (vid,)).fetchall()
    return render_template('ambulance/checks.html', vehicle=v, rows=rows)


@bp.route('/vehicle/<int:vid>/check/new', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def check_new(vid):
    db = get_db()
    v = _vehicle(db, vid)
    if v['status'] == 'Decommissioned':
        flash('A decommissioned vehicle cannot be checked until it is active again.', 'error')
        return redirect(url_for('ambulance.vehicle', vid=vid))
    items = _ordered(db.execute('SELECT * FROM amb_checklist_items WHERE active = 1').fetchall())
    store = _vehicle_store(db, v)
    store_qty = {x['id']: x['qty'] - x['expired_qty'] for x in stock_levels(db, store_id=store['id'])} if store else {}
    header = {'checked_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'shift': 'Morning'}
    if request.method == 'POST':
        require('ambulance', 'create')
        header, lines, errors = _check_form(request.form, items)
        if errors:
            for message in errors:
                flash(message, 'error')
        else:
            check_no = next_no(db, 'amb_checks', 'check_no', 'AMBC')
            cid = db.execute("""INSERT INTO amb_checks (check_no, vehicle_id, shift, checked_at, result, note, checked_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                             (check_no, vid, header['shift'], header['checked_at'], header['result'],
                              header['note'] or None, g.user['id'])).lastrowid
            db.executemany("""INSERT INTO amb_check_lines
                              (check_id, item_id, section, name, expected_qty, found_qty, result, seal_no, lot_no,
                               expiry_date, note)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           [(cid, line['item_id'], line['section'], line['name'], line['expected_qty'],
                             line['found_qty'], line['result'], line['seal_no'] or None, line['lot_no'] or None,
                             line['expiry_date'], line['note'] or None) for line in lines])
            audit('create', 'amb_check', cid)
            db.commit()
            flash(f"Readiness check {check_no} saved as {header['result']}.", 'success')
            return redirect(url_for('ambulance.check_view', cid=cid))
    return render_template('ambulance/check_form.html', vehicle=v, items=items, sections=SECTIONS,
                           shifts=SHIFTS, results=LINE_RESULTS, header=header, form=request.form,
                           store_qty=store_qty)


@bp.route('/check/<int:cid>')
@requires('ambulance', 'view')
def check_view(cid):
    db = get_db()
    c = _check(db, cid)
    v = _vehicle(db, c['vehicle_id'])
    lines = _ordered(db.execute('SELECT * FROM amb_check_lines WHERE check_id = ? ORDER BY id', (cid,)).fetchall())
    return render_template('ambulance/check.html', check=c, vehicle=v, lines=lines)


@bp.route('/check/<int:cid>/print')
@requires('ambulance', 'print')
def check_print(cid):
    db = get_db()
    c = _check(db, cid)
    lines = _ordered(db.execute('SELECT * FROM amb_check_lines WHERE check_id = ? ORDER BY id', (cid,)).fetchall())
    audit('print', 'amb_check', cid)
    db.commit()
    return render_template('ambulance/check_print.html', check=c, lines=lines)


@bp.route('/checklist', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def checklist():
    db = get_db()
    iid = request.args.get('edit', type=int) or (request.form.get('id', type=int) if request.method == 'POST' else None)
    current = dict(row) if iid and (row := db.execute(
        'SELECT * FROM amb_checklist_items WHERE id = ?', (iid,)).fetchone()) else None
    if iid and current is None:
        abort(404)
    if request.method == 'POST':
        require('ambulance', 'edit' if current else 'create')
        data, errors = _checklist_form(db, request.form, iid)
        if errors:
            for message in errors:
                flash(message, 'error')
            current = {**(dict(current) if current else {}), **data, 'id': iid}
        else:
            if current:
                db.execute(f"UPDATE amb_checklist_items SET {', '.join(k + ' = ?' for k in data)} WHERE id = ?",
                           [*data.values(), iid])
                audit('update', 'amb_checklist_item', iid)
            else:
                iid = db.execute(f"INSERT INTO amb_checklist_items ({', '.join(data)}) "
                                 f"VALUES ({', '.join('?' * len(data))})", list(data.values())).lastrowid
                audit('create', 'amb_checklist_item', iid)
            db.commit()
            flash('Checklist item saved.', 'success')
            return redirect(url_for('ambulance.checklist'))
    rows = _ordered(db.execute('SELECT * FROM amb_checklist_items').fetchall())
    items = db.execute("SELECT id, brand_name FROM drug_items WHERE active = 1 ORDER BY brand_name LIMIT 500").fetchall()
    return render_template('ambulance/checklist.html', rows=rows, items=items,
                           item_names={x['id']: x['brand_name'] for x in items},
                           current=current or {'active': 1, 'expected_qty': 1}, sections=SECTIONS)


# ---------------------------------------------------------------- requests (AMB-2)

@bp.route('/requests')
@requires('ambulance', 'view')
def requests_list():
    db = get_db()
    status = request.args.get('status', 'Open')
    q = (request.args.get('q') or '').strip().lower()
    params, where = [], []
    if status == 'Open':
        where.append("r.status IN ('Requested', 'Dispatched')")
    elif status in REQUEST_STATUSES:
        where.append('r.status = ?')
        params.append(status)
    elif status != 'All':
        status = 'Open'
        where.append("r.status IN ('Requested', 'Dispatched')")
    if q:
        where.append("(LOWER(r.request_no) LIKE ? OR LOWER(COALESCE(p.full_name, '')) LIKE ? OR LOWER(COALESCE(p.mrn, '')) LIKE ? OR LOWER(COALESCE(r.to_location, '')) LIKE ?)")
        params.extend([f'%{q}%'] * 4)
    sql = """SELECT r.*, p.full_name AS patient_name, p.mrn,
                    t.id AS trip_id, t.status AS trip_status, t.vehicle_id, v.code AS vehicle_code
             FROM amb_requests r LEFT JOIN patients p ON p.id = r.patient_id
             LEFT JOIN amb_trips t ON t.id = (SELECT id FROM amb_trips WHERE request_id = r.id ORDER BY id DESC LIMIT 1)
             LEFT JOIN amb_vehicles v ON v.id = t.vehicle_id"""
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += " ORDER BY CASE r.status WHEN 'Requested' THEN 0 WHEN 'Dispatched' THEN 1 ELSE 2 END, CASE r.urgency WHEN 'Life-saving < 24 h' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END, r.requested_at DESC, r.id DESC"
    rows = db.execute(sql, params).fetchall()
    return render_template('ambulance/requests.html', rows=rows, status=status, q=q,
                           statuses=('Open', 'All') + REQUEST_STATUSES)


def _patient_pick(db, pid):
    if not pid:
        return None
    return db.execute('SELECT id, mrn, full_name FROM patients WHERE id = ? AND deleted = 0', (pid,)).fetchone()


@bp.route('/requests/new', methods=('GET', 'POST'))
@requires('ambulance', 'create')
def request_new():
    db = get_db()
    pre = {k: (request.values.get(k) or '').strip() for k in
           ('source', 'urgency', 'level_needed', 'from_location', 'to_location', 'mrc_ehala_ref', 'lifeline_1937',
            'receiving_physician', 'receiving_accepted_at', 'consent_by', 'unstable_reason', 'note',
            'encounter_id', 'admission_id', 'icu_episode_id', 'nicu_episode_id')}
    pre['patient_id'] = request.values.get('patient_id', type=int)
    pre.update({k: request.values.get(k) for k in ('need_oxygen', 'need_ventilator', 'need_incubator', 'need_isolation')})
    patient = _patient_pick(db, pre['patient_id'])
    if request.method == 'POST':
        require('ambulance', 'create')
        data, errors = _request_form(request.form, patient['id'] if patient else None)
        for key in ('encounter_id', 'admission_id', 'icu_episode_id', 'nicu_episode_id'):
            data[key] = request.form.get(key, type=int)
        if errors:
            for m in errors:
                flash(m, 'error')
        else:
            if patient_isolated(db, data['patient_id']):
                data['need_isolation'] = 1
            data['level_reason'] = _text(request.form, 'level_reason', 300) or None
            data['request_no'] = next_no(db, 'amb_requests', 'request_no', 'AMR')
            data['requested_by'] = g.user['id']
            cols = ', '.join(data.keys())
            marks = ', '.join('?' for _ in data)
            rid = db.execute(f'INSERT INTO amb_requests ({cols}) VALUES ({marks})', list(data.values())).lastrowid
            audit('create', 'amb_request', rid)
            db.commit()
            flash(f"Transport request {data['request_no']} created.", 'success')
            return redirect(url_for('ambulance.request_view', rid=rid))
    return render_template('ambulance/request_form.html', form={**pre, **(request.form if request.method == 'POST' else {})},
                           patient=patient, sources=REQUEST_SOURCES, urgencies=URGENCIES, levels=SERVICE_LEVELS)


@bp.route('/request/<int:rid>')
@requires('ambulance', 'view')
def request_view(rid):
    db = get_db()
    r = _request(db, rid)
    trip = db.execute("""SELECT t.*, v.code AS vehicle_code, v.plate_no, v.service_level, u.full_name AS dispatched_by_name
                         FROM amb_trips t JOIN amb_vehicles v ON v.id = t.vehicle_id
                         LEFT JOIN users u ON u.id = t.dispatched_by WHERE t.request_id = ? ORDER BY t.id DESC LIMIT 1""",
                      (rid,)).fetchone()
    vehicles = db.execute(VEHICLE_SQL + " ORDER BY v.active DESC, v.code").fetchall()
    assignable = []
    for v in vehicles:
        roster, crew = _dispatch_crew(db, v['id'])
        reason = _assignable_reason(db, v, r['level_needed'], r['need_incubator'], crew)
        assignable.append({'v': v, 'reason': reason, 'ok': reason is None, 'crew': crew, 'roster': roster})
    trip_crew = db.execute("""SELECT * FROM amb_trip_crew WHERE trip_id = ? ORDER BY id""",
                           (trip['id'],)).fetchall() if trip else []
    rec_link = bool(trip and trip['status'] not in ('Back in service', 'Cancelled', 'Diverted'))
    rstp = _rstp_score(r)
    return render_template('ambulance/request.html', req=r, trip=trip, assignable=assignable,
                           problems=request_problems(db, r) if r['status'] == 'Requested' else [], rstp=rstp,
                           outbound=r['source'] in OUTBOUND_SOURCES, isolation=patient_isolated(db, r['patient_id']),
                           trip_crew=trip_crew, rec_link=rec_link,
                           next_status=TRIP_NEXT.get(trip['status']) if trip else None)


@bp.route('/request/<int:rid>/update', methods=('POST',))
@requires('ambulance', 'edit')
def request_update(rid):
    """Complete a waiting request: receiving acceptance, consent, EHALA / 1937 references, level and its reason."""
    db = get_db()
    r = _request(db, rid)
    back = url_for('ambulance.request_view', rid=rid)
    if r['status'] != 'Requested':
        flash('Only a request waiting for dispatch can be changed.', 'error')
        return redirect(back)
    f = request.form
    level = f.get('level_needed') or r['level_needed']
    if level not in SERVICE_LEVELS:
        flash('Choose a valid care level.', 'error')
        return redirect(back)
    vals = {k: _text(f, k, n) or None for k, n in (('receiving_physician', 120), ('receiving_accepted_at', 40),
                                                    ('consent_by', 120), ('mrc_ehala_ref', 60), ('lifeline_1937', 60),
                                                    ('unstable_reason', 500), ('level_reason', 300))}
    db.execute("""UPDATE amb_requests SET receiving_physician = ?, receiving_accepted_at = ?, consent_by = ?, mrc_ehala_ref = ?,
                  lifeline_1937 = ?, unstable_reason = ?, level_reason = ?, level_needed = ?, updated_at = ?, updated_by = ?
                  WHERE id = ?""",
               (vals['receiving_physician'], vals['receiving_accepted_at'], vals['consent_by'], vals['mrc_ehala_ref'],
                vals['lifeline_1937'], vals['unstable_reason'], vals['level_reason'], level, _stamp_now(), g.user['id'], rid))
    audit('update', 'amb_request', rid)
    db.commit()
    flash('Transport request updated.', 'success')
    return redirect(back)


@bp.route('/request/<int:rid>/dispatch', methods=('POST',))
@requires('ambulance', 'edit')
def request_dispatch(rid):
    db = get_db()
    r = _request(db, rid)
    if r['status'] != 'Requested':
        flash('This request is not waiting for dispatch.', 'error')
        return redirect(url_for('ambulance.request_view', rid=rid))
    if _active_trip_for_request(db, rid):
        flash('This request already has an active trip.', 'error')
        return redirect(url_for('ambulance.request_view', rid=rid))
    probs = request_problems(db, r)
    if probs:
        for m in probs:
            flash(m, 'error')
        return redirect(url_for('ambulance.request_view', rid=rid))
    vid = request.form.get('vehicle_id', type=int)
    v = _vehicle_row(db, vid)
    roster, crew = _dispatch_crew(db, vid)
    reason = _assignable_reason(db, v, r['level_needed'], r['need_incubator'], crew)
    if reason:
        flash(reason, 'error')
        return redirect(url_for('ambulance.request_view', rid=rid))
    now = _stamp_now()
    trip_no = next_no(db, 'amb_trips', 'trip_no', 'AMT')
    tid = db.execute("""INSERT INTO amb_trips (trip_no, request_id, vehicle_id, status, dispatched_at, crew_note,
                                              dispatched_by, start_km)
                        VALUES (?, ?, ?, 'Dispatched', ?, ?, ?, ?)""",
                     (trip_no, rid, vid, now, _text(request.form, 'crew_note', 300) or None, g.user['id'],
                      v['odometer_km'] if 'odometer_km' in v.keys() else None)).lastrowid
    for m in crew:
        db.execute("""INSERT INTO amb_trip_crew
                      (trip_id, crew_shift_id, user_id, full_name, crew_role, icu_nurse, nicu_nurse)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   (tid, roster['id'], m['user_id'], m['full_name'], m['crew_role'],
                    m['icu_nurse'], m['nicu_nurse']))
    db.execute("UPDATE amb_requests SET status = 'Dispatched', updated_at = ?, updated_by = ? WHERE id = ?",
               (now, g.user['id'], rid))
    db.execute("UPDATE amb_vehicles SET status = 'On trip', updated_at = ?, updated_by = ? WHERE id = ?",
               (now, g.user['id'], vid))
    audit('dispatch', 'amb_request', rid,
          f'trip={trip_no} vehicle={v["code"]} roster={roster["roster_no"]} crew={len(crew)}')
    audit('create', 'amb_trip', tid)
    db.commit()
    flash(f"Request {r['request_no']} dispatched on {v['code']} (trip {trip_no}).", 'success')
    return redirect(url_for('ambulance.request_view', rid=rid))


def _trip_transition(db, trip, to_status, form):
    now = _stamp_now()
    if to_status == 'Cancelled':
        reason = _text(form, 'reason', 500)
        if not reason:
            return 'A cancellation reason is required.'
        db.execute("""UPDATE amb_trips SET status='Cancelled', cancelled_at=?, cancel_reason=?, updated_at=?, updated_by=? WHERE id=?""",
                   (now, reason, now, g.user['id'], trip['id']))
        db.execute("UPDATE amb_requests SET status='Cancelled', updated_at=?, updated_by=? WHERE id=?",
                   (now, g.user['id'], trip['request_id']))
    elif to_status == 'Diverted':
        # MOH IFCT: deterioration en route → call 1937 and divert to the nearest suitable facility; the trip carries
        # on to the new destination (handover there, then back in service and the charge as usual).
        reason = _text(form, 'reason', 500)
        ref1937 = _text(form, 'lifeline_1937', 60)
        divert_to = _text(form, 'divert_to', 200)
        if not reason or not ref1937 or not divert_to:
            return 'A diversion needs the reason, the Life line 1937 reference and the new destination.'
        if trip['status'] in ('Handover done',):
            return 'The patient has already been handed over: the trip can no longer be diverted.'
        db.execute("""UPDATE amb_trips SET diverted_at=?, divert_reason=?, divert_1937_ref=?, divert_to=?, updated_at=?, updated_by=?
                      WHERE id=?""", (now, reason, ref1937, divert_to, now, g.user['id'], trip['id']))
        db.execute("UPDATE amb_requests SET to_location=?, updated_at=?, updated_by=? WHERE id=?",
                   (divert_to, now, g.user['id'], trip['request_id']))
        db.execute("""INSERT INTO amb_transfer_events (record_id, occurred_at, kind, detail, recorded_by)
                      SELECT id, ?, 'Deterioration', ?, ? FROM amb_transfer_records WHERE trip_id = ?""",
                   (now, f"Diverted to {divert_to} (1937 {ref1937}): {reason}", g.user['id'], trip['id']))
        return None
    else:
        col = TRIP_TIME_COL.get(to_status)
        if not col:
            return 'Invalid trip status.'
        if to_status == 'Patient loaded':
            r = db.execute("SELECT level_needed FROM amb_requests WHERE id = ?", (trip['request_id'],)).fetchone()
            rec = db.execute("SELECT checklist_complete FROM amb_transfer_records WHERE trip_id = ?",
                             (trip['id'],)).fetchone()
            if r and r['level_needed'] == 'Critical care' and (rec is None or not rec['checklist_complete']):
                return "A critical-care transfer can't depart with an incomplete pre-transfer checklist."
        if to_status == 'Handover done':
            rec = db.execute("SELECT signed_at FROM amb_transfer_records WHERE trip_id = ?",
                             (trip['id'],)).fetchone()
            if rec is None or not rec['signed_at']:
                return "The trip can't reach Handover done without a signed transfer record (ISBAR / ATMIST)."
        end_km = None
        if to_status == 'Back in service':
            vehicle = db.execute("SELECT * FROM amb_vehicles WHERE id = ?", (trip['vehicle_id'],)).fetchone()
            end_km = form.get('end_km', type=int)
            if end_km is not None and (end_km < (vehicle['odometer_km'] or 0)
                                       or (trip['start_km'] and end_km < trip['start_km'])):
                return f"The odometer can only increase (vehicle: {vehicle['odometer_km']} km)."
        db.execute(f"UPDATE amb_trips SET status=?, {col}=?, updated_at=?, updated_by=? WHERE id=?",
                   (to_status, now, now, g.user['id'], trip['id']))
        if to_status == 'Patient loaded':
            rec = db.execute("SELECT id FROM amb_transfer_records WHERE trip_id = ?",
                             (trip['id'],)).fetchone()
            if rec:
                db.execute("""UPDATE amb_transfer_records SET status = 'In transit', departed_at = ?,
                              updated_at = ?, updated_by = ? WHERE id = ?""",
                           (now, now, g.user['id'], rec['id']))
            else:
                db.execute("""INSERT INTO amb_transfer_records
                              (record_no, trip_id, status, started_at, departed_at, created_by, updated_by)
                              VALUES (?, ?, 'In transit', ?, ?, ?, ?)""",
                           (next_no(db, 'amb_transfer_records', 'record_no', 'AECR'),
                            trip['id'], now, now, g.user['id'], g.user['id']))
        if to_status == 'Arrived':
            db.execute("UPDATE amb_transfer_records SET arrived_at = ?, updated_at = ?, updated_by = ? WHERE trip_id = ?",
                       (now, now, g.user['id'], trip['id']))
        if to_status == 'Handover done':
            db.execute("UPDATE amb_transfer_records SET handed_over_at = ?, status = 'Completed', updated_at = ?, updated_by = ? WHERE trip_id = ?",
                       (now, now, g.user['id'], trip['id']))
        if to_status == 'Back in service':
            if end_km is not None:
                db.execute("UPDATE amb_trips SET end_km = ? WHERE id = ?", (end_km, trip['id']))
                db.execute("UPDATE amb_vehicles SET odometer_km = ? WHERE id = ?", (end_km, trip['vehicle_id']))
            rq = db.execute("SELECT need_isolation, patient_id FROM amb_requests WHERE id = ?", (trip['request_id'],)).fetchone()
            if rq and (rq['need_isolation'] or patient_isolated(db, rq['patient_id'])):
                db.execute("UPDATE amb_vehicles SET needs_disinfection = 1 WHERE id = ?", (trip['vehicle_id'],))
            db.execute("UPDATE amb_requests SET status='Completed', updated_at=?, updated_by=? WHERE id=?",
                       (now, g.user['id'], trip['request_id']))
            note = charge_trip(db, trip)
            if note:
                flash(note, 'warning')
    if to_status in ('Back in service', 'Cancelled', 'Diverted'):
        other = db.execute("""SELECT 1 FROM amb_trips WHERE vehicle_id = ? AND id != ?
                              AND status NOT IN ('Back in service','Cancelled','Diverted') LIMIT 1""",
                           (trip['vehicle_id'], trip['id'])).fetchone()
        if not other:
            db.execute("UPDATE amb_vehicles SET status='Available', updated_at=?, updated_by=? WHERE id=?",
                       (now, g.user['id'], trip['vehicle_id']))
    else:
        db.execute("UPDATE amb_vehicles SET status='On trip', updated_at=?, updated_by=? WHERE id=?",
                   (now, g.user['id'], trip['vehicle_id']))
    return None


@bp.route('/trip/<int:tid>/status', methods=('POST',))
@requires('ambulance', 'edit')
def trip_status(tid):
    db = get_db()
    trip = _trip(db, tid)
    action = (request.form.get('action') or '').strip()
    if trip['status'] in ('Back in service', 'Cancelled', 'Diverted'):
        flash('This trip is already closed.', 'error')
        return redirect(url_for('ambulance.request_view', rid=trip['request_id']))
    if action == 'next':
        to_status = TRIP_NEXT.get(trip['status'])
        if not to_status:
            flash('This trip has no next step.', 'error')
            return redirect(url_for('ambulance.request_view', rid=trip['request_id']))
    elif action in ('Cancelled', 'Diverted'):
        to_status = action
    else:
        flash('Unknown trip action.', 'error')
        return redirect(url_for('ambulance.request_view', rid=trip['request_id']))
    err = _trip_transition(db, trip, to_status, request.form)
    if err:
        flash(err, 'error')
        return redirect(url_for('ambulance.request_view', rid=trip['request_id']))
    audit('update', 'amb_trip', tid, f'status={to_status}')
    db.commit()
    flash(f"Trip {trip['trip_no']}: {to_status}.", 'success')
    return redirect(url_for('ambulance.request_view', rid=trip['request_id']))


@bp.route('/board')
@requires('ambulance', 'view')
def board():
    db = get_db()
    waiting = db.execute("""SELECT r.*, p.full_name AS patient_name, p.mrn
                            FROM amb_requests r LEFT JOIN patients p ON p.id = r.patient_id
                            WHERE r.status = 'Requested'
                            ORDER BY CASE r.urgency WHEN 'Life-saving < 24 h' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                                     r.requested_at""").fetchall()
    vehicles = db.execute(VEHICLE_SQL + " WHERE v.active = 1 ORDER BY v.code").fetchall()
    active_trips = {r['active_trip_id']: r for r in vehicles if r['active_trip_id']}
    trip_map = {}
    if active_trips:
        ids = list(active_trips.keys())
        marks = ','.join('?' * len(ids))
        for t in db.execute(f"""SELECT t.*, r.request_no, r.urgency, r.level_needed, p.full_name AS patient_name
                                FROM amb_trips t JOIN amb_requests r ON r.id = t.request_id
                                LEFT JOIN patients p ON p.id = r.patient_id WHERE t.id IN ({marks})""", ids):
            trip_map[t['id']] = t
    cards = []
    for v in vehicles:
        trip = trip_map.get(v['active_trip_id'])
        cards.append({'v': v, 'trip': trip, 'due': _check_due(v)})
    return render_template('ambulance/board.html', waiting=waiting, cards=cards)


# ---------------------------------------------------------------- crew and roster screens (AMB-3)

@bp.route('/crew', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def crew():
    db = get_db()
    sid = request.args.get('edit', type=int) or (request.form.get('id', type=int) if request.method == 'POST' else None)
    current = dict(_staff_row(db, sid)) if sid else None
    if request.method == 'POST':
        require('ambulance', 'edit' if current else 'create')
        data, errors = _staff_form(db, request.form, sid)
        if errors:
            for message in errors:
                flash(message, 'error')
            current = {**(current or {}), **data, 'id': sid}
        else:
            if current:
                db.execute(f"UPDATE amb_staff SET {', '.join(k + ' = ?' for k in data)}, "
                           "updated_at = datetime('now','localtime'), updated_by = ? WHERE id = ?",
                           [*data.values(), g.user['id'], sid])
                audit('update', 'amb_staff', sid)
            else:
                data['created_by'] = g.user['id']
                sid = db.execute(f"INSERT INTO amb_staff ({', '.join(data)}) "
                                 f"VALUES ({', '.join('?' * len(data))})", list(data.values())).lastrowid
                audit('create', 'amb_staff', sid)
            db.commit()
            flash("EMS staff profile saved.", 'success')
            return redirect(url_for('ambulance.crew'))
    employees = db.execute("""SELECT id, full_name, employee_no, designation, active FROM users
                              WHERE user_type IS NOT NULL ORDER BY active DESC, full_name""").fetchall()
    rows = db.execute(STAFF_SQL + " ORDER BY s.active DESC, u.full_name").fetchall()
    today = date.today().isoformat()
    staff = [{"s": s, "problems": _competence_problems(db, s, today),
              "certs": _cert_statuses(db, s["user_id"], today)} for s in rows]
    return render_template('ambulance/crew.html', rows=staff, employees=employees, roles=EMS_ROLES,
                           cert_codes=CERT_CODES,
                           current=current or {'active': 1, 'ems_role': 'EMT'})


@bp.route('/rosters')
@requires('ambulance', 'view')
def rosters():
    db = get_db()
    day = request.args.get('date') or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    raw = db.execute("""SELECT cs.*, v.code AS vehicle_code, v.plate_no, v.service_level, v.has_incubator
                        FROM amb_crew_shifts cs JOIN amb_vehicles v ON v.id = cs.vehicle_id
                        WHERE cs.shift_date = ? ORDER BY cs.shift, v.code""", (day,)).fetchall()
    rows = []
    for r in raw:
        members = _crew_members(db, r["id"])
        problem = _composition_problem(members, r["service_level"], 0, r) if r["status"] == "Active" else None
        rows.append({"r": r, "members": members, "problem": problem})
    return render_template('ambulance/rosters.html', rows=rows, day=day,
                           current_shift=current_shift_window()[0])


def _roster_page(db, sid):
    current = dict(_crew_roster(db, sid)) if sid else None
    default_shift, default_day = current_shift_window()
    form = {"vehicle_id": current["vehicle_id"] if current else request.args.get("vehicle_id", type=int),
            "shift_date": current["shift_date"] if current else default_day,
            "shift": current["shift"] if current else default_shift,
            "note": current["note"] if current else ""}
    selected, overrides = set(), {}
    if current:
        for m in _crew_members(db, sid):
            if m["staff_id"]:
                selected.add(str(m["staff_id"]))
                if m["override_reason"]:
                    overrides[f"override_{m['staff_id']}"] = m["override_reason"]
    if request.method == 'POST':
        require('ambulance', 'edit' if current else 'create')
        form = {k: (request.form.get(k) or "") for k in ("vehicle_id", "shift_date", "shift", "note")}
        selected = {str(x) for x in request.form.getlist("staff_id") if str(x).strip().isdigit()}
        overrides = {k: v for k, v in request.form.items() if k.startswith("override_")}
        data, members, errors = _roster_form(db, request.form, sid)
        if errors:
            for message in errors:
                flash(message, 'error')
        else:
            now = _stamp_now()
            if current:
                db.execute("""UPDATE amb_crew_shifts SET vehicle_id = ?, shift_date = ?, shift = ?, note = ?,
                              updated_at = ?, updated_by = ? WHERE id = ?""",
                           (data["vehicle_id"], data["shift_date"], data["shift"], data["note"],
                            now, g.user["id"], sid))
                db.execute("DELETE FROM amb_crew_members WHERE shift_id = ?", (sid,))
                audit('update', 'amb_crew_shift', sid,
                      f"{data['shift_date']} {data['shift']} crew={len(members)}")
            else:
                data["roster_no"] = next_no(db, 'amb_crew_shifts', 'roster_no', 'AMCR')
                data["created_by"] = g.user["id"]
                sid = db.execute(f"INSERT INTO amb_crew_shifts ({', '.join(data)}) "
                                 f"VALUES ({', '.join('?' * len(data))})", list(data.values())).lastrowid
                audit('create', 'amb_crew_shift', sid,
                      f"{data['shift_date']} {data['shift']} crew={len(members)}")
            for m in members:
                if m["override_reason"]:
                    db.execute("""INSERT INTO amb_crew_members
                        (shift_id, user_id, staff_id, full_name, crew_role, icu_nurse, nicu_nurse,
                         override_reason, override_by, override_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                               (sid, m["user_id"], m["staff_id"], m["full_name"], m["crew_role"],
                                m["icu_nurse"], m["nicu_nurse"], m["override_reason"], g.user["id"], now))
                    audit("override", "amb_crew_shift", sid,
                          f"user={m['user_id']} reason={m['override_reason']}")
                else:
                    db.execute("""INSERT INTO amb_crew_members
                        (shift_id, user_id, staff_id, full_name, crew_role, icu_nurse, nicu_nurse)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                               (sid, m["user_id"], m["staff_id"], m["full_name"], m["crew_role"],
                                m["icu_nurse"], m["nicu_nurse"]))
            db.commit()
            flash(f"Crew roster saved for {data['shift_date']} {data['shift']}.", 'success')
            return redirect(url_for('ambulance.rosters', date=data['shift_date']))
    vehicles = db.execute("""SELECT id, code, plate_no, service_level, has_incubator FROM amb_vehicles
                             WHERE active = 1 AND status != 'Decommissioned' ORDER BY code""").fetchall()
    staff_rows = db.execute(STAFF_SQL + " ORDER BY s.active DESC, u.full_name").fetchall()
    day = form.get("shift_date") or default_day
    try:
        date.fromisoformat(day)
    except ValueError:
        day = default_day
    options = [{"s": s, "problems": _competence_problems(db, s, day),
                "certs": _cert_statuses(db, s["user_id"], day)} for s in staff_rows]
    return render_template('ambulance/roster_form.html', current=current, form=form, vehicles=vehicles,
                           options=options, shifts=SHIFTS, cert_codes=CERT_CODES,
                           selected=selected, overrides=overrides,
                           can_override=can("ambulance", "override"))


@bp.route('/rosters/new', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def roster_new():
    return _roster_page(get_db(), None)


@bp.route('/rosters/<int:sid>/edit', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def roster_edit(sid):
    return _roster_page(get_db(), sid)


@bp.route('/rosters/<int:sid>/cancel', methods=('POST',))
@requires('ambulance', 'edit')
def roster_cancel(sid):
    db = get_db()
    r = _crew_roster(db, sid)
    if r["status"] == "Active":
        db.execute("UPDATE amb_crew_shifts SET status = 'Cancelled', updated_at = ?, updated_by = ? WHERE id = ?",
                   (_stamp_now(), g.user["id"], sid))
        audit("cancel", "amb_crew_shift", sid)
        db.commit()
        flash(f"Crew roster {r['roster_no']} cancelled.", "success")
    else:
        flash("This crew roster is already cancelled.", "error")
    return redirect(url_for("ambulance.rosters", date=r["shift_date"]))


# ---------------------------------------------------------------- ePCR / transfer record (AMB-4)

def _rstp_score(req):
    """RSTP (transfer risk) score: suggests BLS / ALS / critical care. Never lowers the clinician's choice."""
    score = 0
    if req['urgency'] in RSTP_URGENT:
        score += 2
    if req['need_oxygen'] or req['need_ventilator']:
        score += 2
    if req['need_incubator']:
        score += 3
    if req['need_isolation']:
        score += 1
    if req['unstable_reason']:
        score += 2
    if score >= 7:
        return score, 'Critical care'
    if score >= 4:
        return score, 'ALS'
    return score, 'BLS'


def _record(db, tid):
    row = db.execute("""SELECT r.*, t.request_id, rq.level_needed, rq.urgency, rq.need_oxygen,
                               rq.need_ventilator, rq.need_incubator, rq.need_isolation, rq.unstable_reason,
                               u.full_name AS signed_by_name
                        FROM amb_transfer_records r
                        JOIN amb_trips t ON t.id = r.trip_id
                        JOIN amb_requests rq ON rq.id = t.request_id
                        LEFT JOIN users u ON u.id = r.signed_by
                        WHERE r.trip_id = ?""", (tid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _transfer_vitals(db, rid):
    return db.execute("""SELECT v.*, u.full_name AS recorded_by_name FROM amb_transfer_vitals v
                         LEFT JOIN users u ON u.id = v.recorded_by
                         WHERE v.record_id = ? ORDER BY v.recorded_at DESC, v.id DESC""", (rid,)).fetchall()


def _transfer_medicines(db, rid):
    return db.execute("""SELECT m.*, u.full_name AS given_by_name, w.full_name AS witnessed_by_name
                         FROM amb_transfer_medicines m
                         LEFT JOIN users u ON u.id = m.given_by
                         LEFT JOIN users w ON w.id = m.witnessed_by
                         WHERE m.record_id = ? ORDER BY m.given_at, m.id""", (rid,)).fetchall()


def _transfer_events(db, rid):
    return db.execute("""SELECT e.*, u.full_name AS by_name FROM amb_transfer_events e
                         LEFT JOIN users u ON u.id = e.recorded_by
                         WHERE e.record_id = ? ORDER BY e.occurred_at, e.id""", (rid,)).fetchall()


def _checklist_rows(record):
    items = []
    try:
        data = json.loads((record['checklist'] if record else None) or '[]')
    except (ValueError, TypeError):
        data = []
    for i, item in enumerate(TRANSFER_CHECKLIST):
        entry = data[i] if i < len(data) and isinstance(data[i], dict) else {}
        items.append({'item': item, 'result': entry.get('result') or 'Not applicable',
                      'note': entry.get('note') or ''})
    return items


def _checklist_complete(items):
    return all(it['result'] in ('OK', 'Not applicable') for it in items)


def _news2(values):
    res = news2(values)
    return res.get('score'), res.get('risk')


def _start_record(db, trip, now):
    """The trip's care record id, starting (and auditing) the record on first use."""
    rec = db.execute("SELECT id FROM amb_transfer_records WHERE trip_id = ?", (trip['id'],)).fetchone()
    if rec:
        return rec['id']
    rno = next_no(db, 'amb_transfer_records', 'record_no', 'AECR')
    rid = db.execute("""INSERT INTO amb_transfer_records
                        (record_no, trip_id, status, started_at, created_by, updated_by)
                        VALUES (?, ?, 'Started', ?, ?, ?)""",
                     (rno, trip['id'], now, g.user['id'], g.user['id'])).lastrowid
    audit('create', 'amb_transfer_record', rid)
    return rid


@bp.route('/trip/<int:tid>/record', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def transfer_record(tid):
    db = get_db()
    trip = _trip(db, tid)
    if trip['status'] in ('Back in service', 'Cancelled', 'Diverted'):
        flash('This trip is closed; the care record can no longer be changed.', 'error')
        return redirect(url_for('ambulance.request_view', rid=trip['request_id']))
    rec = db.execute("SELECT * FROM amb_transfer_records WHERE trip_id = ?", (tid,)).fetchone()
    rec_view = _record(db, tid) if rec else None
    if request.method == 'POST':
        require('ambulance', 'edit' if rec else 'create')
        what = request.form.get('what')
        now = _stamp_now()
        if what == 'checklist':
            rid = rec['id'] if rec else _start_record(db, trip, now)
            results = []
            for i, item in enumerate(TRANSFER_CHECKLIST):
                results.append({'item': item, 'result': request.form.get(f'res_{i}') or 'Not applicable',
                                'note': _text(request.form, f'note_{i}', 300) or None})
            complete = _checklist_complete(results)
            oxygen_flow = request.form.get('oxygen_flow_lpm', type=float)
            oxygen_minutes = request.form.get('oxygen_minutes', type=int)
            sufficient = 0
            if oxygen_flow and oxygen_minutes:
                # flow (L/min) × minutes, cylinder lasts ~ 10 min/L at the carried pressure; +30 % reserve
                sufficient = 1 if oxygen_flow * oxygen_minutes * 1.3 <= 600 else 0
            rstp_score, rstp_level = _rstp_score(trip)
            db.execute("""UPDATE amb_transfer_records
                          SET checklist = ?, checklist_complete = ?, oxygen_flow_lpm = ?, oxygen_minutes = ?,
                              oxygen_sufficient = ?, rstp_score = ?, rstp_level = ?,
                              updated_at = ?, updated_by = ?
                          WHERE id = ?""",
                       (json.dumps(results), 1 if complete else 0, oxygen_flow, oxygen_minutes, sufficient,
                        rstp_score, rstp_level, now, g.user['id'], rid))
            audit('update', 'amb_transfer_record', rid, 'checklist')
            db.commit()
            flash(f"Pre-transfer checklist saved {'(complete)' if complete else '(incomplete)'}.", 'success')
        elif what == 'vitals':
            values = {'resp_rate': request.form.get('resp_rate', type=int),
                      'spo2': request.form.get('spo2', type=int),
                      'oxygen': request.form.get('oxygen'),
                      'bp_systolic': request.form.get('bp_systolic', type=int),
                      'pulse': request.form.get('pulse', type=int),
                      'consciousness': request.form.get('consciousness'),
                      'temperature': request.form.get('temperature', type=float)}
            incubator = request.form.get('incubator_temp_c', type=float)
            score, risk = _news2(values)
            rid = rec['id'] if rec else _start_record(db, trip, now)
            db.execute("""INSERT INTO amb_transfer_vitals
                          (record_id, recorded_at, resp_rate, spo2, oxygen, bp_systolic, pulse,
                           consciousness, temperature, incubator_temp_c, news2_score, news2_risk, recorded_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (rid, now, values['resp_rate'], values['spo2'], values['oxygen'],
                        values['bp_systolic'], values['pulse'], values['consciousness'],
                        values['temperature'], incubator, score, risk, g.user['id']))
            audit('create', 'amb_transfer_vitals', rid)
            db.commit()
            flash(f"Observations recorded (NEWS2 {score} {risk}).", 'success')
        elif what == 'medicine':
            rid = rec['id'] if rec else _start_record(db, trip, now)
            witnessed = request.form.get('witnessed_by', type=int)
            item_id = request.form.get('item_id', type=int)
            medicine = _text(request.form, 'medicine', 120)
            store = _vehicle_store(db, db.execute("SELECT * FROM amb_vehicles WHERE id = ?",
                                                 (trip['vehicle_id'],)).fetchone())
            ok = True
            if witnessed and witnessed == g.user['id']:
                flash('The witness must be another user.', 'error')
                ok = False
            elif item_id and is_controlled(db, item_id=item_id) and not (
                    witnessed and db.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (witnessed,)).fetchone()):
                flash('A controlled medicine needs a witness (another user) before it is recorded as given.', 'error')
                ok = False
            elif item_id:
                item = db.execute("SELECT * FROM drug_items WHERE id = ? AND active = 1", (item_id,)).fetchone()
                if store is None or item is None:
                    flash("Choose a medicine from this vehicle's store.", 'error')
                    ok = False
                elif issue_fefo(db, store['id'], item_id, 1, 'Ambulance use', trip['trip_no'], rid) is None:
                    flash(f"{item['brand_name']} is no longer in stock in this vehicle's store.", 'error')
                    ok = False
                else:
                    medicine = item['brand_name']
            elif not medicine:
                flash('Enter the medicine or choose a stock item.', 'error')
                ok = False
            if ok:
                db.execute("""INSERT INTO amb_transfer_medicines
                              (record_id, given_at, medicine, dose, route, given_by, witnessed_by, note, item_id)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (rid, now, medicine,
                            _text(request.form, 'dose', 60), _text(request.form, 'route', 40),
                            g.user['id'], witnessed or None,
                            _text(request.form, 'note', 500) or None, item_id or None))
                audit('create', 'amb_transfer_medicine', rid)
                db.commit()
                flash("Medicine given recorded.", 'success')
        elif what == 'event':
            rid = rec['id'] if rec else _start_record(db, trip, now)
            db.execute("""INSERT INTO amb_transfer_events
                          (record_id, occurred_at, kind, detail, recorded_by)
                          VALUES (?, ?, ?, ?, ?)""",
                       (rid, now,
                        request.form.get('kind') or 'Note',
                        _text(request.form, 'detail', 1000), g.user['id']))
            audit('create', 'amb_transfer_event', rid)
            db.commit()
            flash("Event recorded.", 'success')
        elif what == 'handover':
            rid = rec['id'] if rec else _start_record(db, trip, now)
            isbar = {k: _text(request.form, k, 500) or None for k in
                     ('identifier', 'situation', 'background', 'assessment', 'recommendation')}
            db.execute("""UPDATE amb_transfer_records
                          SET isbar = ?, receiver_name = ?, receiver_role = ?, signed_at = ?,
                              signed_by = ?, updated_at = ?, updated_by = ?
                          WHERE trip_id = ?""",
                       (json.dumps(isbar),
                        _text(request.form, 'receiver_name', 120) or None,
                        _text(request.form, 'receiver_role', 80) or None,
                        now, g.user['id'], now, g.user['id'], tid))
            audit('update', 'amb_transfer_record', rid, 'handover')
            db.commit()
            flash("Handover (ISBAR / ATMIST) signed.", 'success')
        return redirect(url_for('ambulance.transfer_record', tid=tid))
    items = _checklist_rows(rec)
    vitals = _transfer_vitals(db, rec['id']) if rec else []
    medicines = _transfer_medicines(db, rec['id']) if rec else []
    events = _transfer_events(db, rec['id']) if rec else []
    isbar = {}
    if rec and rec['isbar']:
        try:
            isbar = json.loads(rec['isbar'])
        except (ValueError, TypeError):
            isbar = {}
    rstp_score, rstp_level = _rstp_score(trip)
    crew = db.execute("""SELECT DISTINCT user_id, full_name FROM amb_trip_crew
                         WHERE trip_id = ? AND user_id IS NOT NULL ORDER BY full_name""", (tid,)).fetchall()
    store = _vehicle_store(db, db.execute("SELECT * FROM amb_vehicles WHERE id = ?",
                                         (trip['vehicle_id'],)).fetchone())
    store_items = [x for x in stock_levels(db, store_id=store['id'])
                   if x['qty'] - x['expired_qty'] > 0] if store else []
    return render_template('ambulance/transfer_record.html', trip=trip, rec=rec_view, items=items,
                           vitals=vitals, medicines=medicines, events=events, isbar=isbar,
                           rstp_score=rstp_score, rstp_level=rstp_level, crew=crew, store=store,
                           store_items=store_items,
                           consciousness=CONSCIOUSNESS, oxygen_source=OXYGEN_SOURCE,
                           kinds=TRANSFER_KINDS, levels=SERVICE_LEVELS)


@bp.route('/trip/<int:tid>/record/print')
@requires('ambulance', 'print')
def transfer_record_print(tid):
    db = get_db()
    trip = _trip(db, tid)
    rec = _record(db, tid)
    vitals = _transfer_vitals(db, rec['id'])
    medicines = _transfer_medicines(db, rec['id'])
    events = _transfer_events(db, rec['id'])
    isbar = {}
    if rec['isbar']:
        try:
            isbar = json.loads(rec['isbar'])
        except (ValueError, TypeError):
            isbar = {}
    rstp_score, rstp_level = _rstp_score(rec)
    audit('print', 'amb_transfer_record', rec['id'])
    db.commit()
    return render_template('ambulance/transfer_record_print.html', trip=trip, rec=rec, vitals=vitals,
                           medicines=medicines, events=events, isbar=isbar,
                           items=_checklist_rows(rec), rstp_score=rstp_score, rstp_level=rstp_level,
                           checklist=TRANSFER_CHECKLIST, patient_print=True)


# ---------------------------------------------------------------- vehicle stock and transport charges (AMB-5)

AMB_SERVICES = {"BLS": "AMB01", "ALS": "AMB02", "Critical care": "AMB03"}
AMB_BILL_TYPE = "Ambulance"


def _main_store(db):
    """The store vehicles restock from: the General Main Store when there is one, else the first main store."""
    return (db.execute("SELECT * FROM inv_stores WHERE name = 'General Main Store' AND active = 1").fetchone()
            or db.execute("SELECT * FROM inv_stores WHERE store_type = 'Main' AND active = 1 ORDER BY id LIMIT 1").fetchone())


def _vehicle_store(db, vehicle):
    """The vehicle's stock sub-store (with its main store's name), or None when it has none yet."""
    sid = vehicle["store_id"] if "store_id" in vehicle.keys() else None
    if not sid:
        return None
    return db.execute("""SELECT s.*, m.name AS main_name FROM inv_stores s
                         LEFT JOIN inv_stores m ON m.id = s.main_store_id WHERE s.id = ?""", (sid,)).fetchone()


def _short_lines(db, store):
    """Checklist items linked to a stock item whose usable quantity in the vehicle store is below the expected."""
    if store is None:
        return []
    rows = db.execute("""SELECT c.text, c.expected_qty, c.item_id, i.brand_name, i.uom,
                                COALESCE((SELECT SUM(b.qty) FROM stock_batches b
                                          WHERE b.store_id = ? AND b.item_id = c.item_id AND b.qty > 0
                                            AND (b.expiry_date IS NULL OR b.expiry_date >= date('now', 'localtime'))), 0) AS have
                         FROM amb_checklist_items c JOIN drug_items i ON i.id = c.item_id
                         WHERE c.active = 1 AND c.item_id IS NOT NULL ORDER BY c.section, c.text""",
                        (store["id"],)).fetchall()
    return [r for r in rows if r["have"] < r["expected_qty"]]


@bp.route('/vehicle/<int:vid>/stock', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def vehicle_stock(vid):
    db = get_db()
    v = _vehicle(db, vid)
    if request.method == 'POST':
        require('ambulance', 'edit')
        action = request.form.get('action')
        store = _vehicle_store(db, v)
        if action == 'create':
            main = _main_store(db)
            if store:
                flash('This vehicle already has a stock sub-store.', 'error')
            elif main is None:
                flash('No main store is set up (Master → Stores & Taxes).', 'error')
            else:
                sid = db.execute("""INSERT INTO inv_stores (name, code, store_type, main_store_id, is_ambulance)
                                    VALUES (?, ?, 'Sub', ?, 1)""",
                                 (f"{v['code']} Ambulance Store", f"AMB-{v['code']}", main['id'])).lastrowid
                db.execute("UPDATE amb_vehicles SET store_id = ? WHERE id = ?", (sid, vid))
                audit('create', 'inv_store', sid, f'ambulance vehicle={vid}')
                db.commit()
                flash(f"Stock sub-store linked to {v['code']}.", 'success')
        elif store is None:
            flash('Create the vehicle stock sub-store first.', 'error')
        elif action == 'restock':
            item_id = request.form.get('item_id', type=int)
            qty = request.form.get('qty', type=float)
            if item_id is None or qty is None or not 0 < qty <= 1000:
                flash('Choose an item and a quantity between 1 and 1000.', 'error')
            elif transfer(db, store['main_store_id'], store['id'], item_id, qty,
                          f"Ambulance restock {v['code']}", vid) is None:
                flash('The main store does not hold that quantity.', 'error')
            else:
                audit('stock_in', 'amb_vehicle', vid, f'item={item_id} qty={qty:g}')
                db.commit()
                flash(f"Stock moved to {store['name']}.", 'success')
        elif action == 'request':
            short = _short_lines(db, store)
            if not short:
                flash('No linked checklist item is short: nothing to request.', 'error')
            else:
                req_no = next_no(db, 'store_requests', 'req_no', 'SR')
                rid = db.execute("""INSERT INTO store_requests (req_no, from_store_id, to_store_id, priority, remarks, created_by)
                                    VALUES (?, ?, ?, 'Normal', ?, ?)""",
                                 (req_no, store['id'], store['main_store_id'], f"Ambulance restock {v['code']}",
                                  g.user['id'])).lastrowid
                db.executemany("INSERT INTO store_request_lines (request_id, item_id, qty, remarks) VALUES (?, ?, ?, ?)",
                               [(rid, r['item_id'], r['expected_qty'] - r['have'], r['text']) for r in short])
                audit('create', 'store_request', rid)
                db.commit()
                flash(f"Restock request {req_no} sent to {store['main_name'] or 'the main store'}.", 'success')
        return redirect(url_for('ambulance.vehicle_stock', vid=vid))
    store = _vehicle_store(db, v)
    main = _main_store(db)
    items = db.execute("""SELECT i.id, i.brand_name, i.uom, COALESCE(SUM(b.qty), 0) AS qty
                          FROM drug_items i JOIN stock_batches b ON b.item_id = i.id AND b.store_id = ?
                          WHERE i.active = 1 AND b.qty > 0 GROUP BY i.id ORDER BY i.brand_name LIMIT 500""",
                       (main['id'],)).fetchall() if main else []
    return render_template('ambulance/stock.html', vehicle=v, store=store, main=main,
                           levels=stock_levels(db, store_id=store['id']) if store else [],
                           short=_short_lines(db, store), items=items, day=date.today().isoformat())


def charge_trip(db, trip):
    """Post the transport service of a completed trip once. Returns a note when it could not be charged."""
    from .billing import bill_order, new_bill, recalc
    from .orders import place_services
    if trip["charge_order_id"]:
        return None
    r = db.execute("SELECT * FROM amb_requests WHERE id = ?", (trip["request_id"],)).fetchone()
    if trip["charge_bill_id"]:
        return None
    if r is None or not r["patient_id"]:
        return "Not charged: the request has no patient."
    code = AMB_SERVICES.get(r["level_needed"], AMB_SERVICES["BLS"])
    svc = db.execute("SELECT * FROM services WHERE code = ? AND active = 1", (code,)).fetchone()
    if svc is None:
        return f"Not charged: service {code} is missing from the Service Master."
    e = db.execute("SELECT * FROM encounters WHERE id = ? AND status != 'Cancelled'",
                   (r["encounter_id"],)).fetchone() if r["encounter_id"] else open_visit(db, r["patient_id"])
    if e is None:  # a private trip without a visit: a self-pay invoice for the patient at the master price
        from .price_lists import master_price
        price = master_price(db, svc) or 0
        bid = new_bill(db, r["patient_id"], None, AMB_BILL_TYPE)
        db.execute("UPDATE bills SET payer_type = 'Self pay' WHERE id = ?", (bid,))
        db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount)
                      VALUES (?, 'ambulance', ?, 1, ?, ?)""",
                   (bid, f"{svc['name']} ({trip['trip_no']})", price, price))
        recalc(db, bid)
        db.execute("UPDATE amb_trips SET charge_bill_id = ? WHERE id = ?", (bid, trip["id"]))
        audit('charge', 'amb_trip', trip["id"], f"service={code} self-pay bill={bid}")
        return "The patient had no open visit: the transport was billed as a self-pay invoice."
    _no, placed, problems = place_services(db, e, [(svc["id"], 1, "Routine", trip["trip_no"])], repeat=True)
    if not placed:
        return "Not charged: " + "; ".join(problems)
    oid = placed[0]
    db.execute("UPDATE amb_trips SET charge_order_id = ? WHERE id = ?", (oid, trip["id"]))
    audit('charge', 'amb_trip', trip["id"], f"service={code} visit={e['id']}")
    if e["encounter_type"] == "IP":
        from .ipd import post_orders
        post_orders(db, e, [oid])
        return None
    held = db.execute("SELECT approval_status FROM service_orders WHERE id = ?", (oid,)).fetchone()["approval_status"]
    if held in ("Required", "Not covered", "Awaiting"):  # the insurer's contract holds it: the front office decides
        return ("Transport ordered on the visit but not billed: the insurer's contract needs prior approval (or doesn't "
                "cover it). The front office requests approval or bills it as cash.")
    bid = new_bill(db, r["patient_id"], e, AMB_BILL_TYPE)
    bill_order(db, bid, oid)
    recalc(db, bid)
    return None


@bp.route('/trip/<int:tid>/charge', methods=('POST',))
@requires('ambulance', 'edit')
def trip_charge(tid):
    db = get_db()
    trip = _trip(db, tid)
    note = charge_trip(db, trip)
    if note:
        db.rollback()
        flash(note, 'error')
    else:
        db.commit()
        flash('Transport charge posted.', 'success')
    return redirect(url_for('ambulance.request_view', rid=trip['request_id']))


# ---------------------------------------------------------------- fleet maintenance, fuel and compliance (AMB-6)

def _due_plans(db, vehicle):
    """Active maintenance plans overdue by kilometres or by date."""
    return db.execute("""SELECT * FROM amb_maint_plans p WHERE p.vehicle_id = ? AND p.active = 1
                         AND ((p.interval_km > 0 AND ? >= COALESCE(p.last_km, 0) + p.interval_km)
                           OR (p.interval_days > 0
                               AND date(COALESCE(p.last_at, '1970-01-01'), '+' || p.interval_days || ' days')
                                   <= date('now', 'localtime')))""",
                      (vehicle['id'], vehicle['odometer_km'] or 0)).fetchall()


def _plan_due(plan):
    """['km', 'date'] reasons the joined plan (with v.odometer_km) is due."""
    reasons = []
    if plan['interval_km'] and (plan['odometer_km'] or 0) >= (plan['last_km'] or 0) + plan['interval_km']:
        reasons.append('km')
    if plan['interval_days']:
        try:
            base = date.fromisoformat((plan['last_at'] or '1970-01-01')[:10])
        except ValueError:
            base = date(1970, 1, 1)
        if base + timedelta(days=plan['interval_days']) <= date.today():
            reasons.append('date')
    return reasons


def _vehicle_options(db):
    return db.execute("SELECT id, code, plate_no FROM amb_vehicles WHERE active = 1 ORDER BY code").fetchall()


def _money(raw, label, errors, default=0.0):
    raw = (raw or '').strip()
    if not raw:
        return default
    try:
        value = round(float(raw), 2)
    except ValueError:
        errors.append(f"{label} must be a number.")
        return default
    if not 0 <= value <= 10_000_000:
        errors.append(f"{label} must be between 0 and 10,000,000.")
        return default
    return value


@bp.route('/maintenance', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def maintenance():
    db = get_db()
    if request.method == 'POST':
        action = request.form.get('action')
        require('ambulance', 'edit' if action in ('complete', 'cancel', 'plan_toggle') else 'create')
        vid = request.form.get('vehicle_id', type=int)
        v = db.execute("SELECT * FROM amb_vehicles WHERE id = ?", (vid,)).fetchone() if vid else None
        if action == 'plan':
            errors = []
            title = _text(request.form, 'title', 120)
            every_km = _number(request.form.get('interval_km'), 'Kilometres', errors, 0, 1_000_000, default=0)
            every_days = _number(request.form.get('interval_days'), 'Days', errors, 0, 3650, default=0)
            last_km = _number(request.form.get('last_km'), 'Last service km', errors, 0, 99_999_999)
            last_at = _date(request.form, 'last_at', 'last service date', errors)
            if v is None:
                errors.append('Choose a vehicle.')
            if not title:
                errors.append('Enter what the plan maintains.')
            if not every_km and not every_days:
                errors.append('Set a kilometre or day interval.')
            if errors:
                for m in errors:
                    flash(m, 'error')
            else:
                pid = db.execute("""INSERT INTO amb_maint_plans (vehicle_id, title, interval_km, interval_days,
                                       last_km, last_at, notes, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                                 (vid, title, every_km, every_days, last_km, last_at or None,
                                  _text(request.form, 'notes', 500) or None, g.user['id'])).lastrowid
                audit('create', 'amb_maint_plan', pid)
                db.commit()
                flash('Maintenance plan saved.', 'success')
        elif action == 'plan_toggle':
            pid = request.form.get('plan_id', type=int)
            p = db.execute("SELECT * FROM amb_maint_plans WHERE id = ?", (pid,)).fetchone()
            if p is None:
                abort(404)
            db.execute("UPDATE amb_maint_plans SET active = ?, updated_at = ?, updated_by = ? WHERE id = ?",
                       (0 if p['active'] else 1, _stamp_now(), g.user['id'], pid))
            audit('update', 'amb_maint_plan', pid, f"active={0 if p['active'] else 1}")
            db.commit()
            flash('Maintenance plan updated.', 'success')
        elif action == 'open':
            errors = []
            kind = request.form.get('kind')
            title = _text(request.form, 'title', 120)
            odo = _number(request.form.get('odometer_km'), 'Odometer', errors, 0, 99_999_999,
                          default=v['odometer_km'] if v else 0)
            cost = _money(request.form.get('cost'), 'Cost', errors)
            inv_id = request.form.get('supplier_invoice_id', type=int) or None
            plan_id = request.form.get('plan_id', type=int) or None
            if v is None:
                errors.append('Choose a vehicle.')
            elif v['status'] == 'On trip':
                errors.append('The vehicle is on a trip: finish it before opening a work order.')
            if kind not in MAINT_KINDS:
                errors.append('Choose a valid work kind.')
            if not title:
                errors.append('Enter the work title.')
            if inv_id and db.execute("SELECT 1 FROM supplier_invoices WHERE id = ?", (inv_id,)).fetchone() is None:
                errors.append('Choose a valid supplier invoice.')
            if plan_id and db.execute("SELECT 1 FROM amb_maint_plans WHERE id = ? AND vehicle_id = ?",
                                      (plan_id, vid)).fetchone() is None:
                errors.append('Choose a maintenance plan of this vehicle.')
            if errors:
                for m in errors:
                    flash(m, 'error')
            else:
                wo_no = next_no(db, 'amb_work_orders', 'wo_no', 'AMWO')
                wid = db.execute("""INSERT INTO amb_work_orders (wo_no, vehicle_id, plan_id, kind, title, odometer_km,
                                        vendor_name, supplier_invoice_id, cost, notes, created_by)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                 (wo_no, vid, plan_id, kind, title, odo, _text(request.form, 'vendor_name', 120) or None,
                                  inv_id, cost, _text(request.form, 'notes', 500) or None,
                                  g.user['id'])).lastrowid
                if v['status'] != 'Decommissioned':
                    db.execute("UPDATE amb_vehicles SET status = 'Out of service', updated_at = ?, updated_by = ? "
                               "WHERE id = ?", (_stamp_now(), g.user['id'], vid))
                audit('create', 'amb_work_order', wid, f"vehicle={vid}")
                db.commit()
                flash(f"Work order {wo_no} opened: the vehicle is out of service.", 'success')
        elif action in ('complete', 'cancel'):
            wid = request.form.get('wo_id', type=int)
            w = db.execute("SELECT * FROM amb_work_orders WHERE id = ?", (wid,)).fetchone()
            if w is None or w['status'] != 'Open':
                flash('This work order is not open any more.', 'error')
            else:
                now = _stamp_now()
                if action == 'complete':
                    db.execute("""UPDATE amb_work_orders SET status = 'Completed', completed_at = ?,
                                  work_done = ?, completed_by = ? WHERE id = ?""",
                               (now, _text(request.form, 'work_done', 500) or None, g.user['id'], wid))
                    if w['plan_id']:
                        odo = db.execute("SELECT odometer_km FROM amb_vehicles WHERE id = ?",
                                         (w['vehicle_id'],)).fetchone()['odometer_km']
                        db.execute("""UPDATE amb_maint_plans SET last_km = ?, last_at = date('now', 'localtime'),
                                      updated_at = ?, updated_by = ? WHERE id = ?""",
                                   (w['odometer_km'] or odo, now, g.user['id'], w['plan_id']))
                    audit('complete', 'amb_work_order', wid)
                else:
                    db.execute("UPDATE amb_work_orders SET status = 'Cancelled', completed_at = ?, completed_by = ? "
                               "WHERE id = ?", (now, g.user['id'], wid))
                    audit('cancel', 'amb_work_order', wid)
                still = db.execute("SELECT 1 FROM amb_work_orders WHERE vehicle_id = ? AND status = 'Open' AND id != ?",
                                   (w['vehicle_id'], wid)).fetchone()
                veh = db.execute("SELECT status FROM amb_vehicles WHERE id = ?", (w['vehicle_id'],)).fetchone()
                if not still and veh['status'] == 'Out of service':
                    db.execute("UPDATE amb_vehicles SET status = 'Available', updated_at = ?, updated_by = ? "
                               "WHERE id = ?", (now, g.user['id'], w['vehicle_id']))
                db.commit()
                flash('Work order closed.', 'success')
        return redirect(url_for('ambulance.maintenance'))
    plans = db.execute("""SELECT p.*, v.code AS vehicle_code, v.odometer_km FROM amb_maint_plans p
                          JOIN amb_vehicles v ON v.id = p.vehicle_id
                          ORDER BY p.active DESC, v.code, p.title""").fetchall()
    work_orders = db.execute("""SELECT w.*, v.code AS vehicle_code, u.full_name AS by_name, c.full_name AS done_by_name,
                                       x.doc_no AS invoice_doc
                                FROM amb_work_orders w JOIN amb_vehicles v ON v.id = w.vehicle_id
                                LEFT JOIN users u ON u.id = w.created_by
                                LEFT JOIN users c ON c.id = w.completed_by
                                LEFT JOIN supplier_invoices x ON x.id = w.supplier_invoice_id
                                ORDER BY w.status = 'Open' DESC, w.id DESC LIMIT 200""").fetchall()
    invoices = db.execute("""SELECT id, doc_no, supplier_invoice_no FROM supplier_invoices
                             WHERE status NOT IN ('Cancelled') ORDER BY id DESC LIMIT 200""").fetchall()
    return render_template('ambulance/maintenance.html', vehicles=_vehicle_options(db), plans=plans,
                           plan_due={p['id']: _plan_due(p) for p in plans}, work_orders=work_orders,
                           invoices=invoices, kinds=MAINT_KINDS)


@bp.route('/fuel', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def fuel():
    db = get_db()
    if request.method == 'POST':
        require('ambulance', 'create')
        errors = []
        vid = request.form.get('vehicle_id', type=int)
        v = db.execute("SELECT * FROM amb_vehicles WHERE id = ?", (vid,)).fetchone() if vid else None
        when = (request.form.get('filled_at') or '').strip().replace('T', ' ')
        try:
            filled_at = datetime.strptime(when, '%Y-%m-%d %H:%M').strftime('%Y-%m-%d %H:%M:%S')
        except ValueError:
            filled_at = None
            errors.append('Enter when the fuel was filled.')
        try:
            litres = round(float(request.form.get('litres') or 0), 2)
        except ValueError:
            litres = 0
        if not 0 < litres <= 5000:
            errors.append('Litres must be between 0 and 5000.')
        cost = _money(request.form.get('cost'), 'Cost', errors)
        odo = _number(request.form.get('odometer_km'), 'Odometer', errors, 0, 99_999_999)
        if v is None:
            errors.append('Choose a vehicle.')
        elif isinstance(odo, int) and odo < (v['odometer_km'] or 0):
            errors.append(f"The odometer can only increase (recorded: {v['odometer_km']} km).")
        if errors:
            for m in errors:
                flash(m, 'error')
        else:
            fid = db.execute("""INSERT INTO amb_fuel_log (vehicle_id, filled_at, litres, cost, odometer_km,
                                    station, card_ref, filled_by, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (vid, filled_at, litres, cost, odo, _text(request.form, 'station', 120) or None,
                              _text(request.form, 'card_ref', 60) or None, g.user['id'],
                              _text(request.form, 'note', 300) or None)).lastrowid
            if isinstance(odo, int):
                db.execute("UPDATE amb_vehicles SET odometer_km = ? WHERE id = ?", (odo, vid))
            audit('create', 'amb_fuel', fid, f"vehicle={vid}")
            db.commit()
            flash('Fuel entry saved.', 'success')
        return redirect(url_for('ambulance.fuel'))
    rows = db.execute("""SELECT f.*, v.code AS vehicle_code, u.full_name AS by_name FROM amb_fuel_log f
                         JOIN amb_vehicles v ON v.id = f.vehicle_id LEFT JOIN users u ON u.id = f.filled_by
                         ORDER BY f.filled_at DESC, f.id DESC LIMIT 300""").fetchall()
    summary = {}
    for r in rows:
        x = summary.setdefault(r['vehicle_code'], {'litres': 0, 'cost': 0, 'odos': []})
        x['litres'] += r['litres']
        x['cost'] += r['cost']
        if r['odometer_km']:
            x['odos'].append(r['odometer_km'])
    for x in summary.values():
        km = (max(x['odos']) - min(x['odos'])) if len(x['odos']) > 1 else 0
        x['km'] = km
        x['per_km'] = round(x['cost'] / km, 2) if km else None
    return render_template('ambulance/fuel.html', vehicles=_vehicle_options(db), rows=rows, summary=summary)


@bp.route('/accidents', methods=('GET', 'POST'))
@requires('ambulance', 'view')
def accidents():
    from .incidents import HARMS, RCA_DAYS, SENTINEL_HARMS
    db = get_db()
    if request.method == 'POST':
        require('ambulance', 'create')
        errors = []
        vid = request.form.get('vehicle_id', type=int)
        v = db.execute("SELECT * FROM amb_vehicles WHERE id = ?", (vid,)).fetchone() if vid else None
        when = (request.form.get('occurred_at') or '').strip().replace('T', ' ')
        occurred = None
        try:
            occurred = datetime.strptime(when, '%Y-%m-%d %H:%M')
            if occurred > datetime.now() + timedelta(minutes=5):
                errors.append("The accident time can't be in the future.")
        except ValueError:
            errors.append('Enter when the accident happened.')
        description = _text(request.form, 'description', 1000)
        harm = request.form.get('harm') or 'No harm'
        if v is None:
            errors.append('Choose a vehicle.')
        if len(description) < 10:
            errors.append('Describe the accident (at least a sentence).')
        if harm not in HARMS:
            errors.append('Choose the harm.')
        if errors:
            for m in errors:
                flash(m, 'error')
        else:
            vehicle_code = v['code']
            accident_no = next_no(db, 'amb_accidents', 'accident_no', 'AMAC')
            incident_no = next_no(db, 'incidents', 'incident_no', 'INC')
            sentinel = 1 if harm in SENTINEL_HARMS else 0
            iid = db.execute("""INSERT INTO incidents (incident_no, kind, category, occurred_at, location, harm,
                                    description, people_involved, reported_by, sentinel, rca_due)
                                VALUES (?, 'Incident', 'Ambulance accident', ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (incident_no, occurred.strftime('%Y-%m-%d %H:%M:%S'),
                              _text(request.form, 'location', 200) or None, harm,
                              f"Ambulance accident {vehicle_code}: {description}",
                              _text(request.form, 'injuries', 300) or None, g.user['id'], sentinel,
                              (date.today() + timedelta(days=RCA_DAYS)).isoformat() if sentinel else None)).lastrowid
            aid = db.execute("""INSERT INTO amb_accidents (accident_no, vehicle_id, occurred_at, najm_ref, location,
                                    description, damage, injuries, driver_id, incident_id, created_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (accident_no, vid, occurred.strftime('%Y-%m-%d %H:%M:%S'),
                              _text(request.form, 'najm_ref', 60) or None,
                              _text(request.form, 'location', 200) or None, description,
                              _text(request.form, 'damage', 500) or None,
                              _text(request.form, 'injuries', 300) or None,
                              request.form.get('driver_id', type=int) or None, iid, g.user['id'])).lastrowid
            audit('create', 'amb_accident', aid, f"{accident_no} incident={incident_no}")
            db.commit()
            flash(f"Accident {accident_no} recorded; Quality incident {incident_no} opened.", 'success')
        return redirect(url_for('ambulance.accidents'))
    rows = db.execute("""SELECT a.*, v.code AS vehicle_code, u.full_name AS driver_name, i.incident_no, i.status AS incident_status
                         FROM amb_accidents a JOIN amb_vehicles v ON v.id = a.vehicle_id
                         LEFT JOIN users u ON u.id = a.driver_id LEFT JOIN incidents i ON i.id = a.incident_id
                         ORDER BY a.occurred_at DESC, a.id DESC LIMIT 200""").fetchall()
    staff = db.execute("SELECT id, full_name FROM users WHERE active = 1 ORDER BY full_name").fetchall()
    return render_template('ambulance/accidents.html', vehicles=_vehicle_options(db), rows=rows, staff=staff,
                           harms=HARMS)


@bp.route('/vehicle/<int:vid>/disinfect', methods=('POST',))
@requires('ambulance', 'edit')
def vehicle_disinfect(vid):
    db = get_db()
    v = _vehicle(db, vid)
    method = request.form.get('method')
    if method not in DISINFECTION_METHODS:
        flash('Choose a valid disinfection method.', 'error')
    else:
        did = db.execute("""INSERT INTO amb_disinfections (vehicle_id, done_at, method, done_by, note)
                            VALUES (?, ?, ?, ?, ?)""",
                         (vid, _stamp_now(), method, g.user['id'], _text(request.form, 'note', 300) or None)).lastrowid
        db.execute("UPDATE amb_vehicles SET needs_disinfection = 0, updated_at = ?, updated_by = ? WHERE id = ?",
                   (_stamp_now(), g.user['id'], vid))
        audit('disinfect', 'amb_vehicle', vid, method)
        db.commit()
        flash('Terminal disinfection recorded: the vehicle can be dispatched again.', 'success')
    return redirect(url_for('ambulance.vehicle', vid=vid))


# ---------------------------------------------------------------- reports and KPIs (AMB-7)

def _minutes(a, b):
    """Minutes between two stored time stamps, or None when either is missing."""
    try:
        return round((datetime.fromisoformat(str(b)[:19]) - datetime.fromisoformat(str(a)[:19])).total_seconds() / 60)
    except (TypeError, ValueError):
        return None


def _avg(vals):
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 1) if vals else 0


def _median(vals):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return 0
    n = len(vals)
    m = n // 2
    return round(vals[m] if n % 2 else (vals[m - 1] + vals[m]) / 2, 1)


def _report_range():
    start = request.args.get('start') or date.today().replace(day=1).isoformat()
    end = request.args.get('end') or date.today().isoformat()
    try:
        date.fromisoformat(start)
        date.fromisoformat(end)
    except ValueError:
        start, end = date.today().replace(day=1).isoformat(), date.today().isoformat()
    return start, end


def _report_data(db, start, end):
    """Every AMB-7 KPI for a date range, as plain lists for the page, print and CSV."""
    trips = db.execute("""SELECT t.*, v.code AS vehicle_code, r.request_no, r.requested_at, r.source, r.urgency,
                                 r.level_needed, r.to_location, r.need_isolation
                          FROM amb_trips t JOIN amb_vehicles v ON v.id = t.vehicle_id
                          JOIN amb_requests r ON r.id = t.request_id
                          WHERE date(t.dispatched_at) BETWEEN ? AND ? ORDER BY t.id""", (start, end)).fetchall()
    requests = db.execute("""SELECT r.*, t.dispatched_at, t.back_in_service_at FROM amb_requests r
                             LEFT JOIN amb_trips t ON t.id = (SELECT MAX(id) FROM amb_trips WHERE request_id = r.id)
                             WHERE date(r.requested_at) BETWEEN ? AND ?""", (start, end)).fetchall()
    dispatch_min = [_minutes(r['requested_at'], r['dispatched_at']) for r in requests]
    pickup_min = [_minutes(t['dispatched_at'], t['at_pickup_at']) for t in trips]
    total_min = [_minutes(t['dispatched_at'], t['back_in_service_at']) for t in trips]
    lifesaving = [r for r in requests if r['urgency'] == 'Life-saving < 24 h']
    lifesaving_done = [r for r in lifesaving if (_minutes(r['requested_at'], r['back_in_service_at']) or 10 ** 9) <= 1440]
    times = [
        {'label': 'Request to dispatch (min)', 'n': len([x for x in dispatch_min if x is not None]),
         'avg': _avg(dispatch_min), 'median': _median(dispatch_min)},
        {'label': 'Dispatch to pick-up (min)', 'n': len([x for x in pickup_min if x is not None]),
         'avg': _avg(pickup_min), 'median': _median(pickup_min)},
        {'label': 'Total trip time (min)', 'n': len([x for x in total_min if x is not None]),
         'avg': _avg(total_min), 'median': _median(total_min)},
    ]
    lifesaving_row = {'label': 'Life-saving requests completed within 24 h', 'n': len(lifesaving),
                      'pct': round(len(lifesaving_done) / len(lifesaving) * 100, 1) if lifesaving else 0}
    levels = {}
    sources = {}
    destinations = {}
    for t in trips:
        levels[t['level_needed']] = levels.get(t['level_needed'], 0) + 1
        sources[t['source']] = sources.get(t['source'], 0) + 1
        key = t['to_location'] or 'Not recorded'
        destinations[key] = destinations.get(key, 0) + 1
    cancelled = db.execute("""SELECT cancel_reason AS reason, COUNT(*) AS n FROM amb_trips
                              WHERE status = 'Cancelled' AND date(dispatched_at) BETWEEN ? AND ?
                              GROUP BY cancel_reason ORDER BY n DESC""", (start, end)).fetchall()
    diverted = db.execute("""SELECT divert_reason AS reason, divert_1937_ref AS ref, COUNT(*) AS n FROM amb_trips
                             WHERE diverted_at IS NOT NULL AND date(dispatched_at) BETWEEN ? AND ?
                             GROUP BY divert_reason, divert_1937_ref ORDER BY n DESC""", (start, end)).fetchall()
    checks = db.execute("""SELECT vehicle_id, result FROM amb_checks
                           WHERE date(checked_at) BETWEEN ? AND ?""", (start, end)).fetchall()
    fuel = db.execute("""SELECT vehicle_id, cost, odometer_km FROM amb_fuel_log
                         WHERE date(filled_at) BETWEEN ? AND ?""", (start, end)).fetchall()
    work = db.execute("""SELECT vehicle_id, cost, opened_at, completed_at, status FROM amb_work_orders
                         WHERE date(opened_at) BETWEEN ? AND ?""", (start, end)).fetchall()
    fleet = {}
    for v in db.execute("SELECT id, code, odometer_km FROM amb_vehicles WHERE active = 1 ORDER BY code").fetchall():
        fleet[v['code']] = {'trips': 0, 'busy_min': 0, 'checks_pass': 0, 'checks': 0, 'fuel_cost': 0.0,
                            'maint_cost': 0.0, 'downtime_days': 0.0, 'odos': []}
    for t in trips:
        x = fleet.setdefault(t['vehicle_code'], {'trips': 0, 'busy_min': 0, 'checks_pass': 0, 'checks': 0,
                                                 'fuel_cost': 0.0, 'maint_cost': 0.0, 'downtime_days': 0.0, 'odos': []})
        x['trips'] += 1
        x['busy_min'] += _minutes(t['dispatched_at'], t['back_in_service_at']) or 0
    codes = {v['id']: v['code'] for v in db.execute("SELECT id, code FROM amb_vehicles").fetchall()}
    for c in checks:
        x = fleet.get(codes.get(c['vehicle_id']))
        if x is not None:
            x['checks'] += 1
            x['checks_pass'] += 1 if c['result'] == 'Pass' else 0
    for f in fuel:
        x = fleet.get(codes.get(f['vehicle_id']))
        if x is not None:
            x['fuel_cost'] += f['cost'] or 0
            if f['odometer_km']:
                x['odos'].append(f['odometer_km'])
    for w in work:
        x = fleet.get(codes.get(w['vehicle_id']))
        if x is not None and w['status'] != 'Cancelled':
            x['maint_cost'] += w['cost'] or 0
            x['downtime_days'] += (_minutes(w['opened_at'], w['completed_at']) or 0) / 1440
    days = max((date.fromisoformat(end) - date.fromisoformat(start)).days + 1, 1)
    fleet_rows = []
    for code, x in sorted(fleet.items()):
        km = (max(x['odos']) - min(x['odos'])) if len(x['odos']) > 1 else 0
        fleet_rows.append({
            'code': code, 'trips': x['trips'], 'busy_hours': round(x['busy_min'] / 60, 1),
            'utilisation': round(x['busy_min'] / (days * 24 * 60) * 100, 1),
            'readiness': round(x['checks_pass'] / x['checks'] * 100, 1) if x['checks'] else None,
            'downtime_days': round(x['downtime_days'], 1), 'fuel_cost': round(x['fuel_cost'], 2),
            'maint_cost': round(x['maint_cost'], 2), 'km': km,
            'cost_per_km': round((x['fuel_cost'] + x['maint_cost']) / km, 2) if km else None})
    crew = db.execute("""SELECT m.full_name, COUNT(DISTINCT cs.shift_date || ' ' || cs.shift) AS shifts
                         FROM amb_crew_members m JOIN amb_crew_shifts cs ON cs.id = m.shift_id
                         WHERE cs.status = 'Active' AND cs.shift_date BETWEEN ? AND ?
                         GROUP BY m.user_id, m.full_name ORDER BY shifts DESC, m.full_name""", (start, end)).fetchall()
    crew_rows = [{'name': c['full_name'], 'shifts': c['shifts'], 'hours': c['shifts'] * 8} for c in crew]
    deterioration = db.execute("""SELECT e.*, u.full_name AS by_name, r.record_no, t.trip_no
                                  FROM amb_transfer_events e JOIN amb_transfer_records r ON r.id = e.record_id
                                  JOIN amb_trips t ON t.id = r.trip_id LEFT JOIN users u ON u.id = e.recorded_by
                                  WHERE e.kind = 'Deterioration' AND date(e.occurred_at) BETWEEN ? AND ?
                                  ORDER BY e.occurred_at""", (start, end)).fetchall()
    return {'start': start, 'end': end, 'trips': trips, 'times': times, 'lifesaving': lifesaving_row,
            'levels': sorted(levels.items()), 'sources': sorted(sources.items(), key=lambda kv: -kv[1]),
            'destinations': sorted(destinations.items(), key=lambda kv: -kv[1])[:20],
            'cancelled': cancelled, 'diverted': diverted, 'fleet': fleet_rows, 'crew': crew_rows,
            'deterioration': deterioration}


@bp.route('/reports')
@requires('ambulance', 'view')
def reports():
    db = get_db()
    start, end = _report_range()
    return render_template('ambulance/reports.html', data=_report_data(db, start, end))


@bp.route('/reports/print')
@requires('ambulance', 'print')
def reports_print():
    db = get_db()
    start, end = _report_range()
    audit('print', 'amb_report', None, f'{start}..{end}')
    db.commit()
    return render_template('ambulance/reports_print.html', data=_report_data(db, start, end))


@bp.route('/reports/export.csv')
@requires('ambulance', 'print')
def reports_csv():
    from .security import csv_writer
    db = get_db()
    start, end = _report_range()
    d = _report_data(db, start, end)
    buf = io.StringIO()
    w = csv_writer(buf)
    w.writerow(['Section', 'Metric', 'Value'])
    for x in d['times']:
        w.writerow(['Times', x['label'] + ' (average)', x['avg']])
        w.writerow(['Times', x['label'] + ' (median)', x['median']])
    w.writerow(['Times', d['lifesaving']['label'], f"{d['lifesaving']['pct']} % of {d['lifesaving']['n']}"])
    for k, n in d['levels']:
        w.writerow(['Volume', f'Trips - level {k}', n])
    for k, n in d['sources']:
        w.writerow(['Volume', f'Trips - source {k}', n])
    for k, n in d['destinations']:
        w.writerow(['Volume', f'Trips - destination {k}', n])
    for c in d['cancelled']:
        w.writerow(['Cancelled', c['reason'] or 'No reason', c['n']])
    for c in d['diverted']:
        w.writerow(['Diverted', f"{c['reason'] or 'No reason'} ({c['ref'] or '-'})", c['n']])
    for f in d['fleet']:
        w.writerow(['Fleet', f"{f['code']} trips", f['trips']])
        w.writerow(['Fleet', f"{f['code']} busy hours", f['busy_hours']])
        w.writerow(['Fleet', f"{f['code']} utilisation %", f['utilisation']])
        w.writerow(['Fleet', f"{f['code']} readiness %", f['readiness'] if f['readiness'] is not None else ''])
        w.writerow(['Fleet', f"{f['code']} downtime days", f['downtime_days']])
        w.writerow(['Fleet', f"{f['code']} fuel cost", f['fuel_cost']])
        w.writerow(['Fleet', f"{f['code']} maintenance cost", f['maint_cost']])
        w.writerow(['Fleet', f"{f['code']} cost per km", f['cost_per_km'] if f['cost_per_km'] is not None else ''])
    for c in d['crew']:
        w.writerow(['Crew', f"{c['name']} hours", c['hours']])
    for e in d['deterioration']:
        w.writerow(['Quality', f"{e['trip_no']} {e['record_no']} deterioration", e['detail']])
    audit('export', 'amb_report', None, f'{start}..{end}')
    db.commit()
    return Response(buf.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename=ambulance-{start}-{end}.csv',
                             'X-Content-Type-Options': 'nosniff'})


def create_request_from_source(db, *, source, patient_id=None, encounter_id=None, admission_id=None,
                               icu_episode_id=None, nicu_episode_id=None, from_location=None, to_location=None,
                               urgency='Urgent', level_needed='BLS', note=None, mrc_ehala_ref=None,
                               lifeline_1937=None, receiving_physician=None, consent_by=None,
                               unstable_reason=None, need_oxygen=0, need_ventilator=0, need_incubator=0,
                               need_isolation=0):
    """Create a transport request (AMB-2). Caller commits. Returns (request_id, request_no)."""
    if source not in REQUEST_SOURCES:
        source = 'Intra-campus'
    if urgency not in URGENCIES:
        urgency = 'Urgent'
    if level_needed not in SERVICE_LEVELS:
        level_needed = 'BLS'
    if patient_isolated(db, patient_id):  # infection control: the vehicle will need terminal disinfection
        need_isolation = 1
    req_no = next_no(db, 'amb_requests', 'request_no', 'AMR')
    rid = db.execute("""INSERT INTO amb_requests
        (request_no, source, urgency, level_needed, status, patient_id, encounter_id, admission_id,
         icu_episode_id, nicu_episode_id, from_location, to_location, mrc_ehala_ref, lifeline_1937,
         receiving_physician, consent_by, unstable_reason, need_oxygen, need_ventilator, need_incubator,
         need_isolation, note, requested_by)
        VALUES (?, ?, ?, ?, 'Requested', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (req_no, source, urgency, level_needed, patient_id, encounter_id, admission_id, icu_episode_id,
         nicu_episode_id, (from_location or '')[:200] or None, (to_location or '')[:200] or None,
         (mrc_ehala_ref or '')[:60] or None, (lifeline_1937 or '')[:60] or None,
         (receiving_physician or '')[:120] or None, (consent_by or '')[:120] or None,
         (unstable_reason or '')[:500] or None, 1 if need_oxygen else 0, 1 if need_ventilator else 0,
         1 if need_incubator else 0, 1 if need_isolation else 0, (note or '')[:1000] or None,
         g.user['id'] if g.get('user') else None)).lastrowid
    audit('create', 'amb_request', rid, source)
    return rid, req_no
