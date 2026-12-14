"""Master → Bed Master (blueprint `ipsetup`, /master/ip): bed categories, buildings, floors, nursing stations,
units / wards, rooms and beds."""

from flask import abort, flash, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..modules import require, requires

from . import (BASES, BED_ORDER, BED_SQL, OCCUPANCY, _flash_errors, bed_state, categories, departments, ipsetup,
               money, room_bed_numbers, stations)


# ---------------- Master → IP Setup ----------------


def _setup_page(kind, **kw):
    return render_template("ip/setup.html", kind=kind, **kw)


def _save(db, table, key, d, audit_name):
    """Insert or update a master row; returns its id."""
    if key:
        db.execute(f"UPDATE {table} SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), key])
        audit("update", audit_name, key)
        return key
    key = db.execute(f"INSERT INTO {table} ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})", list(d.values())).lastrowid
    audit("create", audit_name, key)
    return key


def _occupied(db, where, params):
    return db.execute(f"""SELECT 1 FROM bed_stays st JOIN ip_beds b ON b.id = st.bed_id
                          WHERE st.to_at IS NULL AND {where}""", params).fetchone() is not None


def floors(db, active_only=True):
    return db.execute(f"""SELECT f.*, bl.name AS building, bl.active AS building_active FROM ip_floors f
                          JOIN ip_buildings bl ON bl.id = f.building_id
                          {'WHERE f.active = 1 AND bl.active = 1' if active_only else ''}
                          ORDER BY bl.name, f.sort_order, f.name""").fetchall()


def locations(db):
    """Where beds go: active units / wards and rooms, as (value, label) – value 'w<id>' or 'r<id>'."""
    out = [(f"w{r['id']}", f"{r['station']} · {r['name']} (unit / ward)") for r in db.execute(
        """SELECT w.id, w.name, s.name AS station FROM ip_wards w JOIN ip_stations s ON s.id = w.station_id
           WHERE w.active = 1 AND s.active = 1 ORDER BY s.name, w.name""")]
    out += [(f"r{r['id']}", f"{r['station']} · Room {r['room_no']} ({r['occupancy'].lower()}, {r['capacity']} bed"
             f"{'s' if r['capacity'] != 1 else ''})") for r in db.execute(
        """SELECT r.*, s.name AS station FROM ip_rooms r JOIN ip_stations s ON s.id = r.station_id
           WHERE r.active = 1 AND s.active = 1 ORDER BY s.name, r.room_no""")]
    return out


@ipsetup.route("/", endpoint="hierarchy")
@ipsetup.route("/hierarchy", endpoint="hierarchy")
@requires("ip_setup", "view")
def hierarchy_view():
    """Bed Master: Building → Floor → Nursing Station → Unit / Ward or Room → Bed."""
    db = get_db()
    beds_ = db.execute(f"{BED_SQL} ORDER BY {BED_ORDER}").fetchall()
    by_ward, by_room = {}, {}
    for b in beds_:
        (by_ward.setdefault(b["ward_id"], []) if b["ward_id"] else by_room.setdefault(b["room_id"], [])).append(b)
    wards_ = db.execute("SELECT * FROM ip_wards ORDER BY active DESC, name").fetchall()
    rooms_ = db.execute("SELECT * FROM ip_rooms ORDER BY active DESC, room_no").fetchall()
    stations_ = db.execute("SELECT * FROM ip_stations ORDER BY active DESC, name").fetchall()
    tree = []
    for bld in db.execute("SELECT * FROM ip_buildings ORDER BY active DESC, name").fetchall():
        fls = []
        for f in db.execute("SELECT * FROM ip_floors WHERE building_id = ? ORDER BY sort_order, name", (bld["id"],)):
            sts = [{"station": s_, "wards": [(w, by_ward.get(w["id"], [])) for w in wards_ if w["station_id"] == s_["id"]],
                    "rooms": [(r, by_room.get(r["id"], [])) for r in rooms_ if r["station_id"] == s_["id"]]}
                   for s_ in stations_ if s_["floor_id"] == f["id"]]
            fls.append((f, sts))
        tree.append((bld, fls))
    loose = [{"station": s_, "wards": [(w, by_ward.get(w["id"], [])) for w in wards_ if w["station_id"] == s_["id"]],
              "rooms": [(r, by_room.get(r["id"], [])) for r in rooms_ if r["station_id"] == s_["id"]]}
             for s_ in stations_ if not s_["floor_id"]]
    summary = {}
    for b in beds_:
        summary[bed_state(b)] = summary.get(bed_state(b), 0) + 1
    return _setup_page("hierarchy", tree=tree, loose=loose, state=bed_state, summary=summary, total=len(beds_), rid=None)


@ipsetup.route("/categories", methods=("GET", "POST"), endpoint="categories")
@ipsetup.route("/categories/<int:cid>", methods=("GET", "POST"), endpoint="categories")
@requires("ip_setup", "view")
def categories_view(cid=None):
    db = get_db()
    current = db.execute("SELECT * FROM ip_bed_categories WHERE id = ?", (cid,)).fetchone() if cid else None
    if cid and current is None:
        abort(404)
    if request.method == "POST":
        require("ip_setup", "edit" if cid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:80], "charge_basis": f.get("charge_basis"),
             "rate": money(f.get("rate")), "min_hours": f.get("min_hours", type=int) or 1,
             "deposit_required": 1 if f.get("deposit_required") else 0, "deposit_amount": money(f.get("deposit_amount")) or 0,
             "active": 1 if f.get("active") else 0}
        from ..codesets import check as code_check
        errors = []
        d["sbs_code"], err = code_check(db, "SBS", f.get("sbs_code"))
        if err:
            errors.append(err)
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM ip_bed_categories WHERE name = ? COLLATE NOCASE AND id != ?", (d["name"], cid or 0)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if d["charge_basis"] not in BASES:
            errors.append("Choose the charge basis.")
        if d["rate"] is None or d["rate"] < 0:
            errors.append("Enter the rate (0 or more).")
        if not 1 <= d["min_hours"] <= 72:
            errors.append("Minimum hours must be 1 to 72.")
        if d["deposit_required"] and d["deposit_amount"] <= 0:
            errors.append("Enter the deposit amount, or untick 'Deposit required'.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            _save(db, "ip_bed_categories", cid, d, "ip_bed_category")
            db.commit()
            flash(f"Bed category {d['name']} saved. Beds admitted from now on use these charges.", "success")
            return redirect(url_for("ipsetup.categories"))
    rows = db.execute("""SELECT c.*, (SELECT COUNT(*) FROM ip_beds b WHERE b.category_id = c.id AND b.active = 1) AS beds
                         FROM ip_bed_categories c ORDER BY c.active DESC, c.rate, c.name""").fetchall()
    return _setup_page("categories", rows=rows, rid=cid, bases=BASES,
                       current=current or {"active": 1, "charge_basis": "Per day", "min_hours": 1})


@ipsetup.route("/buildings", methods=("GET", "POST"), endpoint="buildings")
@ipsetup.route("/buildings/<int:bid>", methods=("GET", "POST"), endpoint="buildings")
@requires("ip_setup", "view")
def buildings_view(bid=None):
    """Buildings and their floors (one page: a building form and a floor form)."""
    db = get_db()
    current = db.execute("SELECT * FROM ip_buildings WHERE id = ?", (bid,)).fetchone() if bid else None
    if bid and current is None:
        abort(404)
    fid = request.values.get("floor_id", type=int)
    floor = db.execute("SELECT * FROM ip_floors WHERE id = ?", (fid,)).fetchone() if fid else None
    if fid and floor is None:
        abort(404)
    if request.method == "POST" and request.form.get("what") == "floor":
        require("ip_setup", "edit" if fid else "create")
        f = request.form
        d = {"building_id": f.get("building_id", type=int), "name": " ".join(f.get("name", "").split())[:40],
             "sort_order": f.get("sort_order", type=int) or 0, "active": 1 if f.get("active") else 0}
        errors = []
        if not db.execute("SELECT 1 FROM ip_buildings WHERE id = ? AND active = 1", (d["building_id"],)).fetchone():
            errors.append("Choose the building.")
        if not d["name"]:
            errors.append("Enter the floor name (e.g. Ground floor, 1st floor).")
        elif db.execute("SELECT 1 FROM ip_floors WHERE building_id = ? AND name = ? COLLATE NOCASE AND id != ?",
                        (d["building_id"], d["name"], fid or 0)).fetchone():
            errors.append(f"{d['name']} is already a floor of this building.")
        if fid and not d["active"] and _occupied(db, """(b.ward_id IN (SELECT w.id FROM ip_wards w JOIN ip_stations s ON s.id = w.station_id
                       WHERE s.floor_id = ?) OR b.room_id IN (SELECT r.id FROM ip_rooms r JOIN ip_stations s ON s.id = r.station_id
                       WHERE s.floor_id = ?))""", (fid, fid)):
            errors.append("Patients are admitted on this floor: transfer them before making it inactive.")
        if _flash_errors(errors):
            floor = {**(dict(floor) if floor else {}), **d}
        else:
            _save(db, "ip_floors", fid, d, "ip_floor")
            db.commit()
            flash(f"Floor {d['name']} saved.", "success")
            return redirect(url_for("ipsetup.buildings"))
    elif request.method == "POST":
        require("ip_setup", "edit" if bid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:80], "code": f.get("code", "").strip().upper()[:12] or None,
             "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM ip_buildings WHERE name = ? COLLATE NOCASE AND id != ?", (d["name"], bid or 0)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if bid and not d["active"] and db.execute("""SELECT 1 FROM ip_stations s JOIN ip_floors f ON f.id = s.floor_id
                                                     WHERE f.building_id = ? AND s.active = 1""", (bid,)).fetchone():
            errors.append("The building has active nursing stations: make them inactive (or move them) first.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            _save(db, "ip_buildings", bid, d, "ip_building")
            db.commit()
            flash(f"Building {d['name']} saved.", "success")
            return redirect(url_for("ipsetup.buildings"))
    rows = db.execute("""SELECT bl.*, (SELECT COUNT(*) FROM ip_floors f WHERE f.building_id = bl.id) AS n_floors
                         FROM ip_buildings bl ORDER BY bl.active DESC, bl.name""").fetchall()
    floor_rows = db.execute("""SELECT f.*, bl.name AS building,
                                      (SELECT COUNT(*) FROM ip_stations s WHERE s.floor_id = f.id AND s.active = 1) AS stations
                               FROM ip_floors f JOIN ip_buildings bl ON bl.id = f.building_id
                               ORDER BY bl.name, f.sort_order, f.name""").fetchall()
    return _setup_page("buildings", rows=rows, floor_rows=floor_rows, rid=bid, fid=fid,
                       current=current or {"active": 1}, floor=floor or {"active": 1, "building_id": bid},
                       buildings=db.execute("SELECT * FROM ip_buildings WHERE active = 1 ORDER BY name").fetchall())


@ipsetup.route("/stations", methods=("GET", "POST"), endpoint="stations")
@ipsetup.route("/stations/<int:sid>", methods=("GET", "POST"), endpoint="stations")
@requires("ip_setup", "view")
def stations_view(sid=None):
    db = get_db()
    current = db.execute("SELECT * FROM ip_stations WHERE id = ?", (sid,)).fetchone() if sid else None
    if sid and current is None:
        abort(404)
    if request.method == "POST":
        require("ip_setup", "edit" if sid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:80], "code": f.get("code", "").strip().upper()[:12] or None,
             "floor_id": f.get("floor_id", type=int), "active": 1 if f.get("active") else 0,
             "store_id": f.get("store_id", type=int)}
        errors = []
        if d["store_id"] and not any(s_["id"] == d["store_id"] for s_ in _sub_stores(db)):
            errors.append("Choose an active sub-store for the station's consumables (Master → Stores & Taxes).")
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM ip_stations WHERE name = ? COLLATE NOCASE AND id != ?", (d["name"], sid or 0)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if not any(fl["id"] == d["floor_id"] for fl in floors(db)):
            errors.append("Choose the building and floor of the nursing station.")
        if sid and not d["active"] and _occupied(db, """(b.ward_id IN (SELECT id FROM ip_wards WHERE station_id = ?)
                                                         OR b.room_id IN (SELECT id FROM ip_rooms WHERE station_id = ?))""",
                                                  (sid, sid)):
            errors.append("Patients are admitted in this station: transfer them before making it inactive.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            _save(db, "ip_stations", sid, d, "ip_station")
            db.commit()
            flash(f"Nursing station {d['name']} saved.", "success")
            return redirect(url_for("ipsetup.stations"))
    rows = db.execute("""SELECT s.*, f.name AS floor, bl.name AS building, st.name AS store,
                                (SELECT COUNT(*) FROM ip_wards w WHERE w.station_id = s.id AND w.active = 1) AS wards,
                                (SELECT COUNT(*) FROM ip_rooms r WHERE r.station_id = s.id AND r.active = 1) AS rooms,
                                (SELECT COUNT(*) FROM ip_beds b LEFT JOIN ip_wards w ON w.id = b.ward_id
                                 LEFT JOIN ip_rooms r ON r.id = b.room_id
                                 WHERE COALESCE(w.station_id, r.station_id) = s.id AND b.active = 1) AS beds
                         FROM ip_stations s LEFT JOIN ip_floors f ON f.id = s.floor_id
                         LEFT JOIN inv_stores st ON st.id = s.store_id
                         LEFT JOIN ip_buildings bl ON bl.id = f.building_id
                         ORDER BY s.active DESC, bl.name, f.sort_order, s.name""").fetchall()
    return _setup_page("stations", rows=rows, rid=sid, current=current or {"active": 1}, floors=floors(db),
                       sub_stores=_sub_stores(db))


def _sub_stores(db):
    """Active sub-stores a nursing station can keep its consumables in (patient indents)."""
    return db.execute("""SELECT s.id, s.name, m.name AS main FROM inv_stores s JOIN inv_stores m ON m.id = s.main_store_id
                         WHERE s.store_type = 'Sub' AND s.active = 1 ORDER BY s.name""").fetchall()


@ipsetup.route("/wards", methods=("GET", "POST"))
@ipsetup.route("/wards/<int:wid>", methods=("GET", "POST"))
@requires("ip_setup", "view")
def wards(wid=None):
    """Units / wards (ICU, general wards): beds straight in the unit, no rooms."""
    db = get_db()
    current = db.execute("SELECT * FROM ip_wards WHERE id = ?", (wid,)).fetchone() if wid else None
    if wid and current is None:
        abort(404)
    if request.method == "POST":
        require("ip_setup", "edit" if wid else "create")
        f = request.form
        d = {"name": " ".join(f.get("name", "").split())[:80], "station_id": f.get("station_id", type=int),
             "department_id": f.get("department_id", type=int), "gender": f.get("gender") or "Any",
             "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM ip_wards WHERE name = ? COLLATE NOCASE AND id != ?", (d["name"], wid or 0)).fetchone():
            errors.append(f"{d['name']} is already in the list.")
        if not db.execute("SELECT 1 FROM ip_stations WHERE id = ? AND active = 1", (d["station_id"],)).fetchone():
            errors.append("Choose the nursing station.")
        if wid and not d["active"] and _occupied(db, "b.ward_id = ?", (wid,)):
            errors.append("Patients are admitted in this unit: transfer them before making it inactive.")
        errors += _gender_errors(db, d["gender"], "b.ward_id = ?", wid)
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d}
        else:
            _save(db, "ip_wards", wid, d, "ip_ward")
            db.commit()
            flash(f"Unit / ward {d['name']} saved.", "success")
            return redirect(url_for("ipsetup.wards"))
    rows = db.execute("""SELECT w.*, s.name AS station, dep.name AS department, f.name AS floor_name,
                                (SELECT COUNT(*) FROM ip_beds b WHERE b.ward_id = w.id AND b.active = 1) AS beds
                         FROM ip_wards w JOIN ip_stations s ON s.id = w.station_id
                         LEFT JOIN ip_floors f ON f.id = s.floor_id LEFT JOIN departments dep ON dep.id = w.department_id
                         ORDER BY w.active DESC, s.name, w.name""").fetchall()
    return _setup_page("wards", rows=rows, rid=wid, current=current or {"active": 1}, stations=stations(db),
                       departments=departments(db))


def _gender_errors(db, gender, where, loc_id):
    """A unit / room set to one gender while a patient of the other is admitted in it."""
    from . import GENDERS
    if gender not in GENDERS:
        return ["Choose who the unit takes (any, male or female patients)."]
    if gender == "Any" or not loc_id:
        return []
    other = db.execute(f"""SELECT p.full_name FROM bed_stays st JOIN ip_beds b ON b.id = st.bed_id
                           JOIN admissions a ON a.id = st.admission_id JOIN patients p ON p.id = a.patient_id
                           WHERE {where} AND st.to_at IS NULL AND p.gender IN ('Male', 'Female') AND p.gender != ?""",
                       (loc_id, gender)).fetchone()
    return [f"{other['full_name']} is admitted here: transfer them before making it {gender.lower()} only."] if other else []


@ipsetup.route("/rooms", methods=("GET", "POST"))
@ipsetup.route("/rooms/<int:rid>", methods=("GET", "POST"))
@requires("ip_setup", "view")
def rooms(rid=None):
    """Rooms of a nursing station (no unit / ward): single, dual, triple or multi occupancy – the room's beds."""
    db = get_db()
    current = db.execute("SELECT * FROM ip_rooms WHERE id = ?", (rid,)).fetchone() if rid else None
    if rid and current is None:
        abort(404)
    if request.method == "POST":
        require("ip_setup", "edit" if rid else "create")
        f = request.form
        occ = f.get("occupancy")
        d = {"station_id": f.get("station_id", type=int), "room_no": f.get("room_no", "").strip().upper()[:20],
             "occupancy": occ, "capacity": OCCUPANCY.get(occ, 0) if occ != "Multi" else (f.get("capacity", type=int) or 0),
             "department_id": f.get("department_id", type=int), "gender": f.get("gender") or "Any",
             "active": 1 if f.get("active") else 0}
        cat = f.get("category_id", type=int)
        errors = _gender_errors(db, d["gender"], "b.room_id = ?", rid)
        if not db.execute("SELECT 1 FROM ip_stations WHERE id = ? AND active = 1", (d["station_id"],)).fetchone():
            errors.append("Choose the nursing station.")
        if not d["room_no"]:
            errors.append("Enter the room number.")
        elif db.execute("SELECT 1 FROM ip_rooms WHERE station_id = ? AND room_no = ? COLLATE NOCASE AND id != ?",
                        (d["station_id"], d["room_no"], rid or 0)).fetchone():
            errors.append(f"Room {d['room_no']} is already in this nursing station.")
        if occ not in OCCUPANCY:
            errors.append("Choose the occupancy.")
        elif occ == "Multi" and not 4 <= d["capacity"] <= 12:
            errors.append("A multi-occupancy room has 4 to 12 beds.")
        if rid:
            n = db.execute("SELECT COUNT(*) FROM ip_beds WHERE room_id = ? AND active = 1", (rid,)).fetchone()[0]
            if d["capacity"] and n > d["capacity"]:
                errors.append(f"The room has {n} active beds: make some inactive before lowering the occupancy.")
            if not d["active"] and _occupied(db, "b.room_id = ?", (rid,)):
                errors.append("Patients are admitted in this room: transfer them before making it inactive.")
        elif not db.execute("SELECT 1 FROM ip_bed_categories WHERE id = ? AND active = 1", (cat,)).fetchone():
            errors.append("Choose the bed category of the room's beds.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d, "category_id": cat}
        else:
            new = rid is None
            rid = _save(db, "ip_rooms", rid, d, "ip_room")
            numbers = room_bed_numbers(d["room_no"], d["capacity"]) if new else []
            for n_ in numbers:  # the room's beds are created with it
                bed = db.execute("INSERT INTO ip_beds (room_id, bed_no, category_id) VALUES (?, ?, ?)", (rid, n_, cat)).lastrowid
                audit("create", "ip_bed", bed)
            db.commit()
            flash(f"Room {d['room_no']} saved" + (f" with bed{'s' if len(numbers) > 1 else ''} {', '.join(numbers)}." if numbers
                                                 else "."), "success")
            return redirect(url_for("ipsetup.rooms"))
    rows = db.execute("""SELECT r.*, s.name AS station, f.name AS floor_name, dep.name AS department,
                                (SELECT COUNT(*) FROM ip_beds b WHERE b.room_id = r.id AND b.active = 1) AS beds
                         FROM ip_rooms r JOIN ip_stations s ON s.id = r.station_id
                         LEFT JOIN ip_floors f ON f.id = s.floor_id LEFT JOIN departments dep ON dep.id = r.department_id
                         ORDER BY r.active DESC, s.name, r.room_no""").fetchall()
    return _setup_page("rooms", rows=rows, rid=rid, current=current or {"active": 1, "occupancy": "Single"},
                       stations=stations(db), departments=departments(db), cats=categories(db), occupancies=OCCUPANCY)


@ipsetup.route("/beds", methods=("GET", "POST"))
@ipsetup.route("/beds/<int:bid>", methods=("GET", "POST"))
@requires("ip_setup", "view")
def beds(bid=None):
    db = get_db()
    current = db.execute("SELECT * FROM ip_beds WHERE id = ?", (bid,)).fetchone() if bid else None
    if bid and current is None:
        abort(404)
    loc_filter = request.args.get("loc", "")
    if request.method == "POST":
        require("ip_setup", "edit" if bid else "create")
        f = request.form
        loc = f.get("loc", "")
        ward_id = int(loc[1:]) if loc[:1] == "w" and loc[1:].isdigit() else None
        room_id = int(loc[1:]) if loc[:1] == "r" and loc[1:].isdigit() else None
        d = {"ward_id": ward_id, "room_id": room_id, "category_id": f.get("category_id", type=int),
             "active": 1 if f.get("active") else 0}
        numbers = [n.strip().upper()[:20] for n in f.get("bed_no", "").replace("\n", ",").split(",") if n.strip()]
        errors = []
        room = db.execute("SELECT * FROM ip_rooms WHERE id = ? AND active = 1", (room_id,)).fetchone() if room_id else None
        station = None
        if ward_id:
            station = db.execute("SELECT station_id FROM ip_wards WHERE id = ? AND active = 1", (ward_id,)).fetchone()
        elif room:
            station = room
        if station is None:
            errors.append("Choose the unit / ward or room.")
        if not db.execute("SELECT 1 FROM ip_bed_categories WHERE id = ? AND active = 1", (d["category_id"],)).fetchone():
            errors.append("Choose the bed category.")
        if not numbers:
            errors.append("Enter the bed number" + ("" if bid else " (several separated by commas)") + ".")
        elif bid and len(numbers) > 1:
            errors.append("One bed number when editing a bed.")
        elif len(set(numbers)) != len(numbers):
            errors.append("A bed number is repeated.")
        elif station is not None:
            for n in numbers:  # bed numbers are unique within the nursing station
                if db.execute("""SELECT 1 FROM ip_beds b LEFT JOIN ip_wards w ON w.id = b.ward_id
                                 LEFT JOIN ip_rooms r ON r.id = b.room_id
                                 WHERE COALESCE(w.station_id, r.station_id) = ? AND b.bed_no = ? COLLATE NOCASE AND b.id != ?""",
                              (station["station_id"], n, bid or 0)).fetchone():
                    errors.append(f"Bed {n} is already in this nursing station.")
        if room and d["active"]:
            n = db.execute("SELECT COUNT(*) FROM ip_beds WHERE room_id = ? AND active = 1 AND id != ?",
                           (room["id"], bid or 0)).fetchone()[0]
            if n + len(numbers) > room["capacity"]:
                errors.append(f"Room {room['room_no']} is {room['occupancy'].lower()} occupancy ({room['capacity']} bed"
                              f"{'s' if room['capacity'] != 1 else ''}) and has {n} already.")
        moved = bid and (current["ward_id"], current["room_id"]) != (ward_id, room_id)
        if (moved or bid and not d["active"]) and _occupied(db, "b.id = ?", (bid,)):
            errors.append("A patient is in this bed: transfer the patient first.")
        if _flash_errors(errors):
            current = {**(dict(current) if current else {}), **d, "bed_no": f.get("bed_no", "")}
            loc_filter = loc_filter or loc
        else:
            if bid:
                _save(db, "ip_beds", bid, {**d, "bed_no": numbers[0]}, "ip_bed")
            else:
                for n in numbers:
                    _save(db, "ip_beds", None, {**d, "bed_no": n}, "ip_bed")
            db.commit()
            flash(f"Bed{'s' if len(numbers) > 1 else ''} {', '.join(numbers)} saved.", "success")
            return redirect(url_for("ipsetup.beds", loc=loc))
    where, params = "", []
    if loc_filter[:1] in ("w", "r") and loc_filter[1:].isdigit():
        where, params = f"WHERE b.{'ward_id' if loc_filter[0] == 'w' else 'room_id'} = ?", [int(loc_filter[1:])]
    rows = db.execute(f"{BED_SQL} {where} ORDER BY {BED_ORDER}", params).fetchall()
    cur = dict(current) if current else {}
    cur_loc = f"w{cur['ward_id']}" if cur.get("ward_id") else (f"r{cur['room_id']}" if cur.get("room_id") else "")
    return _setup_page("beds", rows=rows, rid=bid, loc_filter=loc_filter, locs=locations(db), cats=categories(db),
                       state=bed_state, current=current or {"active": 1}, cur_loc=cur_loc or loc_filter)
