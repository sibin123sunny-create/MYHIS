"""Master → Blood Bank Setup: ISBT Product Master, Donor Questionnaire & Sub-Questions, Blood Bag Master.

Blueprint `bbmaster` (/master/blood-bank, menu `bb_master` view / create / edit).
"""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..inventory import num
from ..modules import require, requires
from . import (ANSWER_TYPES, BAG_SYSTEMS, DEFERRAL_TYPES, FIN_RE, PLACEHOLDER_FIN, PRODUCT_CATEGORIES, RESULT_SOURCES,
               bag_stock)

bp = Blueprint("bbmaster", __name__, url_prefix="/master/blood-bank")
CODE_RE = re.compile(r"[A-Z0-9][A-Z0-9_-]{1,19}")


@bp.route("/", methods=("GET", "POST"))
@bp.route("/products", methods=("GET", "POST"))
@bp.route("/products/<int:pid>", methods=("GET", "POST"))
@requires("bb_master", "view")
def products(pid=None):
    db = get_db()
    current = None
    if pid:
        current = db.execute("SELECT * FROM bb_isbt_products WHERE id = ?", (pid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("bb_master", "edit" if pid else "create")
        f = request.form
        code = (f.get("product_code") or "").strip().upper()[:20]
        name = " ".join((f.get("name") or "").split())[:100]
        name_ar = " ".join((f.get("name_ar") or "").split())[:100] or None
        cat = f.get("category") or ""
        days = f.get("shelf_life_days", type=int)
        hours = f.get("shelf_life_hours", type=int) or 0
        tmin = num(f.get("temp_min"))
        tmax = num(f.get("temp_max"))
        vol = f.get("default_volume_ml", type=int) if (f.get("default_volume_ml") or "").strip() else None
        sid = f.get("service_id", type=int) or None
        sort_order = f.get("sort_order", type=int) or 0
        sep = f.get("separation_hours", type=int) if (f.get("separation_hours") or "").strip() else None
        d = {
            "product_code": code, "name": name, "name_ar": name_ar, "category": cat,
            "is_whole_blood": 1 if f.get("is_whole_blood") else 0,
            "shelf_life_days": days if days is not None else 0, "shelf_life_hours": hours,
            "temp_min": tmin if tmin is not False else None, "temp_max": tmax if tmax is not False else None,
            "default_volume_ml": vol, "service_id": sid, "sort_order": sort_order,
            "active": 1 if f.get("active") else 0, "separation_hours": sep,
        }
        errors = []
        if not CODE_RE.fullmatch(code):
            errors.append("Enter a valid ISBT product code (e.g. E0312, E0154).")
        elif db.execute("SELECT 1 FROM bb_isbt_products WHERE product_code = ? AND id != ?", (code, pid or -1)).fetchone():
            errors.append(f"ISBT product code {code} already exists.")
        if not name:
            errors.append("Enter the product name.")
        if cat not in PRODUCT_CATEGORIES:
            errors.append("Choose a valid product category.")
        if days is None or days < 0 or hours < 0 or (days == 0 and hours == 0):
            errors.append("Enter shelf life in days or hours.")
        if tmin is False or tmax is False:
            errors.append("Storage temperatures must be numbers.")
        elif tmin is not None and tmax is not None and tmin > tmax:
            errors.append("Minimum storage temperature cannot exceed maximum.")
        if vol is not None and not 1 <= vol <= 2000:
            errors.append("Default volume must be between 1 and 2000 mL.")
        if sep is not None and not 1 <= sep <= 72:
            errors.append("The separation limit must be between 1 and 72 hours (empty = no limit).")
        if sid and not db.execute("SELECT 1 FROM services WHERE id = ? AND active = 1", (sid,)).fetchone():
            errors.append("Choose a valid active service.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": pid}
        else:
            if pid:
                db.execute(f"UPDATE bb_isbt_products SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?",
                           [*d.values(), pid])
                audit("update", "bb_isbt_product", pid)
            else:
                d["created_by"] = g.user["id"]
                pid = db.execute(f"INSERT INTO bb_isbt_products ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "bb_isbt_product", pid)
            db.commit()
            flash(f"ISBT product {code} saved.", "success")
            return redirect(url_for("bbmaster.products"))
    rows = db.execute("""SELECT p.*, s.code AS service_code, s.name AS service_name,
                                (SELECT COUNT(*) FROM bb_questions q WHERE q.isbt_product_id = p.id AND q.active = 1) AS q_count
                         FROM bb_isbt_products p LEFT JOIN services s ON s.id = p.service_id
                         ORDER BY p.active DESC, p.sort_order, p.product_code""").fetchall()
    services = db.execute("SELECT id, code, name FROM services WHERE active = 1 ORDER BY name").fetchall()
    if current is None:
        nxt = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM bb_isbt_products").fetchone()[0]
        current = {"active": 1, "shelf_life_days": 35, "shelf_life_hours": 0, "sort_order": nxt, "category": "Whole Blood"}
    return render_template("blood_bank/master_products.html", rows=rows, current=current, pid=pid,
                           categories=PRODUCT_CATEGORIES, services=services)


@bp.route("/questions", methods=("GET", "POST"))
@bp.route("/questions/<int:qid>", methods=("GET", "POST"))
@requires("bb_master", "view")
def questions(qid=None):
    db = get_db()
    products_list = db.execute("SELECT * FROM bb_isbt_products ORDER BY active DESC, sort_order, product_code").fetchall()
    current = None
    if qid:
        current = db.execute("SELECT * FROM bb_questions WHERE id = ?", (qid,)).fetchone()
        if current is None:
            abort(404)
    prod_id = (current["isbt_product_id"] if current else None) or request.args.get("product_id", type=int) or (
        products_list[0]["id"] if products_list else None)
    if request.method == "POST":
        require("bb_master", "edit" if qid else "create")
        f = request.form
        prod_id = f.get("isbt_product_id", type=int) or prod_id
        parent_id = f.get("parent_question_id", type=int) or None
        trigger_ans = " ".join((f.get("trigger_answer") or "").split())[:60] or None
        qtext = " ".join((f.get("question_text") or "").split())[:300]
        qtext_ar = " ".join((f.get("question_text_ar") or "").split())[:300] or None
        atype = f.get("answer_type") or "Yes/No"
        choices = "|".join(x.strip() for x in (f.get("choices") or "").split("|") if x.strip())[:200] or None
        def_ans = " ".join((f.get("deferral_answer") or "").split())[:60] or None
        def_type = f.get("deferral_type") or "None"
        def_days = f.get("deferral_days", type=int) if (f.get("deferral_days") or "").strip() else None
        def_reason = " ".join((f.get("deferral_reason") or "").split())[:200] or None
        d = {
            "isbt_product_id": prod_id, "parent_question_id": parent_id,
            "trigger_answer": trigger_ans if parent_id else None,
            "question_text": qtext, "question_text_ar": qtext_ar, "answer_type": atype,
            "choices": choices if atype == "Choice" else None,
            "deferral_answer": def_ans if def_type != "None" else None,
            "deferral_type": def_type,
            "deferral_days": def_days if def_type == "Temporary" else None,
            "deferral_reason": def_reason if def_type != "None" else None,
            "required": 1 if f.get("required") else 0,
            "sort_order": f.get("sort_order", type=int) or 0,
            "active": 1 if f.get("active") else 0,
        }
        errors = []
        if not prod_id or not db.execute("SELECT 1 FROM bb_isbt_products WHERE id = ?", (prod_id,)).fetchone():
            errors.append("Choose the ISBT product.")
        if parent_id:
            if parent_id == qid:
                errors.append("A question cannot be its own parent.")
            else:
                parent = db.execute("SELECT * FROM bb_questions WHERE id = ? AND isbt_product_id = ?",
                                    (parent_id, prod_id)).fetchone()
                if parent is None or parent["parent_question_id"] is not None:
                    errors.append("Parent must be a main question of the same ISBT product.")
            if not d["trigger_answer"]:
                errors.append("Enter the parent answer that triggers this sub-question (e.g. Yes).")
        if not qtext:
            errors.append("Enter the question text.")
        if atype not in ANSWER_TYPES:
            errors.append("Choose a valid answer type.")
        if atype == "Choice" and not d["choices"]:
            errors.append("Enter choices separated by |.")
        if def_type not in DEFERRAL_TYPES:
            errors.append("Choose a valid deferral rule.")
        elif def_type != "None":
            if not d["deferral_answer"]:
                errors.append("Enter the answer that triggers deferral.")
            if def_type == "Temporary" and (not def_days or def_days < 1 or def_days > 3650):
                errors.append("Enter temporary deferral days (1 to 3650).")
            if not d["deferral_reason"]:
                errors.append("Enter the deferral reason.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": qid}
        else:
            if qid:
                db.execute(f"UPDATE bb_questions SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?",
                           [*d.values(), qid])
                audit("update", "bb_question", qid)
            else:
                d["created_by"] = g.user["id"]
                qid = db.execute(f"INSERT INTO bb_questions ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "bb_question", qid)
            db.commit()
            flash("Question saved.", "success")
            return redirect(url_for("bbmaster.questions", product_id=prod_id))
    rows = db.execute("""SELECT q.*, p.question_text AS parent_text
                         FROM bb_questions q LEFT JOIN bb_questions p ON p.id = q.parent_question_id
                         WHERE q.isbt_product_id = ?
                         ORDER BY COALESCE(q.parent_question_id, q.id), q.parent_question_id IS NOT NULL, q.sort_order, q.id""",
                      (prod_id,)).fetchall() if prod_id else []
    parents = [r for r in rows if r["parent_question_id"] is None and r["id"] != qid]
    if current is None:
        nxt = (db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM bb_questions WHERE isbt_product_id = ?",
                          (prod_id,)).fetchone()[0] if prod_id else 10)
        current = {"isbt_product_id": prod_id, "answer_type": "Yes/No", "deferral_type": "None",
                   "required": 1, "active": 1, "sort_order": nxt}
    return render_template("blood_bank/master_questions.html", products=products_list, prod_id=prod_id,
                           rows=rows, parents=parents, current=current, qid=qid,
                           answer_types=ANSWER_TYPES, deferral_types=DEFERRAL_TYPES)


@bp.route("/bags", methods=("GET", "POST"))
@bp.route("/bags/<int:bid>", methods=("GET", "POST"))
@requires("bb_master", "view")
def bags(bid=None):
    db = get_db()
    current = None
    if bid:
        current = db.execute("SELECT * FROM bb_bag_types WHERE id = ?", (bid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("bb_master", "edit" if bid else "create")
        f = request.form
        d = {
            "name": " ".join((f.get("name") or "").split())[:80],
            "bag_system": f.get("bag_system") or "",
            "item_id": f.get("item_id", type=int),
            "isbt_product_id": f.get("isbt_product_id", type=int),
            "volume_ml": f.get("volume_ml", type=int),
            "anticoagulant": " ".join((f.get("anticoagulant") or "").split())[:40] or None,
            "active": 1 if f.get("active") else 0,
        }
        errors = []
        if not d["name"]:
            errors.append("Enter the blood bag name.")
        elif db.execute("SELECT 1 FROM bb_bag_types WHERE name = ? AND id != ?", (d["name"], bid or -1)).fetchone():
            errors.append(f"A blood bag named {d['name']} already exists.")
        if d["bag_system"] not in BAG_SYSTEMS:
            errors.append("Choose a valid bag system.")
        if not d["item_id"] or not db.execute("SELECT 1 FROM drug_items WHERE id = ? AND active = 1",
                                              (d["item_id"],)).fetchone():
            errors.append("Link an active empty blood bag item from Item Master.")
        if not d["isbt_product_id"] or not db.execute("SELECT 1 FROM bb_isbt_products WHERE id = ? AND active = 1",
                                                      (d["isbt_product_id"],)).fetchone():
            errors.append("Choose an active ISBT collection product.")
        if not d["volume_ml"] or not 50 <= d["volume_ml"] <= 1000:
            errors.append("Volume must be between 50 and 1000 mL.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": bid}
        else:
            if bid:
                db.execute(f"UPDATE bb_bag_types SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?",
                           [*d.values(), bid])
                audit("update", "bb_bag_type", bid)
            else:
                d["created_by"] = g.user["id"]
                bid = db.execute(f"INSERT INTO bb_bag_types ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "bb_bag_type", bid)
            db.commit()
            flash(f"Blood bag {d['name']} saved.", "success")
            return redirect(url_for("bbmaster.bags"))
    rows = [dict(r, stock=bag_stock(db, r["item_id"])) for r in db.execute(
        """SELECT b.*, i.brand_name AS item_name, i.code AS item_code, p.product_code, p.name AS product_name
           FROM bb_bag_types b JOIN drug_items i ON i.id = b.item_id JOIN bb_isbt_products p ON p.id = b.isbt_product_id
           ORDER BY b.active DESC, b.name""").fetchall()]
    bag_items = db.execute("""SELECT id, code, brand_name, item_type FROM drug_items
                              WHERE active = 1 AND item_type IN ('Blood bag', 'Consumable', 'Surgical')
                              ORDER BY item_type = 'Blood bag' DESC, brand_name""").fetchall()
    products_list = db.execute("""SELECT id, product_code, name FROM bb_isbt_products WHERE active = 1
                                  ORDER BY is_whole_blood DESC, sort_order, product_code""").fetchall()
    bb_stores = db.execute("SELECT name, code FROM inv_stores WHERE is_blood_bank = 1 AND active = 1 ORDER BY name").fetchall()
    if current is None:
        current = {"active": 1, "bag_system": "Triple", "volume_ml": 450}
    return render_template("blood_bank/master_bags.html", rows=rows, current=current, bid=bid,
                           bag_systems=BAG_SYSTEMS, bag_items=bag_items, products=products_list, bb_stores=bb_stores)


def used_elsewhere(db, fin):
    from ..sites import everywhere, here
    if not here():
        return False
    with everywhere(db):
        return db.execute("SELECT 1 FROM bb_settings WHERE facility_code = ? AND facility_id != ?", (fin, here())).fetchone() is not None


@bp.route("/settings", methods=("GET", "POST"))
@requires("bb_master", "view")
def settings():
    """ISBT 128 facility identification number (FIN) used in new donation numbers (phase 58b)."""
    db = get_db()
    row = db.execute("SELECT s.*, u.full_name AS updated_name FROM bb_settings s LEFT JOIN users u ON u.id = s.updated_by "
                     "WHERE s.id = 1").fetchone()
    if request.method == "POST":
        require("bb_master", "edit")
        fin = (request.form.get("facility_code") or "").strip().upper()
        source = request.form.get("result_source") or row["result_source"]
        if not FIN_RE.fullmatch(fin):
            flash("Enter the facility number as one letter and four digits (e.g. W1234).", "error")
        elif source not in RESULT_SOURCES:
            flash("Choose where donor test results are entered.", "error")
        elif fin != PLACEHOLDER_FIN and used_elsewhere(db, fin):
            flash("Another facility of the group uses this number. Every blood bank has its own (ISBT 128).", "error")
        else:
            db.execute("""UPDATE bb_settings SET facility_code = ?, result_source = ?, updated_at = datetime('now', 'localtime'),
                          updated_by = ? WHERE id = 1""", (fin, source, g.user["id"]))
            audit("update", "bb_settings", 1, f"{fin}; results in {source}")
            db.commit()
            flash("Blood Bank settings saved.", "success")
            return redirect(url_for("bbmaster.settings"))
    used = db.execute("SELECT COUNT(*) FROM bb_collections").fetchone()[0]
    return render_template("blood_bank/master_settings.html", s=row, placeholder=PLACEHOLDER_FIN, used=used,
                           sources=RESULT_SOURCES)


@bp.route("/tests", methods=("GET", "POST"))
@bp.route("/tests/<int:tid>", methods=("GET", "POST"))
@requires("bb_master", "view")
def tests(tid=None):
    """Infection (TTI) screening tests every donation must clear before release (phase 58b-2)."""
    db = get_db()
    current = None
    if tid:
        current = db.execute("SELECT * FROM bb_tti_tests WHERE id = ?", (tid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("bb_master", "edit" if tid else "create")
        f = request.form
        d = {"code": (f.get("code") or "").strip().upper()[:20],
             "name": " ".join((f.get("name") or "").split())[:100],
             "name_ar": " ".join((f.get("name_ar") or "").split())[:100] or None,
             "method": " ".join((f.get("method") or "").split())[:60] or None,
             "sort_order": f.get("sort_order", type=int) or 0,
             "active": 1 if f.get("active") else 0}
        errors = []
        if not CODE_RE.fullmatch(d["code"]):
            errors.append("Enter a short test code (letters and digits).")
        elif db.execute("SELECT 1 FROM bb_tti_tests WHERE code = ? AND id != ?", (d["code"], tid or -1)).fetchone():
            errors.append(f"Test code {d['code']} already exists.")
        if not d["name"]:
            errors.append("Enter the test name.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": tid}
        else:
            if tid:
                db.execute(f"UPDATE bb_tti_tests SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), tid])
                audit("update", "bb_tti_test", tid)
            else:
                d["created_by"] = g.user["id"]
                tid = db.execute(f"INSERT INTO bb_tti_tests ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "bb_tti_test", tid)
            db.commit()
            flash(f"Test {d['name']} saved.", "success")
            return redirect(url_for("bbmaster.tests"))
    rows = db.execute("SELECT * FROM bb_tti_tests ORDER BY active DESC, sort_order, code").fetchall()
    return render_template("blood_bank/master_tests.html", rows=rows, tid=tid,
                           current=current or {"active": 1, "sort_order": (len(rows) + 1) * 10})
