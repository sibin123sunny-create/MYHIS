"""Master → Encounter Types: the kinds of visit the front office can open (Normal, Emergency, Follow Up, Dental,
Ophthalmology, ...). Each type runs as an outpatient (OP) or emergency (ER) visit, which decides its number
(OP2026… / ER2026…) and how the rest of the system treats it. Which types a doctor sees, and at what fee, is set on
the doctor (`doctor_fees`): the encounter form offers only the chosen doctor's types and bills that fee."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .modules import require, requires
from . import site_masters

bp = Blueprint("enctypes", __name__, url_prefix="/master/encounter-types")

BASE_TYPES = {"OP": "Outpatient (OP)", "ER": "Emergency (ER)"}
# name, base type, follow-up visit; the first three are what every doctor did before types existed
SEED = [("Normal", "OP", 0), ("Emergency", "ER", 0), ("Follow Up", "OP", 1),
        ("Dental", "OP", 0), ("Ophthalmology", "OP", 0)]
DEFAULT_MAPPED = ("Normal", "Emergency", "Follow Up")


def seed_types(db):
    """The starter list, on first start."""
    if db.execute("SELECT 1 FROM encounter_types LIMIT 1").fetchone():
        return
    for i, (name, base, fu) in enumerate(SEED, 1):
        db.execute("INSERT INTO encounter_types (name, base_type, follow_up, sort_order) VALUES (?, ?, ?, ?)",
                   (name, base, fu, i * 10))


def map_defaults(db, doctor_id, fee):
    """Normal, Emergency and Follow Up at one fee: doctors set up before encounter types existed."""
    db.execute("""INSERT OR IGNORE INTO doctor_fees (doctor_id, encounter_type_id, fee)
                  SELECT ?, id, ? FROM encounter_types WHERE name IN (?, ?, ?)""",
               (doctor_id, fee or 0, *DEFAULT_MAPPED))


def upgrade(db):
    """Existing doctors keep what they could do (at their consultation fee); existing visits get their type."""
    for d in db.execute("SELECT id, consultation_fee FROM doctors").fetchall():
        map_defaults(db, d["id"], d["consultation_fee"])
    by_name = {r["name"]: r for r in db.execute("SELECT * FROM encounter_types")}
    for name, where in (("Emergency", "encounter_type = 'ER'"),
                        ("Follow Up", "encounter_type = 'OP' AND visit_type = 'Follow-up'"),
                        ("Normal", "encounter_type = 'OP' AND visit_type = 'New'")):
        if name in by_name:
            db.execute(f"""UPDATE encounters SET encounter_type_id = ?, encounter_type_name = ?
                           WHERE encounter_type_id IS NULL AND {where}""", (by_name[name]["id"], name))


def all_types(db, active_only=False):
    return db.execute(f"""SELECT * FROM encounter_types {'WHERE active = 1' if active_only else ''}
                          ORDER BY active DESC, sort_order, name""").fetchall()


def doctor_fees(db, doctor_id):
    """{encounter_type_id: fee} of a doctor (all mappings, active types or not)."""
    return {r["encounter_type_id"]: r["fee"] for r in db.execute(
        "SELECT encounter_type_id, fee FROM doctor_fees WHERE doctor_id = ?", (doctor_id,))}


def local_fees(db, facility=None):
    """{(doctor id, encounter type id): fee} where the location has its own (stage SM). Kept by doctor and type: `save_fees` replaces the rows."""
    return {(did, int(field[4:])): v for (did, field), v in
            site_masters.values(db, "doctors", facility or site_masters.place(db)).items() if field.startswith("fee:")}


def fee_of(db, doctor_id, type_id, facility=None):
    """The doctor's fee for a type: the location's own, else the common one; None when the doctor doesn't have the type."""
    r = db.execute("SELECT fee FROM doctor_fees WHERE doctor_id = ? AND encounter_type_id = ?", (doctor_id, type_id)).fetchone()
    if r is None:
        return None
    own = site_masters.value(db, "doctors", doctor_id, f"fee:{type_id}", facility or site_masters.place(db))
    return r["fee"] if own is None else own


def shown_fee(db, doctor_id, common):
    """The fee beside an appointment: the doctor's first type, as in `save_fees`, at this location."""
    own = {t: v for (d, t), v in local_fees(db).items() if d == doctor_id}
    if not own:
        return common
    first = db.execute("""SELECT f.encounter_type_id AS id, f.fee FROM doctor_fees f JOIN encounter_types t ON t.id = f.encounter_type_id
                          WHERE f.doctor_id = ? ORDER BY t.active DESC, t.follow_up, t.sort_order LIMIT 1""", (doctor_id,)).fetchone()
    return own.get(first["id"], first["fee"]) if first else common


def offered(db, doctor_id=None):
    """Active types used at this location, mapped to doctors: {doctor_id: [{id, name, base, follow_up, fee}]}; the fee is this location's."""
    out, own, here = {}, local_fees(db), site_masters.applies("encounter_types", "t", site_masters.place(db))
    for r in db.execute(
            f"""SELECT f.doctor_id, t.id, t.name, t.base_type, t.follow_up, t.couple_visit, f.fee FROM doctor_fees f
                JOIN encounter_types t ON t.id = f.encounter_type_id
                WHERE t.active = 1 AND {here} {'AND f.doctor_id = ?' if doctor_id else ''}
                ORDER BY t.sort_order, t.name""", [doctor_id] if doctor_id else []):
        out.setdefault(r["doctor_id"], []).append(
            {"id": r["id"], "name": r["name"], "base": r["base_type"], "follow_up": r["follow_up"],
             "couple": r["couple_visit"], "fee": own.get((r["doctor_id"], r["id"]), r["fee"])})
    return out


def pick(db, doctor_id, type_id=None, base=None, follow_up=False):
    """The doctor's type: the one asked for, or (older clients sending OP / ER and New / Follow-up) the first
    of the doctor's types with that base and follow-up flag. None when the doctor doesn't have it."""
    types = offered(db, doctor_id).get(doctor_id, [])
    if type_id:
        return next((t for t in types if t["id"] == type_id), None)
    if base:
        same = [t for t in types if t["base"] == base and not t["couple"]]
        return next((t for t in same if bool(t["follow_up"]) == bool(follow_up)), same[0] if same else None)
    return None


def suggest(types, follow_up):
    """Default type on the form: the follow-up one when the visit is a follow-up, else the first other one."""
    if not types:
        return None
    if follow_up:
        t = next((t for t in types if t["follow_up"]), None)
        if t:
            return t["id"]
    return next((t["id"] for t in types if not t["follow_up"] and not t["couple"] and t["base"] == "OP"),
                types[0]["id"])


def read_fees(form, db):
    """Ticked types and fees from the doctor form (`et_<id>` checkbox, `fee_<id>`). Returns ({id: fee}, errors)."""
    fees, errors = {}, []
    for t in all_types(db):
        if not form.get(f"et_{t['id']}"):
            continue
        fee = form.get(f"fee_{t['id']}", 0, type=finite_float)
        if fee is None or fee < 0:
            errors.append(f"{t['name']}: the fee must be zero or more.")
        else:
            fees[t["id"]] = round(fee, 2)
    if not errors and not any(t["active"] for t in all_types(db) if t["id"] in fees):
        errors.append("Tick at least one encounter type the doctor sees, with its fee.")
    return fees, errors


def save_fees(db, doctor_id, fees):
    """Replace the doctor's mapping; consultation_fee keeps the first type's fee (shown on appointments)."""
    db.execute("DELETE FROM doctor_fees WHERE doctor_id = ?", (doctor_id,))
    for tid, fee in fees.items():
        db.execute("INSERT INTO doctor_fees (doctor_id, encounter_type_id, fee) VALUES (?, ?, ?)",
                   (doctor_id, tid, fee))
    first = db.execute("""SELECT f.fee FROM doctor_fees f JOIN encounter_types t ON t.id = f.encounter_type_id
                          WHERE f.doctor_id = ? ORDER BY t.active DESC, t.follow_up, t.sort_order LIMIT 1""",
                       (doctor_id,)).fetchone()
    db.execute("UPDATE doctors SET consultation_fee = ? WHERE id = ?", (first["fee"] if first else 0, doctor_id))


@bp.route("/", methods=("GET", "POST"))
@bp.route("/<int:tid>", methods=("GET", "POST"))
@requires("encounter_types", "view")
def index(tid=None):
    db = get_db()
    current = None
    if tid is not None:
        current = db.execute("SELECT * FROM encounter_types WHERE id = ?", (tid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        if not (site_masters.may_change(db, "encounter_types", tid, "encounter_types") if tid else site_masters.may_add(db, "encounter_types")):
            abort(403)
        ids, errors = site_masters.read_sites(db, "encounter_types", tid, "encounter_types", "edit" if tid else "create")
        f = request.form
        data = {"name": f.get("name", "").strip()[:60], "base_type": f.get("base_type", ""),
                "follow_up": 1 if f.get("follow_up") else 0, "active": 1 if f.get("active") else 0,
                "couple_visit": 1 if f.get("couple_visit") else 0,
                "sort_order": f.get("sort_order", 0, type=int) or 0}
        from .codesets import check as code_check
        data["sbs_code"], err = code_check(db, "SBS", f.get("sbs_code"))
        if err:
            errors.append(err)
        if not data["name"]:
            errors.append("Name is required.")
        elif db.execute("SELECT 1 FROM encounter_types WHERE lower(name) = lower(?) AND id != ?",
                        (data["name"], tid or -1)).fetchone():
            errors.append("An encounter type with this name already exists.")
        if data["base_type"] not in BASE_TYPES:
            errors.append("Choose whether it runs as an outpatient or an emergency visit.")
        elif tid and data["base_type"] != current["base_type"] and db.execute(
                "SELECT 1 FROM encounters WHERE encounter_type_id = ? LIMIT 1", (tid,)).fetchone():
            errors.append("Visits of this type exist: it cannot change between OP and ER (add a new type instead).")
        if data["couple_visit"] and data["base_type"] == "ER":
            errors.append("A couple visit runs as an outpatient (OP) visit.")
        if tid and data["couple_visit"] != (current["couple_visit"] or 0) and db.execute(
                "SELECT 1 FROM encounters WHERE encounter_type_id = ? LIMIT 1", (tid,)).fetchone():
            errors.append("Visits of this type exist: it cannot become or stop being a couple visit (add a new type "
                          "instead).")
        if errors:
            for e in errors:
                flash(e, "error")
            current = {**(dict(current) if current else {}), **data}
        else:
            if tid:
                db.execute(f"UPDATE encounter_types SET {', '.join(k + ' = ?' for k in data)} WHERE id = ?",
                           [*data.values(), tid])
                audit("update", "encounter_type", tid)
            else:
                tid = db.execute(f"INSERT INTO encounter_types ({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                                 list(data.values())).lastrowid
                audit("create", "encounter_type", tid)
            site_masters.save_sites(db, "encounter_types", tid, ids, "encounter_type")
            db.commit()
            flash("Encounter type saved. Set each doctor's fee for it in Personnel → Doctors.", "success")
            return redirect(url_for("enctypes.index"))
    cond, at = site_masters.at_filter(db, "encounter_types", "t")
    rows = db.execute(f"""SELECT t.*, (SELECT COUNT(*) FROM doctor_fees f JOIN doctors d ON d.id = f.doctor_id
                                      WHERE f.encounter_type_id = t.id AND d.active = 1) AS doctor_count
                         FROM encounter_types t {'WHERE ' + cond if cond else ''} ORDER BY t.active DESC, t.sort_order, t.name""").fetchall()
    return render_template("master/encounter_types.html", rows=rows, current=current or {"active": 1, "base_type": "OP"},
                           tid=tid, base_types=BASE_TYPES, at=at)
