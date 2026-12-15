"""Master → Stores & Taxes: the stores stock is held in (main stores receive purchases and supply
their sub-stores; a store can serve the pharmacy Outpatient or Inpatient Panel, and a large hospital can
have several of each) and the tax groups used on items and purchase lines.
A tax group is one or more components, so a country with only VAT has VAT 5% / VAT 15%, while
India has GST 18% = CGST 9% + SGST 9% (and IGST 18% for inter-state purchases)."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .inventory import PANELS, num, tax_groups
from .modules import require, requires

bp = Blueprint("invmaster", __name__, url_prefix="/master/inventory")
STORE_TYPES = ["Main", "Sub"]


@bp.route("/stores", methods=("GET", "POST"))
@bp.route("/stores/<int:sid>", methods=("GET", "POST"))
@requires("inv_setup", "view")
def stores(sid=None):
    db = get_db()
    current = None
    if sid:
        current = db.execute("SELECT * FROM inv_stores WHERE id = ?", (sid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("inv_setup", "edit" if sid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:60], "code": f.get("code", "").strip().upper()[:10] or None,
             "store_type": f.get("store_type", "Sub"), "main_store_id": f.get("main_store_id", type=int),
             "pharmacy_panel": f.get("pharmacy_panel") or None, "is_blood_bank": 1 if f.get("is_blood_bank") else 0,
             "is_cssd": 1 if f.get("is_cssd") else 0,
             "department_id": f.get("department_id", type=int), "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Enter the store name.")
        elif db.execute("SELECT 1 FROM inv_stores WHERE name = ? AND id != ?", (d["name"], sid or -1)).fetchone():
            errors.append(f"A store named {d['name']} already exists.")
        if d["store_type"] not in STORE_TYPES:
            errors.append("Choose Main or Sub store.")
        if d["store_type"] == "Main":
            d["main_store_id"] = None
            d["is_blood_bank"] = 0
            d["is_cssd"] = 0
        else:
            if not d["main_store_id"] or not db.execute(
                    "SELECT 1 FROM inv_stores WHERE id = ? AND store_type = 'Main' AND active = 1 AND id != ?",
                    (d["main_store_id"], sid or -1)).fetchone():
                errors.append("Choose the main store that supplies this sub-store.")
            if sid and db.execute("SELECT 1 FROM inv_stores WHERE main_store_id = ?", (sid,)).fetchone():
                errors.append("Sub-stores are supplied by this store: it must stay a main store.")
        if d["pharmacy_panel"] and d["pharmacy_panel"] not in PANELS:
            errors.append("Choose the pharmacy panel from the list.")
        if d["department_id"] and not db.execute("SELECT 1 FROM departments WHERE id = ?", (d["department_id"],)).fetchone():
            errors.append("Choose a department from the list.")
        if sid and not d["active"]:
            if db.execute("SELECT 1 FROM stock_batches WHERE store_id = ? AND qty > 0", (sid,)).fetchone():
                errors.append("This store still holds stock: transfer or adjust it out before making the store inactive.")
            if db.execute("SELECT 1 FROM inv_stores WHERE main_store_id = ? AND active = 1", (sid,)).fetchone():
                errors.append("Active sub-stores are supplied by this store: move them to another main store first.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d}
        else:
            d["is_pharmacy"] = 1 if d["pharmacy_panel"] else 0
            if sid:
                db.execute(f"UPDATE inv_stores SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), sid])
                audit("update", "inv_store", sid)
            else:
                sid = db.execute(f"INSERT INTO inv_stores ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "inv_store", sid)
            db.commit()
            flash(f"{d['name']} saved.", "success")
            return redirect(url_for("invmaster.stores"))
    rows = db.execute("""SELECT s.*, d.name AS department, m.name AS main_store,
                                (SELECT COUNT(DISTINCT item_id) FROM stock_batches b WHERE b.store_id = s.id AND b.qty > 0) AS items,
                                (SELECT COALESCE(SUM(qty * cost_rate), 0) FROM stock_batches b WHERE b.store_id = s.id) AS value
                         FROM inv_stores s LEFT JOIN departments d ON d.id = s.department_id
                         LEFT JOIN inv_stores m ON m.id = s.main_store_id
                         ORDER BY s.active DESC, COALESCE(m.name, s.name), s.store_type = 'Main' DESC, s.name""").fetchall()
    departments = db.execute("SELECT id, name FROM departments ORDER BY name").fetchall()
    mains = [r for r in rows if r["store_type"] == "Main" and (r["active"] or (current and r["id"] == current["main_store_id"]))
             and r["id"] != sid]
    return render_template("inv/master_stores.html", rows=rows, current=current or {"active": 1, "store_type": "Sub"},
                           sid=sid, store_types=STORE_TYPES, departments=departments, mains=mains, panels=PANELS)


@bp.route("/taxes", methods=("GET", "POST"))
@bp.route("/taxes/<int:tid>", methods=("GET", "POST"))
@requires("inv_setup", "view")
def taxes(tid=None):
    db = get_db()
    current = None
    if tid:
        current = next((t for t in tax_groups(db, active_only=False) if t["id"] == tid), None)
        if current is None:
            abort(404)
    if request.method == "POST":
        require("inv_setup", "edit" if tid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:40], "sort_order": f.get("sort_order", type=int) or 0,
             "active": 1 if f.get("active") else 0}
        comps, errors = [], []
        for name, rate in zip(f.getlist("comp_name"), f.getlist("comp_rate")):
            name = " ".join(name.split())[:20]
            if not name and not rate.strip():
                continue
            r = num(rate)
            if not name or r is None or r is False or not 0 <= r <= 100:
                errors.append("Each component needs a name and a rate between 0 and 100.")
                break
            comps.append((name, round(r, 4)))
        if not d["name"]:
            errors.append("Enter the tax group name, e.g. GST 18% or VAT 15%.")
        elif db.execute("SELECT 1 FROM tax_groups WHERE name = ? AND id != ?", (d["name"], tid or -1)).fetchone():
            errors.append(f"A tax group named {d['name']} already exists.")
        if len({c[0].lower() for c in comps}) != len(comps):
            errors.append("Component names must differ within a group.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(current or {}), **d, "id": tid,
                       "components": [{"name": n, "rate": r} for n, r in comps]}
        else:
            if tid:
                db.execute("UPDATE tax_groups SET name = ?, sort_order = ?, active = ? WHERE id = ?", (*d.values(), tid))
                db.execute("DELETE FROM tax_components WHERE group_id = ?", (tid,))
                audit("update", "tax_group", tid)
            else:
                tid = db.execute("INSERT INTO tax_groups (name, sort_order, active) VALUES (?, ?, ?)",
                                 tuple(d.values())).lastrowid
                audit("create", "tax_group", tid)
            db.executemany("INSERT INTO tax_components (group_id, name, rate, sort_order) VALUES (?, ?, ?, ?)",
                           [(tid, n, r, i) for i, (n, r) in enumerate(comps)])
            db.commit()
            flash(f"{d['name']} saved ({sum(r for _, r in comps):g}%). Lines already saved keep the rate they were saved with.",
                  "success")
            return redirect(url_for("invmaster.taxes"))
    rows = tax_groups(db, active_only=False)
    used = {r[0]: r[1] for r in db.execute("SELECT tax_group_id, COUNT(*) FROM drug_items WHERE tax_group_id IS NOT NULL "
                                           "GROUP BY tax_group_id")}
    if current is None:
        current = {"active": 1, "components": [],
                   "sort_order": db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM tax_groups").fetchone()[0]}
    return render_template("inv/master_taxes.html", rows=rows, current=current, tid=tid, used=used)
