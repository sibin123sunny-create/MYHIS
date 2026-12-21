"""Ambulance & Fleet (AMB-1): vehicle register, shift readiness checks and printable check sheets.

The scope is the hospital's own fleet: every vehicle has a register entry, a small set of active
equipment / medication / safety / documentation lines, and a signed shift check. Quantities, seal
and lot numbers are recorded as seen; this slice does not move stock or dispatch a vehicle.
Menu `ambulance` (view / create / edit / print), granted by hand.
"""
import re
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import next_no
from .modules import require, requires

bp = Blueprint("ambulance", __name__, url_prefix="/ambulance")

VEHICLE_TYPES = ("Ambulance", "Support vehicle")
VEHICLE_STATUSES = ("Available", "On trip", "Out of service", "Decommissioned")
VEHICLE_TABS = ("All",) + VEHICLE_STATUSES
SECTIONS = ("Equipment", "Medication", "Safety", "Documentation")
SHIFTS = ("Morning", "Afternoon", "Night")
LINE_RESULTS = ("OK", "Missing", "Damaged", "Expired", "Not applicable")
CHECK_RESULTS = ("Pass", "Fail")
CODE_RE = re.compile(r"[A-Z0-9][A-Z0-9-]{1,19}")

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
    """Fill the starter readiness checklist only when the hospital has no lines yet."""
    if db.execute("SELECT 1 FROM amb_checklist_items LIMIT 1").fetchone() is not None:
        return
    db.executemany(
        """INSERT OR IGNORE INTO amb_checklist_items (section, text, expected_qty, sort)
           VALUES (?, ?, ?, ?)""",
        [(section, text, qty, n) for n, (section, text, qty) in enumerate(SEED_CHECKLIST, 1)],
    )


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
    year = _number(form.get("model_year"), "Model year", errors, 1980, date.today().year + 1)
    capacity = _number(form.get("capacity"), "Capacity", errors, 1, 12, default=1)
    reg = _date(form, "registration_expiry", "registration expiry", errors)
    insurance = _date(form, "insurance_expiry", "insurance expiry", errors)
    data = {
        "code": code, "plate_no": plate, "vehicle_type": kind, "make": _text(form, "make", 60),
        "model": _text(form, "model", 60), "model_year": year, "base": _text(form, "base", 80),
        "capacity": capacity, "status": status, "registration_expiry": reg or None,
        "insurance_expiry": insurance or None, "notes": _text(form, "notes", 1000),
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
    return data, errors


def _checklist_form(db, form, iid=None):
    errors = []
    section = form.get("section")
    text = _text(form, "text", 120)
    qty = _number(form.get("expected_qty"), "Expected quantity", errors, 0, 99, default=1)
    sort = _number(form.get("sort"), "Sort order", errors, 0, 999, default=0)
    data = {"section": section, "text": text, "expected_qty": qty, "sort": sort,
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
                          ORDER BY c.checked_at DESC, c.id DESC LIMIT 1) AS last_check_id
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


@bp.route("/")
@requires("ambulance", "view")
def index():
    db = get_db()
    status = request.args.get("status", "All")
    if status not in VEHICLE_TABS:
        status = "All"
    q = (request.args.get("q") or "").strip().lower()
    clauses, params = [], []
    if status != "All":
        clauses.append("v.status = ?")
        params.append(status)
    if q:
        clauses.append("(LOWER(v.code) LIKE ? OR LOWER(v.plate_no) LIKE ? OR LOWER(v.model) LIKE ?)")
        params.extend([f"%{q}%"] * 3)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    fleet = db.execute(VEHICLE_SQL + where + " ORDER BY v.active DESC, v.code", params).fetchall()
    all_vehicles = db.execute(VEHICLE_SQL + " ORDER BY v.code").fetchall()
    stats = {
        "total": len(all_vehicles),
        "available": sum(1 for v in all_vehicles if v["status"] == "Available" and v["active"]),
        "out_of_service": sum(1 for v in all_vehicles if v["status"] == "Out of service"),
        "due": sum(1 for v in all_vehicles if v["active"] and _check_due(v)),
    }
    return render_template("ambulance/index.html", rows=fleet, stats=stats, status=status, q=q,
                           statuses=VEHICLE_TABS)


@bp.route("/vehicles", methods=("GET", "POST"))
@requires("ambulance", "view")
def vehicles():
    db = get_db()
    vid = request.args.get("edit", type=int) or (request.form.get("id", type=int) if request.method == "POST" else None)
    current = dict(_vehicle(db, vid)) if vid else None
    if request.method == "POST":
        require("ambulance", "edit" if current else "create")
        data, errors = _vehicle_form(db, request.form, vid)
        if errors:
            for message in errors:
                flash(message, "error")
            current = {**(dict(current) if current else {}), **data, "id": vid}
        else:
            if current:
                db.execute(f"UPDATE amb_vehicles SET {', '.join(k + ' = ?' for k in data)}, "
                           "updated_at = datetime('now','localtime'), updated_by = ? WHERE id = ?",
                           [*data.values(), g.user["id"], vid])
                audit("update", "amb_vehicle", vid)
            else:
                data["created_by"] = g.user["id"]
                vid = db.execute(f"INSERT INTO amb_vehicles ({', '.join(data)}) "
                                 f"VALUES ({', '.join('?' * len(data))})", list(data.values())).lastrowid
                audit("create", "amb_vehicle", vid)
            db.commit()
            flash(f"Vehicle {data['code']} saved.", "success")
            return redirect(url_for("ambulance.vehicles"))
    rows = db.execute("SELECT * FROM amb_vehicles ORDER BY active DESC, code").fetchall()
    return render_template("ambulance/vehicles.html", rows=rows, current=current or {"active": 1},
                           vehicle_types=VEHICLE_TYPES, statuses=VEHICLE_STATUSES)


@bp.route("/vehicle/<int:vid>")
@requires("ambulance", "view")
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
                        (last["id"],)).fetchone()[0] if last else 0
    expiring = []
    soon = date.today() + timedelta(days=30)
    for label, col in (("Registration", "registration_expiry"), ("Insurance", "insurance_expiry")):
        value = v[col]
        if value:
            try:
                if date.fromisoformat(value) <= soon:
                    expiring.append((label, value))
            except ValueError:
                pass
    return render_template("ambulance/vehicle.html", vehicle=v, checks=checks, last=last, issues=issues,
                           expiring=expiring)


@bp.route("/vehicle/<int:vid>/checks")
@requires("ambulance", "view")
def checks(vid):
    db = get_db()
    v = _vehicle(db, vid)
    rows = db.execute("""SELECT c.*, u.full_name AS by_name,
                                (SELECT COUNT(*) FROM amb_check_lines l WHERE l.check_id = c.id
                                  AND l.result IN ('Missing', 'Damaged', 'Expired')) AS issues
                         FROM amb_checks c LEFT JOIN users u ON u.id = c.checked_by
                         WHERE c.vehicle_id = ? ORDER BY c.checked_at DESC, c.id DESC""", (vid,)).fetchall()
    return render_template("ambulance/checks.html", vehicle=v, rows=rows)


@bp.route("/vehicle/<int:vid>/check/new", methods=("GET", "POST"))
@requires("ambulance", "view")
def check_new(vid):
    db = get_db()
    v = _vehicle(db, vid)
    if v["status"] == "Decommissioned":
        flash("A decommissioned vehicle cannot be checked until it is active again.", "error")
        return redirect(url_for("ambulance.vehicle", vid=vid))
    items = _ordered(db.execute("SELECT * FROM amb_checklist_items WHERE active = 1").fetchall())
    header = {"checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "shift": "Morning"}
    if request.method == "POST":
        require("ambulance", "create")
        header, lines, errors = _check_form(request.form, items)
        if errors:
            for message in errors:
                flash(message, "error")
        else:
            check_no = next_no(db, "amb_checks", "check_no", "AMBC")
            cid = db.execute("""INSERT INTO amb_checks (check_no, vehicle_id, shift, checked_at, result, note, checked_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                             (check_no, vid, header["shift"], header["checked_at"], header["result"],
                              header["note"] or None, g.user["id"])).lastrowid
            db.executemany("""INSERT INTO amb_check_lines
                              (check_id, item_id, section, name, expected_qty, found_qty, result, seal_no, lot_no,
                               expiry_date, note)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           [(cid, line["item_id"], line["section"], line["name"], line["expected_qty"],
                             line["found_qty"], line["result"], line["seal_no"] or None, line["lot_no"] or None,
                             line["expiry_date"], line["note"] or None) for line in lines])
            audit("create", "amb_check", cid)
            db.commit()
            flash(f"Readiness check {check_no} saved as {header['result']}.", "success")
            return redirect(url_for("ambulance.check_view", cid=cid))
    return render_template("ambulance/check_form.html", vehicle=v, items=items, sections=SECTIONS,
                           shifts=SHIFTS, results=LINE_RESULTS, header=header, form=request.form)


@bp.route("/check/<int:cid>")
@requires("ambulance", "view")
def check_view(cid):
    db = get_db()
    c = _check(db, cid)
    v = _vehicle(db, c["vehicle_id"])
    lines = _ordered(db.execute("SELECT * FROM amb_check_lines WHERE check_id = ? ORDER BY id", (cid,)).fetchall())
    return render_template("ambulance/check.html", check=c, vehicle=v, lines=lines)


@bp.route("/check/<int:cid>/print")
@requires("ambulance", "print")
def check_print(cid):
    db = get_db()
    c = _check(db, cid)
    lines = _ordered(db.execute("SELECT * FROM amb_check_lines WHERE check_id = ? ORDER BY id", (cid,)).fetchall())
    audit("print", "amb_check", cid)
    db.commit()
    return render_template("ambulance/check_print.html", check=c, lines=lines)


@bp.route("/checklist", methods=("GET", "POST"))
@requires("ambulance", "view")
def checklist():
    db = get_db()
    iid = request.args.get("edit", type=int) or (request.form.get("id", type=int) if request.method == "POST" else None)
    current = dict(row) if iid and (row := db.execute(
        "SELECT * FROM amb_checklist_items WHERE id = ?", (iid,)).fetchone()) else None
    if iid and current is None:
        abort(404)
    if request.method == "POST":
        require("ambulance", "edit" if current else "create")
        data, errors = _checklist_form(db, request.form, iid)
        if errors:
            for message in errors:
                flash(message, "error")
            current = {**(dict(current) if current else {}), **data, "id": iid}
        else:
            if current:
                db.execute(f"UPDATE amb_checklist_items SET {', '.join(k + ' = ?' for k in data)} WHERE id = ?",
                           [*data.values(), iid])
                audit("update", "amb_checklist_item", iid)
            else:
                iid = db.execute(f"INSERT INTO amb_checklist_items ({', '.join(data)}) "
                                 f"VALUES ({', '.join('?' * len(data))})", list(data.values())).lastrowid
                audit("create", "amb_checklist_item", iid)
            db.commit()
            flash("Checklist item saved.", "success")
            return redirect(url_for("ambulance.checklist"))
    rows = _ordered(db.execute("SELECT * FROM amb_checklist_items").fetchall())
    return render_template("ambulance/checklist.html", rows=rows, current=current or {"active": 1, "expected_qty": 1},
                           sections=SECTIONS)
