"""Housekeeping, laundry and facilities (HK-1 … HK-4), beside Bed Cleaning (ipd/housekeeping.py).

HK-1 cleaning schedules: areas with a risk level (High / Moderate / Low – GDIPC / CDC environmental cleaning) and
cleans per day; the day's rounds are made when the board loads; a High-risk round needs every checklist item; a
supervisor (not the cleaner) inspects – below the pass score a re-clean round is added.
HK-2 linen: par levels per area, purchases and issues from the laundry, soiled linen received as batches (infectious
linen apart, thermal disinfection 65 °C ≥ 10 min or 71 °C ≥ 3 min), clean / rejected pieces back.
HK-3 healthcare waste (GCC Unified Law, Royal Decree M/53): bags by category and colour, hazardous bags sealed and
labelled, stored ≤ 24 h, handed over on a manifest to a transporter licensed by MWAN (licence valid), closed with
the treatment certificate.
HK-4 facility rounds: monitoring points on Facility assets (HVAC, medical gases, power …); an out-of-range reading
opens a corrective work order through the asset work-order engine (assets_pm.create_wo); generator load tests
(NFPA 110 / CBAHI FMS: monthly, ≥ 30 min, ≥ 30 % load, transfer ≤ 10 s). Facility tickets: Service Desk team Facilities.
"""
import json
import os
import secrets
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .diagnostics import next_no
from .modules import requires

bp = Blueprint("fac", __name__, url_prefix="/facilities")

RISKS = ("High", "Moderate", "Low")
RISK_CLEANS = {"High": 3, "Moderate": 2, "Low": 1}
CLEAN_CHECKLIST = ("High-touch surfaces disinfected", "Floor cleaned", "Waste bins emptied and relined",
                   "Hand hygiene products refilled", "Sinks and washrooms cleaned")
INSPECT_ITEMS = CLEAN_CHECKLIST + ("No visible dust or stains", "Correct dilution / product used")
LINEN_CATEGORIES = ("Bed linen", "Patient wear", "Theatre linen", "Towels", "Blankets", "Other")
WASTE_CATEGORIES = {   # category → container colour (GCC Unified Law)
    "General": "Black", "Infectious": "Yellow", "Sharps": "Yellow sharps container", "Pathological (human tissue)": "Red",
    "Pharmaceutical": "Brown", "Chemical": "Yellow (in original packaging)", "Cytotoxic": "Purple", "Radioactive": "Lead container"}
HAZARDOUS = tuple(c for c in WASTE_CATEGORIES if c not in ("General", "Radioactive"))
FAC_SYSTEMS = ("HVAC", "Medical gases", "Electrical power", "Generator", "Water", "Fire safety", "Lifts", "Plumbing")
FREQUENCIES = {"Daily": 1, "Weekly": 7, "Monthly": 30}
FILE_KINDS = {"pdf", "jpg", "jpeg", "png", "webp"}
GEN_MIN_MINUTES, GEN_MIN_LOAD, GEN_MAX_TRANSFER = 30, 30, 10


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _text(form, name, limit):
    return " ".join((form.get(name) or "").split())[:limit]


def settings(db):
    r = db.execute("SELECT * FROM fac_settings WHERE id = 1").fetchone()
    return r or {"waste_storage_hours": 24, "inspection_pass_pct": 85, "weight_tolerance_pct": 5}


def seed_facilities(db):
    """Rules row; starter cleaning areas from the nursing stations, theatres and clinics when none exist."""
    db.execute("INSERT OR IGNORE INTO fac_settings (id) VALUES (1)")
    if db.execute("SELECT 1 FROM hk_areas").fetchone():
        return
    rows = [(r["name"], "Ward", "Moderate") for r in db.execute("SELECT name FROM ip_stations")]
    rows += [(r["name"], "Operating theatre", "High") for r in db.execute("SELECT name FROM ot_theatres")]
    rows += [(r["name"], "Clinic", "Low") for r in db.execute("SELECT name FROM clinics")]
    rows += [("Emergency Department", "Emergency", "High"), ("Main lobby", "Public area", "Low")]
    seen = set()
    for name, kind, risk in rows:
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        db.execute("INSERT OR IGNORE INTO hk_areas (name, kind, risk, cleans_per_day) VALUES (?, ?, ?, ?)",
                   (name, kind, risk, RISK_CLEANS[risk]))


def _areas(db, active_only=True):
    return db.execute(f"SELECT * FROM hk_areas {'WHERE active = 1' if active_only else ''} ORDER BY risk = 'High' DESC, name").fetchall()


# ---------------- HK-1 cleaning ----------------

def ensure_tasks(db, day):
    """The day's routine rounds of every active area (made once; a re-clean adds rounds after them)."""
    for a in _areas(db):
        for n in range(1, a["cleans_per_day"] + 1):
            db.execute("INSERT OR IGNORE INTO hk_tasks (area_id, day, round) VALUES (?, ?, ?)", (a["id"], day, n))


def task_state(t, today):
    """Pending rounds of a past day show as Missed (computed)."""
    if t["status"] == "Pending" and t["day"] < today:
        return "Missed"
    return t["status"]


@bp.route("/cleaning")
@requires("hk_cleaning", "view")
def cleaning():
    db = get_db()
    day = request.args.get("day") or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    if day >= date.today().isoformat():
        ensure_tasks(db, day)
        db.commit()
    rows = db.execute("""SELECT t.*, a.name AS area, a.risk, u.full_name AS done_name,
                                (SELECT i.result FROM hk_inspections i WHERE i.task_id = t.id ORDER BY i.id DESC LIMIT 1) AS inspection
                         FROM hk_tasks t JOIN hk_areas a ON a.id = t.area_id LEFT JOIN users u ON u.id = t.done_by WHERE t.day = ?
                         ORDER BY a.risk = 'High' DESC, a.name, t.round""", (day,)).fetchall()
    today = date.today().isoformat()
    items = [{"t": r, "state": task_state(r, today)} for r in rows]
    done = sum(1 for x in items if x["state"] == "Done")
    return render_template("facilities/cleaning.html", items=items, day=day, done=done, checklist=CLEAN_CHECKLIST,
                           inspect_items=INSPECT_ITEMS, areas=_areas(db, False), risks=RISKS)


def _task(db, tid):
    t = db.execute("SELECT t.*, a.risk, a.name AS area FROM hk_tasks t JOIN hk_areas a ON a.id = t.area_id WHERE t.id = ?", (tid,)).fetchone()
    if t is None:
        abort(404)
    return t


@bp.route("/cleaning/task/<int:tid>/done", methods=("POST",))
@requires("hk_cleaning", "create")
def task_done(tid):
    db = get_db()
    t = _task(db, tid)
    ticked = [c for c in CLEAN_CHECKLIST if request.form.get(f"c_{CLEAN_CHECKLIST.index(c)}")]
    if t["status"] != "Pending":
        flash("This round is already recorded.", "error")
    elif t["day"] > date.today().isoformat():
        flash("A round can't be recorded before its day.", "error")
    elif t["risk"] == "High" and len(ticked) < len(CLEAN_CHECKLIST):
        flash("A high-risk area needs every checklist item ticked.", "error")
    else:
        db.execute("UPDATE hk_tasks SET status = 'Done', done_by = ?, done_at = ?, checklist_json = ?, note = ? WHERE id = ?",
                   (g.user["id"], _now(), json.dumps(ticked), _text(request.form, "note", 300) or None, tid))
        audit("done", "hk_task", tid, f"{t['area']} round {t['round']}")
        db.commit()
        flash("Cleaning round recorded.", "success")
    return redirect(url_for("fac.cleaning", day=t["day"]))


@bp.route("/cleaning/task/<int:tid>/missed", methods=("POST",))
@requires("hk_cleaning", "edit")
def task_missed(tid):
    db = get_db()
    t = _task(db, tid)
    reason = _text(request.form, "reason", 300)
    if t["status"] != "Pending" or not reason:
        flash("Give the reason the round was missed.", "error")
    else:
        db.execute("UPDATE hk_tasks SET status = 'Missed', missed_reason = ? WHERE id = ?", (reason, tid))
        audit("missed", "hk_task", tid, reason)
        db.commit()
        flash("Round marked as missed.", "success")
    return redirect(url_for("fac.cleaning", day=t["day"]))


@bp.route("/cleaning/task/<int:tid>/inspect", methods=("POST",))
@requires("hk_cleaning", "approve")
def task_inspect(tid):
    db = get_db()
    t = _task(db, tid)
    if t["status"] != "Done":
        flash("Only a recorded round can be inspected.", "error")
        return redirect(url_for("fac.cleaning", day=t["day"]))
    if t["done_by"] == g.user["id"]:
        flash("The inspection must be done by someone other than the cleaner.", "error")
        return redirect(url_for("fac.cleaning", day=t["day"]))
    passed = [i for i in INSPECT_ITEMS if request.form.get(f"i_{INSPECT_ITEMS.index(i)}")]
    score = round(len(passed) * 100 / len(INSPECT_ITEMS), 1)
    result = "Pass" if score >= settings(db)["inspection_pass_pct"] else "Fail"
    reclean = None
    if result == "Fail":
        nxt = db.execute("SELECT COALESCE(MAX(round), 0) + 1 FROM hk_tasks WHERE area_id = ? AND day = ?", (t["area_id"], t["day"])).fetchone()[0]
        reclean = db.execute("INSERT INTO hk_tasks (area_id, day, round, kind) VALUES (?, ?, ?, 'Re-clean')",
                             (t["area_id"], t["day"], nxt)).lastrowid
    iid = db.execute("""INSERT INTO hk_inspections (task_id, inspector_id, items_json, score, result, note, reclean_task_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""", (tid, g.user["id"], json.dumps(passed), score, result,
                                                         _text(request.form, "note", 300) or None, reclean)).lastrowid
    audit("inspect", "hk_task", tid, f"{score}% {result}")
    db.commit()
    if reclean:
        flash(f"Inspection failed ({score}%): a re-clean round was added.", "warning")
    else:
        flash(f"Inspection passed ({score}%).", "success")
    return redirect(url_for("fac.cleaning", day=t["day"]))


@bp.route("/areas", methods=("POST",))
@requires("hk_cleaning", "edit")
def area_save():
    db = get_db()
    f = request.form
    aid = f.get("area_id", type=int)
    name, risk = _text(f, "name", 120), f.get("risk")
    per_day = f.get("cleans_per_day", type=int) or (RISK_CLEANS.get(risk) or 1)
    if not name or risk not in RISKS or not 1 <= per_day <= 12:
        flash("Enter the area name, its risk and 1 to 12 cleans a day.", "error")
        return redirect(url_for("fac.cleaning"))
    if db.execute("SELECT 1 FROM hk_areas WHERE name = ? AND id != ?", (name, aid or 0)).fetchone():
        flash("An area with that name already exists.", "error")
        return redirect(url_for("fac.cleaning"))
    if aid:
        db.execute("UPDATE hk_areas SET name = ?, kind = ?, risk = ?, cleans_per_day = ?, active = ? WHERE id = ?",
                   (name, _text(f, "kind", 60) or None, risk, per_day, 1 if f.get("active") else 0, aid))
    else:
        aid = db.execute("INSERT INTO hk_areas (name, kind, risk, cleans_per_day) VALUES (?, ?, ?, ?)",
                         (name, _text(f, "kind", 60) or None, risk, per_day)).lastrowid
    audit("save", "hk_area", aid, f"{name} {risk} {per_day}/day")
    db.commit()
    flash("Area saved.", "success")
    return redirect(url_for("fac.cleaning"))


# ---------------- HK-2 linen ----------------

def laundry_stock(db):
    """Clean pieces in the laundry per item: purchases + cleaned − issued − condemned."""
    out = {}
    for r in db.execute("""SELECT i.id, i.name,
                                  COALESCE((SELECT SUM(qty) FROM linen_moves m WHERE m.item_id = i.id AND m.kind = 'Purchase'), 0)
                                + COALESCE((SELECT SUM(clean_qty) FROM linen_batch_lines l WHERE l.item_id = i.id), 0)
                                - COALESCE((SELECT SUM(qty) FROM linen_moves m WHERE m.item_id = i.id AND m.kind IN ('Issue', 'Condemn')), 0) AS qty
                           FROM linen_items i WHERE i.active = 1 ORDER BY i.name"""):
        out[r["id"]] = r["qty"]
    return out


def area_holdings(db, area_id):
    """Pieces in an area per item: issued − sent to the laundry soiled."""
    out = {}
    for r in db.execute("""SELECT i.id,
                                  COALESCE((SELECT SUM(qty) FROM linen_moves m WHERE m.item_id = i.id AND m.kind = 'Issue' AND m.area_id = ?), 0)
                                - COALESCE((SELECT SUM(l.soiled_qty) FROM linen_batch_lines l JOIN linen_batches b ON b.id = l.batch_id
                                            WHERE l.item_id = i.id AND b.area_id = ?), 0) AS qty
                           FROM linen_items i""", (area_id, area_id)):
        out[r["id"]] = r["qty"]
    return out


def par_shortfalls(db):
    out = []
    for p in db.execute("""SELECT p.*, a.name AS area, i.name AS item FROM linen_par p JOIN hk_areas a ON a.id = p.area_id
                           JOIN linen_items i ON i.id = p.item_id WHERE p.qty > 0 AND a.active = 1 AND i.active = 1"""):
        held = area_holdings(db, p["area_id"]).get(p["item_id"], 0)
        if held < p["qty"]:
            out.append({"area": p["area"], "item": p["item"], "area_id": p["area_id"], "item_id": p["item_id"],
                        "par": p["qty"], "held": held, "short": p["qty"] - held})
    return out


@bp.route("/linen")
@requires("hk_linen", "view")
def linen():
    db = get_db()
    items = db.execute("SELECT * FROM linen_items ORDER BY active DESC, name").fetchall()
    batches = db.execute("""SELECT b.*, a.name AS area, (SELECT SUM(soiled_qty) FROM linen_batch_lines l WHERE l.batch_id = b.id) AS pieces
                            FROM linen_batches b JOIN hk_areas a ON a.id = b.area_id ORDER BY b.status = 'Received' DESC, b.id DESC LIMIT 100""").fetchall()
    return render_template("facilities/linen.html", items=items, stock=laundry_stock(db), shortfalls=par_shortfalls(db),
                           batches=batches, areas=_areas(db), categories=LINEN_CATEGORIES)


@bp.route("/linen/items", methods=("POST",))
@requires("hk_linen", "edit")
def linen_item_save():
    db = get_db()
    name, cat = _text(request.form, "name", 80), request.form.get("category")
    if not name or cat not in LINEN_CATEGORIES:
        flash("Enter the item name and category.", "error")
    elif db.execute("SELECT 1 FROM linen_items WHERE name = ?", (name,)).fetchone():
        flash("That linen item already exists.", "error")
    else:
        iid = db.execute("INSERT INTO linen_items (name, category) VALUES (?, ?)", (name, cat)).lastrowid
        audit("create", "linen_item", iid, name)
        db.commit()
        flash("Linen item added.", "success")
    return redirect(url_for("fac.linen"))


@bp.route("/linen/par", methods=("POST",))
@requires("hk_linen", "edit")
def linen_par_save():
    db = get_db()
    aid, iid, qty = request.form.get("area_id", type=int), request.form.get("item_id", type=int), request.form.get("qty", type=int)
    if not aid or not iid or qty is None or qty < 0:
        flash("Choose the area and item and enter the par level.", "error")
    else:
        db.execute("INSERT INTO linen_par (area_id, item_id, qty) VALUES (?, ?, ?) ON CONFLICT (area_id, item_id) DO UPDATE SET qty = excluded.qty",
                   (aid, iid, qty))
        audit("par", "linen_item", iid, f"area {aid}: {qty}")
        db.commit()
        flash("Par level saved.", "success")
    return redirect(url_for("fac.linen"))


@bp.route("/linen/move", methods=("POST",))
@requires("hk_linen", "create")
def linen_move():
    db = get_db()
    f = request.form
    kind, iid, qty = f.get("kind"), f.get("item_id", type=int), f.get("qty", type=int)
    aid = f.get("area_id", type=int)
    problems = []
    if kind not in ("Purchase", "Issue", "Condemn"):
        problems.append("Choose the movement.")
    if not iid or not qty or qty <= 0:
        problems.append("Choose the item and a quantity above zero.")
    if kind == "Issue" and not aid:
        problems.append("Choose the area the linen goes to.")
    if kind == "Condemn" and not _text(f, "reason", 200):
        problems.append("Give the reason the linen is condemned.")
    if not problems and kind in ("Issue", "Condemn") and laundry_stock(db).get(iid, 0) < qty:
        problems.append(f"Only {laundry_stock(db).get(iid, 0)} clean pieces are in the laundry.")
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fac.linen"))
    mid = db.execute("INSERT INTO linen_moves (kind, area_id, item_id, qty, reason, by_user) VALUES (?, ?, ?, ?, ?, ?)",
                     (kind, aid if kind == "Issue" else None, iid, qty, _text(f, "reason", 200) or None, g.user["id"])).lastrowid
    audit(kind.lower(), "linen_move", mid, f"{qty}")
    db.commit()
    flash("Linen movement recorded.", "success")
    return redirect(url_for("fac.linen"))


@bp.route("/linen/batch", methods=("POST",))
@requires("hk_linen", "create")
def linen_batch_new():
    """Soiled linen received at the laundry from an area (infectious linen in its own batch)."""
    db = get_db()
    f = request.form
    aid = f.get("area_id", type=int)
    lines = [(iid, f.get(f"q_{iid}", type=int)) for iid in [r["id"] for r in db.execute("SELECT id FROM linen_items WHERE active = 1")]]
    lines = [(i, q) for i, q in lines if q and q > 0]
    if not aid or not lines:
        flash("Choose the area and enter the soiled pieces received.", "error")
        return redirect(url_for("fac.linen"))
    held = area_holdings(db, aid)
    over = [db.execute("SELECT name FROM linen_items WHERE id = ?", (i,)).fetchone()[0] for i, q in lines if q > held.get(i, 0)]
    if over and not f.get("confirm_over"):
        flash("More pieces than the area holds: " + ", ".join(over) + ". Tick 'count checked' to receive them anyway.", "error")
        return redirect(url_for("fac.linen"))
    bid = db.execute("INSERT INTO linen_batches (batch_no, area_id, infectious, received_by) VALUES (?, ?, ?, ?)",
                     (next_no(db, "linen_batches", "batch_no", "LB"), aid, 1 if f.get("infectious") else 0, g.user["id"])).lastrowid
    for i, q in lines:
        db.execute("INSERT INTO linen_batch_lines (batch_id, item_id, soiled_qty) VALUES (?, ?, ?)", (bid, i, q))
    audit("receive", "linen_batch", bid, f"{sum(q for _i, q in lines)} pieces")
    db.commit()
    flash("Soiled linen received.", "success")
    return redirect(url_for("fac.linen"))


def thermal_ok(temp, minutes):
    """Thermal disinfection: 65 °C for at least 10 minutes or 71 °C for at least 3 minutes."""
    return temp is not None and minutes is not None and ((temp >= 71 and minutes >= 3) or (temp >= 65 and minutes >= 10))


@bp.route("/linen/batch/<int:bid>/clean", methods=("POST",))
@requires("hk_linen", "edit")
def linen_batch_clean(bid):
    db = get_db()
    b = db.execute("SELECT * FROM linen_batches WHERE id = ?", (bid,)).fetchone()
    if b is None:
        abort(404)
    f = request.form
    try:
        temp = f.get("temp_c", type=finite_float)
    except ValueError:
        temp = None
    minutes = f.get("minutes", type=int)
    lines = db.execute("SELECT * FROM linen_batch_lines WHERE batch_id = ?", (bid,)).fetchall()
    problems = []
    if b["status"] != "Received":
        problems.append("This batch is already processed.")
    if not thermal_ok(temp, minutes):
        problems.append("Thermal disinfection not reached: 65 °C for 10 minutes or 71 °C for 3 minutes.")
    vals = {}
    for ln in lines:
        c, r = f.get(f"c_{ln['id']}", type=int), f.get(f"r_{ln['id']}", type=int) or 0
        if c is None or c < 0 or r < 0 or c + r != ln["soiled_qty"]:
            problems.append("Clean and rejected pieces must add up to the pieces received for every item.")
            break
        vals[ln["id"]] = (c, r)
    if any(r for _c, r in vals.values()) and not _text(f, "note", 300):
        problems.append("Say why pieces were rejected.")
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fac.linen"))
    for ln in lines:
        c, r = vals[ln["id"]]
        db.execute("UPDATE linen_batch_lines SET clean_qty = ?, rejected_qty = ? WHERE id = ?", (c, r, ln["id"]))
    db.execute("UPDATE linen_batches SET status = 'Clean', temp_c = ?, minutes = ?, cleaned_by = ?, cleaned_at = ?, note = ? WHERE id = ?",
               (temp, minutes, g.user["id"], _now(), _text(f, "note", 300) or None, bid))
    audit("clean", "linen_batch", bid, f"{temp} °C {minutes} min")
    db.commit()
    flash("Batch processed: clean pieces are back in the laundry stock.", "success")
    return redirect(url_for("fac.linen"))


# ---------------- HK-3 waste ----------------

def overdue_bags(db):
    """Hazardous bags still on site past the storage limit (GCC: 24 hours)."""
    hours = int(settings(db)["waste_storage_hours"])
    marks = ",".join("?" for _ in HAZARDOUS)
    return db.execute(f"""SELECT w.*, a.name AS area FROM waste_bags w JOIN hk_areas a ON a.id = w.area_id
                          WHERE w.manifest_id IS NULL AND w.category IN ({marks})
                          AND w.collected_at <= datetime('now', 'localtime', '-{hours} hours') ORDER BY w.collected_at""",
                      HAZARDOUS).fetchall()


def contractor_problem(c, day):
    if c is None or not c["active"]:
        return "Choose an active licensed transporter."
    if c["licence_valid_to"] < day:
        return f"The transporter's MWAN licence expired on {c['licence_valid_to']}."
    return None


@bp.route("/waste")
@requires("hk_waste", "view")
def waste():
    db = get_db()
    on_site = db.execute("""SELECT w.*, a.name AS area, u.full_name AS by_name FROM waste_bags w JOIN hk_areas a ON a.id = w.area_id
                            LEFT JOIN users u ON u.id = w.collected_by WHERE w.manifest_id IS NULL ORDER BY w.collected_at""").fetchall()
    manifests = db.execute("""SELECT m.*, c.name AS contractor FROM waste_manifests m JOIN waste_contractors c ON c.id = m.contractor_id
                              ORDER BY m.status = 'Handed over' DESC, m.id DESC LIMIT 100""").fetchall()
    contractors = db.execute("SELECT * FROM waste_contractors ORDER BY active DESC, name").fetchall()
    totals = db.execute("""SELECT category, ROUND(SUM(weight_kg), 2) AS kg, COUNT(*) AS bags FROM waste_bags
                           WHERE date(collected_at) >= date('now', 'localtime', '-30 days') GROUP BY category ORDER BY kg DESC""").fetchall()
    return render_template("facilities/waste.html", on_site=on_site, overdue={b["id"] for b in overdue_bags(db)}, manifests=manifests,
                           contractors=contractors, totals=totals, areas=_areas(db), categories=WASTE_CATEGORIES,
                           hazardous=HAZARDOUS, st=settings(db), today=date.today().isoformat())


@bp.route("/waste/bag", methods=("POST",))
@requires("hk_waste", "create")
def waste_bag():
    db = get_db()
    f = request.form
    cat, aid = f.get("category"), f.get("area_id", type=int)
    try:
        kg = f.get("weight_kg", type=finite_float)
    except ValueError:
        kg = None
    problems = []
    if cat not in WASTE_CATEGORIES or not aid:
        problems.append("Choose the area and the waste category.")
    if not kg or kg <= 0:
        problems.append("Enter the weight in kg.")
    if cat in HAZARDOUS and not f.get("sealed_labelled"):
        problems.append("Hazardous waste must be sealed and labelled in the producing area before collection.")
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fac.waste"))
    wid = db.execute("""INSERT INTO waste_bags (bag_no, area_id, category, weight_kg, sealed_labelled, collected_by, note)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (next_no(db, "waste_bags", "bag_no", "WB"), aid, cat, round(kg, 2), 1 if f.get("sealed_labelled") else 0,
                      g.user["id"], _text(f, "note", 200) or None)).lastrowid
    audit("collect", "waste_bag", wid, f"{cat} {kg} kg")
    db.commit()
    flash("Waste collection recorded.", "success")
    return redirect(url_for("fac.waste"))


@bp.route("/waste/contractors", methods=("POST",))
@requires("hk_waste", "edit")
def waste_contractor_save():
    db = get_db()
    f = request.form
    name, lic, valid = _text(f, "name", 120), _text(f, "licence_no", 60), (f.get("licence_valid_to") or "").strip()
    try:
        date.fromisoformat(valid)
    except ValueError:
        valid = ""
    if not name or not lic or not valid:
        flash("Enter the transporter, its MWAN licence number and the date it is valid until.", "error")
    else:
        cid = db.execute("INSERT INTO waste_contractors (name, licence_no, licence_valid_to, phone) VALUES (?, ?, ?, ?)",
                         (name, lic, valid, _text(f, "phone", 20) or None)).lastrowid
        audit("create", "waste_contractor", cid, f"{name} {lic}")
        db.commit()
        flash("Transporter saved.", "success")
    return redirect(url_for("fac.waste"))


@bp.route("/waste/manifest", methods=("POST",))
@requires("hk_waste", "edit")
def waste_manifest():
    """Hand the ticked hazardous bags to a licensed transporter on a manifest signed by both sides."""
    db = get_db()
    f = request.form
    c = db.execute("SELECT * FROM waste_contractors WHERE id = ?", (f.get("contractor_id", type=int),)).fetchone()
    ids = [int(x) for x in f.getlist("bag") if x.isdigit()]
    bags = [db.execute("SELECT * FROM waste_bags WHERE id = ? AND manifest_id IS NULL", (i,)).fetchone() for i in ids]
    bags = [b for b in bags if b]
    problems = []
    cp = contractor_problem(c, date.today().isoformat())
    if cp:
        problems.append(cp)
    if not bags:
        problems.append("Tick the bags handed over.")
    if any(b["category"] not in HAZARDOUS for b in bags):
        problems.append("General waste goes with the municipal collection, not on a hazardous waste manifest.")
    if not _text(f, "vehicle_no", 20) or not _text(f, "driver_name", 100):
        problems.append("Enter the vehicle number and the driver who signs for the waste.")
    if not f.get("transporter_signed"):
        problems.append("The transporter must sign the transport document.")
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fac.waste"))
    total = round(sum(b["weight_kg"] for b in bags), 2)
    mid = db.execute("""INSERT INTO waste_manifests (manifest_no, contractor_id, vehicle_no, driver_name, handed_by, total_kg)
                        VALUES (?, ?, ?, ?, ?, ?)""", (next_no(db, "waste_manifests", "manifest_no", "WM"), c["id"],
                                                     _text(f, "vehicle_no", 20), _text(f, "driver_name", 100), g.user["id"], total)).lastrowid
    db.execute(f"UPDATE waste_bags SET manifest_id = ? WHERE id IN ({','.join('?' for _ in bags)})", [mid] + [b["id"] for b in bags])
    audit("handover", "waste_manifest", mid, f"{len(bags)} bags {total} kg")
    db.commit()
    flash("Manifest issued: the waste was handed over.", "success")
    return redirect(url_for("fac.manifest_view", mid=mid))


def _manifest(db, mid):
    m = db.execute("""SELECT m.*, c.name AS contractor, c.licence_no, c.licence_valid_to, u.full_name AS handed_name
                      FROM waste_manifests m JOIN waste_contractors c ON c.id = m.contractor_id
                      JOIN users u ON u.id = m.handed_by WHERE m.id = ?""", (mid,)).fetchone()
    if m is None:
        abort(404)
    return m


@bp.route("/waste/manifest/<int:mid>")
@requires("hk_waste", "view")
def manifest_view(mid):
    db = get_db()
    m = _manifest(db, mid)
    bags = db.execute("""SELECT w.*, a.name AS area FROM waste_bags w JOIN hk_areas a ON a.id = w.area_id
                         WHERE w.manifest_id = ? ORDER BY w.category, w.id""", (mid,)).fetchall()
    by_cat = {}
    for b in bags:
        by_cat[b["category"]] = round(by_cat.get(b["category"], 0) + b["weight_kg"], 2)
    tmpl = "facilities/manifest_print.html" if request.args.get("print") else "facilities/manifest.html"
    if request.args.get("print"):
        audit("print", "waste_manifest", mid)
        db.commit()
    return render_template(tmpl, m=m, bags=bags, by_cat=by_cat, colours=WASTE_CATEGORIES, st=settings(db))


@bp.route("/waste/manifest/<int:mid>/close", methods=("POST",))
@requires("hk_waste", "edit")
def manifest_close(mid):
    db = get_db()
    m = _manifest(db, mid)
    f = request.form
    try:
        treated = f.get("treated_kg", type=finite_float)
    except ValueError:
        treated = None
    up = request.files.get("certificate")
    problems = []
    if m["status"] != "Handed over":
        problems.append("This manifest is already closed.")
    if not _text(f, "certificate_no", 60) or not up or not up.filename:
        problems.append("Enter the treatment certificate number and upload the certificate.")
    if treated is None or treated <= 0:
        problems.append("Enter the treated weight in kg.")
    tol = settings(db)["weight_tolerance_pct"]
    if treated and abs(treated - m["total_kg"]) * 100 / m["total_kg"] > tol and not _text(f, "difference_note", 300):
        problems.append(f"The treated weight differs from the handed-over weight by more than {tol}%: explain the difference.")
    name = None
    if not problems:
        from .uploads import check
        ext, why = check(up, FILE_KINDS)
        if why:
            problems.append(why)
        else:
            name = f"wm-{secrets.token_hex(8)}.{ext}"
            up.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
    if problems:
        for p in problems:
            flash(p, "error")
        return redirect(url_for("fac.manifest_view", mid=mid))
    db.execute("""UPDATE waste_manifests SET status = 'Closed', certificate_file = ?, certificate_no = ?, treated_kg = ?, difference_note = ?,
                  closed_by = ?, closed_at = ? WHERE id = ?""",
               (name, _text(f, "certificate_no", 60), round(treated, 2), _text(f, "difference_note", 300) or None, g.user["id"], _now(), mid))
    audit("close", "waste_manifest", mid, f"treated {treated} kg")
    db.commit()
    flash("Manifest closed with the treatment certificate.", "success")
    return redirect(url_for("fac.manifest_view", mid=mid))


@bp.route("/waste/manifest/<int:mid>/certificate")
@requires("hk_waste", "view")
def manifest_certificate(mid):
    m = _manifest(get_db(), mid)
    if not m["certificate_file"]:
        abort(404)
    from .uploads import send
    return send(m["certificate_file"], FILE_KINDS)


# ---------------- HK-4 facility rounds ----------------

def _facility_assets(db):
    return db.execute("SELECT id, asset_tag, name FROM assets WHERE asset_class = 'Facility' AND status != 'Disposed' ORDER BY name").fetchall()


def point_due(db, p, today=None):
    today = today or date.today()
    last = db.execute("SELECT at FROM fac_readings WHERE point_id = ? ORDER BY at DESC LIMIT 1", (p["id"],)).fetchone()
    if not last:
        return True
    return date.fromisoformat(last["at"][:10]) + timedelta(days=FREQUENCIES[p["frequency"]]) <= today


def open_wo_for(db, asset_id):
    return db.execute("""SELECT id, wo_no FROM asset_work_orders WHERE asset_id = ? AND kind = 'Corrective'
                         AND status IN ('Open', 'In progress') ORDER BY id DESC LIMIT 1""", (asset_id,)).fetchone()


def generators(db):
    """Facility assets that are generators: a Generator point or a test on record."""
    return db.execute("""SELECT DISTINCT a.id, a.asset_tag, a.name FROM assets a
                         WHERE a.asset_class = 'Facility' AND a.status != 'Disposed'
                         AND (a.id IN (SELECT asset_id FROM fac_points WHERE system = 'Generator' AND active = 1)
                              OR a.id IN (SELECT asset_id FROM fac_generator_tests)) ORDER BY a.name""").fetchall()


def generator_due(db, asset_id, today=None):
    today = today or date.today()
    last = db.execute("SELECT at, result FROM fac_generator_tests WHERE asset_id = ? ORDER BY at DESC LIMIT 1", (asset_id,)).fetchone()
    if not last:
        return True, None
    return date.fromisoformat(last["at"][:10]) + timedelta(days=30) <= today or last["result"] == "Fail", last


@bp.route("/rounds")
@requires("fac_rounds", "view")
def rounds():
    db = get_db()
    pts = db.execute("""SELECT p.*, a.asset_tag, a.name AS asset_name,
                               (SELECT value FROM fac_readings r WHERE r.point_id = p.id ORDER BY r.at DESC LIMIT 1) AS last_value,
                               (SELECT at FROM fac_readings r WHERE r.point_id = p.id ORDER BY r.at DESC LIMIT 1) AS last_at,
                               (SELECT out_of_range FROM fac_readings r WHERE r.point_id = p.id ORDER BY r.at DESC LIMIT 1) AS last_out
                        FROM fac_points p JOIN assets a ON a.id = p.asset_id WHERE p.active = 1 ORDER BY p.system, a.name, p.parameter""").fetchall()
    gens = [{"a": a, "due": generator_due(db, a["id"])} for a in generators(db)]
    tests = db.execute("""SELECT t.*, a.asset_tag, a.name AS asset_name FROM fac_generator_tests t JOIN assets a ON a.id = t.asset_id
                          ORDER BY t.at DESC LIMIT 20""").fetchall()
    return render_template("facilities/rounds.html", points=[{"p": p, "due": point_due(db, p)} for p in pts], gens=gens, tests=tests,
                           assets=_facility_assets(db), systems=FAC_SYSTEMS, frequencies=list(FREQUENCIES))


@bp.route("/rounds/point", methods=("POST",))
@requires("fac_rounds", "edit")
def point_save():
    db = get_db()
    f = request.form
    asset = db.execute("SELECT id FROM assets WHERE id = ? AND asset_class = 'Facility'", (f.get("asset_id", type=int),)).fetchone()
    try:
        low, high = f.get("low", type=finite_float), f.get("high", type=finite_float)
    except ValueError:
        low = high = "bad"
    problems = []
    if asset is None:
        problems.append("Choose a facility asset (asset class Facility).")
    if f.get("system") not in FAC_SYSTEMS or not _text(f, "parameter", 80) or f.get("frequency") not in FREQUENCIES:
        problems.append("Choose the system, the parameter and how often it is read.")
    if low == "bad" or (low is None and high is None):
        problems.append("Enter the acceptable low and / or high limit.")
    elif low is not None and high is not None and low >= high:
        problems.append("The low limit must be below the high limit.")
    if problems:
        for m in problems:
            flash(m, "error")
        return redirect(url_for("fac.rounds"))
    pid = db.execute("""INSERT INTO fac_points (asset_id, system, parameter, unit, low, high, frequency, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (asset["id"], f.get("system"), _text(f, "parameter", 80), _text(f, "unit", 20) or None,
                                                            low, high, f.get("frequency"), g.user["id"])).lastrowid
    audit("create", "fac_point", pid)
    db.commit()
    flash("Monitoring point saved.", "success")
    return redirect(url_for("fac.rounds"))


def _corrective(db, asset_id, note):
    """Out of range: a corrective work order through the asset engine, unless one is open already."""
    from .assets_pm import create_wo
    have = open_wo_for(db, asset_id)
    if have:
        return have["id"], have["wo_no"], False
    wid, wo_no = create_wo(db, asset_id, "Corrective", note=note[:1000])
    return wid, wo_no, True


@bp.route("/rounds/point/<int:pid>/reading", methods=("POST",))
@requires("fac_rounds", "create")
def reading(pid):
    db = get_db()
    p = db.execute("SELECT p.*, a.name AS asset_name FROM fac_points p JOIN assets a ON a.id = p.asset_id WHERE p.id = ?", (pid,)).fetchone()
    if p is None or not p["active"]:
        abort(404)
    try:
        val = request.form.get("value", type=finite_float)
    except ValueError:
        val = None
    if val is None:
        flash("Enter the reading.", "error")
        return redirect(url_for("fac.rounds"))
    out = (p["low"] is not None and val < p["low"]) or (p["high"] is not None and val > p["high"])
    wid = None
    if out:
        wid, wo_no, new = _corrective(db, p["asset_id"], f"{p['system']} – {p['parameter']} {val} {p['unit'] or ''} out of range "
                                                       f"({p['low'] if p['low'] is not None else '…'}–{p['high'] if p['high'] is not None else '…'})")
    rid = db.execute("INSERT INTO fac_readings (point_id, value, out_of_range, work_order_id, note, by_user) VALUES (?, ?, ?, ?, ?, ?)",
                     (pid, val, 1 if out else 0, wid, _text(request.form, "note", 200) or None, g.user["id"])).lastrowid
    audit("reading", "fac_point", pid, f"{val}{' OUT' if out else ''}")
    db.commit()
    if out:
        flash(f"Out of range: work order {wo_no} opened for the asset." if new else
              f"Out of range: work order {wo_no} is already open for the asset.", "warning")
    else:
        flash("Reading recorded.", "success")
    return redirect(url_for("fac.rounds"))


@bp.route("/rounds/generator", methods=("POST",))
@requires("fac_rounds", "create")
def generator_test():
    db = get_db()
    f = request.form
    asset = db.execute("SELECT id, name FROM assets WHERE id = ? AND asset_class = 'Facility'", (f.get("asset_id", type=int),)).fetchone()
    try:
        load, transfer = f.get("load_pct", type=finite_float), f.get("transfer_seconds", type=finite_float)
    except ValueError:
        load = transfer = None
    run = f.get("run_minutes", type=int)
    if asset is None or run is None or load is None or transfer is None or run < 0 or not 0 <= load <= 150 or transfer < 0:
        flash("Choose the generator and enter the run minutes, load % and transfer time.", "error")
        return redirect(url_for("fac.rounds"))
    fails = []
    if run < GEN_MIN_MINUTES:
        fails.append(f"ran {run} min (< {GEN_MIN_MINUTES})")
    if load < GEN_MIN_LOAD:
        fails.append(f"load {load}% (< {GEN_MIN_LOAD}%)")
    if transfer > GEN_MAX_TRANSFER:
        fails.append(f"transfer {transfer} s (> {GEN_MAX_TRANSFER} s)")
    result = "Fail" if fails else "Pass"
    wid = None
    if fails:
        wid, wo_no, _new = _corrective(db, asset["id"], "Generator load test failed: " + "; ".join(fails))
    tid = db.execute("""INSERT INTO fac_generator_tests (asset_id, run_minutes, load_pct, transfer_seconds, result, work_order_id, note, by_user)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (asset["id"], run, load, transfer, result, wid, _text(f, "note", 200) or None,
                                                            g.user["id"])).lastrowid
    audit("generator_test", "asset", asset["id"], f"{result}: {'; '.join(fails)}")
    db.commit()
    if fails:
        flash(f"Generator test failed – work order {wo_no}: {'; '.join(fails)}", "warning")
    else:
        flash("Generator test passed.", "success")
    return redirect(url_for("fac.rounds"))


# ---------------- dashboard ----------------

@bp.route("/")
@requires("fac_dashboard", "view")
def dashboard():
    db = get_db()
    today = date.today().isoformat()
    ensure_tasks(db, today)
    db.commit()
    t = db.execute("SELECT COUNT(*) AS n, SUM(status = 'Done') AS done FROM hk_tasks WHERE day = ?", (today,)).fetchone()
    fails = db.execute("SELECT COUNT(*) FROM hk_inspections WHERE date(at) >= date('now', 'localtime', '-7 days') AND result = 'Fail'").fetchone()[0]
    pts = db.execute("SELECT * FROM fac_points WHERE active = 1").fetchall()
    out_now = db.execute("""SELECT COUNT(*) FROM fac_points p WHERE p.active = 1 AND
                            (SELECT out_of_range FROM fac_readings r WHERE r.point_id = p.id ORDER BY r.at DESC LIMIT 1) = 1""").fetchone()[0]
    figures = {
        "cleaning_done": t["done"] or 0, "cleaning_total": t["n"] or 0, "inspection_fails": fails,
        "linen_short": len(par_shortfalls(db)), "waste_overdue": len(overdue_bags(db)),
        "manifests_open": db.execute("SELECT COUNT(*) FROM waste_manifests WHERE status = 'Handed over'").fetchone()[0],
        "readings_due": sum(1 for p in pts if point_due(db, p)), "readings_out": out_now,
        "generators_due": sum(1 for a in generators(db) if generator_due(db, a["id"])[0]),
        "tickets_open": db.execute("SELECT COUNT(*) FROM helpdesk_tickets WHERE team = 'Facilities' AND status IN ('New', 'Assigned', 'In progress', 'On hold')").fetchone()[0],
        "beds_cleaning": db.execute("SELECT COUNT(*) FROM bed_cleaning WHERE status != 'Done'").fetchone()[0],
    }
    return render_template("facilities/dashboard.html", f=figures)


@bp.app_context_processor
def helpers():
    def batch_lines(bid):
        return get_db().execute("""SELECT l.*, i.name AS item FROM linen_batch_lines l JOIN linen_items i ON i.id = l.item_id
                                   WHERE l.batch_id = ? ORDER BY i.name""", (bid,)).fetchall()
    return {"fac_batch_lines": batch_lines}
