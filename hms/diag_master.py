"""Master → Diagnostics Setup: lab test parameters and sample types, imaging / cardiology rooms and
resources, and per-section workflow settings (authorisation levels, PACS viewer link)."""
from .db import finite_float
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .diagnostics import IMAGING, SECTIONS, VALUE_TYPES, crit_range, ref_range, settings
from .modules import require, requires

bp = Blueprint("diagmaster", __name__, url_prefix="/master/diagnostics")


def _num(raw):
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return finite_float(raw)
    except ValueError:
        return False


@bp.route("/lab-tests")
@requires("diag_setup", "view")
def lab_tests():
    db = get_db()
    q = request.args.get("q", "").strip()
    params = []
    where = ""
    if q:
        where = " AND (v.code LIKE ? OR v.name LIKE ?)"
        params = [f"{q}%", f"%{q}%"]
    rows = db.execute(f"""SELECT v.*, c.name AS category, s.name AS subcategory,
                                 (SELECT COUNT(*) FROM lab_parameters x WHERE x.service_id = v.id AND x.active = 1) AS n_params
                          FROM services v JOIN service_categories c ON c.id = v.category_id
                          LEFT JOIN service_subcategories s ON s.id = v.subcategory_id
                          WHERE c.section = 'Laboratory' {where} ORDER BY v.active DESC, s.sort_order, v.name""",
                      params).fetchall()
    return render_template("diag/master_lab_tests.html", rows=rows, q=q)


@bp.route("/lab-tests/<int:sid>", methods=("GET", "POST"))
@bp.route("/lab-tests/<int:sid>/param/<int:pid>", methods=("GET", "POST"))
@requires("diag_setup", "view")
def lab_test(sid, pid=None):
    from .fields import lookups
    db = get_db()
    svc = db.execute("""SELECT v.*, c.name AS category FROM services v JOIN service_categories c ON c.id = v.category_id
                        WHERE v.id = ? AND c.section = 'Laboratory'""", (sid,)).fetchone()
    if svc is None:
        abort(404)
    current = None
    if pid:
        current = db.execute("SELECT * FROM lab_parameters WHERE id = ? AND service_id = ?", (pid, sid)).fetchone()
        if current is None:
            abort(404)
    f = request.form
    if request.method == "POST" and f.get("form") == "sample":
        require("diag_setup", "edit")
        st = f.get("sample_type", "")
        if st and st not in lookups()["sample_type"]:
            flash("Choose a sample type from the list.", "error")
        else:
            db.execute("UPDATE services SET sample_type = ? WHERE id = ?", (st or None, sid))
            audit("update", "service", sid)
            db.commit()
            flash("Sample type saved.", "success")
        return redirect(url_for("diagmaster.lab_test", sid=sid))
    if request.method == "POST":
        require("diag_setup", "edit" if pid else "create")
        d = {"name": " ".join(f.get("name", "").split())[:80], "unit": f.get("unit", "").strip()[:30] or None,
             "value_type": f.get("value_type", "Numeric"), "ref_low": _num(f.get("ref_low")),
             "ref_high": _num(f.get("ref_high")), "ref_text": f.get("ref_text", "").strip()[:80] or None,
             "crit_low": _num(f.get("crit_low")), "crit_high": _num(f.get("crit_high")),
             "crit_options": "|".join(o for o in f.getlist("crit_options") if o.strip())[:300] or None,
             "options": "|".join(o.strip() for o in f.get("options", "").replace("\n", "|").split("|") if o.strip())[:500] or None,
             "sort_order": f.get("sort_order", type=int) or 0, "active": 1 if f.get("active") else 0}
        errors = []
        from .codesets import check as code_check
        d["loinc_code"], err = code_check(db, "LOINC", f.get("loinc_code"))
        if err:
            errors.append(err)
        if not d["name"]:
            errors.append("Enter the parameter name.")
        if d["value_type"] not in VALUE_TYPES:
            errors.append("Choose the value type.")
        if d["ref_low"] is False or d["ref_high"] is False:
            errors.append("Reference low / high must be numbers.")
        elif d["ref_low"] is not None and d["ref_high"] is not None and d["ref_low"] > d["ref_high"]:
            errors.append("Reference low is above reference high.")
        if d["crit_low"] is False or d["crit_high"] is False:
            errors.append("Critical low / high must be numbers.")
        else:
            if d["crit_low"] is not None and d["ref_low"] not in (None, False) and d["crit_low"] > d["ref_low"]:
                errors.append("Critical low must not be above the reference low.")
            if d["crit_high"] is not None and d["ref_high"] not in (None, False) and d["crit_high"] < d["ref_high"]:
                errors.append("Critical high must not be below the reference high.")
        if d["value_type"] == "Option" and not d["options"]:
            errors.append("Enter the choices for an Option parameter (one per line or separated by |).")
        if d["value_type"] != "Option":
            d["options"] = d["crit_options"] = None
        elif d["crit_options"]:  # only choices of the list can be critical
            d["crit_options"] = "|".join(c for c in d["crit_options"].split("|") if c in d["options"].split("|")) or None
        if d["value_type"] != "Numeric":
            d["ref_low"] = d["ref_high"] = d["crit_low"] = d["crit_high"] = None
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d,
                       **{k: None for k in ("ref_low", "ref_high", "crit_low", "crit_high") if d[k] is False}}
        else:
            if pid:
                db.execute(f"UPDATE lab_parameters SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), pid])
                audit("update", "lab_parameter", pid)
            else:
                pid = db.execute(f"INSERT INTO lab_parameters (service_id, {', '.join(d)}) VALUES (?, {', '.join('?' * len(d))})",
                                 [sid, *d.values()]).lastrowid
                audit("create", "lab_parameter", pid)
            db.commit()
            flash(f"Parameter {d['name']} saved.", "success")
            return redirect(url_for("diagmaster.lab_test", sid=sid))
    rows = db.execute("SELECT * FROM lab_parameters WHERE service_id = ? ORDER BY active DESC, sort_order, id",
                      (sid,)).fetchall()
    if current is None:
        nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM lab_parameters WHERE service_id = ?",
                         (sid,)).fetchone()[0]
        current = {"active": 1, "value_type": "Numeric", "sort_order": nxt}
    return render_template("diag/master_lab_test.html", svc=svc, rows=rows, current=current, pid=pid,
                           value_types=VALUE_TYPES, sample_types=lookups()["sample_type"], ref_range=ref_range,
                           crit_range=crit_range)


@bp.route("/resources", methods=("GET", "POST"))
@bp.route("/resources/<int:rid>", methods=("GET", "POST"))
@requires("diag_setup", "view")
def resources(rid=None):
    db = get_db()
    current = None
    if rid:
        current = db.execute("SELECT * FROM diag_resources WHERE id = ?", (rid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("diag_setup", "edit" if rid else "create")
        f = request.form
        d = {"section": f.get("section", ""), "name": " ".join(f.get("name", "").split())[:60],
             "modality": f.get("modality", "").strip()[:40] or None, "sort_order": f.get("sort_order", type=int) or 0,
             "active": 1 if f.get("active") else 0}
        errors = []
        if d["section"] not in IMAGING:
            errors.append("Choose Radiology or Cardiology.")
        if not d["name"]:
            errors.append("Enter the room / resource name.")
        elif db.execute("SELECT 1 FROM diag_resources WHERE section = ? AND name = ? AND id != ?",
                        (d["section"], d["name"], rid or -1)).fetchone():
            errors.append(f"{d['section']} already has a resource with this name.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d}
        else:
            if rid:
                db.execute(f"UPDATE diag_resources SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), rid])
                audit("update", "diag_resource", rid)
            else:
                rid = db.execute(f"INSERT INTO diag_resources ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "diag_resource", rid)
            db.commit()
            flash(f"{d['name']} saved.", "success")
            return redirect(url_for("diagmaster.resources"))
    rows = db.execute("""SELECT r.*, (SELECT COUNT(*) FROM service_orders o WHERE o.resource_id = r.id) AS used
                         FROM diag_resources r ORDER BY r.section DESC, r.active DESC, r.sort_order, r.name""").fetchall()
    if current is None:
        current = {"active": 1, "section": request.args.get("section", "Radiology"),
                   "sort_order": db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM diag_resources").fetchone()[0]}
    return render_template("diag/master_resources.html", rows=rows, current=current, rid=rid, sections=IMAGING)


@bp.route("/settings", methods=("GET", "POST"), endpoint="settings")
@requires("diag_setup", "view")
def settings_page():
    db = get_db()
    if request.method == "POST":
        require("diag_setup", "edit")
        f = request.form
        section = f.get("section", "")
        if section not in SECTIONS:
            abort(400)
        levels = f.get("auth_levels", type=int)
        url = f.get("pacs_url", "").strip()[:300] or None
        escalate = f.get("crit_escalate_min", type=int) if section == "Laboratory" else 30
        from .lab import LABEL_SIZES
        lsize = f.get("label_size") if f.get("label_size") in LABEL_SIZES else "50x25"
        if levels not in (1, 2, 3):
            flash("Choose 1, 2 or 3 authorisation levels.", "error")
        elif escalate is None or not 5 <= escalate <= 1440:
            flash("Critical results escalate after 5 to 1440 minutes.", "error")
        elif url and not url.lower().startswith(("http://", "https://")):
            flash("The PACS viewer link must start with http:// or https://.", "error")
        else:
            names = [f.get(f"level{n}_name", "").strip()[:60] or None for n in (1, 2, 3)]
            db.execute("""INSERT INTO diag_settings (section, auth_levels, level1_name, level2_name, level3_name,
                                                     distinct_users, pacs_url, crit_escalate_min, label_size)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                          ON CONFLICT(section) DO UPDATE SET auth_levels = excluded.auth_levels,
                            level1_name = excluded.level1_name, level2_name = excluded.level2_name,
                            level3_name = excluded.level3_name, distinct_users = excluded.distinct_users,
                            pacs_url = excluded.pacs_url, crit_escalate_min = excluded.crit_escalate_min,
                            label_size = excluded.label_size""",
                       (section, levels, *names, 1 if f.get("distinct_users") else 0,
                        url if section in IMAGING else None, escalate, lsize))
            audit("update", "diag_settings", None)
            db.commit()
            flash(f"{section} workflow saved. Results already waiting keep the levels they were submitted with.",
                  "success")
        return redirect(url_for("diagmaster.settings"))
    rows = [settings(db, s) for s in SECTIONS]
    from .lab import LABEL_SIZES
    return render_template("diag/master_settings.html", rows=rows, imaging=IMAGING, label_sizes=LABEL_SIZES)

