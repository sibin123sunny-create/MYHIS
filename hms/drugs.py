"""Drug masters and prescribing from them.

- **Generic Master** – the generic (active ingredient), e.g. Paracetamol, with its drug class.
- **Recommended Dose** – the strengths and dosage forms a generic is prescribed in, e.g.
  Paracetamol 500 MG Tablet, 650 MG Tablet, 1000 MG IV Infusion, each with default route, dose,
  frequency and duration that are filled in when the doctor picks it.
- **Item Master** – the brands available for a recommended dose, e.g. Adol 500 Tablet and
  Dolo 500 Tablet for Paracetamol 500 MG Tablet, with manufacturer, pack and unit price.

In the EMR the doctor searches a generic (or a brand name), picks the recommended dose and,
optionally, a brand. Dosage forms are a dropdown list in Settings → Dropdown lists. Nothing is
deleted: inactive entries are no longer offered, and prescriptions keep the text they were saved with."""
import calendar
from datetime import date
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .errors import json_endpoint
from .auth import login_required
from .db import audit, get_db
from .inventory import ITEM_TYPES, UOMS, num, tax_groups
from .modules import PICKER_MENUS, require, requires

bp = Blueprint("drugs", __name__, url_prefix="/master/drugs")
emr_bp = Blueprint("drugsearch", __name__, url_prefix="/emr/drugs")
CODE_RE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,19}")
BARCODE_RE = re.compile(r"[A-Z0-9._/+()-]{3,80}")
_GS1_B_GTIN = re.compile(r"\(01\)(\d{14})")
_GS1_R_GTIN = re.compile(r"^01(\d{14})(?=(?:17\d{6}|10[^\x1d]{1,20}|21[^\x1d]{1,20}|\x1d|$))")
_GS1_B_EXP = re.compile(r"\(17\)(\d{6})")
_GS1_R_EXP = re.compile(r"(?:^01\d{14}|\x1d)17(\d{6})")
_GS1_B_LOT = re.compile(r"\(10\)([^(]+)")
_GS1_R_LOT = re.compile(r"(?:^01\d{14}(?:17\d{6})?|\x1d)10([^\x1d]+)")
_GS1_B_SER = re.compile(r"\(21\)([^(]+)")
_GS1_R_SER = re.compile(r"(?:^01\d{14}(?:17\d{6})?|\x1d)21([^\x1d]+)")
PAGE = 50


def _gs1_expiry(yymmdd):
    try:
        yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:6])
        year = 2000 + yy
        if dd == 0:
            dd = calendar.monthrange(year, mm)[1]
        return date(year, mm, dd).isoformat()
    except ValueError:
        return None


def parse_barcode(raw):
    """Parse a medicine barcode or GS1 DataMatrix/128 string into lookup keys and metadata."""
    cleaned = "".join(ch for ch in (raw or "").strip() if ch == "\x1d" or ord(ch) >= 32).upper()
    if not cleaned:
        return None
    no_gs = cleaned.replace("\x1d", "")
    m_gtin = _GS1_B_GTIN.search(no_gs) or _GS1_R_GTIN.search(cleaned)
    gtin = m_gtin.group(1) if m_gtin else None
    m_exp = _GS1_B_EXP.search(no_gs) or _GS1_R_EXP.search(cleaned)
    expiry = _gs1_expiry(m_exp.group(1)) if m_exp else None
    m_lot = _GS1_B_LOT.search(no_gs) or _GS1_R_LOT.search(cleaned)
    lot = m_lot.group(1).strip()[:40] if m_lot else None
    m_ser = _GS1_B_SER.search(no_gs) or _GS1_R_SER.search(cleaned)
    serial = m_ser.group(1).strip()[:40] if m_ser else None
    code = (gtin or no_gs)[:80]
    variants = [code]
    if code.isdigit() and len(code) == 14 and code.startswith("0"):
        variants.append(code[1:])
    elif code.isdigit() and len(code) == 13:
        variants.append("0" + code)
    return {"raw": no_gs[:120], "code": code, "gtin": gtin, "lot": lot, "expiry": expiry, "serial": serial,
            "variants": variants}

# generic, class, [(strength, form, route, dose, frequency, duration, [(brand, manufacturer, pack, price)])]
SEED = [
    ("Paracetamol", "Analgesic / antipyretic", [
        ("500 MG", "Tablet", "Oral", "1 tablet", "TDS (three times daily)", "3 days",
         [("Adol 500 Tablet", "Julphar", "Strip of 10", 1.0), ("Dolo 500 Tablet", "Micro Labs", "Strip of 15", 0.8)]),
        ("650 MG", "Tablet", "Oral", "1 tablet", "TDS (three times daily)", "3 days",
         [("Dolo 650 Tablet", "Micro Labs", "Strip of 15", 2.0), ("Calpol 650 Tablet", "GSK", "Strip of 15", 2.0)]),
        ("1000 MG", "IV Infusion", "IV", "1000 MG over 15 min", "QID (four times daily)", "1 day",
         [("Perfalgan 1 g/100 mL Infusion", "Bristol-Myers Squibb", "Vial 100 mL", 120.0)]),
        ("120 MG/5 ML", "Syrup", "Oral", "5 ML", "TDS (three times daily)", "3 days",
         [("Calpol Syrup", "GSK", "Bottle 60 mL", 45.0), ("Adol Syrup", "Julphar", "Bottle 100 mL", 50.0)]),
    ]),
    ("Ibuprofen", "NSAID", [
        ("400 MG", "Tablet", "Oral", "1 tablet", "TDS (three times daily)", "3 days",
         [("Brufen 400 Tablet", "Abbott", "Strip of 10", 1.5)]),
    ]),
    ("Amoxicillin", "Antibiotic (penicillin)", [
        ("500 MG", "Capsule", "Oral", "1 capsule", "TDS (three times daily)", "5 days",
         [("Mox 500 Capsule", "Sun Pharma", "Strip of 10", 7.0), ("Novamox 500 Capsule", "Cipla", "Strip of 10", 7.5)]),
    ]),
    ("Amoxicillin + Clavulanic Acid", "Antibiotic (penicillin + beta-lactamase inhibitor)", [
        ("625 MG", "Tablet", "Oral", "1 tablet", "BD (twice daily)", "5 days",
         [("Augmentin 625 Tablet", "GSK", "Strip of 10", 22.0), ("Clavam 625 Tablet", "Alkem", "Strip of 10", 20.0)]),
    ]),
    ("Azithromycin", "Antibiotic (macrolide)", [
        ("500 MG", "Tablet", "Oral", "1 tablet", "OD (once daily)", "3 days",
         [("Azithral 500 Tablet", "Alembic", "Strip of 3", 25.0), ("Zithromax 500 Tablet", "Pfizer", "Strip of 3", 40.0)]),
    ]),
    ("Pantoprazole", "Proton pump inhibitor", [
        ("40 MG", "Tablet", "Oral", "1 tablet", "OD (once daily)", "14 days",
         [("Pantocid 40 Tablet", "Sun Pharma", "Strip of 15", 9.0), ("Pan 40 Tablet", "Alkem", "Strip of 15", 8.5)]),
        ("40 MG", "Injection", "IV", "40 MG", "OD (once daily)", "3 days",
         [("Pantocid IV 40 Injection", "Sun Pharma", "Vial", 55.0)]),
    ]),
    ("Ondansetron", "Antiemetic", [
        ("4 MG", "Tablet", "Oral", "1 tablet", "SOS (as needed)", "2 days",
         [("Emeset 4 Tablet", "Cipla", "Strip of 10", 5.0), ("Zofran 4 Tablet", "Novartis", "Strip of 10", 9.0)]),
        ("4 MG/2 ML", "Injection", "IV", "4 MG", "Stat (once now)", "",
         [("Emeset 4 mg/2 mL Injection", "Cipla", "Ampoule", 15.0)]),
    ]),
    ("Cetirizine", "Antihistamine", [
        ("10 MG", "Tablet", "Oral", "1 tablet", "HS (at bedtime)", "5 days",
         [("Zyrtec 10 Tablet", "UCB", "Strip of 10", 4.0), ("Cetzine 10 Tablet", "Dr. Reddy's", "Strip of 10", 2.0)]),
    ]),
    ("Metformin", "Antidiabetic (biguanide)", [
        ("500 MG", "Tablet", "Oral", "1 tablet", "BD (twice daily)", "30 days",
         [("Glycomet 500 Tablet", "USV", "Strip of 20", 1.5), ("Glucophage 500 Tablet", "Merck", "Strip of 20", 2.5)]),
    ]),
    ("Amlodipine", "Calcium channel blocker", [
        ("5 MG", "Tablet", "Oral", "1 tablet", "OD (once daily)", "30 days",
         [("Amlong 5 Tablet", "Micro Labs", "Strip of 15", 2.5), ("Norvasc 5 Tablet", "Pfizer", "Strip of 10", 6.0)]),
    ]),
    ("Salbutamol", "Bronchodilator (beta-2 agonist)", [
        ("100 MCG", "Inhaler", "Inhalation", "2 puffs", "SOS (as needed)", "",
         [("Ventolin Inhaler", "GSK", "200 doses", 150.0), ("Asthalin Inhaler", "Cipla", "200 doses", 120.0)]),
    ]),
]


def seed_drugs(db):
    if db.execute("SELECT 1 FROM drug_generics LIMIT 1").fetchone() is not None:
        return
    n = 0
    for name, cls, doses in SEED:
        gid = db.execute("INSERT INTO drug_generics (name, drug_class) VALUES (?, ?)", (name, cls)).lastrowid
        for i, (strength, form, route, dose, freq, dur, brands) in enumerate(doses, 1):
            did = db.execute("""INSERT INTO drug_doses (generic_id, strength, dosage_form, route, default_dose,
                                default_frequency, default_duration, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                             (gid, strength, form, route, dose, freq, dur or None, i * 10)).lastrowid
            for brand, mfr, pack, price in brands:
                n += 1
                db.execute("""INSERT INTO drug_items (dose_id, code, brand_name, manufacturer, pack, price)
                              VALUES (?, ?, ?, ?, ?, ?)""", (did, f"D{n:04d}", brand, mfr, pack, price))


def dose_label(generic, strength, form):
    return f"{generic} {strength} {form}"


DOSE_SQL = """SELECT d.*, g.name AS generic, g.active AS generic_active,
                     g.name || ' ' || d.strength || ' ' || d.dosage_form AS label,
                     (SELECT COUNT(*) FROM drug_items i WHERE i.dose_id = d.id) AS item_count
              FROM drug_doses d JOIN drug_generics g ON g.id = d.generic_id"""
# Medicines join their recommended dose; other item types (consumables, implants, …) have none.
ITEM_SQL = """SELECT i.*, d.generic_id, g.name AS generic, g.name || ' ' || d.strength || ' ' || d.dosage_form AS dose_label,
                     t.name AS tax_name
              FROM drug_items i LEFT JOIN drug_doses d ON d.id = i.dose_id LEFT JOIN drug_generics g ON g.id = d.generic_id
              LEFT JOIN tax_groups t ON t.id = i.tax_group_id"""


def _flash_all(errors):
    for e in errors:
        flash(e, "error")
    return bool(errors)


def generics_list(db):
    return db.execute("SELECT * FROM drug_generics ORDER BY active DESC, name").fetchall()


def doses_list(db, generic_id=None):
    where, params = ("WHERE d.generic_id = ?", [generic_id]) if generic_id else ("", [])
    return db.execute(f"{DOSE_SQL} {where} ORDER BY g.name, d.sort_order, d.id", params).fetchall()


# ---------------- Generic Master ----------------

@bp.route("/generics", methods=("GET", "POST"))
@bp.route("/generics/<int:gid>", methods=("GET", "POST"))
@login_required
def generics(gid=None):
    db = get_db()
    current = None
    if gid is not None:
        current = db.execute("SELECT * FROM drug_generics WHERE id = ?", (gid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("drug_generics", "edit" if gid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:100], "code": f.get("code", "").strip().upper()[:20] or None,
             "drug_class": f.get("drug_class", "").strip()[:100] or None, "active": 1 if f.get("active") else 0,
             "high_alert": 1 if f.get("high_alert") else 0, "lasa": 1 if f.get("lasa") else 0,
             "controlled": f.get("controlled") if f.get("controlled") in ("Narcotic", "Psychotropic", "Controlled") else None,
             "restricted_amr": 1 if f.get("restricted_amr") else 0}
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM drug_generics WHERE name = ? AND id != ?", (d["name"], gid or -1)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if _flash_all(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            if gid:
                db.execute("""UPDATE drug_generics SET name = ?, code = ?, drug_class = ?, active = ?, high_alert = ?, lasa = ?,
                              controlled = ?, restricted_amr = ? WHERE id = ?""", (*d.values(), gid))
                audit("update", "drug_generic", gid)
            else:
                gid = db.execute("""INSERT INTO drug_generics (name, code, drug_class, active, high_alert, lasa, controlled,
                                    restricted_amr) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", tuple(d.values())).lastrowid
                audit("create", "drug_generic", gid)
            db.commit()
            flash(f"Generic {d['name']} saved.", "success")
            return redirect(url_for("drugs.generics", q=request.args.get("q") or None))
    q = request.args.get("q", "").strip()
    rows = db.execute("""SELECT g.*, (SELECT COUNT(*) FROM drug_doses d WHERE d.generic_id = g.id) AS dose_count,
                                (SELECT COUNT(*) FROM drug_items i JOIN drug_doses d ON d.id = i.dose_id
                                 WHERE d.generic_id = g.id) AS item_count
                         FROM drug_generics g WHERE g.name LIKE ? OR g.drug_class LIKE ?
                         ORDER BY g.active DESC, g.name""", (f"%{q}%", f"%{q}%")).fetchall()
    return render_template("master/drug_generics.html", rows=rows, current=current or {"active": 1}, gid=gid, q=q)


# ---------------- Recommended Dose ----------------

@bp.route("/doses", methods=("GET", "POST"))
@bp.route("/doses/<int:did>", methods=("GET", "POST"))
@login_required
def doses(did=None):
    from .fields import lookups
    db = get_db()
    lk = lookups()
    current = None
    if did is not None:
        current = db.execute("SELECT * FROM drug_doses WHERE id = ?", (did,)).fetchone()
        if current is None:
            abort(404)
    gen_filter = request.args.get("generic_id", type=int)
    if request.method == "POST":
        require("drug_doses", "edit" if did else "create")
        f = request.form
        d = {"generic_id": f.get("generic_id", type=int),
             "strength": " ".join(f.get("strength", "").upper().split())[:40],
             "dosage_form": f.get("dosage_form", ""), "route": f.get("route") or None,
             "default_dose": f.get("default_dose", "").strip()[:60] or None,
             "default_frequency": f.get("default_frequency") or None,
             "default_duration": f.get("default_duration", "").strip()[:60] or None,
             "sort_order": f.get("sort_order", type=int) or 0, "active": 1 if f.get("active") else 0}
        errors = []
        if not d["generic_id"] or not db.execute("SELECT 1 FROM drug_generics WHERE id = ?", (d["generic_id"],)).fetchone():
            errors.append("Choose the generic.")
        if not d["strength"]:
            errors.append("Strength is required (e.g. 500 MG).")
        if d["dosage_form"] not in lk["dosage_form"] and not (current and d["dosage_form"] == current["dosage_form"]):
            errors.append("Choose the dosage form.")
        if d["route"] and d["route"] not in lk["med_route"] and not (current and d["route"] == current["route"]):
            errors.append("Choose a valid route.")
        if d["default_frequency"] and d["default_frequency"] not in lk["med_frequency"] and not (current and d["default_frequency"] == current["default_frequency"]):
            errors.append("Choose a valid frequency.")
        if not errors and db.execute("""SELECT 1 FROM drug_doses WHERE generic_id = ? AND strength = ? AND dosage_form = ?
                                        AND id != ?""", (d["generic_id"], d["strength"], d["dosage_form"],
                                                         did or -1)).fetchone():
            errors.append("This generic already has this strength and dosage form.")
        if did and current["generic_id"] != d["generic_id"] and db.execute(
                "SELECT 1 FROM drug_items WHERE dose_id = ?", (did,)).fetchone():
            errors.append("Brands are linked to this dose: it can't move to another generic.")
        if _flash_all(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            if did:
                db.execute(f"UPDATE drug_doses SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), did])
                audit("update", "drug_dose", did)
            else:
                did = db.execute(f"INSERT INTO drug_doses ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "drug_dose", did)
            db.commit()
            g_name = db.execute("SELECT name FROM drug_generics WHERE id = ?", (d["generic_id"],)).fetchone()[0]
            flash(f"{dose_label(g_name, d['strength'], d['dosage_form'])} saved.", "success")
            return redirect(url_for("drugs.doses", generic_id=gen_filter or None))
    if current is None:
        current = {"active": 1, "generic_id": gen_filter, "sort_order": 10}
    return render_template("master/drug_doses.html", rows=doses_list(db, gen_filter), current=current, did=did,
                           gen_filter=gen_filter, generics=generics_list(db), forms=lk["dosage_form"],
                           routes=lk["med_route"], frequencies=lk["med_frequency"])


@bp.route("/doses/<int:did>/locations", methods=("GET", "POST"))
@requires("drug_doses", "view")
def dose_locations(did):
    """What is filled in for this dose at chosen locations (stage SM-2). The dose stays one record: brands, stock and charts hang on it."""
    from . import site_masters
    from .fields import lookups
    from .i18n import tr
    db = get_db()
    d = db.execute(f"{DOSE_SQL} WHERE d.id = ?", (did,)).fetchone()
    if d is None:
        abort(404)
    lk = lookups()

    def read(f):
        v = {"route": f.get("route") or None, "dose": f.get("dose", "").strip()[:60] or None, "frequency": f.get("frequency") or None,
             "duration": f.get("duration", "").strip()[:60] or None}
        errors = []
        if v["route"] and v["route"] not in lk["med_route"]:
            errors.append("Choose a valid route.")
        if v["frequency"] and v["frequency"] not in lk["med_frequency"]:
            errors.append("Choose a valid frequency.")
        return v, errors
    common = {"route": d["route"], "dose": d["default_dose"], "frequency": d["default_frequency"], "duration": d["default_duration"]}
    inputs = [{"name": "route", "label": "Route", "options": [""] + lk["med_route"], "value": d["route"]}, {"name": "dose", "label": "Default dose", "value": d["default_dose"]},
              {"name": "frequency", "label": "Default frequency", "options": [""] + lk["med_frequency"], "value": d["default_frequency"]},
              {"name": "duration", "label": "Default duration", "value": d["default_duration"]}]
    return site_masters.texts_page(db, "drug_doses", did, inputs, read, common, lambda v: " · ".join(x for x in v.values() if x) or "—", "drug_doses",
                                   tr("Usual dose per location: %(name)s", name=d["label"]),
                                   tr("Filled in when a doctor of the location picks this dose; it can still be changed on the prescription."), url_for("drugs.doses"), "drug_dose")


# ---------------- Item Master ----------------

@bp.route("/items", methods=("GET", "POST"))
@bp.route("/items/<int:iid>", methods=("GET", "POST"))
@login_required
def items(iid=None):
    db = get_db()
    current = None
    if iid is not None:
        current = db.execute("SELECT * FROM drug_items WHERE id = ?", (iid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("drug_items", "edit" if iid else "create")
        f = request.form
        d = {"item_type": f.get("item_type", "Medicine"), "dose_id": f.get("dose_id", type=int),
             "code": f.get("code", "").strip().upper()[:20] or None,
             "barcode": f.get("barcode", "").strip().upper()[:80] or None,
             "brand_name": " ".join(f.get("brand_name", "").split())[:120],
             "manufacturer": f.get("manufacturer", "").strip()[:100] or None,
             "pack": f.get("pack", "").strip()[:60] or None, "uom": f.get("uom", "").strip()[:30] or None,
             "tax_group_id": f.get("tax_group_id", type=int), "hsn_code": f.get("hsn_code", "").strip()[:20] or None,
             "track_expiry": 1 if f.get("track_expiry") else 0, "active": 1 if f.get("active") else 0,
             "requires_cold": 1 if f.get("requires_cold") else 0}
        errors = []
        if d["barcode"]:
            parsed = parse_barcode(d["barcode"])
            if parsed and parsed["gtin"]:
                d["barcode"] = parsed["gtin"]
            if not BARCODE_RE.fullmatch(d["barcode"]):
                errors.append("Barcode / GTIN: 3 to 80 characters, no spaces.")
            else:
                variants = (parsed["variants"] if parsed else [d["barcode"]])
                placeholders = ", ".join("lower(?)" for _ in variants)
                clash = db.execute(
                    f"SELECT brand_name FROM drug_items WHERE lower(barcode) IN ({placeholders}) AND id != ?",
                    [*variants, iid or -1],
                ).fetchone()
                if clash:
                    errors.append(f"Barcode {d['barcode']} is already used by {clash['brand_name']}.")
        from .codesets import check as code_check
        if f.get("item_type") == "Medicine":
            d["sfda_code"], err = code_check(db, "SFDA", f.get("sfda_code"))
            if err:
                errors.append(err)
        else:  # devices (implants, instruments): SFDA medical device registration (MDNR), not the drug list
            d["sfda_code"] = "".join((f.get("sfda_code") or "").split()).upper()[:40] or None
        if d["item_type"] not in ITEM_TYPES:
            errors.append("Choose the item type.")
        if d["item_type"] != "Medicine":
            d["dose_id"] = None
        for key, label in (("price", "Selling price"), ("reorder_level", "Reorder level")):
            v = num(f.get(key), 0)
            if v is False or v < 0:
                errors.append(f"{label}: a number of 0 or more.")
                v = 0
            d[key] = round(v, 2)
        if d["item_type"] == "Medicine" and (
                not d["dose_id"] or not db.execute("SELECT 1 FROM drug_doses WHERE id = ?", (d["dose_id"],)).fetchone()):
            errors.append("Choose the recommended dose (medicines are brands of a recommended dose).")
        if d["tax_group_id"] and not db.execute("SELECT 1 FROM tax_groups WHERE id = ?", (d["tax_group_id"],)).fetchone():
            errors.append("Choose a tax group from the list.")
        if not d["brand_name"]:
            errors.append("Item name is required.")
        if d["code"] and not CODE_RE.fullmatch(d["code"]):
            errors.append("Code: up to 20 letters, digits, dash or underscore.")
        elif d["code"] and db.execute("SELECT 1 FROM drug_items WHERE code = ? AND id != ?", (d["code"], iid or -1)).fetchone():
            errors.append(f"Code {d['code']} is already used.")
        if not errors and db.execute("""SELECT 1 FROM drug_items WHERE COALESCE(dose_id, 0) = ? AND item_type = ?
                                        AND lower(brand_name) = lower(?) AND id != ?""",
                                     (d["dose_id"] or 0, d["item_type"], d["brand_name"], iid or -1)).fetchone():
            errors.append("This item is already listed" + (" for this dose." if d["dose_id"] else "."))
        if _flash_all(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            if iid:
                db.execute(f"UPDATE drug_items SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), iid])
                audit("update", "drug_item", iid)
            else:
                iid = db.execute(f"INSERT INTO drug_items ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "drug_item", iid)
            db.commit()
            flash(f"{d['brand_name']} saved.", "success")
            return redirect(url_for("drugs.items", dose_id=request.args.get("dose_id") or None,
                                    type=request.args.get("type") or None, q=request.args.get("q") or None))
    q = request.args.get("q", "").strip()
    dose_filter = request.args.get("dose_id", type=int)
    gen_filter = request.args.get("generic_id", type=int)
    type_filter = request.args.get("type", "")
    where, params = ["1 = 1"], []
    if q:
        where.append("(i.brand_name LIKE ? OR i.code LIKE ? OR i.barcode LIKE ? OR g.name LIKE ? OR i.manufacturer LIKE ?)")
        params += [f"%{q}%", q + "%", f"%{q}%", f"%{q}%", f"%{q}%"]
    if type_filter in ITEM_TYPES:
        where.append("i.item_type = ?")
        params.append(type_filter)
    if dose_filter:
        where.append("i.dose_id = ?")
        params.append(dose_filter)
    elif gen_filter:
        where.append("d.generic_id = ?")
        params.append(gen_filter)
    page = max(request.args.get("page", 1, type=int), 1)
    w = " AND ".join(where)
    total = db.execute(f"""SELECT COUNT(*) FROM drug_items i LEFT JOIN drug_doses d ON d.id = i.dose_id
                           LEFT JOIN drug_generics g ON g.id = d.generic_id WHERE {w}""", params).fetchone()[0]
    rows = db.execute(f"""{ITEM_SQL} WHERE {w} ORDER BY i.item_type != 'Medicine', i.item_type, g.name, d.sort_order,
                          i.brand_name LIMIT ? OFFSET ?""", params + [PAGE, (page - 1) * PAGE]).fetchall()
    if current is None:
        current = {"active": 1, "dose_id": dose_filter, "track_expiry": 1,
                   "item_type": type_filter if type_filter in ITEM_TYPES else "Medicine"}
    return render_template("master/drug_items.html", rows=rows, current=current, iid=iid, q=q, dose_filter=dose_filter,
                           gen_filter=gen_filter, type_filter=type_filter, page=page, total=total,
                           pages=max((total + PAGE - 1) // PAGE, 1), doses=doses_list(db), generics=generics_list(db),
                           item_types=ITEM_TYPES, uoms=UOMS, taxes=tax_groups(db, active_only=False))


# ---------------- EMR: prescribing from the masters ----------------

@emr_bp.route("/search")
@requires(PICKER_MENUS, "view")
@json_endpoint
def search():
    """Generics for the prescribing picker, by generic name or by a brand name (which preselects it)."""
    q = request.args.get("q", "").strip()
    if not q:
        return {"results": []}
    db = get_db()
    out, seen = [], set()
    for g in db.execute("""SELECT id, name, drug_class FROM drug_generics WHERE active = 1 AND name LIKE ?
                           ORDER BY name LIKE ? DESC, name LIMIT 15""", (f"%{q}%", q + "%")):
        seen.add(g["id"])
        out.append({"id": g["id"], "name": g["name"], "drug_class": g["drug_class"]})
    for b in db.execute(f"""{ITEM_SQL} WHERE i.active = 1 AND d.active = 1 AND g.active = 1 AND i.brand_name LIKE ?
                            ORDER BY i.brand_name LIMIT 10""", (f"%{q}%",)):
        out.append({"id": b["generic_id"], "name": b["generic"], "brand": b["brand_name"],
                    "dose_label": b["dose_label"], "dose_id": b["dose_id"], "item_id": b["id"]})
    return {"results": out[:20]}


@emr_bp.route("/generic/<int:gid>")
@requires(PICKER_MENUS, "view")
@json_endpoint
def generic_doses(gid):
    """The generic's active recommended doses, each with its active brands."""
    db = get_db()
    g = db.execute("SELECT * FROM drug_generics WHERE id = ? AND active = 1", (gid,)).fetchone()
    if g is None:
        abort(404)
    from . import site_masters
    doses_, own = [], site_masters.texts(db, "drug_doses", site_masters.place(db))
    for d in db.execute(f"{DOSE_SQL} WHERE d.generic_id = ? AND d.active = 1 ORDER BY d.sort_order, d.id", (gid,)):
        brands = [{"id": i["id"], "name": i["brand_name"], "manufacturer": i["manufacturer"], "pack": i["pack"],
                   "price": i["price"]} for i in db.execute(
            "SELECT * FROM drug_items WHERE dose_id = ? AND active = 1 ORDER BY brand_name", (d["id"],))]
        doses_.append({"id": d["id"], "label": d["label"], "brands": brands,
                       **own.get(d["id"], {"route": d["route"], "dose": d["default_dose"], "frequency": d["default_frequency"], "duration": d["default_duration"]})})
    return {"id": g["id"], "name": g["name"], "drug_class": g["drug_class"], "doses": doses_}


def from_master(db, f):
    """The prescription picked from the masters: ({generic_id, dose_id, item_id, drug}, error).
    ({}, None) when the form has no recommended dose (free-text medicine)."""
    did = f.get("dose_id", type=int)
    if not did:
        return {}, None
    d = db.execute(f"{DOSE_SQL} WHERE d.id = ? AND d.active = 1 AND g.active = 1", (did,)).fetchone()
    if d is None or d["generic_id"] != f.get("generic_id", type=int):
        return {}, "Choose the recommended dose again: it is no longer available."
    out = {"generic_id": d["generic_id"], "dose_id": d["id"], "item_id": None, "drug": d["label"]}
    iid = f.get("item_id", type=int)
    if iid:
        i = db.execute("SELECT * FROM drug_items WHERE id = ? AND dose_id = ? AND active = 1", (iid, did)).fetchone()
        if i is None:
            return {}, "Choose the brand again: it is no longer available for this dose."
        out.update(item_id=i["id"], drug=f"{i['brand_name']} ({d['label']})")
    return out, None
