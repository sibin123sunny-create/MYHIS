"""Master → Vitals, Vital Category and Vital Templates.

*Vitals* are the vital signs a nurse can record: name, short name for lists, unit, input type
(number, dropdown or text), accepted range and the normal / critical ranges that flag a value.
A *mandatory* vital must be entered whenever it is on the nurse's form (Nursing, or opened from
the EMR).
The built-in vitals (BP, pulse, temperature, …) can be renamed, re-ranged or made inactive; their
codes are fixed because the BP pair, °F entry and BMI depend on them.

A *Vital Category* (e.g. General, Emergency) is the set of vitals recorded together. It can be
mapped to an encounter type (OP / ER) and a department: the closest match is chosen by default on
the nurse's form, where it can be changed. Triage levels are recorded only with categories that
have *Triage* ticked (Emergency)."""
import re

from .db import finite_float
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import site_masters
from .auth import login_required
from .db import audit, get_db
from .modules import require, requires
from .nursing import ENCOUNTER_TYPES, opts

bp = Blueprint("vitalmaster", __name__, url_prefix="/master")
CODE_RE = re.compile(r"[a-z][a-z0-9_]{1,29}")
RESERVED = {"notes", "triage_level", "category_id", "temp_unit", "next", "bmi", "bp"}
INPUT_TYPES = {"number": "Number", "select": "Dropdown", "text": "Text"}
RANGES = ["min_value", "max_value", "normal_low", "normal_high", "critical_low", "critical_high"]


def _num(f, key):
    raw = (f.get(key) or "").strip().replace(",", ".")
    if not raw:
        return None, False
    try:
        return finite_float(raw), False
    except ValueError:
        return None, True


@bp.route("/vitals", methods=("GET", "POST"))
@bp.route("/vitals/<int:pid>", methods=("GET", "POST"))
@login_required
def params(pid=None):
    db = get_db()
    current = None
    if pid is not None:
        current = db.execute("SELECT * FROM vital_params WHERE id = ?", (pid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("vital_params", "edit" if pid else "create")
        f = request.form
        builtin = bool(current and current["builtin"])
        d = {"name": f.get("name", "").strip()[:60], "short_name": f.get("short_name", "").strip()[:15] or None,
             "unit": f.get("unit", "").strip()[:15] or None,
             "input_type": current["input_type"] if builtin else f.get("input_type", "number"),
             "decimals": 1 if f.get("decimals") == "1" else 0,
             "options": "|".join(opts(f.get("options"))) or None,
             "abnormal_options": "|".join(opts(f.get("abnormal_options"))) or None,
             "sort_order": f.get("sort_order", type=int) or 0, "active": 1 if f.get("active") else 0,
             "is_mandatory": 1 if f.get("is_mandatory") else 0}
        code = current["code"] if current else f.get("code", "").strip().lower()
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        if not current:
            if not CODE_RE.fullmatch(code) or code in RESERVED:
                errors.append("Code: 2–30 lower-case letters, digits or underscore, starting with a letter "
                              "(not a reserved word such as notes or bmi).")
            elif db.execute("SELECT 1 FROM vital_params WHERE code = ?", (code,)).fetchone():
                errors.append("A vital with this code already exists.")
        if d["input_type"] not in INPUT_TYPES:
            errors.append("Choose the input type.")
        if db.execute("SELECT 1 FROM vital_params WHERE lower(name) = lower(?) AND id != ?",
                      (d["name"], pid or -1)).fetchone():
            errors.append("A vital with this name already exists.")
        for key in RANGES:
            d[key], bad = _num(f, key) if d["input_type"] == "number" else (None, False)
            if bad:
                errors.append("Ranges must be numbers.")
                break
        for lo, hi, label in (("min_value", "max_value", "Accepted"), ("normal_low", "normal_high", "Normal"),
                              ("critical_low", "critical_high", "Critical")):
            if d[lo] is not None and d[hi] is not None and d[lo] > d[hi]:
                errors.append(f"{label} range: the low value is above the high value.")
        if d["input_type"] == "select":
            if not d["options"]:
                errors.append("Enter the dropdown values, separated by |.")
            elif any(o not in opts(d["options"]) for o in opts(d["abnormal_options"])):
                errors.append("Flagged values must be among the dropdown values.")
        else:
            d["options"] = d["abnormal_options"] = None
        if errors:
            for msg in errors:
                flash(msg, "error")
            current = {**(dict(current) if current else {}), **d, "code": code}
        else:
            if pid:
                db.execute(f"UPDATE vital_params SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?",
                           [*d.values(), pid])
                audit("update", "vital_param", pid)
            else:
                cols = {**d, "code": code}
                pid = db.execute(f"INSERT INTO vital_params ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                 list(cols.values())).lastrowid
                audit("create", "vital_param", pid)
            db.commit()
            flash("Vital saved.", "success")
            return redirect(url_for("vitalmaster.params"))
    rows = db.execute("""SELECT p.*, (SELECT COUNT(*) FROM vital_category_params cp WHERE cp.param_id = p.id)
                                AS category_count
                         FROM vital_params p ORDER BY p.active DESC, p.sort_order, p.id""").fetchall()
    if current is None:
        nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM vital_params").fetchone()[0]
        current = {"active": 1, "input_type": "number", "decimals": 0, "sort_order": nxt}
    return render_template("master/vitals.html", rows=rows, current=current, pid=pid, input_types=INPUT_TYPES)


@bp.route("/vital-categories", methods=("GET", "POST"))
@bp.route("/vital-categories/<int:cid>", methods=("GET", "POST"))
@login_required
def categories(cid=None):
    db = get_db()
    current, chosen = None, set()
    if cid is not None:
        current = db.execute("SELECT * FROM vital_categories WHERE id = ?", (cid,)).fetchone()
        if current is None:
            abort(404)
        chosen = {r[0] for r in db.execute("SELECT param_id FROM vital_category_params WHERE category_id = ?", (cid,))}
    params = db.execute("SELECT * FROM vital_params ORDER BY active DESC, sort_order, id").fetchall()
    depts = db.execute("SELECT * FROM departments ORDER BY active DESC, name").fetchall()
    if request.method == "POST":
        require("vital_categories", "edit" if cid else "create")
        f = request.form
        d = {"name": f.get("name", "").strip()[:60], "triage": 1 if f.get("triage") else 0,
             "encounter_type": f.get("encounter_type") or None,
             "department_id": f.get("department_id", type=int) or None,
             "is_default": 1 if f.get("is_default") else 0, "active": 1 if f.get("active") else 0,
             "sort_order": f.get("sort_order", type=int) or 0}
        valid_ids = {p["id"] for p in params}
        chosen = {int(x) for x in f.getlist("param_id") if x.isdigit() and int(x) in valid_ids}
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM vital_categories WHERE lower(name) = lower(?) AND id != ?",
                        (d["name"], cid or -1)).fetchone():
            errors.append("A category with this name already exists.")
        if d["encounter_type"] and d["encounter_type"] not in ENCOUNTER_TYPES:
            errors.append("Choose a valid encounter type.")
        if d["department_id"] and d["department_id"] not in {x["id"] for x in depts}:
            errors.append("Choose a valid department.")
        if not chosen and not d["triage"]:
            errors.append("Tick the vitals recorded with this category.")
        if d["is_default"] and not d["active"]:
            errors.append("The default category must be active.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            current = {**(dict(current) if current else {}), **d}
        else:
            if d["is_default"]:
                db.execute("UPDATE vital_categories SET is_default = 0")
            if cid:
                db.execute(f"UPDATE vital_categories SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?",
                           [*d.values(), cid])
                audit("update", "vital_category", cid)
            else:
                cid = db.execute(f"INSERT INTO vital_categories ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "vital_category", cid)
            db.execute("DELETE FROM vital_category_params WHERE category_id = ?", (cid,))
            db.executemany("INSERT INTO vital_category_params VALUES (?, ?)", [(cid, p) for p in chosen])
            db.commit()
            flash("Vital category saved.", "success")
            return redirect(url_for("vitalmaster.categories"))
    rows = db.execute("""SELECT c.*, dep.name AS department,
                                (SELECT group_concat(p.short_name, ', ') FROM
                                   (SELECT p.short_name FROM vital_category_params cp JOIN vital_params p ON p.id = cp.param_id
                                    WHERE cp.category_id = c.id AND p.active = 1 ORDER BY p.sort_order) p) AS vitals
                         FROM vital_categories c LEFT JOIN departments dep ON dep.id = c.department_id
                         ORDER BY c.active DESC, c.sort_order, c.name""").fetchall()
    if current is None:
        nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM vital_categories").fetchone()[0]
        current = {"active": 1, "sort_order": nxt}
    return render_template("master/vital_categories.html", rows=rows, current=current, cid=cid, chosen=chosen,
                           params=params, departments=depts, encounter_types=ENCOUNTER_TYPES)


# ---------------- Vital Templates ----------------

def _template_from_form(f):
    """(head, questions, bands, errors) from the template editor."""
    from .assessments import FLAGS
    errors = []
    head = {"name": f.get("name", "").strip()[:80], "description": f.get("description", "").strip()[:300] or None,
            "sort_order": f.get("sort_order", type=int) or 0, "active": 1 if f.get("active") else 0}
    if not head["name"]:
        errors.append("Name is required.")
    questions = []
    for k in f.getlist("q_key"):
        text = f.get(f"q_text_{k}", "").strip()[:200]
        answers = []
        for a_text, a_score in zip(f.getlist(f"a_text_{k}"), f.getlist(f"a_score_{k}")):
            a_text, a_score = a_text.strip()[:120], a_score.strip().replace(",", ".")
            if not a_text and not a_score:
                continue
            score, bad = _num({"x": a_score}, "x")
            if not a_text or bad or score is None:
                errors.append(f"Question “{text or '?'}”: every answer needs a text and a numeric score.")
            answers.append({"answer": a_text, "score": score if score is not None else a_score})
        if not text and not answers:
            continue
        if not text:
            errors.append("Every question needs its text.")
        if len(answers) < 2:
            errors.append(f"Question “{text or '?'}”: give at least two answers.")
        questions.append({"key": k, "question": text, "answers": answers})
    if not questions:
        errors.append("Add at least one question.")
    bands = []
    for lo, hi, res, fl in zip(f.getlist("b_min"), f.getlist("b_max"), f.getlist("b_result"), f.getlist("b_flag")):
        if not (lo.strip() or hi.strip() or res.strip()):
            continue
        (lo_v, bad1), (hi_v, bad2) = _num({"x": lo}, "x"), _num({"x": hi}, "x")
        if bad1 or bad2:
            errors.append("Score ranges must be numbers.")
        elif lo_v is not None and hi_v is not None and lo_v > hi_v:
            errors.append(f"Result “{res.strip()}”: the from score is above the to score.")
        if not res.strip():
            errors.append("Every score range needs a result.")
        bands.append({"min_score": lo_v if not bad1 else lo, "max_score": hi_v if not bad2 else hi,
                      "result": res.strip()[:80], "flag": fl if fl in FLAGS else ""})
    return head, questions, bands, list(dict.fromkeys(errors))


@bp.route("/vital-templates", methods=("GET", "POST"))
@bp.route("/vital-templates/<int:tid>", methods=("GET", "POST"))
@bp.route("/vital-templates/new", methods=("GET", "POST"), defaults={"tid": 0})
@login_required
def templates(tid=None):
    from .assessments import FLAGS, load_template, save_template
    db = get_db()
    if tid is None and request.method == "GET":
        cond, at = site_masters.at_filter(db, "vital_templates", "t")
        rows = db.execute(f"""SELECT t.*,
                                (SELECT COUNT(*) FROM vital_template_questions q WHERE q.template_id = t.id) AS questions,
                                (SELECT group_concat(b.result, ' · ') FROM
                                   (SELECT result FROM vital_template_bands WHERE template_id = t.id ORDER BY id) b) AS results,
                                (SELECT COUNT(*) FROM assessments a WHERE a.template_id = t.id AND a.deleted = 0) AS used
                             FROM vital_templates t {'WHERE ' + cond if cond else ''} ORDER BY t.active DESC, t.sort_order, t.name""").fetchall()
        return render_template("master/vital_templates.html", rows=rows, at=at)
    if tid is None:
        abort(405)
    t = load_template(db, tid) if tid else None
    if tid and t is None:
        abort(404)
    if request.method == "POST":
        if not can_save_template(tid):
            abort(403)
        head, questions, bands, errors = _template_from_form(request.form)
        ids, site_errors = site_masters.read_sites(db, "vital_templates", tid or None, "vital_templates", "edit" if tid else "create")
        errors += site_errors
        if head["active"] and not errors:
            errors += site_masters.clashes(db, "vital_templates", tid or None, ids)
        if head["name"] and db.execute("SELECT 1 FROM vital_templates WHERE lower(name) = lower(?) AND id != ?",
                                       (head["name"], tid or -1)).fetchone():
            errors.append("A template with this name already exists.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            t = {**head, "id": tid, "questions": questions, "bands": bands}
        else:
            new_id = save_template(db, tid or None, head, questions, bands)
            audit("update" if tid else "create", "vital_template", new_id)
            site_masters.save_sites(db, "vital_templates", new_id, ids, "vital_template")
            db.commit()
            flash("Vital template saved.", "success")
            return redirect(url_for("vitalmaster.templates"))
    if t is None:
        nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM vital_templates").fetchone()[0]
        t = {"id": 0, "active": 1, "sort_order": nxt, "questions": [], "bands": []}
    for i, q in enumerate(t["questions"]):
        q.setdefault("key", str(q.get("id") or i))
    return render_template("master/vital_template_form.html", t=t, tid=tid, flags=FLAGS,
                           can_save=can_save_template(tid))


def can_save_template(tid):
    if tid:
        return site_masters.may_change(get_db(), "vital_templates", tid, "vital_templates")
    return site_masters.may_add(get_db(), "vital_templates")


@bp.route("/vital-templates/<int:tid>/version", methods=("GET", "POST"))
@requires("vital_templates", "view")
def template_version(tid):
    """The scored template again for some locations, with its questions, answers and score ranges (stage SM-2)."""
    from .assessments import load_template, save_template
    db = get_db()
    t = load_template(db, tid)
    if t is None:
        abort(404)
    copy = lambda name: save_template(db, None, {"name": name, "description": t["description"], "sort_order": t["sort_order"], "active": 1},
                                      t["questions"], t["bands"])
    return site_masters.version_page(db, "vital_templates", "vital_templates", t, url_for("vitalmaster.templates", tid=tid), copy, "vital_template",
                                     lambda new: url_for("vitalmaster.templates", tid=new))
