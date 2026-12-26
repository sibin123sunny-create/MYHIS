"""The facility a connection works for (stage E2, rules in IMPLEMENTATION_PLAN.md).

On PostgreSQL every connection starts blind: it sees no row of an owned table (`facility_map.py`) until `apply` or `whole_group` says
which facilities it may see. SQLite holds one facility and has no filter; a second one is refused there.
"""
import re
from contextlib import contextmanager

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, session, url_for
from flask import has_request_context

from . import dbapi
from .modules import requires

bp = Blueprint("sites", __name__, url_prefix="/admin/facilities")
KINDS = ["Hospital", "Medical centre", "Laboratory", "Pharmacy", "Warehouse", "Home-care base"]


def seed(db):
    """The group with its one facility, for a new database and at the upgrade: every existing row already belongs to facility 1."""
    if db.execute("SELECT 1 FROM facilities").fetchone():
        return
    seller = db.execute("SELECT seller_name, seller_name_ar, vat_number, cr_number FROM einvoice_settings").fetchone()
    name = (seller and seller["seller_name"]) or "Hospital"
    ar = seller["seller_name_ar"] if seller else None
    gid = db.execute("INSERT INTO org_groups (name, name_ar) VALUES (?, ?)", (name, ar)).lastrowid
    eid = db.execute("INSERT INTO legal_entities (group_id, name, name_ar, cr_number, vat_number) VALUES (?, ?, ?, ?, ?)",
                     (gid, name, ar, seller["cr_number"] if seller else None, seller["vat_number"] if seller else None)).lastrowid
    db.execute("INSERT INTO facilities (id, legal_entity_id, code, name, name_ar) VALUES (1, ?, 'H1', ?, ?)", (eid, name, ar))
    if db.engine == "postgresql":
        db.number_on("facilities")


def all_ids(db, closed=True):
    """`closed`: with the facilities that are no longer active. A backup without them would lose their records."""
    try:
        return [r[0] for r in db.execute(f"SELECT id FROM facilities {'' if closed else 'WHERE active = 1'} ORDER BY id")]
    except dbapi.OperationalError:  # the very first start: the tables are about to be made
        return []


def apply(db):
    """For a new connection of the application. In a request: the working facility. Commands and jobs: the whole group."""
    if db.engine != "postgresql":
        return
    if not has_request_context():
        return whole_group(db)
    ids = all_ids(db, closed=False)
    if len(ids) == 1:
        return db.see(ids[0], ids)
    g.several_facilities = True
    if _public(db):
        return
    row = _working(db)
    g.facility = dict(row) if row else None
    if row:
        db.see(row["id"], all_ids(db) if request.endpoint in WHOLE_GROUP else [row["id"]])
    # else blind: nobody is signed in, or the login may not work anywhere (`choose` says so)


# Pages that act for the whole group (rule 6): a merge that left another facility's visits behind would split the patient's record.
WHOLE_GROUP = {"merge.page", "merge.undo", "retention.index", "retention.run", "privacy.export", "gl.postings", "dr.run", "jobs.run"}


@contextmanager
def everywhere(db):
    """Read the records of every facility, closed ones too: one patient's record or a safety check (E2-3), never a list."""
    ids = g.get("all_facilities") if db.engine == "postgresql" else None
    if db.engine == "postgresql" and ids is None:
        ids = g.all_facilities = all_ids(db)
    if not ids or len(ids) == 1:
        yield
        return
    with db.reading(ids):
        yield


@contextmanager
def one_facility(db, f):
    """For the worker and commands: this block works at facility `f` like a signed-in user would; the whole group again after it."""
    before = g.get("several_facilities"), g.get("facility")
    db.see(f["id"], [f["id"]])
    g.several_facilities, g.facility = True, dict(f)
    try:
        yield
    finally:
        g.several_facilities, g.facility = before
        if db.in_transaction:
            db.rollback()  # the caller's save failed or was forgotten: the view can't change inside it
        whole_group(db)


def here():
    """The facility of this request; None with one facility, in jobs and commands."""
    return g.facility["id"] if g.get("several_facilities") and g.get("facility") else None


def _public(db):
    """Rule 10: a page without a signed-in user works for the facility of its record: the donor link's, the monitored patient's, or in
    the patient portal the visit, bill or booking. True when this request is such a page."""
    kind = request.endpoint if request.endpoint in ("bbeq.fill", "icub.feed") else request.blueprint
    if kind not in ("bbeq.fill", "icub.feed", "portal", "portalx", "portalpd") or (request.blueprint.startswith("portal") and "portal" not in session):
        return False
    whole_group(db)
    seen = all_ids(db)
    if kind == "bbeq.fill":
        r = db.execute("SELECT facility_id FROM bb_questionnaire_links WHERE token = ?", (request.view_args["token"],)).fetchone()
        seen = [r[0]] if r else []
    elif kind == "icub.feed":
        r = db.execute("""SELECT i.facility_id FROM icu_episodes i JOIN patients p ON p.id = i.patient_id WHERE p.mrn = ? AND i.status = 'Active'
                          ORDER BY i.id DESC LIMIT 1""", (str((request.get_json(silent=True) or {}).get("mrn") or ""),)).fetchone()
        seen = [r[0]] if r else []
    else:  # the patient reads the own record of every facility; portal.py asks for the patient in each query
        from .portal import place
        r = place(db)
        if request.endpoint == "portal.book" and r:
            seen = [r[0]]  # free times and rules of that hospital only
    row = db.execute("SELECT id, code, name, name_ar FROM facilities WHERE id = ?", (r[0],)).fetchone() if r else None
    g.facility = dict(row) if row else None
    db.see(r[0] if r else None, seen)
    return True


def _working(db):
    """The facility of this sign-in, from the server's own record and checked at every request (rule 9)."""
    if not session.get("sid"):
        return None
    return db.execute("""SELECT f.id, f.code, f.name, f.name_ar FROM user_sessions s JOIN users u ON u.id = s.user_id
                         JOIN facilities f ON f.id = s.working_facility AND f.active = 1
                         WHERE s.sid = ? AND s.ended_at IS NULL AND (u.role = 'admin' OR EXISTS (
                             SELECT 1 FROM user_facilities x WHERE x.user_id = u.id AND x.facility = f.id))""", (session["sid"],)).fetchone()


def of_user(db, user):
    """The open facilities where this login may work."""
    return db.execute("""SELECT f.* FROM facilities f WHERE f.active = 1 AND (? = 'admin' OR EXISTS (
                             SELECT 1 FROM user_facilities x WHERE x.user_id = ? AND x.facility = f.id)) ORDER BY f.name""",
                      (user["role"], user["id"])).fetchall()


def start(db, user):
    """At sign-in, after the session record is saved: where this person worked last, else the first allowed facility."""
    if db.engine != "postgresql" or not g.get("several_facilities"):
        return
    last = db.execute("""SELECT working_facility FROM user_sessions WHERE user_id = ? AND working_facility IS NOT NULL
                         ORDER BY id DESC LIMIT 1""", (user["id"],)).fetchone()
    allowed = [f["id"] for f in of_user(db, user)]
    if allowed:
        db.execute("UPDATE user_sessions SET working_facility = ? WHERE sid = ?",
                   (last[0] if last and last[0] in allowed else allowed[0], session["sid"]))
        db.commit()
        apply(db)


def wrong_page():
    """A form or script call of a page that was opened at another facility (rule 9), or no facility at all."""
    if not g.get("several_facilities") or g.get("user") is None:
        return None
    if g.get("facility") is None:
        return "Your login may not work at any facility. Ask an administrator."
    sent = request.form.get("_facility") or request.headers.get("X-Facility")
    if sent != str(g.facility["id"]):
        return "You changed to another facility after opening this page. Nothing was saved. Open the page again."
    return None


def whole_group(db):
    """Read and change rows of all facilities (rule 6). A new row needs its facility named unless there is only one."""
    if db.engine == "postgresql":
        ids = all_ids(db)
        db.see(ids[0] if len(ids) == 1 else None, ids)


def add(db, form):
    """A new facility with its own settings and starter data. The caller has checked `form`."""
    from .db import audit, migrate
    fid = db.execute(f"INSERT INTO facilities ({', '.join(form)}) VALUES ({', '.join('?' * len(form))})", list(form.values())).lastrowid
    # everyone keeps the place they worked at; the new one is granted by hand
    db.execute("""INSERT OR IGNORE INTO user_facilities (user_id, facility) SELECT u.id, f.id FROM users u CROSS JOIN facilities f
                  WHERE f.id = (SELECT MIN(id) FROM facilities) AND NOT EXISTS (SELECT 1 FROM user_facilities x WHERE x.user_id = u.id)""")
    db.execute("""UPDATE user_sessions SET working_facility = (SELECT MIN(id) FROM facilities)
                  WHERE ended_at IS NULL AND working_facility IS NULL""")  # whoever is signed in now goes on there
    audit("create", "facility", fid, form["name"])
    db.commit()
    migrate()
    apply(db)
    return fid


def places(db, uid):
    """For the login form: [(facility, may work there)], empty while there is one facility."""
    if not g.get("several_facilities"):
        return []
    have = {r[0] for r in db.execute("SELECT facility FROM user_facilities WHERE user_id = ?", (uid,))} if uid else {g.facility["id"]}
    return [(f, f["id"] in have) for f in db.execute("SELECT * FROM facilities WHERE active = 1 ORDER BY name").fetchall()]


def save_places(db, uid, form):
    """Only an administrator gives access to other facilities; anyone else who makes a login gives it the own one."""
    if not g.get("several_facilities"):
        return
    here = g.facility["id"]
    if g.user["role"] == "admin":
        db.execute("UPDATE users SET group_editor = ? WHERE id = ?", (1 if form.get("group_editor") else 0, uid))
        wanted = {f["id"] for f, _have in places(db, uid)} & {int(x) for x in form.getlist("places") if x.isdigit()}
        db.execute("DELETE FROM user_facilities WHERE user_id = ? AND facility IN (SELECT id FROM facilities WHERE active = 1)", (uid,))
    else:
        wanted = {here}
    for f in sorted(wanted):
        db.execute("INSERT OR IGNORE INTO user_facilities (user_id, facility) VALUES (?, ?)", (uid, f))


def elsewhere(db, uid):
    """May this login work at a facility other than the one open now?"""
    return bool(g.get("several_facilities") and db.execute("SELECT 1 FROM user_facilities WHERE user_id = ? AND facility != ?",
                                                           (uid, g.facility["id"])).fetchone())


def problems(db, form, fid=None):
    out = []
    if not re.fullmatch(r"[A-Z0-9]{1,4}", form["code"] or ""):
        out.append("Code: one to four letters or digits, used in document numbers.")
    if not form["name"]:
        out.append("Enter the facility's name.")
    if form["kind"] not in KINDS:
        out.append("Choose the kind of facility.")
    if not form["legal_entity_id"] or not db.execute("SELECT 1 FROM legal_entities WHERE id = ?", (form["legal_entity_id"],)).fetchone():
        out.append("Choose the legal entity.")
    if db.execute("SELECT 1 FROM facilities WHERE (code = ? OR lower(name) = lower(?)) AND id IS DISTINCT FROM ?", (form["code"], form["name"], fid)).fetchone():
        out.append("Another facility has this code or name.")
    return out


def cant_add(db):
    """None, or why no further facility can be made here."""
    if db.engine != "postgresql":
        return "Several facilities need PostgreSQL. This HIS runs on SQLite, which holds one."
    if not current_app.config.get("MULTI_FACILITY"):
        return "A second facility is switched on by IT (HMS_MULTI_FACILITY=yes) after the group has agreed its rules."
    return None


@bp.route("/")
@requires("facilities", "view")
def index():
    from .db import get_db
    db = get_db()
    rows = db.execute("SELECT f.*, e.name AS entity FROM facilities f JOIN legal_entities e ON e.id = f.legal_entity_id ORDER BY f.id").fetchall()
    return render_template("admin/facilities.html", rows=rows, why_not=cant_add(db), entities=db.execute("SELECT * FROM legal_entities ORDER BY id").fetchall())


@bp.route("/new", methods=("GET", "POST"), defaults={"fid": None})
@bp.route("/<int:fid>", methods=("GET", "POST"))
@requires("facilities", "edit")
def edit(fid):
    from .db import audit, get_db
    db = get_db()
    row = db.execute("SELECT * FROM facilities WHERE id = ?", (fid,)).fetchone() if fid else None
    if fid and row is None:
        abort(404)
    if not fid and cant_add(db):
        abort(403, cant_add(db))
    form = dict(row) if row else {"kind": "Hospital", "active": 1}
    if request.method == "POST":
        f = request.form
        new = {k: f.get(k, "").strip() or None for k in ("name", "name_ar", "licence_no", "address", "city", "phone", "kind")}
        new["code"] = f.get("code", "").strip().upper()
        new["legal_entity_id"] = f.get("legal_entity_id", type=int)
        errors = problems(db, new, fid)
        if row:
            new["active"] = 1 if f.get("active") else 0
            if not new["active"] and db.execute("SELECT COUNT(*) FROM facilities WHERE active = 1 AND id != ?", (fid,)).fetchone()[0] == 0:
                errors.append("The last open facility can't be closed.")
        if errors:
            for e in errors:
                flash(e, "error")
            form = {**form, **new}
        else:
            if row:
                db.execute(f"UPDATE facilities SET {', '.join(k + ' = ?' for k in new)} WHERE id = ?", [*new.values(), fid])
                audit("update", "facility", fid, new["name"])
                db.commit()
            else:
                add(db, new)
            flash("Facility saved.", "success")
            return redirect(url_for("sites.index"))
    return render_template("admin/facility_form.html", f=form, fid=fid, kinds=KINDS,
                           entities=db.execute("SELECT id, name FROM legal_entities WHERE active = 1 ORDER BY name").fetchall())


@bp.route("/groups", methods=("GET", "POST"))
@requires("facilities", "edit")
def groups():
    """Named groups of locations that tick several at once on the masters (stage SM, rule 1). Changing one changes no master."""
    from .db import audit, get_db
    db = get_db()
    if request.method == "POST":
        sid, name = request.form.get("id", type=int), " ".join(request.form.get("name", "").split())[:60]
        if sid and not db.execute("SELECT 1 FROM facility_sets WHERE id = ?", (sid,)).fetchone():
            abort(404)
        if sid and request.form.get("what") == "delete":
            db.execute("DELETE FROM facility_set_members WHERE set_id = ?", (sid,))
            db.execute("DELETE FROM facility_sets WHERE id = ?", (sid,))
            audit("delete", "facility_set", sid)
            db.commit()
            flash("Group removed. The masters keep their locations.", "success")
            return redirect(url_for("sites.groups"))
        ids = {int(x) for x in request.form.getlist("site_ids") if x.isdigit()} & set(all_ids(db, closed=False))
        errors = [] if name else ["Enter the group's name."]
        if not ids:
            errors.append("Tick at least one location.")
        if db.execute("SELECT 1 FROM facility_sets WHERE name = ? COLLATE NOCASE AND id != ?", (name, sid or 0)).fetchone():
            errors.append("Another group has this name.")
        for e in errors:
            flash(e, "error")
        if not errors:
            if sid:
                db.execute("UPDATE facility_sets SET name = ? WHERE id = ?", (name, sid))
                db.execute("DELETE FROM facility_set_members WHERE set_id = ?", (sid,))
            else:
                sid = db.execute("INSERT INTO facility_sets (name) VALUES (?)", (name,)).lastrowid
            for f in sorted(ids):
                db.execute("INSERT INTO facility_set_members (set_id, facility) VALUES (?, ?)", (sid, f))
            audit("save", "facility_set", sid, f"{name}: {', '.join(map(str, sorted(ids)))}")
            db.commit()
            flash("Group saved.", "success")
        return redirect(url_for("sites.groups"))
    sets = {}
    for r in db.execute("""SELECT s.id, s.name, m.facility FROM facility_sets s LEFT JOIN facility_set_members m ON m.set_id = s.id
                           ORDER BY s.name, m.facility"""):
        sets.setdefault((r["id"], r["name"]), []).append(r["facility"])
    return render_template("admin/facility_groups.html", sets=[{"id": k[0], "name": k[1], "ids": v} for k, v in sets.items()],
                           places=db.execute("SELECT id, name FROM facilities WHERE active = 1 ORDER BY name").fetchall())


@bp.route("/entity/new", methods=("GET", "POST"), defaults={"eid": None})
@bp.route("/entity/<int:eid>", methods=("GET", "POST"))
@requires("facilities", "edit")
def entity(eid):
    """A company of the group: the seller on its facilities' tax invoices."""
    from .db import audit, get_db
    from .einvoice import vat_number_problem
    db = get_db()
    row = db.execute("SELECT * FROM legal_entities WHERE id = ?", (eid,)).fetchone() if eid else None
    if eid and row is None:
        abort(404)
    form = dict(row) if row else {}
    if request.method == "POST":
        new = {k: request.form.get(k, "").strip()[:150] or None for k in ("name", "name_ar", "cr_number", "vat_number")}
        errors = [] if new["name"] else ["Enter the company's legal name."]
        if new["vat_number"] and vat_number_problem(new["vat_number"]):
            errors.append(vat_number_problem(new["vat_number"]))
        if new["name"] and db.execute("SELECT 1 FROM legal_entities WHERE lower(name) = lower(?) AND id IS DISTINCT FROM ?", (new["name"], eid)).fetchone():
            errors.append("Another legal entity has this name.")
        if not errors:
            if row:
                db.execute(f"UPDATE legal_entities SET {', '.join(k + ' = ?' for k in new)} WHERE id = ?", [*new.values(), eid])
            else:
                eid = db.execute(f"INSERT INTO legal_entities (group_id, {', '.join(new)}) VALUES ((SELECT MIN(id) FROM org_groups), ?, ?, ?, ?)",
                                 list(new.values())).lastrowid
            audit("update" if row else "create", "legal_entity", eid, new["name"])
            db.commit()
            flash("Legal entity saved.", "success")
            return redirect(url_for("sites.index"))
        for e in errors:
            flash(e, "error")
        form = {**form, **new}
    return render_template("admin/entity_form.html", f=form, eid=eid)


@bp.route("/work-at", methods=("POST",))
def switch():
    """Any signed-in user: another of the own facilities (header)."""
    from .auth import landing_page
    from .db import audit, get_db
    db = get_db()
    fid = request.form.get("facility", type=int)
    if fid not in {f["id"] for f in of_user(db, g.user)}:
        abort(403)
    db.execute("UPDATE user_sessions SET working_facility = ? WHERE sid = ?", (fid, session["sid"]))
    audit("change_facility", "facility", fid)
    db.commit()
    g.pop("_privs", None)
    apply(db)
    return redirect(landing_page(g.user))


def register(app):
    """After the other blueprints: `auth.load_user` has run when the page's facility is checked."""
    from .errors import is_json_request
    from .modules import PUBLIC_ENDPOINTS
    app.register_blueprint(bp)

    @app.before_request
    def same_facility():
        if ((request.method == "POST" or is_json_request()) and request.endpoint not in PUBLIC_ENDPOINTS
                and request.endpoint not in ("sites.switch", "auth.logout", "auth.tab_check")):
            why = wrong_page()
            if why:
                abort(409, why)

    @app.context_processor
    def names():
        def facility_name(fid):
            """Shown to patients beside a visit or bill; empty while there is one facility."""
            if not g.get("several_facilities") or not fid:
                return ""
            if "_facility_names" not in g:
                from .db import get_db
                g._facility_names = {f["id"]: f for f in get_db().execute("SELECT id, name, name_ar FROM facilities").fetchall()}
            f = g._facility_names.get(fid)
            from .i18n import lang
            return (lang() == "ar" and f["name_ar"] or f["name"]) if f else ""
        return {"facility_name": facility_name}

    @app.context_processor
    def inject():
        if g.get("several_facilities") and g.get("user") is None and g.get("facility"):  # a sheet printed by the worker
            return {"working_facility": g.facility, "my_facilities": []}
        if not g.get("several_facilities") or g.get("user") is None:
            return {"working_facility": None, "my_facilities": []}
        from .db import get_db
        return {"working_facility": g.get("facility"), "my_facilities": of_user(get_db(), g.user)}
