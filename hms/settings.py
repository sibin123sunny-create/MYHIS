"""Admin settings: registration field rules and dropdown lists."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from . import fields as F, site_masters
from .auth import login_required
from .modules import can, require, requires
from .db import audit, get_db

bp = Blueprint("settings", __name__, url_prefix="/settings")


@bp.route("/fields", methods=("GET", "POST"))
@login_required
def fields():
    db = get_db()
    if request.method == "POST":
        require("settings", "edit")
        form = request.form
        for f in F.FIELDS:
            vis = 1 if f.lock or form.get(f"v_{f.key}") else 0
            man = 1 if f.lock or (vis and f.type != "checkbox" and form.get(f"m_{f.key}")) else 0
            label = form.get(f"l_{f.key}", "").strip()[:80] or None
            if label == f.label:
                label = None
            default = form.get(f"d_{f.key}", "").strip()[:200] or None
            if f.type == "select" and default and default not in F.common_lookups()[f.lookup]:
                flash(f"Default for '{f.label}' must be one of its dropdown values; it was cleared.", "error")
                default = None
            db.execute(
                """INSERT INTO field_settings (field_key, visible, mandatory, label, default_value)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(field_key) DO UPDATE SET visible = excluded.visible,
                     mandatory = excluded.mandatory, label = excluded.label,
                     default_value = excluded.default_value""",
                (f.key, vis, man, label, default),
            )
        audit("update", "field_settings")
        db.commit()
        flash("Registration field settings saved.", "success")
        return redirect(url_for("settings.fields", section=request.form.get("section", "")))
    cfg = F.config()
    sections = []
    for key, title in F.SECTIONS.items():
        fs = [f for f in F.FIELDS if f.section == key]
        sections.append((key, title, fs, sum(cfg[f.key].visible for f in fs)))
    return render_template("settings/fields.html", sections=sections, cfg=cfg, lookups=F.common_lookups(),
                           active=request.args.get("section") or "personal")


@bp.route("/fields/reset", methods=("POST",))
@requires("settings", "edit")
def reset_fields():
    db = get_db()
    db.execute("DELETE FROM field_settings")
    audit("reset", "field_settings")
    db.commit()
    flash("All registration fields are back to factory defaults.", "success")
    return redirect(url_for("settings.fields"))


@bp.route("/lookups", methods=("GET", "POST"))
@login_required
def lookups():
    cat = request.values.get("cat", "title")
    if cat not in F.LOOKUP_CATEGORIES:
        abort(404)
    db = get_db()
    if request.method == "POST":
        action = request.form.get("action")
        local_ok = cat not in F.COMMON_LISTS
        if not (can("settings", "edit") or (local_ok and site_masters.may_add(db, "settings", "edit"))):
            abort(403)
        if action == "add":
            ids, errors = site_masters.read_sites(db, "lookups", None, "settings", "edit") if local_ok else (None, [])
            value = request.form.get("value", "").strip()[:100]
            if not value:
                errors.append("Enter a value.")
            for m in errors:
                flash(m, "error")
            if not errors:
                existing = db.execute("SELECT id, active FROM lookups WHERE category = ? AND lower(value) = lower(?)",
                                      (cat, value)).fetchone()
                if existing:
                    before = site_masters.sites_of(db, "lookups", existing["id"])
                    if not existing["active"] and not site_masters.may_change(db, "lookups", existing["id"], "settings"):
                        flash("This value is switched off for all locations: only a login that may change what all facilities share can switch it on.", "error")
                        return redirect(url_for("settings.lookups", cat=cat))
                    db.execute("UPDATE lookups SET active = 1 WHERE id = ?", (existing["id"],))
                    if ids is not None and before:  # local so far: these locations join, all = common from now on; a common one stays common
                        site_masters.save_sites(db, "lookups", existing["id"], before | ids if ids else set(), "lookup")
                else:
                    nxt = db.execute("SELECT COALESCE(MAX(sort), -1) + 1 FROM lookups WHERE category = ?",
                                     (cat,)).fetchone()[0]
                    lid = db.execute("INSERT INTO lookups (category, value, sort) VALUES (?, ?, ?)", (cat, value, nxt)).lastrowid
                    site_masters.save_sites(db, "lookups", lid, ids, "lookup")
                flash(f"Added '{value}'.", "success")
        elif action in ("toggle", "up", "down", "locations"):
            lid = request.form.get("id", type=int)
            row = db.execute("SELECT * FROM lookups WHERE id = ? AND category = ?", (lid, cat)).fetchone()
            if row is None:
                abort(404)
            site_masters.require_change(db, "lookups", lid, "settings")
            if action == "locations":
                ids, errors = site_masters.read_sites(db, "lookups", lid, "settings", "edit") if local_ok else (None, [])
                for m in errors:
                    flash(m, "error")
                if errors:
                    return redirect(url_for("settings.lookups", cat=cat, loc=lid))
                site_masters.save_sites(db, "lookups", lid, ids, "lookup")
            elif action == "toggle":
                db.execute("UPDATE lookups SET active = 1 - active WHERE id = ?", (lid,))
            else:
                items = db.execute("SELECT id FROM lookups WHERE category = ? ORDER BY sort, value", (cat,)).fetchall()
                ids = [r["id"] for r in items]
                i = ids.index(lid)
                j = i - 1 if action == "up" else i + 1
                if 0 <= j < len(ids):
                    ids[i], ids[j] = ids[j], ids[i]
                    db.executemany("UPDATE lookups SET sort = ? WHERE id = ?", list(enumerate(ids)))
        audit("update", f"lookup:{cat}")
        db.commit()
        return redirect(url_for("settings.lookups", cat=cat))
    cond, at = site_masters.at_filter(db, "lookups", "l")
    items = db.execute(f"SELECT l.* FROM lookups l WHERE l.category = ? {'AND ' + cond if cond else ''} ORDER BY l.sort, l.value", (cat,)).fetchall()
    used_by = [f.label for f in F.FIELDS if f.lookup == cat]
    return render_template("settings/lookups.html", cat=cat, items=items, used_by=used_by,
                           categories=F.LOOKUP_CATEGORIES, at=at, common=cat in F.COMMON_LISTS, loc=request.args.get("loc", type=int))
