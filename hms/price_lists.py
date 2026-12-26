"""Price lists per payer (Master → Price Lists, blueprint `pricelists`, menu `price_lists`).

A list belongs to a payer type (Insurance, Corporate, …) and, for insurance, optionally one insurance company; it is
in force between `valid_from` and `valid_to` (open ends allowed). Only one active list may be in force at a time for
the same payer type and company. `resolve(db, payer_type, insurance_id, day)` picks the list for a charge: the
company's own list first, else the payer type's general list, else none (master prices).

Every charge path prices through this module:
- service orders (`orders.place_services`: OP / ER orders, IP orders posted to the IP account, admission orders) –
  `service_price`; the order keeps the rate and `price_list_id` (billing copies the order's rate);
- pharmacy lines (`pharmacy.issue_line`, OP and IP panels, items issued by hand) – `item_price` from the bill's list,
  else the batch selling price;
- every bill records the list in force when it was made (`bills.price_list_id`, `billing.new_bill` /
  `create_for_encounter`), shown on the bill.
Prices already on orders and bills never change when a list is edited.
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import requires
from . import site_masters

bp = Blueprint("pricelists", __name__, url_prefix="/master/price-lists")


# ---------------- the resolver ----------------
def company_of(db, insurance_id):
    if not insurance_id:
        return None
    r = db.execute("SELECT ins_company FROM patient_insurance WHERE id = ?", (insurance_id,)).fetchone()
    return r[0] if r else None


def resolve(db, payer_type, insurance_id=None, day=None, facility=None):
    """The price list in force for the payer on the day (a row), or None: the insurer's own list before the payer type's, and in each the
    location's version before the common one (stage SM, rule 12)."""
    if not payer_type:
        return None
    day = (day or date.today().isoformat())[:10]
    company = company_of(db, insurance_id) if payer_type == "Insurance" else None
    fid = facility or site_masters.place(db)
    return db.execute(f"""SELECT pl.* FROM price_lists pl WHERE pl.active = 1 AND pl.payer_type = ?
                           AND (pl.insurance_company IS NULL OR pl.insurance_company = ?)
                           AND (pl.valid_from IS NULL OR pl.valid_from <= ?) AND (pl.valid_to IS NULL OR pl.valid_to >= ?)
                           AND {site_masters.applies('price_lists', 'pl', fid)}
                         ORDER BY pl.insurance_company IS NULL, CASE WHEN {site_masters.local('price_lists', 'pl')} THEN 0 ELSE 1 END,
                                  pl.valid_from DESC, pl.id DESC LIMIT 1""",
                      (payer_type, company, day, day)).fetchone()


def for_encounter(db, e, day=None):
    return resolve(db, e["payer_type"], e["insurance_id"], day, site_masters.place(db, e)) if e else None


def for_bill(db, bid):
    """The list in force today for the bill's visit (None for a bill without a visit)."""
    e = db.execute("""SELECT e.* FROM bills b JOIN encounters e ON e.id = b.encounter_id WHERE b.id = ?""",
                   (bid,)).fetchone()
    return for_encounter(db, e)


def package_price(db, pl, package_item):
    """(price, list id when the list's price was used) for an IVF package stage under list `pl` (row or None)."""
    if pl:
        r = db.execute("SELECT price FROM price_list_packages WHERE list_id = ? AND package_item_id = ?",
                       (pl["id"], package_item["id"])).fetchone()
        if r is not None:
            return r[0], pl["id"]
    return package_item["amount"], None


def surgery_package(db, pl, service_id, room_category_id=None):
    """The payer list's flat price row for an operation (Surgery service) in a room category – the exact row
    first, then the generic one – or None."""
    if pl is None:
        return None
    return db.execute("""SELECT * FROM price_list_surgery_packages WHERE list_id = ? AND service_id = ?
                         AND (room_category_id IS NOT DISTINCT FROM ? OR room_category_id IS NULL)
                         ORDER BY room_category_id IS NULL, id LIMIT 1""",
                      (pl["id"], service_id, room_category_id)).fetchone()


def consultation_fee(db, pl, encounter_type_id):
    """The payer list's consultation fee for an encounter type, or None."""
    if pl is None or not encounter_type_id:
        return None
    r = db.execute("SELECT price FROM price_list_consultations WHERE list_id = ? AND encounter_type_id = ?",
                   (pl["id"], encounter_type_id)).fetchone()
    return r["price"] if r else None


def bed_rate(db, pl, category_name):
    """The payer list's day rate for a bed category (by name, as the bed stays snapshot it), or None."""
    if pl is None or not category_name:
        return None
    r = db.execute("""SELECT x.price FROM price_list_beds x JOIN ip_bed_categories c ON c.id = x.bed_category_id
                      WHERE x.list_id = ? AND c.name = ? COLLATE NOCASE""", (pl["id"], category_name)).fetchone()
    return r["price"] if r else None


def list_price(db, list_id, service_id=None, item_id=None):
    if not list_id:
        return None
    col, val = ("service_id", service_id) if service_id else ("item_id", item_id)
    r = db.execute(f"SELECT price FROM price_list_items WHERE list_id = ? AND {col} = ?", (list_id, val)).fetchone()
    return r[0] if r else None


def master_price(db, service, facility=None):
    """A service's price without a payer list: the location's own, else the common one."""
    p = site_masters.value(db, "services", service["id"], "price", facility or site_masters.place(db))
    return service["price"] if p is None else p


def service_price(db, pl, service, facility=None):
    """(price, list id when the list's price was used) for a service under list `pl` (row or None)."""
    p = list_price(db, pl["id"], service_id=service["id"]) if pl else None
    return (p, pl["id"]) if p is not None else (master_price(db, service, facility), None)


def item_price(db, list_id, item_id):
    """The list's price for an item, or None (the batch selling price applies)."""
    return list_price(db, list_id, item_id=item_id)


def service_prices(db, pl, ids):
    """{service id: list price} for a list (for the order picker)."""
    if not pl or not ids:
        return {}
    return {r[0]: r[1] for r in db.execute(
        f"""SELECT service_id, price FROM price_list_items WHERE list_id = ?
            AND service_id IN ({','.join('?' * len(ids))})""", [pl["id"], *ids])}


# ---------------- Master → Price Lists ----------------
def _lookups():
    from .fields import lookups
    lk = lookups()
    return lk["payer_type"], lk["insurance_company"]


def _get(lid):
    r = get_db().execute("SELECT * FROM price_lists WHERE id = ?", (lid,)).fetchone()
    if r is None:
        abort(404)
    return r


def _in_force(r, day=None):
    day = day or date.today().isoformat()
    return bool(r["active"]) and (not r["valid_from"] or r["valid_from"] <= day) and (not r["valid_to"] or r["valid_to"] >= day)


@bp.route("/")
@requires("price_lists", "view")
def index():
    db = get_db()
    cond, at = site_masters.at_filter(db, "price_lists", "l")
    rows = db.execute(f"""SELECT l.*, (SELECT COUNT(*) FROM price_list_items x WHERE x.list_id = l.id AND x.service_id IS NOT NULL) AS services,
                                (SELECT COUNT(*) FROM price_list_items x WHERE x.list_id = l.id AND x.item_id IS NOT NULL) AS items
                         FROM price_lists l {'WHERE ' + cond if cond else ''} ORDER BY l.active DESC, l.payer_type, l.insurance_company IS NULL,
                                                     l.insurance_company, l.valid_from DESC, l.name""").fetchall()
    return render_template("master/price_lists.html", rows=rows, in_force=_in_force, at=at)


def _read_header(f, lid=None, ids=None):
    """`ids`: the locations ticked on the form (None: not asked, they stay as they are)."""
    payers, companies = _lookups()
    d = {"name": " ".join(f.get("name", "").split())[:80], "payer_type": f.get("payer_type", ""),
         "insurance_company": f.get("insurance_company") or None, "valid_from": f.get("valid_from") or None,
         "valid_to": f.get("valid_to") or None, "active": 1 if f.get("active") else 0,
         "notes": f.get("notes", "").strip()[:300] or None}
    errors = []
    if not d["name"]:
        errors.append("Enter the list name.")
    if d["payer_type"] not in payers:
        errors.append("Choose the payer type.")
    if d["payer_type"] != "Insurance":
        d["insurance_company"] = None
    elif d["insurance_company"] and d["insurance_company"] not in companies:
        errors.append("Choose an insurance company from the list.")
    for k in ("valid_from", "valid_to"):
        if d[k]:
            try:
                date.fromisoformat(d[k])
            except ValueError:
                errors.append("Enter valid dates.")
    if d["valid_from"] and d["valid_to"] and d["valid_to"] < d["valid_from"]:
        errors.append("The list ends before it starts.")
    db = get_db()
    if d["name"] and db.execute("SELECT 1 FROM price_lists WHERE name = ? COLLATE NOCASE AND id != ?",
                                (d["name"], lid or 0)).fetchone():
        errors.append(f"A price list named {d['name']} already exists.")
    if not errors and d["active"]:
        ids = site_masters.sites_of(db, "price_lists", lid) if ids is None else ids
        clash = next((r for r in db.execute("""SELECT id, name FROM price_lists WHERE active = 1 AND id != ? AND payer_type = ?
                                AND COALESCE(insurance_company, '') = COALESCE(?, '')
                                AND COALESCE(valid_from, '0000-00-00') <= COALESCE(?, '9999-12-31')
                                AND COALESCE(valid_to, '9999-12-31') >= COALESCE(?, '0000-00-00')""",
                           (lid or 0, d["payer_type"], d["insurance_company"], d["valid_to"], d["valid_from"])).fetchall()
                      if site_masters.overlap(ids, site_masters.sites_of(db, "price_lists", r["id"]))), None)
        if clash:
            who = d["insurance_company"] or f"all {d['payer_type']} payers"
            errors.append(f"{clash['name']} is already in force for {who} in these dates: end it first or change the dates.")
    return d, errors


CHILDREN = {"price_list_items": "service_id, item_id", "price_list_packages": "package_item_id",
            "price_list_surgery_packages": "service_id, stay_days, multi_procedures, bilateral, room_category_id",
            "price_list_consultations": "encounter_type_id", "price_list_beds": "bed_category_id"}


def copy_prices(db, src, dst, pct=0):
    """Every price of list `src` into `dst`, changed by `pct` percent: (number of prices)."""
    return sum(db.execute(f"""INSERT INTO {table} (list_id, {cols}, price) SELECT ?, {cols}, ROUND(price * (1 + ? / 100.0), 2)
                              FROM {table} WHERE list_id = ?""", (dst, pct, src)).rowcount for table, cols in CHILDREN.items())


@bp.route("/<int:lid>/version", methods=("GET", "POST"))
@requires("price_lists", "view")
def version(lid):
    """The list again for some locations: there it applies instead of the common one (stage SM, rule 2)."""
    db = get_db()
    src = _get(lid)
    if not site_masters.several():
        abort(404)
    if not site_masters.may_add(db, "price_lists"):
        abort(403)
    if request.method == "POST":
        name = " ".join(request.form.get("name", "").split())[:80]
        pct = finite_float(request.form.get("adjust") or "0")
        ids, errors = site_masters.read_sites(db, "price_lists", None, "price_lists", "create")
        if not ids and not errors:
            errors.append("Tick at least one location: a version is made for chosen locations.")
        if not -90 <= pct <= 500:
            errors.append("The adjustment is between -90 % and +500 %.")
        d, more = _read_header({**{k: v or "" for k, v in dict(src).items()}, "name": name}, None, ids or set())
        errors += more
        if not errors:
            new_id = db.execute(f"""INSERT INTO price_lists ({', '.join(d)}, created_by, based_on_id) VALUES ({', '.join('?' * len(d))}, ?, ?)""",
                                [*d.values(), g.user["id"], src["based_on_id"] or lid]).lastrowid
            n = copy_prices(db, lid, new_id, pct)
            site_masters.save_sites(db, "price_lists", new_id, ids, "price_list")
            audit("create", "price_list", new_id, f"version of {lid}")
            db.commit()
            flash(f"Price list {name} created with {n} prices copied.", "success")
            return redirect(url_for("pricelists.view", lid=new_id))
        for e in errors:
            flash(e, "error")
    return render_template("master/site_version.html", title=src["name"], table="price_lists", menu="price_lists", with_name=True, with_adjust=True,
                           back=url_for("pricelists.view", lid=lid))


@bp.route("/new", methods=("GET", "POST"))
@requires("price_lists", "view")
def new():
    db = get_db()
    if not site_masters.may_add(db, "price_lists"):
        abort(403)
    payers, companies = _lookups()
    lists = db.execute("SELECT id, name FROM price_lists ORDER BY name").fetchall()
    if request.method == "POST":
        ids, site_errors = site_masters.read_sites(db, "price_lists", None, "price_lists", "create")
        d, errors = _read_header(request.form, None, ids or set())
        errors += site_errors
        src = request.form.get("copy_from", type=int)
        pct = finite_float(request.form.get("adjust") or "0")
        if src and not db.execute("SELECT 1 FROM price_lists WHERE id = ?", (src,)).fetchone():
            errors.append("Choose the list to copy from.")
        if not -90 <= pct <= 500:
            errors.append("The adjustment is between -90 % and +500 %.")
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("master/price_list_form.html", d=d, payers=payers, companies=companies,
                                   lists=lists, new=True, src=src, adjust=request.form.get("adjust", ""))
        lid = db.execute("""INSERT INTO price_lists (name, payer_type, insurance_company, valid_from, valid_to, active,
                            notes, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                         (*d.values(), g.user["id"])).lastrowid
        n = 0
        if src:
            n = copy_prices(db, src, lid, pct)
        site_masters.save_sites(db, "price_lists", lid, ids, "price_list")
        audit("create", "price_list", lid)
        db.commit()
        flash(f"Price list {d['name']} created" + (f" with {n} prices copied" + (f" ({pct:+g} %)" if pct else "") if src else "")
              + ".", "success")
        return redirect(url_for("pricelists.view", lid=lid))
    return render_template("master/price_list_form.html", d={"active": 1, "payer_type": "Insurance"}, payers=payers,
                           companies=companies, lists=lists, new=True, src=None, adjust="")


@bp.route("/<int:lid>/edit", methods=("GET", "POST"))
@requires("price_lists", "view")
def edit(lid):
    db = get_db()
    cur = _get(lid)
    site_masters.require_change(db, "price_lists", lid, "price_lists")
    payers, companies = _lookups()
    if request.method == "POST":
        ids, site_errors = site_masters.read_sites(db, "price_lists", lid, "price_lists", "edit")
        d, errors = _read_header(request.form, lid, ids)
        errors += site_errors
        if errors:
            for e in errors:
                flash(e, "error")
            return render_template("master/price_list_form.html", d=d, payers=payers, companies=companies,
                                   lists=[], new=False, lid=lid)
        db.execute(f"""UPDATE price_lists SET {', '.join(f'{k} = ?' for k in d)}, updated_at = datetime('now', 'localtime')
                       WHERE id = ?""", [*d.values(), lid])
        audit("update", "price_list", lid)
        site_masters.save_sites(db, "price_lists", lid, ids, "price_list")
        db.commit()
        flash("Price list saved.", "success")
        return redirect(url_for("pricelists.view", lid=lid))
    return render_template("master/price_list_form.html", d=dict(cur), payers=payers, companies=companies,
                           lists=[], new=False, lid=lid)


@bp.route("/<int:lid>")
@requires("price_lists", "view")
def view(lid):
    db = get_db()
    pl = _get(lid)
    tab = request.args.get("tab") if request.args.get("tab") in (
        "items", "packages", "surgery", "consultations", "beds") else "services"
    q = request.args.get("q", "").strip()
    only = request.args.get("only") == "1"
    params = [lid]
    rooms = []
    if tab == "services":
        cat = request.args.get("category_id", type=int)
        where = ["v.active = 1"]
        if cat:
            where.append("v.category_id = ?"); params.append(cat)
        if q:
            where.append("(v.name LIKE ? OR v.code LIKE ?)"); params += [f"%{q}%"] * 2
        if only:
            where.append("x.price IS NOT NULL")
        rows = db.execute(f"""SELECT v.id, v.code, v.name, v.price AS master, c.name AS category, x.price
                              FROM services v JOIN service_categories c ON c.id = v.category_id
                              LEFT JOIN price_list_items x ON x.service_id = v.id AND x.list_id = ?
                              WHERE {' AND '.join(where)} ORDER BY c.sort_order, c.name, v.name LIMIT 500""",
                          params).fetchall()
        cats = db.execute("SELECT id, name FROM service_categories WHERE active = 1 ORDER BY sort_order, name").fetchall()
    elif tab == "surgery":
        cat, cats = None, []
        rooms = db.execute("SELECT id, name FROM ip_bed_categories ORDER BY name").fetchall()
        where = ["v.active = 1", "c.name = 'Surgery'"]
        if q:
            where.append("(v.name LIKE ? OR v.code LIKE ?)"); params += [f"%{q}%"] * 2
        if only:
            where.append("x.price IS NOT NULL")
        rows = db.execute(f"""SELECT v.id, v.code, v.name, v.price AS master, sc.name AS category, x.price,
                                     x.stay_days, x.multi_procedures, x.bilateral, x.room_category_id,
                                     rc.name AS room_category_name
                              FROM services v JOIN service_categories c ON c.id = v.category_id
                              LEFT JOIN service_subcategories sc ON sc.id = v.subcategory_id
                              LEFT JOIN price_list_surgery_packages x ON x.service_id = v.id AND x.list_id = ?
                              LEFT JOIN ip_bed_categories rc ON rc.id = x.room_category_id
                              WHERE {' AND '.join(where)} ORDER BY v.name""", params).fetchall()
    elif tab == "consultations":
        cat, cats = None, []
        rows = db.execute("""SELECT t.id, '' AS code, t.name AS name, t.base_type AS category, NULL AS master, x.price
                             FROM encounter_types t LEFT JOIN price_list_consultations x
                               ON x.encounter_type_id = t.id AND x.list_id = ?
                             ORDER BY t.name""", [lid]).fetchall()
    elif tab == "beds":
        cat, cats = None, []
        rows = db.execute("""SELECT c.id, '' AS code, c.name AS name, c.charge_basis AS category, c.rate AS master, x.price
                             FROM ip_bed_categories c LEFT JOIN price_list_beds x ON x.bed_category_id = c.id AND x.list_id = ?
                             WHERE c.active = 1 ORDER BY c.name""", [lid]).fetchall()
    elif tab == "packages":
        cat, cats = None, []
        where = ["p.active = 1"]
        if q:
            where.append("(p.name LIKE ? OR i.description LIKE ?)"); params += [f"%{q}%"] * 2
        if only:
            where.append("x.price IS NOT NULL")
        rows = db.execute(f"""SELECT i.id, p.cycle_type AS code, p.name || ' – ' || i.description AS name, i.amount AS master,
                                     i.stage || CASE WHEN i.per_embryo = 1 THEN ' (per embryo)' ELSE '' END AS category, x.price
                              FROM ivf_package_items i JOIN ivf_packages p ON p.id = i.package_id
                              LEFT JOIN price_list_packages x ON x.package_item_id = i.id AND x.list_id = ?
                              WHERE {' AND '.join(where)} ORDER BY p.name, i.id""", params).fetchall()
    else:
        cat, cats = None, []
        where = ["i.active = 1"]
        if q:
            where.append("(i.brand_name LIKE ? OR i.code LIKE ?)"); params += [f"%{q}%"] * 2
        if only:
            where.append("x.price IS NOT NULL")
        rows = db.execute(f"""SELECT i.id, i.code AS code, i.brand_name AS name, i.price AS master,
                                     i.item_type AS category, x.price
                              FROM drug_items i LEFT JOIN price_list_items x ON x.item_id = i.id AND x.list_id = ?
                              WHERE {' AND '.join(where)} ORDER BY i.brand_name LIMIT 300""", params).fetchall()
    c = db.execute("""SELECT SUM(service_id IS NOT NULL), SUM(item_id IS NOT NULL) FROM price_list_items
                      WHERE list_id = ?""", (lid,)).fetchone()
    counts = (c[0], c[1], db.execute("SELECT COUNT(*) FROM price_list_packages WHERE list_id = ?", (lid,)).fetchone()[0],
              db.execute("SELECT COUNT(*) FROM price_list_surgery_packages WHERE list_id = ?", (lid,)).fetchone()[0],
              db.execute("SELECT COUNT(*) FROM price_list_consultations WHERE list_id = ?", (lid,)).fetchone()[0],
              db.execute("SELECT COUNT(*) FROM price_list_beds WHERE list_id = ?", (lid,)).fetchone()[0])
    return render_template("master/price_list_view.html", pl=pl, rows=rows, tab=tab, q=q, cats=cats, cat=cat,
                           only=only, counts=counts, in_force=_in_force(pl), rooms=rooms)


@bp.route("/<int:lid>/prices", methods=("POST",))
@requires("price_lists", "view")
def save_prices(lid):
    db = get_db()
    _get(lid)
    site_masters.require_change(db, "price_lists", lid, "price_lists")
    f = request.form
    kind = {"items": "item_id", "packages": "package_item_id"}.get(f.get("tab"), "service_id")
    table = "price_list_packages" if kind == "package_item_id" else "price_list_items"
    if f.get("tab") in ("consultations", "beds"):
        table = "price_list_consultations" if f.get("tab") == "consultations" else "price_list_beds"
        kind = "encounter_type_id" if f.get("tab") == "consultations" else "bed_category_id"
    if f.get("tab") == "surgery":  # flat operation prices: only Surgery services
        table = "price_list_surgery_packages"
        surgery = {r[0] for r in db.execute("""SELECT v.id FROM services v JOIN service_categories c ON c.id = v.category_id
                                                WHERE c.name = 'Surgery'""")}
    back = url_for("pricelists.view", lid=lid, tab=f.get("tab"), q=f.get("q") or None,
                   category_id=f.get("category_id") or None, only=f.get("only") or None)
    changes, bad = [], []
    for key in f:
        if not key.startswith("price_"):
            continue
        rid = key[6:]
        if not rid.isdigit() or (table == "price_list_surgery_packages" and int(rid) not in surgery):
            continue
        raw = f.get(key, "").replace(",", "").strip()
        if raw == "":
            changes.append((int(rid), None))
            continue
        try:
            v = round(float(raw), 2)
            if not 0 <= v < 1e9 or v != v:
                raise ValueError
        except ValueError:
            bad.append(raw)
            continue
        changes.append((int(rid), v))
    if bad:
        raise RuleError(f"Prices must be numbers of 0 or more (not {', '.join(bad[:3])}). Nothing was saved.", back=back)
    n = 0
    for rid, v in changes:
        old = db.execute(f"SELECT price FROM {table} WHERE list_id = ? AND {kind} = ?", (lid, rid)).fetchone()
        if v is None:
            if old:
                db.execute(f"DELETE FROM {table} WHERE list_id = ? AND {kind} = ?", (lid, rid)); n += 1
        elif old is None:
            db.execute(f"INSERT INTO {table} (list_id, {kind}, price) VALUES (?, ?, ?)", (lid, rid, v)); n += 1
        elif abs(old[0] - v) > 0.004:
            db.execute(f"UPDATE {table} SET price = ? WHERE list_id = ? AND {kind} = ?", (v, lid, rid)); n += 1
    if f.get("tab") == "surgery":  # what a package covers, next to its price
        for rid in surgery:
            if not any(f"stay_{rid}" in f or f"{k}_{rid}" in f for k in ("multi", "bilat", "room")):
                continue
            row = db.execute("SELECT id FROM price_list_surgery_packages WHERE list_id = ? AND service_id = ? "
                             "ORDER BY id LIMIT 1", (lid, rid)).fetchone()
            if row is None:
                continue  # a package needs its price first
            raw = (f.get(f"stay_{rid}") or "0").strip()
            try:
                stay = int(raw or 0)
                if not 0 <= stay <= 60:
                    raise ValueError
            except ValueError:
                raise RuleError("Stay days must be a whole number from 0 to 60. Nothing was saved.", back=back)
            db.execute("""UPDATE price_list_surgery_packages SET stay_days = ?, multi_procedures = ?, bilateral = ?,
                          room_category_id = ? WHERE id = ?""",
                       (stay, 1 if f.get(f"multi_{rid}") else 0, 1 if f.get(f"bilat_{rid}") else 0,
                        f.get(f"room_{rid}", type=int) or None, row["id"]))
            n += 1
    if n:
        db.execute("UPDATE price_lists SET updated_at = datetime('now', 'localtime') WHERE id = ?", (lid,))
        audit("prices", "price_list", lid)
    db.commit()
    flash(f"{n} price{'s' if n != 1 else ''} changed. Orders and bills already made keep their prices." if n
          else "No prices changed.", "success")
    return redirect(back)
