"""Master module: departments and clinics (specialties)."""
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import site_masters
from .auth import login_required
from .modules import require
from .db import audit, get_db

bp = Blueprint("master", __name__, url_prefix="/master")
CODE_RE = re.compile(r"[A-Za-z0-9_-]{1,12}")


def departments_here(db, keep=None):
    """Active departments of this location, for forms that choose one; `keep`: the one already saved stays in the list."""
    return db.execute(f"""SELECT dep.id, dep.name FROM departments dep WHERE (dep.active = 1 AND {site_masters.applies("departments", "dep", site_masters.place(db))})
                          OR dep.id = ? ORDER BY dep.name""", (int(keep or 0),)).fetchall()


def _common(f):
    name = f.get("name", "").strip()[:100]
    code = f.get("code", "").strip().upper()[:12] or None
    errors = []
    if not name:
        errors.append("Name is required.")
    if code and not CODE_RE.fullmatch(code):
        errors.append("Code: up to 12 letters, digits, dash or underscore.")
    return name, code, errors


# ---------------- Departments ----------------

@bp.route("/departments", methods=("GET", "POST"))
@bp.route("/departments/<int:did>", methods=("GET", "POST"))
@login_required
def departments(did=None):
    db = get_db()
    current = None
    if did is not None:
        current = db.execute("SELECT * FROM departments WHERE id = ?", (did,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        if not (site_masters.may_change(db, "departments", did, "departments") if did else site_masters.may_add(db, "departments")):
            abort(403)
        ids, errors = site_masters.read_sites(db, "departments", did, "departments", "edit" if did else "create")
        name, code, more = _common(request.form)
        errors += more
        active = 1 if request.form.get("active") else 0
        dup = db.execute("SELECT 1 FROM departments WHERE lower(name) = lower(?) AND id != ?",
                         (name, did or -1)).fetchone()
        if dup:
            errors.append("A department with this name already exists.")
        if errors:
            for e in errors:
                flash(e, "error")
            current = {**(dict(current) if current else {}), "name": name, "code": code, "active": active}
        else:
            if did:
                db.execute("UPDATE departments SET name = ?, code = ?, active = ? WHERE id = ?",
                           (name, code, active, did))
                audit("update", "department", did)
            else:
                did = db.execute("INSERT INTO departments (name, code, active) VALUES (?, ?, ?)",
                                 (name, code, active)).lastrowid
                audit("create", "department", did)
            site_masters.save_sites(db, "departments", did, ids, "department")
            db.commit()
            flash("Department saved.", "success")
            return redirect(url_for("master.departments"))
    cond, at = site_masters.at_filter(db, "departments", "dep")
    rows = db.execute(
        f"""SELECT dep.*,
                  (SELECT COUNT(*) FROM clinics c WHERE c.department_id = dep.id) AS clinic_count,
                  (SELECT COUNT(*) FROM doctors d WHERE d.department_id = dep.id AND d.active = 1) AS doctor_count
           FROM departments dep {'WHERE ' + cond if cond else ''} ORDER BY dep.active DESC, dep.name"""
    ).fetchall()
    return render_template("master/departments.html", rows=rows, current=current or {"active": 1}, did=did, at=at)


# ---------------- Clinics (Specialty) ----------------

@bp.route("/clinics", methods=("GET", "POST"))
@bp.route("/clinics/<int:cid>", methods=("GET", "POST"))
@login_required
def clinics(cid=None):
    db = get_db()
    current = None
    if cid is not None:
        current = db.execute("SELECT * FROM clinics WHERE id = ?", (cid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("clinics", "edit" if cid else "create")
        name, code, errors = _common(request.form)
        dept_id = request.form.get("department_id", type=int)
        description = request.form.get("description", "").strip()[:300] or None
        active = 1 if request.form.get("active") else 0
        if not dept_id or not db.execute("SELECT 1 FROM departments WHERE id = ?", (dept_id,)).fetchone():
            errors.append("Choose a department.")
        if db.execute("SELECT 1 FROM clinics WHERE lower(name) = lower(?) AND id != ?", (name, cid or -1)).fetchone():
            errors.append("A clinic with this name already exists.")
        if errors:
            for e in errors:
                flash(e, "error")
            current = {**(dict(current) if current else {}), "name": name, "code": code,
                       "department_id": dept_id, "description": description, "active": active}
        else:
            if cid:
                db.execute("""UPDATE clinics SET name = ?, code = ?, department_id = ?, description = ?, active = ?
                              WHERE id = ?""", (name, code, dept_id, description, active, cid))
                # Keep doctors of this clinic in the clinic's department.
                db.execute("UPDATE doctors SET department_id = ? WHERE clinic_id = ?", (dept_id, cid))
                audit("update", "clinic", cid)
            else:
                cid = db.execute(
                    "INSERT INTO clinics (name, code, department_id, description, active) VALUES (?, ?, ?, ?, ?)",
                    (name, code, dept_id, description, active)).lastrowid
                audit("create", "clinic", cid)
            db.commit()
            flash("Clinic saved.", "success")
            return redirect(url_for("master.clinics"))
    dept_filter = request.args.get("department_id", type=int)
    rows = db.execute(
        f"""SELECT c.*, dep.name AS department,
                   (SELECT COUNT(*) FROM doctors d WHERE d.clinic_id = c.id AND d.active = 1) AS doctor_count
            FROM clinics c JOIN departments dep ON dep.id = c.department_id
            {'WHERE c.department_id = ?' if dept_filter else ''}
            ORDER BY c.active DESC, dep.name, c.name""",
        [dept_filter] if dept_filter else [],
    ).fetchall()
    depts = db.execute("SELECT * FROM departments ORDER BY active DESC, name").fetchall()
    offered = {d["id"] for d in departments_here(db, (current or {})["department_id"] if current and "department_id" in current.keys() else None)}
    return render_template("master/clinics.html", rows=rows, current=current or {"active": 1}, cid=cid,
                           departments=depts, dept_filter=dept_filter, offered=offered)
