"""Consent texts of one or several locations (stage SM-2): a surgery / anaesthesia / blood or IVF consent worded for chosen locations.

The common text stays in `ot_consent_templates` / `ivf_consent_templates` (one per kind). At a location with an active text of its own here, that one
is copied when a consent is prepared; consents already prepared keep the words they were printed with."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import site_masters
from .db import audit, get_db
from .modules import can

bp = Blueprint("consentver", __name__, url_prefix="/master/consent-texts")

AREAS = {"ot": ("OT", "ot_tariff", "ot_consent_templates", "ottariff.index", "Surgery consents per location"),
         "ivf": ("IVF", "ivf_consent_forms", "ivf_consent_templates", "ivfconsentforms.forms", "IVF consents per location")}


def local_text(db, area, kind, row=None):
    """The location's own text, or None: the common one applies. `row`: the request, cycle, donor or consent, for its location."""
    fid = site_masters.place(db, row)
    if not fid:
        return None
    return db.execute(f"""SELECT c.* FROM consent_versions c WHERE c.area = ? AND c.kind = ? AND c.active = 1
                          AND {site_masters.local('consent_versions', 'c')} AND {site_masters.applies('consent_versions', 'c', fid)} ORDER BY c.id LIMIT 1""",
                      (area, kind)).fetchone()


def _clash(db, area, kind, vid, ids):
    out = []
    for r in db.execute("SELECT id, title FROM consent_versions WHERE area = ? AND kind = ? AND active = 1 AND id != ? ORDER BY id", (area, kind, vid or 0)).fetchall():
        both = ids & site_masters.sites_of(db, "consent_versions", r["id"])
        if both:
            out.append(f"{r['title']} already applies at {site_masters.names(db, both)}: change its locations first, or make it inactive.")
    return out


@bp.route("/<area>", methods=("GET", "POST"))
@bp.route("/<area>/<int:vid>", methods=("GET", "POST"))
def index(area, vid=None):
    """List and form; `?kind=` starts a new text from the common one."""
    if g.user is None:
        return redirect(url_for("auth.login", next=request.path))
    if area not in AREAS:
        abort(404)
    name, menu, table, back, title = AREAS[area]
    if not can(menu, "view"):
        abort(403)
    if not site_masters.several():
        abort(404)
    db = get_db()
    commons = {r["kind"]: r for r in db.execute(f"SELECT * FROM {table} ORDER BY id")}
    current = None
    if vid:
        current = db.execute("SELECT * FROM consent_versions WHERE id = ? AND area = ?", (vid, name)).fetchone()
        if current is None:
            abort(404)
    kind = current["kind"] if current else request.values.get("kind")
    if kind and kind not in commons:
        abort(404)
    may = site_masters.may_change(db, "consent_versions", vid, menu) if vid else site_masters.may_add(db, menu, "edit")
    if request.method == "POST":
        if not kind:
            abort(404)
        if not may:
            abort(403)
        f = request.form
        ids, errors = site_masters.read_sites(db, "consent_versions", vid, menu, "edit")
        if not ids and not errors:
            errors.append("Tick at least one location: a version is made for chosen locations.")
        d = {"title": f.get("title", "").strip()[:150], "body": f.get("body", "").strip()[:8000], "body_ar": f.get("body_ar", "").strip()[:8000] or None,
             "valid_days": f.get("valid_days", type=int) if area == "ivf" else None, "required": 1 if area == "ot" or f.get("required") else 0,
             "active": 1 if f.get("active") else 0}
        if not d["title"] or not d["body"]:
            errors.append("Enter the title and the text.")
        if d["valid_days"] is not None and not 1 <= d["valid_days"] <= 3650:
            errors.append("Valid for: 1 to 3650 days, or empty for no end.")
        if d["active"] and not errors:
            errors += _clash(db, name, kind, vid, ids)
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {"version": 1}), **d, "kind": kind}
        else:
            d["updated_by"] = g.user["id"]
            if vid:
                d["version"] = current["version"] + (1 if (d["title"], d["body"], d["body_ar"]) != (current["title"], current["body"], current["body_ar"]) else 0)
                db.execute(f"UPDATE consent_versions SET {', '.join(k + ' = ?' for k in d)}, updated_at = datetime('now', 'localtime') WHERE id = ?", [*d.values(), vid])
            else:
                vid = db.execute(f"INSERT INTO consent_versions (area, kind, {', '.join(d)}) VALUES (?, ?, {', '.join('?' * len(d))})", [name, kind, *d.values()]).lastrowid
            site_masters.save_sites(db, "consent_versions", vid, ids, "consent_version")
            audit("save", "consent_version", vid)
            db.commit()
            flash("Consent text saved. Consents already prepared keep their own text.", "success")
            return redirect(url_for("consentver.index", area=area))
    elif kind and current is None:
        c = dict(commons[kind])
        current = {"title": c["title"], "body": c["body"], "body_ar": c["body_ar"], "required": c.get("required", 1), "valid_days": c.get("valid_days"), "active": 1, "version": 1}
    rows = db.execute("SELECT * FROM consent_versions WHERE area = ? ORDER BY active DESC, kind, id", (name,)).fetchall()
    return render_template("master/consent_versions.html", rows=rows, commons=commons, current=current, kind=kind, vid=vid, area=area, title=title, may=may, menu=menu,
                           back=url_for(back))
