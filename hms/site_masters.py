"""Masters that are common, or made for one or several locations (stage SM, rules in IMPLEMENTATION_PLAN.md).

`master_sites` holds the chosen locations of a record; no row = all locations, also those added later. `master_values` holds the value one
location has instead of the common one (a service's price, a doctor's fee). A location's own version wins, without one the common record
applies. With one facility nothing of this is shown."""
import json

from flask import abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float
from .modules import can, group_editor

# Every master table has one kind (rule 8, test `test_every_master_has_a_kind`). WIRED: the ones the screens use so far.
KINDS = {
    # one record, values per location: stock, allergies, results and history hang on it
    "A": "services service_categories service_subcategories departments doctors encounter_types lab_parameters drug_generics drug_items vendors "
         "waste_contractors corporate_accounts ip_bed_categories ot_anaesthesia_types vital_params vital_categories chief_complaints lookups "
         "dental_diagnoses dental_treatments diet_types micro_organisms micro_antibiotics linen_items cssd_sets cssd_packaging bb_bag_types "
         "drug_doses med_frequency_times",  # brands, orders and charts hang on a dose; a frequency is one name with other times
    # a version of its own per location
    "B": "price_lists payer_contracts vendor_contracts vendor_prices ivf_packages dental_lab_rates form_templates order_sets "
         "vital_templates path_templates path_tat_targets onc_regimens ivf_consent_templates ot_consent_templates consent_versions ob_anc_tests "
         "micro_panels micro_incubation rad_drl cssd_checklist_items hc_bag_items amb_checklist_items bi_reports",
    # the common one always applies, a location can only add
    "C": "drug_interactions bb_questions bb_tti_tests micro_cascade",
    # common only: law, standards, or belongs to a person
    "D": "code_catalogue icd10_codes tax_groups micro_intrinsic bb_isbt_products nphies_payers acc_standards practitioner_licences discount_authority",
    # rows of a parent above
    "child": "form_headings tax_components vital_category_params vital_template_questions vital_template_answers vital_template_bands order_set_lines path_template_fields "
             "onc_regimen_drugs cssd_set_items cssd_set_versions cssd_service_sets payer_contract_rules payer_contract_shares price_list_items "
             "price_list_beds price_list_consultations price_list_packages price_list_surgery_packages ivf_package_items doctor_fees vendor_evaluations",
}
WIRED = {"services", "price_lists", "payer_contracts", "form_templates", "vital_templates", "order_sets", "consent_versions", "lookups", "chief_complaints",
         "encounter_types", "departments"}
FAMILY = {"form_templates", "vital_templates", "order_sets"}  # `based_on_id`: a local version replaces its common record
MAX_VALUE = 1e9


# ---------------- which version applies ----------------
def several():
    return bool(g.get("several_facilities"))


def place(db, e=None):
    """The location a charge or an order belongs to: the visit's, else the one worked at, else the only open one. None (a job for the whole
    group): only common records apply."""
    if e is not None and "facility_id" in e.keys() and e["facility_id"]:
        return e["facility_id"]
    from .sites import all_ids, here
    if here():
        return here()
    if "_only_facility" not in g:
        ids = all_ids(db, closed=False)
        g._only_facility = ids[0] if len(ids) == 1 else None
    return g._only_facility


def _known(table):
    if table not in WIRED:
        raise ValueError(f"{table} has no versions per location")
    return table


def local(table, alias):
    """SQL condition: the record is made for chosen locations."""
    return f"EXISTS (SELECT 1 FROM master_sites ms WHERE ms.table_name = '{_known(table)}' AND ms.row_id = {alias}.id)"


def applies(table, alias, fid):
    """SQL condition: the record applies at location `fid` (common, or made for it)."""
    return (f"(NOT {local(table, alias)} OR EXISTS (SELECT 1 FROM master_sites mx WHERE mx.table_name = '{table}' "
            f"AND mx.row_id = {alias}.id AND mx.facility = {int(fid or 0)}))")


def current(table, alias, fid):
    """SQL condition: the version in force at location `fid`: it applies there, and the location has no active version of its own beside it."""
    if table not in FAMILY:
        raise ValueError(f"{table} has no versions that replace a common record")
    root = f"COALESCE({alias}.based_on_id, {alias}.id)"
    return (f"({applies(table, alias, fid)} AND ({local(table, alias)} OR NOT EXISTS (SELECT 1 FROM {table} vv JOIN master_sites mv "
            f"ON mv.table_name = '{table}' AND mv.row_id = vv.id AND mv.facility = {int(fid or 0)} "
            f"WHERE vv.active = 1 AND vv.id != {alias}.id AND (vv.id = {root} OR vv.based_on_id = {root}))))")


def clashes(db, table, rid, ids, root=None):
    """[messages]: active versions of the same record that already hold one of the locations (rule 3). Also when it is switched on again."""
    if table not in FAMILY or not several():
        return []
    if root is None:
        r = db.execute(f"SELECT COALESCE(based_on_id, id) FROM {table} WHERE id = ?", (rid,)).fetchone()
        root = r[0] if r else None
    if root is None:
        return []
    if ids is None:
        ids = sites_of(db, table, rid)
    out = []
    for r in db.execute(f"SELECT id, name FROM {table} WHERE active = 1 AND (id = ? OR based_on_id = ?) AND id != ? ORDER BY id", (root, root, rid or 0)).fetchall():
        other = sites_of(db, table, r["id"])
        if overlap(ids, other):
            out.append(f"{r['name']} already applies at {names(db, ids & other) or 'all locations'}: change its locations first, or make it inactive.")
    return out


def value(db, table, rid, field, fid):
    """The location's own value, or None: the common one applies."""
    if not fid:
        return None
    r = db.execute("SELECT value FROM master_values WHERE table_name = ? AND row_id = ? AND field = ? AND facility = ?",
                   (table, rid, field, fid)).fetchone()
    return r[0] if r else None


def values(db, table, fid, field=None):
    """{(row id, field): value} of location `fid`."""
    if not fid:
        return {}
    more = " AND field = ?" if field else ""
    return {(r[0], r[1]): r[2] for r in db.execute(
        f"SELECT row_id, field, value FROM master_values WHERE table_name = ? AND facility = ?{more}", [table, fid] + ([field] if field else []))}


def sites_of(db, table, rid):
    """The chosen locations of a record; an empty set = all locations."""
    if not rid:
        return set()
    return {r[0] for r in db.execute("SELECT facility FROM master_sites WHERE table_name = ? AND row_id = ?", (table, rid))}


def overlap(a, b):
    """Would two versions both apply as *the* version of one location? Common beside local is no clash: the local one wins."""
    return bool(a & b) if a or b else True


# ---------------- who may change what (rule 16) ----------------
def allowed(db, menu, action):
    """The locations for which this user may make versions: with the group right all, else where the login holds the menu's own right."""
    from .sites import all_ids, everywhere
    if group_editor():
        return set(all_ids(db)) if can(menu, action) else set()
    cache = g.setdefault("_site_rights", {})
    if (menu, action) not in cache:
        with everywhere(db):
            cache[(menu, action)] = {r[0] for r in db.execute(
                """SELECT p.facility_id FROM user_privileges p JOIN user_facilities x ON x.user_id = p.user_id AND x.facility = p.facility_id
                   WHERE p.user_id = ? AND p.menu = ? AND p.action = ?""", (g.user["id"], menu, action))}
    return cache[(menu, action)]


def may_add(db, menu, action="create"):
    from .sites import here
    return can(menu, action) or (several() and here() in allowed(db, menu, action))


def may_change(db, table, rid, menu, action="edit"):
    if not several() or group_editor():
        return can(menu, action)
    mine = sites_of(db, table, rid)
    return bool(mine) and mine <= allowed(db, menu, action)


def require_change(db, table, rid, menu, action="edit"):
    if not may_change(db, table, rid, menu, action):
        abort(403)


# ---------------- the selection box ----------------
def all_places(db):
    if "_all_places" not in g:
        g._all_places = db.execute("SELECT id, code, name, name_ar, active FROM facilities ORDER BY name").fetchall()
    return g._all_places


def names(db, ids):
    return ", ".join(f["name"] for f in all_places(db) if f["id"] in ids)


def codes(db, ids):
    return ", ".join(f["code"] for f in all_places(db) if f["id"] in ids) or "all"


def box(db, table, rid, menu, action):
    """What `master/_sites.html` shows; None with one facility."""
    if not several():
        return None
    chosen, mine = sites_of(db, table, rid), allowed(db, menu, action)
    mode = "selected" if chosen or not group_editor() else "all"
    if request.method == "POST" and request.form.get("sites_shown"):
        chosen = {int(x) for x in request.form.getlist("site_ids") if x.isdigit()}
        mode = "all" if request.form.get("sites_mode") == "all" else "selected"
    shown = [f for f in all_places(db) if (f["active"] and f["id"] in mine) or f["id"] in chosen]
    return {"mode": mode, "chosen": chosen, "places": shown, "mine": mine, "can_all": group_editor(), "sets": place_sets(db)}


def place_sets(db):
    out = {}
    for r in db.execute("""SELECT s.id, s.name, m.facility FROM facility_sets s JOIN facility_set_members m ON m.set_id = s.id
                           JOIN facilities f ON f.id = m.facility AND f.active = 1 ORDER BY s.name, m.facility"""):
        out.setdefault((r["id"], r["name"]), []).append(r["facility"])
    return [{"id": k[0], "name": k[1], "ids": v} for k, v in out.items()]


def read_sites(db, table, rid, menu, action):
    """The locations ticked on the form: (set, [messages]). An empty set = all; None = the form had no box, nothing changes."""
    errors = []
    if not several():
        return None, errors
    if not request.form.get("sites_shown"):
        if not rid and not group_editor():
            abort(403)  # it would become common
        return None, errors
    if request.form.get("sites_mode") == "all":
        if not group_editor():
            abort(403)
        return set(), errors
    return _ticked(db, sites_of(db, table, rid), menu, action, errors), errors


def _ticked(db, before, menu, action, errors):
    ids = {int(x) for x in request.form.getlist("site_ids") if x.isdigit()}
    if not ids:
        errors.append("Tick at least one location, or choose All locations.")
    elif not ids <= {f["id"] for f in all_places(db) if f["active"]} | before:
        errors.append("Choose open locations from the list.")
    elif not ids - before <= allowed(db, menu, action):
        errors.append("You may only choose locations where you have this right yourself.")
    return ids


def save_sites(db, table, rid, ids, entity):
    if ids is None:
        return
    before = sites_of(db, table, rid)
    if ids == before:
        return
    db.execute("DELETE FROM master_sites WHERE table_name = ? AND row_id = ?", (table, rid))
    for f in sorted(ids):
        db.execute("INSERT INTO master_sites (table_name, row_id, facility) VALUES (?, ?, ?)", (table, rid, f))
    audit("locations", entity, rid, f"{codes(db, before)} -> {codes(db, ids)}")


def at_filter(db, table, alias):
    """The list's *Location* filter: (SQL condition or None, chosen value). `common`, or what one location's staff see."""
    at = request.args.get("at", "")
    if not several() or not at:
        return None, ""
    if at == "common":
        return f"NOT {local(table, alias)}", at
    if at.isdigit() and int(at) in {f["id"] for f in all_places(db)}:
        return applies(table, alias, int(at)), at
    return None, ""


# ---------------- one value per location: a service's price, a doctor's fee ----------------
def grouped(db, table, rids):
    """{(row, field): [(value, set of locations)]}: equal values together, for lists and the values page."""
    out = {}
    if rids:
        for r in db.execute(f"""SELECT row_id, field, value, facility FROM master_values WHERE table_name = ? AND row_id IN ({','.join('?' * len(rids))})
                                ORDER BY row_id, field, value""", [table, *rids]):
            out.setdefault((r["row_id"], r["field"]), {}).setdefault(r["value"], set()).add(r["facility"])
    return {k: list(v.items()) for k, v in out.items()}


def values_page(db, table, rid, fields, menu, title, back, entity):
    """`fields`: [(field, label, common value)]. Sets or removes the value of the ticked locations; the common record isn't touched."""
    if not several():
        abort(404)
    mine = allowed(db, menu, "edit")
    known = {f[0] for f in fields}
    if request.method == "POST":
        if not mine:
            abort(403)
        f, errors = request.form, []
        field = f.get("field", "")
        ids = _ticked(db, set(), menu, "edit", errors) if f.get("what") != "remove" else {int(x) for x in f.getlist("site_ids") if x.isdigit()}
        if field not in known:
            errors.append("Choose what the value is for.")
        new = None
        if f.get("what") == "remove":
            if not ids <= mine:
                abort(403)
        else:
            try:
                new = round(finite_float((f.get("value") or "").replace(",", "")), 2)
                if not 0 <= new < MAX_VALUE:
                    raise ValueError
            except ValueError:
                errors.append("Enter an amount of 0 or more.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            before = {fid: value(db, table, rid, field, fid) for fid in sorted(ids)}
            for fid in sorted(ids):
                db.execute("DELETE FROM master_values WHERE table_name = ? AND row_id = ? AND field = ? AND facility = ?", (table, rid, field, fid))
                if new is not None:
                    db.execute("INSERT INTO master_values (table_name, row_id, field, facility, value) VALUES (?, ?, ?, ?, ?)", (table, rid, field, fid, new))
            code = {p["id"]: p["code"] for p in all_places(db)}
            audit("local_value", entity, rid, f"{field}: " + ", ".join(f"{code.get(i, i)} {'common' if v is None else v}" for i, v in before.items())
                  + f" -> {'common' if new is None else new}")
            db.commit()
            flash("Saved. Orders and bills already made keep their prices.", "success")
            return redirect(request.url)
    have = grouped(db, table, [rid])
    lines = [{"field": k, "label": label, "common": common, "groups": [{"value": v, "ids": sorted(ids), "names": names(db, ids), "mine": ids <= mine}
                                                                       for v, ids in have.get((rid, k), [])]} for k, label, common in fields]
    return render_template("master/site_values.html", title=title, lines=lines, back=back, sets=place_sets(db), mine=mine,
                           places=[p for p in all_places(db) if p["active"] and p["id"] in mine])


def copy_row(db, table, rid, **changes):
    """The row again with a new id: (new id). Dates and the maker are the new row's own."""
    row = dict(db.execute(f"SELECT * FROM {table} WHERE id = ?", (rid,)).fetchone())
    for k in ("id", "created_at"):
        row.pop(k, None)
    if "created_by" in row:
        row["created_by"] = g.user["id"]
    row.update(changes)
    return db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values())).lastrowid


def version_page(db, table, menu, src, back, copy, entity, done):
    """*Version for other locations* of a record with a name: `copy(name)` copies the row and everything below it and returns the new id."""
    if not several():
        abort(404)
    if not may_add(db, menu):
        abort(403)
    if request.method == "POST":
        name = " ".join(request.form.get("name", "").split())[:120]
        ids, errors = read_sites(db, table, None, menu, "create")
        if not ids and not errors:
            errors.append("Tick at least one location: a version is made for chosen locations.")
        if not name:
            errors.append("Enter the name of the version.")
        elif db.execute(f"SELECT 1 FROM {table} WHERE lower(name) = lower(?)", (name,)).fetchone():
            errors.append("This name is already used: give the version its own name.")
        root = src["based_on_id"] or src["id"]
        if not errors:
            errors += clashes(db, table, None, ids, root)
        if not errors:
            new_id = copy(name)
            db.execute(f"UPDATE {table} SET based_on_id = ?, active = 1 WHERE id = ?", (root, new_id))
            save_sites(db, table, new_id, ids, entity)
            audit("create", entity, new_id, f"version of {src['id']}")
            db.commit()
            flash("Version created. Now change what differs.", "success")
            return redirect(done(new_id))
        for m in errors:
            flash(m, "error")
    return render_template("master/site_version.html", title=src["name"], table=table, menu=menu, with_name=True, with_adjust=False, back=back)


# ---------------- one text per location: dose times, the usual dose ----------------
def texts(db, table, fid, field="set"):
    """{row id: the location's own values (dict)}."""
    if not fid:
        return {}
    return {r[0]: json.loads(r[1]) for r in db.execute(
        "SELECT row_id, value FROM master_texts WHERE table_name = ? AND facility = ? AND field = ?", (table, fid, field))}


def texts_page(db, table, rid, inputs, read, common, show, menu, title, note, back, entity):
    """The values of the ticked locations, stored together so that they never mix with the common ones. `inputs`: the form fields; `read(form)`: (values,
    [messages]); `show(values)`: one line of text."""
    if not several():
        abort(404)
    mine = allowed(db, menu, "edit")
    typed = {}
    if request.method == "POST":
        if not mine:
            abort(403)
        f, errors, new = request.form, [], None
        if f.get("what") == "remove":
            ids = {int(x) for x in f.getlist("site_ids") if x.isdigit()}
            if not ids <= mine:
                abort(403)
        else:
            ids = _ticked(db, set(), menu, "edit", errors)
            new, more = read(f)
            errors += more
            typed = f
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            db.executemany("DELETE FROM master_texts WHERE table_name = ? AND row_id = ? AND field = 'set' AND facility = ?", [(table, rid, i) for i in sorted(ids)])
            if new is not None:
                db.executemany("INSERT INTO master_texts (table_name, row_id, field, facility, value) VALUES (?, ?, 'set', ?, ?)",
                               [(table, rid, i, json.dumps(new, ensure_ascii=False, sort_keys=True)) for i in sorted(ids)])
            audit("local_value", entity, rid, f"{codes(db, ids) if ids else '-'}: {'common' if new is None else show(new)}")
            db.commit()
            flash("Saved for the chosen locations.", "success")
            return redirect(request.url)
    have = {}
    for r in db.execute("SELECT value, facility FROM master_texts WHERE table_name = ? AND row_id = ? AND field = 'set' ORDER BY value, facility", (table, rid)):
        have.setdefault(r["value"], set()).add(r["facility"])
    return render_template("master/site_texts.html", title=title, note=note, inputs=inputs, typed=typed, common=show(common), back=back, sets=place_sets(db),
                           lines=[{"text": show(json.loads(v)), "ids": sorted(ids), "names": names(db, ids), "mine": ids <= mine} for v, ids in have.items()],
                           mine=mine, places=[p for p in all_places(db) if p["active"] and p["id"] in mine])


def register(app):
    from .db import get_db

    @app.context_processor
    def inject():
        def where(table, rid):
            """Names of the record's locations, empty = all (cached per page)."""
            cache = g.setdefault("_master_sites", {})
            if table not in cache:
                cache[table] = {}
                for r in get_db().execute("SELECT row_id, facility FROM master_sites WHERE table_name = ?", (table,)):
                    cache[table].setdefault(r[0], set()).add(r[1])
            return names(get_db(), cache[table].get(rid, set()))
        return {"several_places": several(), "site_box": lambda *a: box(get_db(), *a), "site_names": where,
                "site_may_add": lambda *a: may_add(get_db(), *a), "site_may_change": lambda *a: may_change(get_db(), *a),
                "site_places": lambda: [f for f in all_places(get_db()) if f["active"]] if several() else []}
