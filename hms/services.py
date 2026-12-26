"""Master → Service Master: service categories, sub-categories and the services the doctor orders.

Categories are the ordering groups (Laboratory, Radiology, Cardiology, OP Procedures, Surgery, …),
sub-categories split them (Hematology, X-Ray, ECG, …) and each service has a code, name, price and
optional instructions (fasting, preparation) shown when ordering and on the requisition.

*Department mapping*: a category or sub-category can be mapped to the department that performs it
(Laboratory, Radiology, …); a service can override it. The ordered service goes to the service's
own department, else its sub-category's, else its category's.

Nothing is deleted: inactive entries are no longer offered, and orders keep the name and price
they were placed with."""
import re

from .db import finite_float
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .auth import login_required
from .db import audit, get_db
from .modules import require, requires
from . import site_masters

bp = Blueprint("services", __name__, url_prefix="/master/services")
CODE_RE = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,19}")
PAGE = 50

SEED_DEPARTMENTS = ["Laboratory", "Radiology", "Operation Theatre"]
# category, code, department, [sub-categories]
SEED_CATEGORIES = [
    ("Laboratory", "LAB", "Laboratory", ["Hematology", "Biochemistry", "Microbiology", "Clinical Pathology",
                                         "Serology & Immunology", "Histopathology"]),
    ("Radiology", "RAD", "Radiology", ["X-Ray", "Ultrasound", "CT", "MRI", "Mammography"]),
    ("Cardiology", "CARD", "Cardiology", ["ECG", "Echocardiography", "Stress Test", "Holter"]),
    ("OP Procedures", "OPP", None, ["Dressing & Wound Care", "Injections & Infusions", "Minor Procedures"]),
    ("Surgery", "SURG", "Operation Theatre", ["General Surgery", "Orthopaedic Surgery", "Obstetrics & Gynaecology"]),
]
# Sample services with indicative prices: set the hospital's own tariff in the master.
SEED_SERVICES = [
    ("L001", "Complete Blood Count (CBC)", "Laboratory", "Hematology", 250, None),
    ("L002", "ESR", "Laboratory", "Hematology", 100, None),
    ("L003", "Fasting Blood Sugar", "Laboratory", "Biochemistry", 80, "Fasting 8–10 hours"),
    ("L004", "HbA1c", "Laboratory", "Biochemistry", 450, None),
    ("L005", "Lipid Profile", "Laboratory", "Biochemistry", 500, "Fasting 10–12 hours"),
    ("L006", "Liver Function Test (LFT)", "Laboratory", "Biochemistry", 600, None),
    ("L007", "Renal Function Test (RFT)", "Laboratory", "Biochemistry", 500, None),
    ("L008", "Vitamin D (25-OH)", "Laboratory", "Biochemistry", 1200, None),
    ("L009", "Thyroid Profile (T3, T4, TSH)", "Laboratory", "Serology & Immunology", 550, None),
    ("L010", "C-Reactive Protein (CRP)", "Laboratory", "Serology & Immunology", 350, None),
    ("L011", "Dengue NS1 Antigen", "Laboratory", "Serology & Immunology", 600, None),
    ("L012", "Urine Routine & Microscopy", "Laboratory", "Clinical Pathology", 120, "Early morning mid-stream sample"),
    ("L013", "Urine Culture & Sensitivity", "Laboratory", "Microbiology", 600, "Sterile container, before antibiotics"),
    ("L014", "Blood Culture & Sensitivity", "Laboratory", "Microbiology", 900, "Before antibiotics"),
    ("L015", "Biopsy – small specimen", "Laboratory", "Histopathology", 1500, None),
    ("R001", "X-Ray Chest PA", "Radiology", "X-Ray", 350, None),
    ("R002", "X-Ray Knee AP/Lateral", "Radiology", "X-Ray", 450, None),
    ("R003", "X-Ray Lumbar Spine AP/Lateral", "Radiology", "X-Ray", 500, None),
    ("R004", "USG Abdomen & Pelvis", "Radiology", "Ultrasound", 1200, "Fasting 6 hours, full bladder"),
    ("R005", "USG Obstetric", "Radiology", "Ultrasound", 1300, None),
    ("R006", "CT Brain (Plain)", "Radiology", "CT", 2500, None),
    ("R007", "CT Abdomen (Contrast)", "Radiology", "CT", 5500, "Serum creatinine report required"),
    ("R008", "MRI Brain", "Radiology", "MRI", 6500, "Remove all metal objects"),
    ("R009", "MRI Lumbar Spine", "Radiology", "MRI", 6500, "Remove all metal objects"),
    ("R010", "Mammography (Bilateral)", "Radiology", "Mammography", 2000, None),
    ("C001", "ECG (12-lead)", "Cardiology", "ECG", 250, None),
    ("C002", "2D Echocardiography", "Cardiology", "Echocardiography", 2000, None),
    ("C003", "Treadmill Test (TMT)", "Cardiology", "Stress Test", 2200, "Light meal 2 hours before; walking shoes"),
    ("C004", "Holter Monitoring (24 h)", "Cardiology", "Holter", 3000, None),
    ("P001", "Simple Dressing", "OP Procedures", "Dressing & Wound Care", 200, None),
    ("P002", "Suture Removal", "OP Procedures", "Dressing & Wound Care", 250, None),
    ("P003", "Injection (IM / IV)", "OP Procedures", "Injections & Infusions", 100, None),
    ("P004", "IV Infusion", "OP Procedures", "Injections & Infusions", 400, None),
    ("P005", "Nebulization", "OP Procedures", "Injections & Infusions", 200, None),
    ("P006", "Incision & Drainage", "OP Procedures", "Minor Procedures", 1500, None),
    ("P007", "Ear Wax Removal", "OP Procedures", "Minor Procedures", 400, None),
    ("S001", "Appendectomy", "Surgery", "General Surgery", 45000, None),
    ("S002", "Inguinal Hernia Repair", "Surgery", "General Surgery", 40000, None),
    ("S003", "Laparoscopic Cholecystectomy", "Surgery", "General Surgery", 65000, None),
    ("S004", "Total Knee Replacement", "Surgery", "Orthopaedic Surgery", 250000, None),
    ("S005", "Caesarean Section", "Surgery", "Obstetrics & Gynaecology", 55000, None),
]


def seed_services(db):
    """Categories, sub-categories, their departments and sample services, on first start."""
    if db.execute("SELECT 1 FROM service_categories LIMIT 1").fetchone() is not None:
        return
    db.executemany("INSERT OR IGNORE INTO departments (name) VALUES (?)", [(d,) for d in SEED_DEPARTMENTS])
    dept = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM departments")}
    sub_ids = {}
    for i, (name, code, d, subs) in enumerate(SEED_CATEGORIES, 1):
        cid = db.execute("INSERT INTO service_categories (name, code, department_id, sort_order) VALUES (?, ?, ?, ?)",
                         (name, code, dept.get(d), i * 10)).lastrowid
        for j, sub in enumerate(subs, 1):
            sub_ids[(name, sub)] = (cid, db.execute(
                "INSERT INTO service_subcategories (category_id, name, sort_order) VALUES (?, ?, ?)",
                (cid, sub, j * 10)).lastrowid)
    for code, name, cat, sub, price, instr in SEED_SERVICES:
        cid, sid = sub_ids[(cat, sub)]
        db.execute("""INSERT OR IGNORE INTO services (code, name, category_id, subcategory_id, price, instructions)
                      VALUES (?, ?, ?, ?, ?, ?)""", (code, name, cid, sid, price, instr))


def departments(db):
    return db.execute("SELECT id, name FROM departments ORDER BY name").fetchall()


def categories_list(db, active_only=False):
    return db.execute(f"""SELECT c.*, d.name AS department FROM service_categories c
                          LEFT JOIN departments d ON d.id = c.department_id
                          {"WHERE c.active = 1 AND c.name != 'Surgery'" if active_only else ''}
                          ORDER BY c.sort_order, c.name""").fetchall()  # order pickers: surgery is requested, not ordered


def subcategories_list(db, category_id=None):
    where, params = "", []
    if category_id:
        where, params = "WHERE s.category_id = ?", [category_id]
    return db.execute(f"""SELECT s.*, c.name AS category, d.name AS department, cd.name AS category_department,
                                 (SELECT COUNT(*) FROM services v WHERE v.subcategory_id = s.id) AS service_count
                          FROM service_subcategories s JOIN service_categories c ON c.id = s.category_id
                          LEFT JOIN departments d ON d.id = s.department_id
                          LEFT JOIN departments cd ON cd.id = c.department_id
                          {where} ORDER BY c.sort_order, c.name, s.sort_order, s.name""", params).fetchall()


SERVICE_SQL = """SELECT v.*, c.name AS category, s.name AS subcategory,
                        COALESCE(v.department_id, s.department_id, c.department_id) AS dept_id,
                        d.name AS department, v.department_id IS NULL AS dept_inherited
                 FROM services v JOIN service_categories c ON c.id = v.category_id
                 LEFT JOIN service_subcategories s ON s.id = v.subcategory_id
                 LEFT JOIN departments d ON d.id = COALESCE(v.department_id, s.department_id, c.department_id)"""


def _flash_all(errors):
    for e in errors:
        flash(e, "error")


def _dept(db, raw):
    """A department id from the form, None for blank; False if it doesn't exist."""
    if not raw:
        return None
    did = int(raw) if str(raw).isdigit() else -1
    return did if db.execute("SELECT 1 FROM departments WHERE id = ?", (did,)).fetchone() else False


# ---------------- Services ----------------

@bp.route("/", methods=("GET", "POST"))
@bp.route("/<int:sid>", methods=("GET", "POST"))
@login_required
def index(sid=None):
    db = get_db()
    current = None
    if sid is not None:
        current = db.execute("SELECT * FROM services WHERE id = ?", (sid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        if not (site_masters.may_change(db, "services", sid, "services") if sid else site_masters.may_add(db, "services")):
            abort(403)
        ids, site_errors = site_masters.read_sites(db, "services", sid, "services", "edit" if sid else "create")
        f = request.form
        d = {"code": f.get("code", "").strip().upper()[:20], "name": " ".join(f.get("name", "").split())[:150],
             "category_id": f.get("category_id", type=int), "subcategory_id": f.get("subcategory_id", type=int),
             "department_id": _dept(db, f.get("department_id")),
             "instructions": f.get("instructions", "").strip()[:300] or None, "active": 1 if f.get("active") else 0}
        errors = site_errors
        try:
            d["price"] = round(finite_float((f.get("price") or "0").replace(",", "")), 2)
            if d["price"] < 0:
                raise ValueError
        except ValueError:
            errors.append("Price: a number of 0 or more.")
            d["price"] = 0
        from .codesets import check as code_check
        d["sbs_code"], err = code_check(db, "SBS", f.get("sbs_code"))
        if err:
            errors.append(err)
        d["loinc_code"], err = code_check(db, "LOINC", f.get("loinc_code"))
        if err:
            errors.append(err)
        if not CODE_RE.fullmatch(d["code"]):
            errors.append("Code: up to 20 letters, digits, dash or underscore.")
        elif db.execute("SELECT 1 FROM services WHERE code = ? AND id != ?", (d["code"], sid or -1)).fetchone():
            errors.append(f"Code {d['code']} is already used.")
        if not d["name"]:
            errors.append("Name is required.")
        if not d["category_id"] or not db.execute("SELECT 1 FROM service_categories WHERE id = ?",
                                                  (d["category_id"],)).fetchone():
            errors.append("Choose a category.")
        if d["subcategory_id"] and not db.execute(
                "SELECT 1 FROM service_subcategories WHERE id = ? AND category_id = ?",
                (d["subcategory_id"], d["category_id"] or -1)).fetchone():
            errors.append("The sub-category doesn't belong to the chosen category.")
        if d["department_id"] is False:
            errors.append("Choose a valid department.")
        if errors:
            _flash_all(errors)
            current = {**(dict(current) if current else {}), **d, "department_id": d["department_id"] or None}
        else:
            if sid:
                db.execute(f"UPDATE services SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), sid])
                audit("update", "service", sid)
            else:
                sid = db.execute(f"INSERT INTO services ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "service", sid)
            site_masters.save_sites(db, "services", sid, ids, "service")
            db.commit()
            flash(f"{d['code']} {d['name']} saved.", "success")
            return redirect(url_for("services.index", category_id=request.args.get("category_id") or None,
                                    q=request.args.get("q") or None))
    q = request.args.get("q", "").strip()
    cat = request.args.get("category_id", type=int)
    sub = request.args.get("subcategory_id", type=int)
    status = request.args.get("status", "")
    page = max(request.args.get("page", 1, type=int), 1)
    where, params = ["1 = 1"], []
    if q:
        where.append("(v.code LIKE ? OR v.name LIKE ?)")
        params += [q + "%", f"%{q}%"]
    if cat:
        where.append("v.category_id = ?")
        params.append(cat)
    if sub:
        where.append("v.subcategory_id = ?")
        params.append(sub)
    if status in ("1", "0"):
        where.append("v.active = ?")
        params.append(int(status))
    cond, at = site_masters.at_filter(db, "services", "v")
    if cond:
        where.append(cond)
    w = " AND ".join(where)
    total = db.execute(f"SELECT COUNT(*) FROM services v WHERE {w}", params).fetchone()[0]
    rows = db.execute(f"""{SERVICE_SQL} WHERE {w} ORDER BY c.sort_order, c.name, s.sort_order, s.name, v.name
                          LIMIT ? OFFSET ?""", params + [PAGE, (page - 1) * PAGE]).fetchall()
    return render_template("master/services.html", rows=rows, current=current or {"active": 1, "category_id": cat,
                                                                                  "subcategory_id": sub},
                           sid=sid, q=q, cat=cat, sub=sub, status=status, page=page, at=at,
                           local_prices=local_prices(db, [r["id"] for r in rows]), total=total,
                           pages=max((total + PAGE - 1) // PAGE, 1), categories=categories_list(db),
                           subcategories=subcategories_list(db), departments=departments(db))


def local_prices(db, ids):
    """{service id: [(price, names of the locations)]} for the list."""
    if not site_masters.several():
        return {}
    return {k[0]: [(v, site_masters.names(db, places)) for v, places in rows] for k, rows in site_masters.grouped(db, "services", ids).items()}


@bp.route("/<int:sid>/locations", methods=("GET", "POST"))
@requires("services", "view")
def locations(sid):
    """The service's price at one, several or all locations (stage SM)."""
    db = get_db()
    s = db.execute("SELECT * FROM services WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    return site_masters.values_page(db, "services", sid, [("price", "Price", s["price"])], "services", f"{s['code']} {s['name']}",
                                    url_for("services.index"), "service")


# ---------------- Categories ----------------

@bp.route("/categories", methods=("GET", "POST"))
@bp.route("/categories/<int:cid>", methods=("GET", "POST"))
@login_required
def categories(cid=None):
    db = get_db()
    current = None
    if cid is not None:
        current = db.execute("SELECT * FROM service_categories WHERE id = ?", (cid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("services", "edit" if cid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:60], "code": f.get("code", "").strip().upper()[:12] or None,
             "department_id": _dept(db, f.get("department_id")), "sort_order": f.get("sort_order", type=int) or 0,
             "active": 1 if f.get("active") else 0, "section": f.get("section") or None}
        errors = []
        from .diagnostics import SECTIONS
        if d["section"] and d["section"] not in SECTIONS:
            errors.append("Choose a valid worklist.")
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM service_categories WHERE name = ? AND id != ?", (d["name"], cid or -1)).fetchone():
            errors.append("A category with this name already exists.")
        if d["department_id"] is False:
            errors.append("Choose a valid department.")
        if errors:
            _flash_all(errors)
            current = {**(dict(current) if current else {}), **d, "department_id": d["department_id"] or None}
        else:
            if cid:
                db.execute(f"UPDATE service_categories SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?",
                           [*d.values(), cid])
                audit("update", "service_category", cid)
            else:
                cid = db.execute(f"INSERT INTO service_categories ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "service_category", cid)
            db.commit()
            flash(f"Category {d['name']} saved.", "success")
            return redirect(url_for("services.categories"))
    rows = db.execute("""SELECT c.*, d.name AS department,
                                (SELECT COUNT(*) FROM service_subcategories s WHERE s.category_id = c.id) AS sub_count,
                                (SELECT COUNT(*) FROM services v WHERE v.category_id = c.id) AS service_count
                         FROM service_categories c LEFT JOIN departments d ON d.id = c.department_id
                         ORDER BY c.active DESC, c.sort_order, c.name""").fetchall()
    if current is None:
        nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM service_categories").fetchone()[0]
        current = {"active": 1, "sort_order": nxt}
    from .diagnostics import SECTIONS
    return render_template("master/service_categories.html", rows=rows, current=current, cid=cid,
                           departments=departments(db), sections=list(SECTIONS))


# ---------------- Sub-categories ----------------

@bp.route("/subcategories", methods=("GET", "POST"))
@bp.route("/subcategories/<int:sid>", methods=("GET", "POST"))
@login_required
def subcategories(sid=None):
    db = get_db()
    current = None
    if sid is not None:
        current = db.execute("SELECT * FROM service_subcategories WHERE id = ?", (sid,)).fetchone()
        if current is None:
            abort(404)
    cat_filter = request.args.get("category_id", type=int)
    if request.method == "POST":
        require("services", "edit" if sid else "create")
        f = request.form
        d = {"category_id": f.get("category_id", type=int), "name": " ".join(f.get("name", "").split())[:60],
             "code": f.get("code", "").strip().upper()[:12] or None, "department_id": _dept(db, f.get("department_id")),
             "sort_order": f.get("sort_order", type=int) or 0, "active": 1 if f.get("active") else 0}
        errors = []
        if not d["category_id"] or not db.execute("SELECT 1 FROM service_categories WHERE id = ?",
                                                  (d["category_id"],)).fetchone():
            errors.append("Choose a category.")
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM service_subcategories WHERE category_id = ? AND name = ? AND id != ?",
                        (d["category_id"] or -1, d["name"], sid or -1)).fetchone():
            errors.append("This category already has a sub-category with this name.")
        if sid and current["category_id"] != d["category_id"] and db.execute(
                "SELECT 1 FROM services WHERE subcategory_id = ?", (sid,)).fetchone():
            errors.append("Services use this sub-category: it can't move to another category.")
        if d["department_id"] is False:
            errors.append("Choose a valid department.")
        if errors:
            _flash_all(errors)
            current = {**(dict(current) if current else {}), **d, "department_id": d["department_id"] or None}
        else:
            if sid:
                db.execute(f"UPDATE service_subcategories SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?",
                           [*d.values(), sid])
                audit("update", "service_subcategory", sid)
            else:
                sid = db.execute(
                    f"INSERT INTO service_subcategories ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                    list(d.values())).lastrowid
                audit("create", "service_subcategory", sid)
            db.commit()
            flash(f"Sub-category {d['name']} saved.", "success")
            return redirect(url_for("services.subcategories", category_id=cat_filter or None))
    if current is None:
        current = {"active": 1, "category_id": cat_filter, "sort_order": 10}
    return render_template("master/service_subcategories.html", rows=subcategories_list(db, cat_filter),
                           current=current, sid=sid, cat_filter=cat_filter, categories=categories_list(db),
                           departments=departments(db))
