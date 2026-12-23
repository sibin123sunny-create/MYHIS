"""Biomedical, IT & Asset register (BIT-1).

CBAHI FMS.25/26: inventory with locations, acceptance before commissioning (incl. demo/loan), PM/electrical
safety tag info, backup for life-support devices. NCA ECC 2-1: IT asset owner/location/classification.
One module for Medical equipment, IT hardware, Facility and Furniture & fittings.
"""
import io
import re
from datetime import date, datetime, timedelta

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .barcode import code128_svg
from .db import audit, get_db
from .diagnostics import next_no
from .drugs import parse_barcode
from .modules import can, require, requires
from .security import csv_writer

bp = Blueprint("assets", __name__, url_prefix="/assets")

ASSET_CLASSES = ("Medical equipment", "IT hardware", "Facility", "Furniture & fittings")
STATUSES = ("In store", "Awaiting acceptance", "In service", "Out of service", "Under repair", "Condemned", "Disposed")
OWNERSHIPS = ("Owned", "Demo", "Loan", "Leased")
IT_KINDS = ("Desktop", "Laptop", "Server", "Network", "Printer", "Mobile", "Medical-IT interface", "Other")
DATA_CLASSES = ("Public", "Restricted", "Secret", "Top Secret")
RISK_LEVELS = ("High", "Medium", "Low")
ELECTRICAL = ("Pass", "Fail", "N/A")
TAG_RE = re.compile(r"[A-Z0-9][A-Z0-9._/-]{1,39}", re.I)
HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}")
MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}([-:])){5}[0-9A-Fa-f]{2}$|^[0-9A-Fa-f]{4}(\.[0-9A-Fa-f]{4}){2}$")


def _text(form, name, limit):
    return " ".join((form.get(name) or "").split())[:limit]


def _date(form, name, label, errors, required=False):
    value = (form.get(name) or "").strip()
    if not value:
        if required:
            errors.append(f"{label} is required.")
        return None
    try:
        date.fromisoformat(value)
    except ValueError:
        errors.append(f"Enter a valid {label} date.")
        return value
    return value


def _money(form, name, label, errors):
    raw = (form.get(name) or "").strip()
    if raw == "":
        return None
    try:
        v = round(float(raw), 2)
    except ValueError:
        errors.append(f"{label} must be a number.")
        return None
    if v < 0:
        errors.append(f"{label} can't be negative.")
    return v


def _int(form, name, label, errors, low, high, required=False):
    raw = (form.get(name) or "").strip()
    if raw == "":
        if required:
            errors.append(f"{label} is required.")
        return None
    if not raw.lstrip("-").isdigit():
        errors.append(f"{label} must be a whole number.")
        return None
    v = int(raw)
    if not low <= v <= high:
        errors.append(f"{label} must be from {low} to {high}.")
    return v


DISPOSAL_REASONS = ("Beyond economic repair", "Obsolete", "Unsafe", "Lost / stolen")
ACCEPT_CHECKS = ("checklist_physical", "checklist_labels", "checklist_power", "checklist_accessories")


def acceptable(row):
    """Acceptance is the gate into service (CBAHI FMS.26.1): a new asset, or one whose last acceptance failed."""
    return row["status"] == "Awaiting acceptance" or (
        row["status"] == "Out of service" and row["last_acceptance_result"] == "Fail")


def acceptance_result(medical, checks, electrical, training, failed_by_hand):
    """Pass only when every checklist line is ticked, nothing failed, and – for medical equipment – the electrical
    safety test passed and user training was done."""
    if failed_by_hand or electrical == "Fail" or not all(checks):
        return "Fail"
    if medical and (electrical != "Pass" or not training):
        return "Fail"
    return "Pass"


def compute_risk(function, physical, maintenance):
    if function is None or physical is None or maintenance is None:
        return None, None
    score = function + physical + maintenance
    if score >= 9:
        level = "High"
    elif score >= 6:
        level = "Medium"
    else:
        level = "Low"
    return score, level


def _asset(db, aid):
    row = db.execute("""SELECT a.*, d.name AS department_name, u.full_name AS custodian_name,
                               v.name AS vendor_name, au.full_name AS assigned_user_name,
                               b.asset_tag AS backup_tag, b.name AS backup_name
                        FROM assets a
                        LEFT JOIN departments d ON d.id = a.department_id
                        LEFT JOIN users u ON u.id = a.custodian_id
                        LEFT JOIN vendors v ON v.id = a.vendor_id
                        LEFT JOIN users au ON au.id = a.assigned_user_id
                        LEFT JOIN assets b ON b.id = a.backup_asset_id
                        WHERE a.id = ?""", (aid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _choices(db):
    return {
        "departments": db.execute("SELECT id, name FROM departments ORDER BY name").fetchall(),
        "users": db.execute("SELECT id, full_name, username, gender FROM users WHERE active = 1 ORDER BY full_name").fetchall(),
        "vendors": db.execute("SELECT id, code, name FROM vendors WHERE active = 1 ORDER BY name").fetchall(),
        "assets": db.execute("SELECT id, asset_tag, name, asset_class FROM assets ORDER BY asset_tag").fetchall(),
    }


def _serial_conflict(db, manufacturer, model, serial_no, aid=None):
    if not (manufacturer and model and serial_no):
        return False
    return db.execute("""SELECT 1 FROM assets WHERE manufacturer = ? COLLATE NOCASE AND model = ? COLLATE NOCASE
                         AND serial_no = ? COLLATE NOCASE AND id != ?""",
                      (manufacturer, model, serial_no, aid or -1)).fetchone() is not None


def _form_data(db, form, aid=None):
    errors = []
    asset_class = form.get("asset_class") or ""
    tag = _text(form, "asset_tag", 40).upper()
    name = _text(form, "name", 160)
    manufacturer = _text(form, "manufacturer", 120) or None
    model = _text(form, "model", 120) or None
    serial_no = _text(form, "serial_no", 120) or None
    department_id = form.get("department_id", type=int)
    location = _text(form, "location", 160) or None
    custodian_id = form.get("custodian_id", type=int)
    purchase_date = _date(form, "purchase_date", "Purchase date", errors)
    cost = _money(form, "cost", "Cost", errors)
    vendor_id = form.get("vendor_id", type=int)
    warranty_end = _date(form, "warranty_end", "Warranty end", errors)
    capitalised = 1 if form.get("capitalised") else 0
    useful_life_years = _int(form, "useful_life_years", "Useful life (years)", errors, 1, 60)
    ownership = form.get("ownership") or "Owned"
    return_date = _date(form, "return_date", "Return date", errors)
    notes = _text(form, "notes", 1000) or None

    mdma_number = _text(form, "mdma_number", 80) or None
    udi_raw = _text(form, "udi_gtin", 120)
    parsed = parse_barcode(udi_raw) if udi_raw else None
    udi_gtin = (parsed["gtin"] or parsed["code"]) if parsed else (udi_raw.upper() or None)
    device_type = _text(form, "device_type", 120) or None
    risk_function = _int(form, "risk_function", "Function score", errors, 1, 5)
    risk_physical = _int(form, "risk_physical", "Physical risk score", errors, 1, 5)
    risk_maintenance = _int(form, "risk_maintenance", "Maintenance score", errors, 1, 3)
    risk_score, risk_level = compute_risk(risk_function, risk_physical, risk_maintenance)
    life_support = 1 if form.get("life_support") else 0
    backup_asset_id = form.get("backup_asset_id", type=int)

    it_kind = form.get("it_kind") or None
    hostname = _text(form, "hostname", 63) or None
    ip_address = _text(form, "ip_address", 64) or None
    mac_address = _text(form, "mac_address", 32).upper() or None
    os_version = _text(form, "os_version", 120) or None
    assigned_user_id = form.get("assigned_user_id", type=int)
    data_class = form.get("data_class") or None
    holds_patient_data = 1 if form.get("holds_patient_data") else 0

    if asset_class not in ASSET_CLASSES:
        errors.append("Choose an asset class.")
    if not tag:
        errors.append("Asset tag is required.")
    elif not TAG_RE.fullmatch(tag):
        errors.append("Asset tag must be 2-40 characters (letters, digits, dot, dash, underscore, slash).")
    elif db.execute("SELECT 1 FROM assets WHERE asset_tag = ? COLLATE NOCASE AND id != ?", (tag, aid or -1)).fetchone():
        errors.append("That asset tag is already in use.")
    if not name:
        errors.append("Asset name is required.")
    if _serial_conflict(db, manufacturer, model, serial_no, aid):
        errors.append("That serial number is already registered for the same manufacturer and model.")
    if department_id and not db.execute("SELECT 1 FROM departments WHERE id = ?", (department_id,)).fetchone():
        errors.append("Choose a valid department.")
    if custodian_id and not db.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (custodian_id,)).fetchone():
        errors.append("Choose a valid custodian.")
    if vendor_id and not db.execute("SELECT 1 FROM vendors WHERE id = ?", (vendor_id,)).fetchone():
        errors.append("Choose a valid vendor.")
    if ownership not in OWNERSHIPS:
        errors.append("Choose a valid ownership type.")
    if ownership in ("Demo", "Loan") and not return_date:
        errors.append("Demo and loan assets need a return date.")
    if capitalised and not useful_life_years:
        errors.append("Capitalised assets need a useful life (years).")

    if asset_class == "Medical equipment":
        if any(v is None for v in (risk_function, risk_physical, risk_maintenance)):
            errors.append("Medical equipment needs the three risk scores (function, physical risk, maintenance).")
        if backup_asset_id:
            backup = db.execute("SELECT asset_class, status FROM assets WHERE id = ?", (backup_asset_id,)).fetchone()
            if backup_asset_id == aid:
                errors.append("An asset can't be its own backup.")
            elif backup is None or backup["asset_class"] != "Medical equipment" \
                    or backup["status"] in ("Condemned", "Disposed"):
                errors.append("The backup must be another medical device that is not condemned or disposed.")
    else:
        # clear med-only values for non-medical classes to keep data tidy
        mdma_number = device_type = udi_gtin = risk_level = None
        risk_function = risk_physical = risk_maintenance = None
        risk_score = None
        life_support = 0
        backup_asset_id = None

    if asset_class == "IT hardware":
        if it_kind and it_kind not in IT_KINDS:
            errors.append("Choose a valid IT hardware kind.")
        if hostname and not HOST_RE.fullmatch(hostname):
            errors.append("Hostname contains invalid characters.")
        if hostname and db.execute("SELECT 1 FROM assets WHERE hostname = ? COLLATE NOCASE AND id != ?", (hostname, aid or -1)).fetchone():
            errors.append("That hostname is already in use.")
        if ip_address:
            ok = False
            try:
                import ipaddress
                ipaddress.ip_address(ip_address)
                ok = True
            except ValueError:
                ok = False
            if not ok:
                errors.append("Enter a valid IP address.")
        if mac_address and not MAC_RE.fullmatch(mac_address):
            errors.append("Enter a valid MAC address.")
        if data_class and data_class not in DATA_CLASSES:
            errors.append("Choose a valid data classification.")
        if assigned_user_id and not db.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (assigned_user_id,)).fetchone():
            errors.append("Choose a valid assigned user.")
        sensitive = holds_patient_data or data_class in ("Restricted", "Secret", "Top Secret")
        if sensitive and not custodian_id:
            errors.append("Restricted / patient-data IT assets need an assigned custodian.")
    else:
        it_kind = hostname = ip_address = mac_address = os_version = data_class = None
        assigned_user_id = None
        holds_patient_data = 0

    data = {
        "asset_class": asset_class, "asset_tag": tag, "name": name, "manufacturer": manufacturer, "model": model,
        "serial_no": serial_no, "department_id": department_id, "location": location, "custodian_id": custodian_id,
        "purchase_date": purchase_date, "cost": cost, "vendor_id": vendor_id, "warranty_end": warranty_end,
        "capitalised": capitalised, "useful_life_years": useful_life_years, "ownership": ownership,
        "return_date": return_date, "mdma_number": mdma_number, "udi_gtin": udi_gtin, "device_type": device_type,
        "risk_function": risk_function, "risk_physical": risk_physical, "risk_maintenance": risk_maintenance,
        "risk_level": risk_level, "life_support": life_support, "backup_asset_id": backup_asset_id,
        "it_kind": it_kind, "hostname": hostname, "ip_address": ip_address, "mac_address": mac_address,
        "os_version": os_version, "assigned_user_id": assigned_user_id, "data_class": data_class,
        "holds_patient_data": holds_patient_data, "notes": notes,
    }
    return data, errors, risk_score


@bp.route("/")
@requires("assets", "view")
def index():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    asset_class = request.args.get("class") or ""
    status = request.args.get("status") or ""
    dept = request.args.get("department_id", type=int)
    warranty_days = request.args.get("warranty_days", type=int)
    no_backup = request.args.get("no_backup") == "1"
    where = ["1=1"]
    args = []
    if q:
        like = f"%{q}%"
        where.append("(a.asset_tag LIKE ? OR a.name LIKE ? OR a.serial_no LIKE ? OR a.hostname LIKE ? OR a.model LIKE ?)")
        args += [like, like, like, like, like]
    if asset_class in ASSET_CLASSES:
        where.append("a.asset_class = ?")
        args.append(asset_class)
    if status in STATUSES:
        where.append("a.status = ?")
        args.append(status)
    if dept:
        where.append("a.department_id = ?")
        args.append(dept)
    if warranty_days and warranty_days > 0:
        today = date.today().isoformat()
        end = (date.today() + timedelta(days=warranty_days)).isoformat()
        where.append("a.warranty_end IS NOT NULL AND a.warranty_end >= ? AND a.warranty_end <= ?")
        args += [today, end]
    if no_backup:
        where.append("a.asset_class = 'Medical equipment' AND a.life_support = 1 AND a.backup_asset_id IS NULL AND a.status != 'Disposed'")
    rows = db.execute(f"""SELECT a.*, d.name AS department_name, u.full_name AS custodian_name,
                                 v.name AS vendor_name
                          FROM assets a
                          LEFT JOIN departments d ON d.id = a.department_id
                          LEFT JOIN users u ON u.id = a.custodian_id
                          LEFT JOIN vendors v ON v.id = a.vendor_id
                          WHERE {' AND '.join(where)}
                          ORDER BY a.id DESC LIMIT 500""", args).fetchall()
    counts = {s: db.execute("SELECT COUNT(*) FROM assets WHERE status = ?", (s,)).fetchone()[0] for s in STATUSES}
    return render_template("assets/index.html", rows=rows, q=q, asset_class=asset_class, status=status,
                           dept=dept, warranty_days=warranty_days or "", no_backup=no_backup,
                           classes=ASSET_CLASSES, statuses=STATUSES, counts=counts,
                           departments=db.execute("SELECT id, name FROM departments ORDER BY name").fetchall())


@bp.route("/export.csv")
@requires("assets", "view")
def export_csv():
    db = get_db()
    rows = db.execute("""SELECT a.asset_no, a.asset_tag, a.asset_class, a.name, a.manufacturer, a.model, a.serial_no,
                                d.name AS department, a.location, u.full_name AS custodian, a.status, a.ownership,
                                a.purchase_date, a.cost, v.name AS vendor, a.warranty_end, a.risk_level,
                                a.life_support, a.hostname, a.ip_address, a.data_class, a.holds_patient_data
                         FROM assets a
                         LEFT JOIN departments d ON d.id = a.department_id
                         LEFT JOIN users u ON u.id = a.custodian_id
                         LEFT JOIN vendors v ON v.id = a.vendor_id
                         ORDER BY a.asset_class, a.asset_tag""").fetchall()
    buf = io.StringIO()
    w = csv_writer(buf)
    w.writerow(["Asset no", "Tag", "Class", "Name", "Manufacturer", "Model", "Serial", "Department", "Location",
                "Custodian", "Status", "Ownership", "Purchase date", "Cost", "Vendor", "Warranty end", "Risk level",
                "Life support", "Hostname", "IP", "Data class", "Holds patient data"])
    for r in rows:
        w.writerow([r["asset_no"], r["asset_tag"], r["asset_class"], r["name"], r["manufacturer"], r["model"],
                    r["serial_no"], r["department"], r["location"], r["custodian"], r["status"], r["ownership"],
                    r["purchase_date"], r["cost"], r["vendor"], r["warranty_end"], r["risk_level"],
                    "Yes" if r["life_support"] else "No", r["hostname"], r["ip_address"], r["data_class"],
                    "Yes" if r["holds_patient_data"] else "No"])
    audit("export", "asset", None, f"rows={len(rows)}")
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=assets.csv"})


@bp.route("/new", methods=("GET", "POST"))
@requires("assets", "create")
def new():
    db = get_db()
    if request.method == "POST":
        data, errors, risk_score = _form_data(db, request.form)
        if errors:
            for m in errors:
                flash(m, "error")
            return render_template("assets/form.html", current=data, edit=False, risk_score=risk_score, **_choices(db),
                                   classes=ASSET_CLASSES, ownerships=OWNERSHIPS, it_kinds=IT_KINDS, data_classes=DATA_CLASSES)
        data["asset_no"] = next_no(db, "assets", "asset_no", "AST")
        data["status"] = "Awaiting acceptance"
        data["created_by"] = g.user["id"]
        cols = ", ".join(data.keys())
        marks = ", ".join("?" for _ in data)
        aid = db.execute(f"INSERT INTO assets ({cols}) VALUES ({marks})", list(data.values())).lastrowid
        audit("create", "asset", aid, data["asset_tag"])
        db.commit()
        flash(f"Asset {data['asset_tag']} registered. Acceptance is required before it goes into service.", "success")
        return redirect(url_for("assets.view", aid=aid))
    return render_template("assets/form.html", current={"asset_class": "Medical equipment", "ownership": "Owned", "capitalised": 0, "life_support": 0, "holds_patient_data": 0},
                           edit=False, risk_score=None, **_choices(db), classes=ASSET_CLASSES, ownerships=OWNERSHIPS,
                           it_kinds=IT_KINDS, data_classes=DATA_CLASSES)


@bp.route("/<int:aid>/edit", methods=("GET", "POST"))
@requires("assets", "edit")
def edit(aid):
    db = get_db()
    row = _asset(db, aid)
    if request.method == "POST":
        data, errors, risk_score = _form_data(db, request.form, aid=aid)
        if errors:
            for m in errors:
                flash(m, "error")
            data["id"] = aid
            data["status"] = row["status"]
            data["asset_no"] = row["asset_no"]
            return render_template("assets/form.html", current=data, edit=True, risk_score=risk_score, **_choices(db),
                                   classes=ASSET_CLASSES, ownerships=OWNERSHIPS, it_kinds=IT_KINDS, data_classes=DATA_CLASSES)
        data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        data["updated_by"] = g.user["id"]
        sets = ", ".join(f"{k} = ?" for k in data.keys())
        db.execute(f"UPDATE assets SET {sets} WHERE id = ?", [*data.values(), aid])
        audit("edit", "asset", aid, data["asset_tag"])
        db.commit()
        flash("Asset saved.", "success")
        return redirect(url_for("assets.view", aid=aid))
    current = dict(row)
    risk_score, _ = compute_risk(row["risk_function"], row["risk_physical"], row["risk_maintenance"])
    return render_template("assets/form.html", current=current, edit=True, risk_score=risk_score, **_choices(db),
                           classes=ASSET_CLASSES, ownerships=OWNERSHIPS, it_kinds=IT_KINDS, data_classes=DATA_CLASSES)


@bp.route("/<int:aid>")
@requires("assets", "view")
def view(aid):
    db = get_db()
    row = _asset(db, aid)
    acceptances = db.execute("""SELECT a.*, u.full_name AS inspector_name FROM asset_acceptances a
                                LEFT JOIN users u ON u.id = a.inspected_by
                                WHERE a.asset_id = ? ORDER BY a.inspected_at DESC, a.id DESC""", (aid,)).fetchall()
    moves = db.execute("""SELECT m.*, fd.name AS from_dept, td.name AS to_dept, u.full_name AS by_name
                          FROM asset_moves m
                          LEFT JOIN departments fd ON fd.id = m.from_department_id
                          LEFT JOIN departments td ON td.id = m.to_department_id
                          LEFT JOIN users u ON u.id = m.moved_by
                          WHERE m.asset_id = ? ORDER BY m.moved_at DESC, m.id DESC""", (aid,)).fetchall()
    risk_score, _ = compute_risk(row["risk_function"], row["risk_physical"], row["risk_maintenance"])
    missing_backup = row["asset_class"] == "Medical equipment" and row["life_support"] and not row["backup_asset_id"] and row["status"] != "Disposed"
    departments = db.execute("SELECT id, name FROM departments ORDER BY name").fetchall()
    cover = _contract_cover_rows(db, aid)
    plans = db.execute("""SELECT * FROM asset_pm_plans WHERE asset_id=? ORDER BY active DESC, kind, id DESC""", (aid,)).fetchall()
    open_wos = db.execute("""SELECT * FROM asset_work_orders WHERE asset_id=? ORDER BY id DESC LIMIT 20""", (aid,)).fetchall()
    return render_template("assets/view.html", a=row, acceptances=acceptances, moves=moves, risk_score=risk_score,
                           missing_backup=missing_backup, electrical=ELECTRICAL, departments=departments,
                           cover=cover, plans=plans, open_wos=open_wos, today=date.today().isoformat(),
                           can_accept=acceptable(row), disposal_reasons=DISPOSAL_REASONS,
                           disposal_open=db.execute("SELECT status FROM asset_disposals WHERE asset_id = ? AND status IN ('Requested', 'Approved')",
                                                    (aid,)).fetchone())


@bp.route("/<int:aid>/accept", methods=("POST",))
@requires("assets", "approve")
def accept(aid):
    db = get_db()
    row = _asset(db, aid)
    if not acceptable(row):
        flash("Only an asset awaiting acceptance, or one that failed its acceptance, can be inspected for acceptance.", "error")
        return redirect(url_for("assets.view", aid=aid))
    inspected_at = (request.form.get("inspected_at") or "").strip()
    if not inspected_at:
        inspected_at = datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        # accept datetime-local or date
        if len(inspected_at) == 16:
            datetime.strptime(inspected_at, "%Y-%m-%dT%H:%M")
            inspected_at = inspected_at.replace("T", " ") + ":00"
        elif len(inspected_at) == 10:
            date.fromisoformat(inspected_at)
            inspected_at = inspected_at + " 00:00:00"
        else:
            datetime.strptime(inspected_at, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        flash("Enter a valid inspection date/time.", "error")
        return redirect(url_for("assets.view", aid=aid))
    electrical = request.form.get("electrical_safety") or "N/A"
    if electrical not in ELECTRICAL:
        flash("Choose a valid electrical safety result.", "error")
        return redirect(url_for("assets.view", aid=aid))
    if inspected_at > datetime.now().strftime("%Y-%m-%d %H:%M:%S"):
        flash("The inspection time can't be in the future.", "error")
        return redirect(url_for("assets.view", aid=aid))
    checks = [1 if request.form.get(k) else 0 for k in ACCEPT_CHECKS]
    training = 1 if request.form.get("training_done") else 0
    medical = row["asset_class"] == "Medical equipment"
    result = acceptance_result(medical, checks, electrical, training, request.form.get("result") == "Fail")
    note = _text(request.form, "note", 1000) or None
    if result == "Fail" and not note:
        flash("Write what failed in the note.", "error")
        return redirect(url_for("assets.view", aid=aid))
    db.execute("""INSERT INTO asset_acceptances (asset_id, inspected_at, inspected_by, checklist_physical, checklist_labels,
                  checklist_power, checklist_accessories, electrical_safety, training_done, result, note)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
               (aid, inspected_at, g.user["id"], *checks, electrical, training, result, note))
    new_status = "In service" if result == "Pass" else "Out of service"
    db.execute("""UPDATE assets SET status = ?, last_acceptance_at = ?, last_acceptance_result = ?,
                  last_electrical_safety_at = CASE WHEN ? IN ('Pass','Fail') THEN ? ELSE last_electrical_safety_at END,
                  updated_at = datetime('now','localtime'), updated_by = ?
                  WHERE id = ?""",
               (new_status, inspected_at, result, electrical, inspected_at[:10], g.user["id"], aid))
    audit("accept", "asset", aid, f"result={result} status={new_status}")
    db.commit()
    if result == "Pass":
        flash("Acceptance passed. The asset is now in service.", "success")
    else:
        flash("Acceptance failed. The asset remains out of service.", "warning")
    return redirect(url_for("assets.view", aid=aid))


@bp.route("/<int:aid>/move", methods=("POST",))
@requires("assets", "edit")
def move(aid):
    db = get_db()
    row = _asset(db, aid)
    to_department_id = request.form.get("to_department_id", type=int)
    to_location = _text(request.form, "to_location", 160) or None
    reason = _text(request.form, "reason", 300) or None
    if not to_department_id and not to_location:
        flash("Choose a destination department or location.", "error")
        return redirect(url_for("assets.view", aid=aid))
    if to_department_id and not db.execute("SELECT 1 FROM departments WHERE id = ?", (to_department_id,)).fetchone():
        flash("Choose a valid department.", "error")
        return redirect(url_for("assets.view", aid=aid))
    if to_department_id == row["department_id"] and (to_location or "") == (row["location"] or ""):
        flash("The asset is already at that department and location.", "error")
        return redirect(url_for("assets.view", aid=aid))
    db.execute("""INSERT INTO asset_moves (asset_id, from_department_id, to_department_id, from_location, to_location, reason, moved_by)
                  VALUES (?, ?, ?, ?, ?, ?, ?)""",
               (aid, row["department_id"], to_department_id, row["location"], to_location, reason, g.user["id"]))
    db.execute("""UPDATE assets SET department_id = ?, location = ?, updated_at = datetime('now','localtime'), updated_by = ?
                  WHERE id = ?""", (to_department_id, to_location, g.user["id"], aid))
    audit("move", "asset", aid, f"to_dept={to_department_id} to={to_location or ''}")
    db.commit()
    flash("Asset moved.", "success")
    return redirect(url_for("assets.view", aid=aid))


@bp.route("/<int:aid>/tag")
@requires("assets", "print")
def tag(aid):
    db = get_db()
    row = _asset(db, aid)
    svg = code128_svg(row["asset_tag"], height=50, module=1.2, label=True)
    audit("print", "asset_tag", aid, row["asset_tag"])
    db.commit()
    return render_template("assets/tag.html", a=row, barcode=svg)


def seed_assets(db):
    """Service-desk SLA rows; and OpenCode's draft `asset_wo_parts` pointed at a table that doesn't exist (inv_items):
    rebuild it, while still empty, to point at the Item Master (drug_items)."""
    from .helpdesk import seed_helpdesk
    seed_helpdesk(db)
    sql = (db.execute("SELECT sql FROM sqlite_master WHERE name = 'asset_wo_parts'").fetchone() or [""])[0] or ""
    if "inv_items" in sql and not db.execute("SELECT 1 FROM asset_wo_parts").fetchone():
        db.execute("DROP TABLE asset_wo_parts")
        db.execute("""CREATE TABLE asset_wo_parts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, work_order_id INTEGER NOT NULL REFERENCES asset_work_orders(id),
            item_id INTEGER NOT NULL REFERENCES drug_items(id), batch_id INTEGER REFERENCES stock_batches(id),
            qty REAL NOT NULL, cost REAL NOT NULL DEFAULT 0,
            issued_at TEXT NOT NULL DEFAULT (datetime('now','localtime')), issued_by INTEGER REFERENCES users(id))""")
        db.execute("CREATE INDEX IF NOT EXISTS ix_asset_wo_parts_wo ON asset_wo_parts(work_order_id)")


FILE_KINDS = {"pdf", "jpg", "jpeg", "png", "webp"}


def _save_upload(prefix, kinds=FILE_KINDS, field="file"):
    """(stored name or None, problem or None) for an optional upload, checked by content (uploads.check)."""
    import os
    import secrets
    from flask import current_app
    from .uploads import check
    up = request.files.get(field)
    if not up or not up.filename:
        return None, None
    ext, why = check(up, kinds)
    if why:
        return None, why
    name = f"{prefix}-{secrets.token_hex(8)}.{ext}"
    up.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
    return name, None


# ---------------- BIT-2 Warranty / AMC / service contracts ----------------

CONTRACT_KINDS = ("Warranty", "AMC", "CMC", "Lease", "Software support")
CONTRACT_STATUSES = ("Draft", "Active", "Terminated")


def _contract(db, cid):
    row = db.execute("""SELECT c.*, v.name AS vendor_name, u.full_name AS approved_by_name, cb.full_name AS created_by_name
                        FROM asset_contracts c
                        JOIN vendors v ON v.id = c.vendor_id
                        LEFT JOIN users u ON u.id = c.approved_by
                        LEFT JOIN users cb ON cb.id = c.created_by
                        WHERE c.id = ?""", (cid,)).fetchone()
    if row is None:
        abort(404)
    return row


def _contract_form(form, errors):
    data = {
        "vendor_id": form.get("vendor_id", type=int),
        "kind": (form.get("kind") or "").strip(),
        "start_date": (form.get("start_date") or "").strip(),
        "end_date": (form.get("end_date") or "").strip(),
        "annual_cost": _money(form, "annual_cost", "Annual cost", errors),
        "payment_terms": _text(form, "payment_terms", 200) or None,
        "coverage_text": _text(form, "coverage_text", 1000) or None,
        "pm_visits_per_year": _int(form, "pm_visits_per_year", "PM visits per year", errors, 0, 365),
        "response_hours": _money(form, "response_hours", "Response hours", errors),
        "resolution_hours": _money(form, "resolution_hours", "Resolution hours", errors),
        "uptime_pct": _money(form, "uptime_pct", "Uptime %", errors),
    }
    if not data["vendor_id"]:
        errors.append("Choose a vendor.")
    if data["kind"] not in CONTRACT_KINDS:
        errors.append("Choose a contract kind.")
    for label, key in (("Start date", "start_date"), ("End date", "end_date")):
        v = data[key]
        if not v:
            errors.append(f"{label} is required.")
        else:
            try:
                date.fromisoformat(v)
            except ValueError:
                errors.append(f"Enter a valid {label.lower()}.")
    if data["start_date"] and data["end_date"]:
        try:
            if date.fromisoformat(data["end_date"]) <= date.fromisoformat(data["start_date"]):
                errors.append("End date must be after start date.")
        except ValueError:
            pass
    if data["uptime_pct"] is not None and not (0 <= data["uptime_pct"] <= 100):
        errors.append("Uptime % must be between 0 and 100.")
    return data


def _contract_cover_rows(db, asset_id, on_date=None):
    on_date = on_date or date.today().isoformat()
    return db.execute("""SELECT c.*, v.name AS vendor_name
                         FROM asset_contract_items ci
                         JOIN asset_contracts c ON c.id = ci.contract_id
                         JOIN vendors v ON v.id = c.vendor_id
                         WHERE ci.asset_id = ? AND c.status = 'Active' AND c.start_date <= ? AND c.end_date >= ?
                         ORDER BY c.kind""", (asset_id, on_date, on_date)).fetchall()


def _overlapping_contract(db, asset_id, kind, start_date, end_date, exclude_contract_id=None):
    return db.execute("""SELECT c.id, c.contract_no FROM asset_contract_items ci
                         JOIN asset_contracts c ON c.id = ci.contract_id
                         WHERE ci.asset_id = ? AND c.kind = ? AND c.status != 'Terminated'
                           AND c.id != ? AND NOT (c.end_date < ? OR c.start_date > ?)""",
                      (asset_id, kind, exclude_contract_id or -1, start_date, end_date)).fetchone()


@bp.route("/contracts")
@requires("asset_contracts", "view")
def contracts():
    db = get_db()
    kind = request.args.get("kind") or ""
    status = request.args.get("status") or ""
    ending = request.args.get("ending", type=int)
    where = ["1=1"]
    args = []
    if kind in CONTRACT_KINDS:
        where.append("c.kind = ?"); args.append(kind)
    if status in ("Draft", "Active", "Terminated", "Expired"):
        if status == "Expired":
            where.append("c.status = 'Active' AND c.end_date < ?"); args.append(date.today().isoformat())
        else:
            where.append("c.status = ?"); args.append(status)
    if ending in (30, 60, 90):
        today = date.today().isoformat()
        upto = (date.today() + timedelta(days=ending)).isoformat()
        where.append("c.status = 'Active' AND c.end_date >= ? AND c.end_date <= ?"); args += [today, upto]
    rows = db.execute(f"""SELECT c.*, v.name AS vendor_name,
                                 (SELECT COUNT(*) FROM asset_contract_items ci WHERE ci.contract_id = c.id) AS item_count
                          FROM asset_contracts c JOIN vendors v ON v.id = c.vendor_id
                          WHERE {' AND '.join(where)} ORDER BY c.end_date, c.id DESC""", args).fetchall()
    return render_template("assets/contracts.html", rows=rows, kind=kind, status=status, ending=ending or "",
                           kinds=CONTRACT_KINDS, today=date.today().isoformat())


@bp.route("/contracts/new", methods=("GET", "POST"))
@requires("asset_contracts", "create")
def contract_new():
    db = get_db()
    if request.method == "POST":
        errors = []
        data = _contract_form(request.form, errors)
        if not data["vendor_id"] or not db.execute("SELECT 1 FROM vendors WHERE id = ?", (data["vendor_id"],)).fetchone():
            if "Choose a vendor." not in errors:
                errors.append("Choose a vendor.")
        if errors:
            for m in errors: flash(m, "error")
            return render_template("assets/contract_form.html", current=data, edit=False, kinds=CONTRACT_KINDS,
                                   vendors=db.execute("SELECT id, code, name FROM vendors WHERE active=1 ORDER BY name").fetchall())
        data["contract_no"] = next_no(db, "asset_contracts", "contract_no", "CTR")
        data["created_by"] = g.user["id"]
        cols = ", ".join(data.keys()); marks = ", ".join("?" for _ in data)
        cid = db.execute(f"INSERT INTO asset_contracts ({cols}) VALUES ({marks})", list(data.values())).lastrowid
        audit("create", "asset_contract", cid, data["contract_no"])
        db.commit()
        flash(f"Contract {data['contract_no']} created (Draft).", "success")
        return redirect(url_for("assets.contract_view", cid=cid))
    return render_template("assets/contract_form.html", current={"kind": "Warranty"}, edit=False, kinds=CONTRACT_KINDS,
                           vendors=db.execute("SELECT id, code, name FROM vendors WHERE active=1 ORDER BY name").fetchall())


@bp.route("/contracts/<int:cid>")
@requires("asset_contracts", "view")
def contract_view(cid):
    db = get_db()
    row = _contract(db, cid)
    items = db.execute("""SELECT ci.id, ci.asset_id, a.asset_tag, a.name, a.asset_class, a.status, a.life_support
                          FROM asset_contract_items ci JOIN assets a ON a.id = ci.asset_id
                          WHERE ci.contract_id = ? ORDER BY a.asset_tag""", (cid,)).fetchall()
    visits = db.execute("""SELECT v.*, a.asset_tag, w.wo_no FROM asset_vendor_visits v
                           LEFT JOIN assets a ON a.id = v.asset_id
                           LEFT JOIN asset_work_orders w ON w.id = v.work_order_id
                           WHERE v.contract_id = ? ORDER BY v.visit_date DESC, v.id DESC""", (cid,)).fetchall()
    available_assets = db.execute("SELECT id, asset_tag, name, asset_class FROM assets WHERE status != 'Disposed' ORDER BY asset_tag").fetchall()
    expired = row["status"] == "Active" and (row["end_date"] or "") < date.today().isoformat()
    due_days = None
    if row["status"] == "Active" and row["end_date"]:
        try: due_days = (date.fromisoformat(row["end_date"]) - date.today()).days
        except ValueError: pass
    pm_done = db.execute("SELECT COUNT(*) FROM asset_vendor_visits WHERE contract_id = ?", (cid,)).fetchone()[0]
    return render_template("assets/contract_view.html", c=row, items=items, visits=visits, available_assets=available_assets,
                           expired=expired, due_days=due_days, pm_done=pm_done, today=date.today().isoformat())


@bp.route("/contracts/<int:cid>/edit", methods=("GET", "POST"))
@requires("asset_contracts", "edit")
def contract_edit(cid):
    db = get_db()
    row = _contract(db, cid)
    if row["status"] != "Draft":
        flash("Only draft contracts can be edited.", "error")
        return redirect(url_for("assets.contract_view", cid=cid))
    if request.method == "POST":
        errors = []
        data = _contract_form(request.form, errors)
        if errors:
            for m in errors: flash(m, "error")
            data["id"] = cid; data["contract_no"] = row["contract_no"]; data["status"] = row["status"]
            return render_template("assets/contract_form.html", current=data, edit=True, kinds=CONTRACT_KINDS,
                                   vendors=db.execute("SELECT id, code, name FROM vendors WHERE active=1 ORDER BY name").fetchall())
        data["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S"); data["updated_by"] = g.user["id"]
        sets = ", ".join(f"{k}=?" for k in data)
        db.execute(f"UPDATE asset_contracts SET {sets} WHERE id=?", [*data.values(), cid])
        audit("edit", "asset_contract", cid)
        db.commit()
        flash("Contract saved.", "success")
        return redirect(url_for("assets.contract_view", cid=cid))
    return render_template("assets/contract_form.html", current=dict(row), edit=True, kinds=CONTRACT_KINDS,
                           vendors=db.execute("SELECT id, code, name FROM vendors WHERE active=1 ORDER BY name").fetchall())


@bp.route("/contracts/<int:cid>/approve", methods=("POST",))
@requires("asset_contracts", "approve")
def contract_approve(cid):
    db = get_db()
    row = _contract(db, cid)
    if row["status"] != "Draft":
        flash("Only draft contracts can be approved.", "error")
        return redirect(url_for("assets.contract_view", cid=cid))
    if row["created_by"] == g.user["id"]:
        flash("The contract creator cannot approve it.", "error")
        return redirect(url_for("assets.contract_view", cid=cid))
    db.execute("UPDATE asset_contracts SET status='Active', approved_by=?, approved_at=datetime('now','localtime'), updated_at=datetime('now','localtime'), updated_by=? WHERE id=?",
               (g.user["id"], g.user["id"], cid))
    audit("approve", "asset_contract", cid)
    db.commit(); flash("Contract approved and active.", "success")
    return redirect(url_for("assets.contract_view", cid=cid))


@bp.route("/contracts/<int:cid>/terminate", methods=("POST",))
@requires("asset_contracts", "approve")
def contract_terminate(cid):
    db = get_db()
    row = _contract(db, cid)
    if row["status"] == "Terminated":
        flash("The contract is already terminated.", "error"); return redirect(url_for("assets.contract_view", cid=cid))
    reason = _text(request.form, "terminated_reason", 300)
    if not reason:
        flash("Termination reason is required.", "error"); return redirect(url_for("assets.contract_view", cid=cid))
    db.execute("UPDATE asset_contracts SET status='Terminated', terminated_reason=?, updated_at=datetime('now','localtime'), updated_by=? WHERE id=?",
               (reason, g.user["id"], cid))
    audit("terminate", "asset_contract", cid, reason)
    db.commit(); flash("Contract terminated.", "warning")
    return redirect(url_for("assets.contract_view", cid=cid))


@bp.route("/contracts/<int:cid>/add-asset", methods=("POST",))
@requires("asset_contracts", "edit")
def contract_add_asset(cid):
    db = get_db()
    row = _contract(db, cid)
    asset_id = request.form.get("asset_id", type=int)
    asset = db.execute("SELECT id, asset_tag FROM assets WHERE id=?", (asset_id,)).fetchone() if asset_id else None
    if not asset:
        flash("Choose a valid asset.", "error"); return redirect(url_for("assets.contract_view", cid=cid))
    if db.execute("SELECT 1 FROM asset_contract_items WHERE contract_id=? AND asset_id=?", (cid, asset_id)).fetchone():
        flash("Asset is already on this contract.", "error"); return redirect(url_for("assets.contract_view", cid=cid))
    overlap = _overlapping_contract(db, asset_id, row["kind"], row["start_date"], row["end_date"], exclude_contract_id=cid)
    if overlap:
        flash(f"Asset already has an overlapping {row['kind']} contract ({overlap['contract_no']}).", "error")
        return redirect(url_for("assets.contract_view", cid=cid))
    db.execute("INSERT INTO asset_contract_items (contract_id, asset_id) VALUES (?, ?)", (cid, asset_id))
    audit("edit", "asset_contract", cid, f"add asset {asset['asset_tag']}")
    db.commit(); flash("Asset added to contract.", "success")
    return redirect(url_for("assets.contract_view", cid=cid))


@bp.route("/contracts/<int:cid>/remove-asset/<int:item_id>", methods=("POST",))
@requires("asset_contracts", "edit")
def contract_remove_asset(cid, item_id):
    db = get_db()
    _contract(db, cid)
    db.execute("DELETE FROM asset_contract_items WHERE id=? AND contract_id=?", (item_id, cid))
    audit("edit", "asset_contract", cid, f"remove item {item_id}")
    db.commit(); flash("Asset removed from contract.", "success")
    return redirect(url_for("assets.contract_view", cid=cid))


@bp.route("/contracts/<int:cid>/visit", methods=("POST",))
@requires("asset_contracts", "edit")
def contract_visit(cid):
    db = get_db()
    row = _contract(db, cid)
    visit_date = (request.form.get("visit_date") or "").strip()
    engineer = _text(request.form, "engineer_name", 120) or None
    note = _text(request.form, "report_note", 1000) or None
    asset_id = request.form.get("asset_id", type=int)
    work_order_id = request.form.get("work_order_id", type=int)
    errors = []
    if not visit_date:
        errors.append("Visit date is required.")
    else:
        try: date.fromisoformat(visit_date)
        except ValueError: errors.append("Enter a valid visit date.")
    if asset_id and not db.execute("SELECT 1 FROM assets WHERE id=?", (asset_id,)).fetchone():
        errors.append("Choose a valid asset.")
    if work_order_id and not db.execute("SELECT 1 FROM asset_work_orders WHERE id=?", (work_order_id,)).fetchone():
        errors.append("Choose a valid work order.")
    if row["status"] != "Active":
        errors.append("Vendor visits are recorded only on an active contract.")
    report_file = None
    if not errors:
        report_file, why = _save_upload("visit", field="report_file")
        if why:
            errors.append(why)
    if errors:
        for m in errors: flash(m, "error")
        return redirect(url_for("assets.contract_view", cid=cid))
    db.execute("""INSERT INTO asset_vendor_visits (contract_id, asset_id, work_order_id, visit_date, engineer_name, report_note, report_file, created_by)
                  VALUES (?,?,?,?,?,?,?,?)""", (cid, asset_id, work_order_id, visit_date, engineer, note, report_file, g.user["id"]))
    audit("create", "asset_vendor_visit", cid, visit_date)
    db.commit(); flash("Vendor visit recorded.", "success")
    return redirect(url_for("assets.contract_view", cid=cid))


@bp.route("/contracts/visit/<int:vid>/file")
@requires("asset_contracts", "view")
def visit_file(vid):
    v = get_db().execute("SELECT report_file FROM asset_vendor_visits WHERE id = ?", (vid,)).fetchone()
    if not v or not v["report_file"]:
        abort(404)
    from .uploads import send
    return send(v["report_file"], FILE_KINDS)


from . import assets_pm  # noqa: E402,F401  BIT-3 / BIT-6 / BIT-7 routes on this blueprint
