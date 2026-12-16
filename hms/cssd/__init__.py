"""CSSD – central sterile services (phase 59): shared constants, seed data and helpers.

Saudi MOH GDIPC *Guidelines for Central Sterile Processing* (2021) and the CBAHI CSS chapter: every set copy is
tracked dirty → washed → packed (count checked by a second person) → sterilized in a monitored load (physical
parameters, chemical indicators, process challenge device, biological indicator daily and in every implant load) →
released by someone other than the operator (implant loads only after a negative BI) → sterile store → issued to a
department → used on a patient → back dirty. Every step is a `cssd_events` row; records are kept for traceability
and recall.
"""
from datetime import datetime, timedelta

from ..diagnostics import next_no

MACHINE_KINDS = ["Steam", "ETO", "Plasma", "Washer-disinfector", "Ultrasonic", "Sealer"]
STERILIZERS = ("Steam", "ETO", "Plasma")
WASHERS = ("Washer-disinfector", "Ultrasonic")
COPY_STATUSES = ["Dirty", "Washed", "Packed", "In load", "Quarantine", "Sterile", "Issued", "Retired"]
PACK_STATUSES = ["Packed", "In load", "Quarantine", "Sterile", "Failed", "Issued", "Used", "Expired", "Recalled",
                 "Returned unused"]
LOAD_STATUSES = ["Running", "Released", "Quarantine", "Failed", "Recalled"]
BI_RESULTS = ["Pending", "Negative", "Positive"]
LOCATION_KINDS = ["OT theatre", "OPD clinic", "Procedure room", "Ward", "ER", "Dental", "Other"]
MAPPED_CATEGORIES = ("Surgery", "OP Procedures", "Dental")   # services a set can be mapped to
# fixed event keys (shown translated; details go in the note)
EVENTS = ["Added to service", "Received dirty", "Washed", "Wash failed", "Inspected", "Packed", "Loaded", "Load failed",
          "Released sterile", "Early release", "Recalled", "Issued", "Used", "Returned unused", "Expired",
          "Put away", "Moved", "Reserved", "Reservation released", "Received at destination", "Returned to store",
          "Loaner received", "Loaner returned", "Non-conformance"]
PASS_FAIL = ["Pass", "Fail"]

# (name, shelf life days, item code, items per pack)
SEED_PACKAGING = [("Peel pouch", 180, "CSSD-POUCH", 1), ("Double wrap (SMS)", 30, "CSSD-WRAP", 2),
                  ("Rigid container", 180, "CSSD-FILTER", 1)]
# CSSD sub-store items (code, name, type, unit)
SEED_ITEMS = [("CSSD-POUCH", "Sterilization peel pouch 200 x 300 mm", "CSSD consumable", "Piece"),
              ("CSSD-WRAP", "SMS sterilization wrap 100 x 100 cm", "CSSD consumable", "Piece"),
              ("CSSD-FILTER", "Container filter (single use)", "CSSD consumable", "Piece"),
              ("CSSD-BI-STEAM", "Biological indicator, self-contained (steam)", "CSSD consumable", "Piece"),
              ("CSSD-BI-H2O2", "Biological indicator, self-contained (hydrogen peroxide plasma)", "CSSD consumable", "Piece")]
SEED_MACHINES = [("Steam Sterilizer 1", "Steam", "134 °C 4 min (wrapped)|134 °C 18 min (prion)|121 °C 20 min", "CSSD-BI-STEAM"),
                 ("Plasma Sterilizer 1", "Plasma", "Standard cycle|Advanced cycle", "CSSD-BI-H2O2"),
                 ("Washer-disinfector 1", "Washer-disinfector", "Instruments 90 °C 5 min", None),
                 ("Ultrasonic Cleaner 1", "Ultrasonic", "Standard 10 min", None),
                 ("Heat Sealer 1", "Sealer", None, None)]
# (code, name, packaging, implant, [(qty, item)])
SEED_SETS = [
    ("LAP-MAJ", "Major laparotomy set", "Double wrap (SMS)", 0,
     [(2, "Scalpel handle No. 4"), (2, "Mayo scissors"), (2, "Metzenbaum scissors"), (12, "Artery forceps"),
      (4, "Allis forceps"), (2, "Needle holder"), (2, "Toothed dissecting forceps"), (1, "Deaver retractor")]),
    ("MINOR", "Minor procedure set", "Peel pouch", 0,
     [(1, "Scalpel handle No. 3"), (1, "Iris scissors"), (2, "Mosquito forceps"), (1, "Needle holder"),
      (1, "Dissecting forceps")]),
    ("ORTHO-IMP", "Orthopaedic plating set (with implants)", "Rigid container", 1,
     [(1, "Drill guide"), (2, "Bone holding forceps"), (1, "Depth gauge"), (1, "Screwdriver"),
      (1, "Plate and screw caddy")]),
    ("DELIVERY", "Normal delivery set", "Double wrap (SMS)", 0,
     [(2, "Cord clamp forceps"), (1, "Episiotomy scissors"), (1, "Cord scissors"), (1, "Needle holder"),
      (1, "Sponge holding forceps")]),
]


CHECK_STAGES = ["Inspection", "Packing"]
INSPECTION_RESULTS = ["Complete", "Discrepancy"]
# MOH GDIPC / AAMI ST79 practice: inspection after cleaning, packing checks before sealing
SEED_CHECKLIST = [("Inspection", "Clean: no visible soil, blood or residue (magnifier on hinges and serrations)"),
                  ("Inspection", "Dry: no moisture in lumens or on instruments"),
                  ("Inspection", "Function tested: hinges move, jaws align, edges sharp, insulation intact"),
                  ("Packing", "Instruments open, unlocked and arranged as the set list"),
                  ("Packing", "Internal chemical indicator placed"),
                  ("Packing", "Packaging intact and suitable for the sterilization method"),
                  ("Packing", "Sealed or taped; label attached with set, packer and date")]


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def log(db, copy_id, event, pack_id=None, department_id=None, note=None, user_id=None):
    assert event in EVENTS, event
    db.execute("""INSERT INTO cssd_events (copy_id, pack_id, event, department_id, note, by_user)
                  VALUES (?, ?, ?, ?, ?, ?)""", (copy_id, pack_id, event, department_id, note, user_id))


def licence_problem(db, user_id, day=None):
    """Why this user can't release loads or close recalls (59d, CBAHI CSS: licensed sterilization staff), or None.
    Checked only when Personnel → Licences → *Licence required in the CSSD* is on."""
    from ..identity import current_licence, settings
    st = settings(db)
    if not (st["require_cssd_licence"] if "require_cssd_licence" in st.keys() else 0):
        return None
    day = str(day or now_str())[:10]
    lic = current_licence(db, user_id, day)
    if lic is None:
        return ("You have no practising licence recorded: CSSD loads are released and recalls closed by licensed "
                "sterilization staff (add the licence on your employee record).")
    if lic["valid_to"] and lic["valid_to"] < day:
        return f"Your licence ({lic['authority']} {lic['licence_no']}) expired on {lic['valid_to']}: record the renewal first."
    if lic["valid_from"] and lic["valid_from"] > day:
        return f"Your licence ({lic['authority']} {lic['licence_no']}) starts on {lic['valid_from']}."
    return None


def leave_store(db, pack_id):
    """A pack leaves the sterile store (issued, used, failed, recalled, expired, received back): no bin, no reservation."""
    db.execute("""UPDATE cssd_packs SET bin_id = NULL, reserved_ot_request_id = NULL, reserved_at = NULL,
                  reserved_by = NULL WHERE id = ?""", (pack_id,))


# a reservation lapses when its surgery is no longer coming: cancelled, completed, postponed, or started > 24 h ago
STALE_RESERVATION = """(k.status != 'Sterile' OR r.status IN ('Cancelled', 'Completed', 'Postponed')
                         OR r.scheduled_start IS NULL OR r.scheduled_start < datetime('now', 'localtime', '-1 day'))"""


def release_stale_reservations(db, user_id=None):
    """Free packs reserved for surgeries that are no longer coming (run when the store pages load)."""
    rows = db.execute(f"""SELECT k.id, k.copy_id, r.request_no FROM cssd_packs k
                          JOIN ot_requests r ON r.id = k.reserved_ot_request_id WHERE {STALE_RESERVATION}""").fetchall()
    for k in rows:
        db.execute("UPDATE cssd_packs SET reserved_ot_request_id = NULL, reserved_at = NULL, reserved_by = NULL WHERE id = ?",
                   (k["id"],))
        log(db, k["copy_id"], "Reservation released", k["id"], note=f"{k['request_no']} · lapsed", user_id=user_id)
    if rows:
        db.commit()
    return len(rows)


def set_copy(db, copy_id, status, pack_id=False):
    if pack_id is False:
        db.execute("UPDATE cssd_copies SET status = ?, updated_at = ? WHERE id = ?", (status, now_str(), copy_id))
    else:
        db.execute("UPDATE cssd_copies SET status = ?, pack_id = ?, updated_at = ? WHERE id = ?",
                   (status, pack_id, now_str(), copy_id))


def add_copies(db, set_row, n):
    """Create n more physical copies of a set (barcode = set code + '-' + two-digit number)."""
    have = db.execute("SELECT COUNT(*) FROM cssd_copies WHERE set_id = ?", (set_row["id"],)).fetchone()[0]
    for k in range(have + 1, have + n + 1):
        cid = db.execute("INSERT INTO cssd_copies (barcode, set_id, status, updated_at) VALUES (?, ?, 'Dirty', ?)",
                         (f"{set_row['code']}-{k:02d}", set_row["id"], now_str())).lastrowid
        log(db, cid, "Added to service")


def pack_expiry(released_at, packaging_row):
    days = packaging_row["shelf_life_days"] if packaging_row else 30
    return (datetime.strptime(released_at[:19], "%Y-%m-%d %H:%M:%S") + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def next_pack_no(db):
    return next_no(db, "cssd_packs", "pack_no", "PK")


def next_load_no(db):
    return next_no(db, "cssd_loads", "load_no", "LD")


def cssd_stores(db):
    return db.execute("SELECT * FROM inv_stores WHERE is_cssd = 1 AND active = 1 ORDER BY name").fetchall()


def take_stock(db, store_id, item_id, qty, kind, ref_no, ref_id, back):
    """Take qty of an item from the CSSD sub-store, first expiry first; refused when there is not enough."""
    from ..errors import RuleError
    from ..inventory import issue_fefo
    if not item_id or not qty:
        return
    if issue_fefo(db, store_id, item_id, qty, kind, ref_no, ref_id) is None:
        item = db.execute("SELECT brand_name FROM drug_items WHERE id = ?", (item_id,)).fetchone()
        store = db.execute("SELECT name FROM inv_stores WHERE id = ?", (store_id,)).fetchone()
        raise RuleError(f"Not enough {item['brand_name'] if item else 'stock'} in {store['name'] if store else 'the CSSD store'}. "
                        "Request it from the main store first.", back=back)


def seed_store(db):
    """The CSSD sub-store (supplied by the General Main Store) and its starter items, once."""
    if db.execute("SELECT 1 FROM inv_stores WHERE is_cssd = 1").fetchone() is None:
        main = db.execute("SELECT id FROM inv_stores WHERE name = 'General Main Store'").fetchone()
        if main is not None and not db.execute("SELECT 1 FROM inv_stores WHERE name = 'CSSD Sub-Store'").fetchone():
            db.execute("""INSERT INTO inv_stores (name, code, store_type, main_store_id, is_cssd)
                          VALUES ('CSSD Sub-Store', 'CSSD', 'Sub', ?, 1)""", (main["id"],))
    ids = {}
    for code, name, kind, uom in SEED_ITEMS:
        r = db.execute("SELECT id FROM drug_items WHERE code = ?", (code,)).fetchone()
        ids[code] = r["id"] if r else db.execute(
            """INSERT INTO drug_items (code, brand_name, item_type, uom, pack, price, track_expiry, active)
               VALUES (?, ?, ?, ?, 'Each', 0, 1, 1)""", (code, name, kind, uom)).lastrowid
    return ids


def seed_locations(db):
    """Locations from the OT theatres, clinics, nursing stations and the ER, once (then kept in CSSD Setup)."""
    if db.execute("SELECT 1 FROM cssd_locations LIMIT 1").fetchone() is not None:
        return
    rows = [(f"OT – {t['name']}", "OT theatre", None, t["id"], None, None)
            for t in db.execute("SELECT id, name FROM ot_theatres WHERE active = 1 ORDER BY name")]
    rows += [(f"OPD – {c['name']}", "OPD clinic", c["department_id"], None, c["id"], None)
             for c in db.execute("SELECT id, name, department_id FROM clinics WHERE active = 1 ORDER BY name")]
    rows += [(f"Ward – {w['name']}", "Ward", None, None, None, w["id"])
             for w in db.execute("SELECT id, name FROM ip_stations WHERE active = 1 ORDER BY name")]
    rows += [("Emergency Department", "ER", None, None, None, None), ("Procedure Room 1", "Procedure room", None, None, None, None)]
    seen = set()
    for name, kind, dept, theatre, clinic, station in rows:
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        db.execute("""INSERT INTO cssd_locations (name, kind, department_id, theatre_id, clinic_id, station_id)
                      VALUES (?, ?, ?, ?, ?, ?)""", (name[:80], kind, dept, theatre, clinic, station))


def current_version(db, set_id):
    return db.execute("SELECT * FROM cssd_set_versions WHERE set_id = ? ORDER BY version_no DESC LIMIT 1",
                      (set_id,)).fetchone()


def set_items(db, set_id):
    return [{"name": r["name"], "qty": r["qty"], "item_id": r["item_id"]} for r in db.execute(
        "SELECT * FROM cssd_set_items WHERE set_id = ? ORDER BY sort, id", (set_id,))]


def save_version(db, set_id, user_id=None, note=None):
    """A new composition version when the set's instruments differ from its current version (kept forever)."""
    import json
    items = set_items(db, set_id)
    cur = current_version(db, set_id)
    if cur is not None and json.loads(cur["items_json"]) == items:
        return cur["id"]
    return db.execute("""INSERT INTO cssd_set_versions (set_id, version_no, items_json, note, created_by)
                         VALUES (?, ?, ?, ?, ?)""",
                      (set_id, (cur["version_no"] + 1) if cur else 1, json.dumps(items), note, user_id)).lastrowid


def checklist(db, stage):
    return db.execute("SELECT * FROM cssd_checklist_items WHERE stage = ? AND active = 1 ORDER BY sort, id", (stage,)).fetchall()


def next_receipt_no(db):
    return next_no(db, "cssd_receipts", "receipt_no", "CSR")


def seed(db):
    """Starter data (when empty) and version 1 of every set without a version."""
    if db.execute("SELECT 1 FROM cssd_checklist_items LIMIT 1").fetchone() is None:
        for n, (stage, text) in enumerate(SEED_CHECKLIST):
            db.execute("INSERT INTO cssd_checklist_items (stage, text, sort) VALUES (?, ?, ?)", (stage, text, n))
    if db.execute("SELECT 1 FROM cssd_bins LIMIT 1").fetchone() is None:  # starter rack (59c-1), edited in CSSD Setup
        for rack, shelf, b in [("R1", "S1", "B1"), ("R1", "S1", "B2"), ("R1", "S2", "B1"), ("R1", "S2", "B2")]:
            db.execute("INSERT INTO cssd_bins (code, rack, shelf, bin) VALUES (?, ?, ?, ?)",
                       (f"{rack}-{shelf}-{b}", f"Rack {rack[1:]}", f"Shelf {shelf[1:]}", f"Bin {b[1:]}"))
    _seed(db)
    for r in db.execute("""SELECT id FROM cssd_sets s WHERE NOT EXISTS
                           (SELECT 1 FROM cssd_set_versions v WHERE v.set_id = s.id)""").fetchall():
        save_version(db, r["id"], note="Initial composition")
    db.commit()


def _seed(db):
    """Starter packaging, machines and sets (two copies each) when CSSD Setup is empty."""
    seed_locations(db)
    if db.execute("SELECT 1 FROM cssd_packaging LIMIT 1").fetchone() is not None:
        db.commit()
        return
    items = seed_store(db)
    pk = {}
    for name, days, code, qty in SEED_PACKAGING:
        pk[name] = db.execute("INSERT INTO cssd_packaging (name, shelf_life_days, item_id, item_qty) VALUES (?, ?, ?, ?)",
                              (name, days, items.get(code), qty)).lastrowid
    for name, kind, programs, bi in SEED_MACHINES:
        db.execute("INSERT INTO cssd_machines (name, kind, programs, bi_item_id) VALUES (?, ?, ?, ?)",
                   (name, kind, programs, items.get(bi) if bi else None))
    for code, name, pack, implant, items in SEED_SETS:
        sid = db.execute("INSERT INTO cssd_sets (code, name, packaging_id, implant) VALUES (?, ?, ?, ?)",
                         (code, name, pk[pack], implant)).lastrowid
        for n, (qty, item) in enumerate(items):
            db.execute("INSERT INTO cssd_set_items (set_id, name, qty, sort) VALUES (?, ?, ?, ?)", (sid, item, qty, n))
        add_copies(db, db.execute("SELECT * FROM cssd_sets WHERE id = ?", (sid,)).fetchone(), 2)
    db.commit()
