"""Master → CSSD Setup (phase 59a): instrument sets (items and counts, packaging, implant flag, copies), sterilizers /
washers / sealers with their programs, packaging types with their shelf life.

Blueprint `cssdmaster` (/master/cssd, menu `cssd_setup` view / create / edit; granted on upgrade to Service Master
holders).
"""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..modules import require, requires
from . import CHECK_STAGES, LOCATION_KINDS, MACHINE_KINDS, MAPPED_CATEGORIES, add_copies, save_version

bp = Blueprint("cssdmaster", __name__, url_prefix="/master/cssd")
CODE_RE = re.compile(r"[A-Z0-9][A-Z0-9-]{1,19}")
ITEM_RE = re.compile(r"^\s*(\d{1,3})\s*[x×*]?\s+(.+?)\s*$")
CODE_TAG = re.compile(r"\[([A-Za-z0-9_.-]{1,30})\]\s*$")
CSSD_ITEM_TYPES = ("Instrument", "Surgical", "CSSD consumable", "Consumable")


def parse_items(text):
    """'2 x Mayo scissors [INS-012]' lines → [(qty, name, item code or None)]; a line without a number counts 1;
    the optional [code] links the instrument to its Item Master item (CSSD sub-store)."""
    out = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        code = None
        tag = CODE_TAG.search(line)
        if tag:
            code, line = tag.group(1).upper(), line[:tag.start()]
        m = ITEM_RE.match(line)
        qty, name = (int(m.group(1)), m.group(2)) if m else (1, line.strip())
        out.append((max(1, qty), " ".join(name.split())[:100], code))
    return out


def mappable_services(db):
    return db.execute(f"""SELECT v.id, v.name, v.code, c.name AS category FROM services v
                          JOIN service_categories c ON c.id = v.category_id
                          WHERE v.active = 1 AND c.name IN ({','.join('?' * len(MAPPED_CATEGORIES))})
                          ORDER BY c.name, v.name""", MAPPED_CATEGORIES).fetchall()


def cssd_items(db):
    return db.execute(f"""SELECT id, code, brand_name, item_type FROM drug_items WHERE active = 1
                          AND item_type IN ({','.join('?' * len(CSSD_ITEM_TYPES))}) ORDER BY item_type, brand_name""",
                      CSSD_ITEM_TYPES).fetchall()


@bp.route("/", methods=("GET", "POST"))
@bp.route("/sets", methods=("GET", "POST"))
@bp.route("/sets/<int:sid>", methods=("GET", "POST"))
@requires("cssd_setup", "view")
def sets(sid=None):
    db = get_db()
    current = None
    if sid:
        current = db.execute("SELECT * FROM cssd_sets WHERE id = ?", (sid,)).fetchone()
        if current is None:
            abort(404)
    if request.method == "POST":
        require("cssd_setup", "edit" if sid else "create")
        f = request.form
        d = {"code": (f.get("code") or "").strip().upper()[:20], "name": " ".join((f.get("name") or "").split())[:100],
             "name_ar": " ".join((f.get("name_ar") or "").split())[:100] or None,
             "department_id": f.get("department_id", type=int) or None,
             "packaging_id": f.get("packaging_id", type=int) or None, "implant": 1 if f.get("implant") else 0,
             "notes": " ".join((f.get("notes") or "").split())[:300] or None, "active": 1 if f.get("active") else 0}
        items = parse_items(f.get("items"))
        copies = f.get("add_copies", type=int) or 0
        errors = []
        if not CODE_RE.fullmatch(d["code"]):
            errors.append("Enter a set code (letters, digits and dashes).")
        elif db.execute("SELECT 1 FROM cssd_sets WHERE code = ? AND id != ?", (d["code"], sid or -1)).fetchone():
            errors.append(f"Set code {d['code']} already exists.")
        if not d["name"]:
            errors.append("Enter the set name.")
        if not items:
            errors.append("List the instruments of the set, one per line (e.g. 2 x Mayo scissors).")
        codes = {}
        for _q, _n, code in items:
            if code:
                r = db.execute("SELECT id FROM drug_items WHERE code = ? COLLATE NOCASE AND active = 1", (code,)).fetchone()
                if r is None:
                    errors.append(f"No active item with code {code} in Item Master.")
                else:
                    codes[code] = r["id"]
        service_ids = list(dict.fromkeys(int(x) for x in f.getlist("service_id") if x.isdigit()))
        if set(service_ids) - {r["id"] for r in mappable_services(db)}:
            errors.append("Choose surgery, procedure or dental services only.")
        if not 0 <= copies <= 20:
            errors.append("Copies to add: 0 to 20.")
        if d["packaging_id"] and not db.execute("SELECT 1 FROM cssd_packaging WHERE id = ?", (d["packaging_id"],)).fetchone():
            errors.append("Choose a valid packaging.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": sid, "items_text": f.get("items"),
                       "service_ids": service_ids}
        else:
            if sid:
                db.execute(f"UPDATE cssd_sets SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), sid])
                db.execute("DELETE FROM cssd_set_items WHERE set_id = ?", (sid,))
                audit("update", "cssd_set", sid)
            else:
                d["created_by"] = g.user["id"]
                sid = db.execute(f"INSERT INTO cssd_sets ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "cssd_set", sid)
            for n, (qty, name, code) in enumerate(items):
                db.execute("INSERT INTO cssd_set_items (set_id, name, qty, item_id, sort) VALUES (?, ?, ?, ?, ?)",
                           (sid, name, qty, codes.get(code), n))
            save_version(db, sid, g.user["id"], " ".join((f.get("version_note") or "").split())[:200] or None)
            db.execute("DELETE FROM cssd_service_sets WHERE set_id = ?", (sid,))
            for svc in service_ids:
                db.execute("INSERT INTO cssd_service_sets (service_id, set_id, qty) VALUES (?, ?, 1)", (svc, sid))
            if copies:
                add_copies(db, db.execute("SELECT * FROM cssd_sets WHERE id = ?", (sid,)).fetchone(), copies)
            db.commit()
            flash(f"Set {d['name']} saved.", "success")
            return redirect(url_for("cssdmaster.sets"))
    rows = db.execute("""SELECT s.*, p.name AS packaging_name, d.name AS department_name,
                                (SELECT COUNT(*) FROM cssd_copies c WHERE c.set_id = s.id AND c.status != 'Retired') AS copies,
                                (SELECT SUM(qty) FROM cssd_set_items i WHERE i.set_id = s.id) AS pieces,
                                (SELECT MAX(version_no) FROM cssd_set_versions v WHERE v.set_id = s.id) AS version_no,
                                (SELECT GROUP_CONCAT(v.name, ' · ') FROM cssd_service_sets m JOIN services v ON v.id = m.service_id
                                 WHERE m.set_id = s.id) AS services
                         FROM cssd_sets s LEFT JOIN cssd_packaging p ON p.id = s.packaging_id
                         LEFT JOIN departments d ON d.id = s.department_id ORDER BY s.active DESC, s.name""").fetchall()
    if current is not None and "service_ids" not in current:
        current = dict(current, service_ids=[r["service_id"] for r in db.execute(
            "SELECT service_id FROM cssd_service_sets WHERE set_id = ?", (sid,))])
    if current is not None and "items_text" not in current:
        current = dict(current, items_text="\n".join(
            f"{r['qty']} x {r['name']}" + (f" [{r['code']}]" if r["code"] else "") for r in db.execute(
                """SELECT i.*, d.code FROM cssd_set_items i LEFT JOIN drug_items d ON d.id = i.item_id
                   WHERE i.set_id = ? ORDER BY i.sort, i.id""", (sid,))))
    versions = db.execute("""SELECT v.*, u.full_name AS by_name FROM cssd_set_versions v LEFT JOIN users u ON u.id = v.created_by
                             WHERE v.set_id = ? ORDER BY v.version_no DESC""", (sid,)).fetchall() if sid else []
    return render_template("cssd/master_sets.html", rows=rows, sid=sid, versions=versions,
                           current=current or {"active": 1, "add_copies": 2, "service_ids": []}, services=mappable_services(db),
                           packagings=db.execute("SELECT * FROM cssd_packaging WHERE active = 1 ORDER BY name").fetchall(),
                           departments=db.execute("SELECT id, name FROM departments WHERE active = 1 ORDER BY name").fetchall())


@bp.route("/machines", methods=("GET", "POST"))
@bp.route("/machines/<int:mid>", methods=("GET", "POST"))
@requires("cssd_setup", "view")
def machines(mid=None):
    db = get_db()
    current = db.execute("SELECT * FROM cssd_machines WHERE id = ?", (mid,)).fetchone() if mid else None
    if mid and current is None:
        abort(404)
    if request.method == "POST":
        require("cssd_setup", "edit" if mid else "create")
        f = request.form
        progs = [" ".join(p.split()) for p in (f.get("programs") or "").splitlines() if p.strip()]
        d = {"name": " ".join((f.get("name") or "").split())[:80], "kind": f.get("kind") or "",
             "programs": "|".join(progs)[:500] or None, "location": " ".join((f.get("location") or "").split())[:80] or None,
             "bi_item_id": f.get("bi_item_id", type=int) or None, "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Enter the machine name.")
        elif db.execute("SELECT 1 FROM cssd_machines WHERE name = ? AND id != ?", (d["name"], mid or -1)).fetchone():
            errors.append(f"A machine named {d['name']} already exists.")
        if d["kind"] not in MACHINE_KINDS:
            errors.append("Choose the machine type.")
        if d["bi_item_id"] and d["bi_item_id"] not in {r["id"] for r in cssd_items(db)}:
            errors.append("Choose a CSSD item for the biological indicator.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": mid}
        else:
            if mid:
                db.execute(f"UPDATE cssd_machines SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), mid])
                audit("update", "cssd_machine", mid)
            else:
                mid = db.execute(f"INSERT INTO cssd_machines ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "cssd_machine", mid)
            db.commit()
            flash(f"Machine {d['name']} saved.", "success")
            return redirect(url_for("cssdmaster.machines"))
    rows = db.execute("""SELECT m.*, d.brand_name AS bi_item FROM cssd_machines m LEFT JOIN drug_items d ON d.id = m.bi_item_id
                         ORDER BY m.active DESC, m.kind, m.name""").fetchall()
    return render_template("cssd/master_machines.html", rows=rows, mid=mid, kinds=MACHINE_KINDS, items=cssd_items(db),
                           current=current or {"active": 1, "kind": "Steam"})


@bp.route("/packaging", methods=("GET", "POST"))
@bp.route("/packaging/<int:pid>", methods=("GET", "POST"))
@requires("cssd_setup", "view")
def packaging(pid=None):
    db = get_db()
    current = db.execute("SELECT * FROM cssd_packaging WHERE id = ?", (pid,)).fetchone() if pid else None
    if pid and current is None:
        abort(404)
    if request.method == "POST":
        require("cssd_setup", "edit" if pid else "create")
        f = request.form
        d = {"name": " ".join((f.get("name") or "").split())[:80], "shelf_life_days": f.get("shelf_life_days", type=int),
             "item_id": f.get("item_id", type=int) or None, "item_qty": f.get("item_qty", type=int) or 1,
             "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Enter the packaging name.")
        elif db.execute("SELECT 1 FROM cssd_packaging WHERE name = ? AND id != ?", (d["name"], pid or -1)).fetchone():
            errors.append(f"Packaging {d['name']} already exists.")
        if not d["shelf_life_days"] or not 1 <= d["shelf_life_days"] <= 730:
            errors.append("Shelf life: 1 to 730 days.")
        if d["item_id"] and d["item_id"] not in {r["id"] for r in cssd_items(db)}:
            errors.append("Choose a CSSD item for the packaging.")
        if not 1 <= d["item_qty"] <= 10:
            errors.append("Items per pack: 1 to 10.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": pid}
        else:
            if pid:
                db.execute(f"UPDATE cssd_packaging SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), pid])
                audit("update", "cssd_packaging", pid)
            else:
                pid = db.execute(f"INSERT INTO cssd_packaging ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "cssd_packaging", pid)
            db.commit()
            flash(f"Packaging {d['name']} saved.", "success")
            return redirect(url_for("cssdmaster.packaging"))
    rows = db.execute("""SELECT p.*, d.brand_name AS item_name, d.code AS item_code FROM cssd_packaging p
                         LEFT JOIN drug_items d ON d.id = p.item_id ORDER BY p.active DESC, p.name""").fetchall()
    stock = {r["item_id"]: r["qty"] for r in db.execute(
        """SELECT b.item_id, SUM(b.qty) AS qty FROM stock_batches b JOIN inv_stores s ON s.id = b.store_id
           WHERE s.is_cssd = 1 AND b.qty > 0 GROUP BY b.item_id""")}
    return render_template("cssd/master_packaging.html", rows=rows, pid=pid, items=cssd_items(db), stock=stock,
                           current=current or {"active": 1, "shelf_life_days": 30, "item_qty": 1})


@bp.route("/locations", methods=("GET", "POST"))
@bp.route("/locations/<int:lid>", methods=("GET", "POST"))
@requires("cssd_setup", "view")
def locations(lid=None):
    """Where packs go: OT theatres, OPD clinics, procedure rooms, wards, ER, dental …"""
    db = get_db()
    current = db.execute("SELECT * FROM cssd_locations WHERE id = ?", (lid,)).fetchone() if lid else None
    if lid and current is None:
        abort(404)
    if request.method == "POST":
        require("cssd_setup", "edit" if lid else "create")
        f = request.form
        d = {"name": " ".join((f.get("name") or "").split())[:80], "kind": f.get("kind") or "",
             "department_id": f.get("department_id", type=int) or None, "theatre_id": f.get("theatre_id", type=int) or None,
             "active": 1 if f.get("active") else 0}
        errors = []
        if not d["name"]:
            errors.append("Enter the location name.")
        elif db.execute("SELECT 1 FROM cssd_locations WHERE name = ? AND id != ?", (d["name"], lid or -1)).fetchone():
            errors.append(f"A location named {d['name']} already exists.")
        if d["kind"] not in LOCATION_KINDS:
            errors.append("Choose the location type.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": lid}
        else:
            if lid:
                db.execute(f"UPDATE cssd_locations SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), lid])
                audit("update", "cssd_location", lid)
            else:
                lid = db.execute(f"INSERT INTO cssd_locations ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "cssd_location", lid)
            db.commit()
            flash(f"Location {d['name']} saved.", "success")
            return redirect(url_for("cssdmaster.locations"))
    rows = db.execute("""SELECT l.*, d.name AS department_name, t.name AS theatre_name FROM cssd_locations l
                         LEFT JOIN departments d ON d.id = l.department_id LEFT JOIN ot_theatres t ON t.id = l.theatre_id
                         ORDER BY l.active DESC, l.kind, l.name""").fetchall()
    return render_template("cssd/master_locations.html", rows=rows, lid=lid, kinds=LOCATION_KINDS,
                           current=current or {"active": 1, "kind": "Procedure room"},
                           departments=db.execute("SELECT id, name FROM departments WHERE active = 1 ORDER BY name").fetchall(),
                           theatres=db.execute("SELECT id, name FROM ot_theatres WHERE active = 1 ORDER BY name").fetchall())


@bp.route("/checklists", methods=("GET", "POST"))
@requires("cssd_setup", "view")
def checklists():
    """Inspection and packing checklist items (every active item must be ticked)."""
    db = get_db()
    if request.method == "POST":
        require("cssd_setup", "edit")
        f = request.form
        if f.get("add"):
            stage, text = f.get("stage"), " ".join((f.get("text") or "").split())[:200]
            if stage not in CHECK_STAGES or not text:
                flash("Choose the stage and enter the checklist item.", "error")
                return redirect(url_for("cssdmaster.checklists"))
            iid = db.execute("INSERT INTO cssd_checklist_items (stage, text, sort) VALUES (?, ?, 99)", (stage, text)).lastrowid
            audit("create", "cssd_checklist_item", iid)
        else:
            active = {int(x) for x in f.getlist("active") if x.isdigit()}
            for r in db.execute("SELECT id FROM cssd_checklist_items").fetchall():
                db.execute("UPDATE cssd_checklist_items SET active = ? WHERE id = ?", (1 if r["id"] in active else 0, r["id"]))
            audit("update", "cssd_checklist_item", None)
        db.commit()
        flash("Checklists saved.", "success")
        return redirect(url_for("cssdmaster.checklists"))
    rows = db.execute("SELECT * FROM cssd_checklist_items ORDER BY stage, sort, id").fetchall()
    return render_template("cssd/master_checklists.html", rows=rows, stages=CHECK_STAGES)


@bp.route("/bins", methods=("GET", "POST"))
@bp.route("/bins/<int:bid>", methods=("GET", "POST"))
@requires("cssd_setup", "view")
def bins(bid=None):
    """Sterile store bins: rack / shelf / bin, scanned at put-away."""
    db = get_db()
    current = db.execute("SELECT * FROM cssd_bins WHERE id = ?", (bid,)).fetchone() if bid else None
    if bid and current is None:
        abort(404)
    if request.method == "POST":
        require("cssd_setup", "edit" if bid else "create")
        f = request.form
        d = {"code": "".join((f.get("code") or "").split()).upper()[:30],
             "rack": " ".join((f.get("rack") or "").split())[:40], "shelf": " ".join((f.get("shelf") or "").split())[:40] or None,
             "bin": " ".join((f.get("bin") or "").split())[:40] or None, "note": " ".join((f.get("note") or "").split())[:200] or None,
             "active": 1 if f.get("active") else 0}
        errors = []
        if not d["code"]:
            errors.append("Enter the bin code (printed on the bin label).")
        elif db.execute("SELECT 1 FROM cssd_bins WHERE code = ? AND id != ?", (d["code"], bid or -1)).fetchone():
            errors.append(f"A bin with code {d['code']} already exists.")
        if not d["rack"]:
            errors.append("Enter the rack.")
        if bid and not d["active"] and db.execute(
                "SELECT 1 FROM cssd_packs WHERE bin_id = ? AND status = 'Sterile'", (bid,)).fetchone():
            errors.append("Move the packs out of this bin before making it inactive.")
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**(dict(current) if current else {}), **d, "id": bid}
        else:
            if bid:
                db.execute(f"UPDATE cssd_bins SET {', '.join(k + ' = ?' for k in d)} WHERE id = ?", [*d.values(), bid])
                audit("update", "cssd_bin", bid)
            else:
                bid = db.execute(f"INSERT INTO cssd_bins ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                                 list(d.values())).lastrowid
                audit("create", "cssd_bin", bid)
            db.commit()
            flash(f"Bin {d['code']} saved.", "success")
            return redirect(url_for("cssdmaster.bins"))
    rows = db.execute("""SELECT b.*, (SELECT COUNT(*) FROM cssd_packs k WHERE k.bin_id = b.id AND k.status = 'Sterile') AS packs
                         FROM cssd_bins b ORDER BY b.active DESC, b.rack, b.shelf, b.bin, b.code""").fetchall()
    return render_template("cssd/master_bins.html", rows=rows, bid=bid, current=current or {"active": 1})
