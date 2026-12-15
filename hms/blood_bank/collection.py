"""Blood Bank → Collection (phase 58b-1): a donor who passed the physical exam gives blood.

Collecting allocates the ISBT 128 donation identification number (DIN), takes one empty bag of the chosen bag type
from a Blood Bank sub-store (first expiry first), records times, volume, outcome and any donor reaction, sets the
donation Collected and the donor's last donation date, and creates the first unit (the bag type's whole-blood
product) in Quarantine. Bag labels carry the DIN as a Code 128 barcode with the eye-readable check character.

Blueprint `bbcollect` (/blood-bank/collection, menu `bb_collection` view / create / print).
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..inventory import issue_fefo
from ..modules import requires
from . import (
    COLLECTION_OUTCOMES, DONOR_REACTIONS, PLACEHOLDER_FIN, blood_bank_stores, create_unit, din_display,
    eligibility_problems, facility_code, iso7064_check, next_din,
)

bp = Blueprint("bbcollect", __name__, url_prefix="/blood-bank/collection")

MAX_VOLUME_ML = 600
LABEL_W, LABEL_H = 100, 50   # mm, one label per page


def _donation(db, eid):
    e = db.execute("""SELECT e.*, d.donor_no, d.full_name AS donor_name, d.gender, d.date_of_birth, d.blood_group,
                             p.product_code, p.name AS product_name
                      FROM bb_donations e JOIN bb_donors d ON d.id = e.donor_id
                      JOIN bb_isbt_products p ON p.id = e.isbt_product_id WHERE e.id = ?""", (eid,)).fetchone()
    if e is None:
        abort(404)
    return e


def collection_row(db, cid):
    c = db.execute("""SELECT c.*, e.donation_no, d.donor_no, d.full_name AS donor_name, d.gender, d.blood_group,
                             bt.name AS bag_name, bt.bag_system, s.name AS store_name, u.full_name AS collector_name,
                             gu.full_name AS grouped_name
                      FROM bb_collections c JOIN bb_donations e ON e.id = c.donation_id
                      JOIN bb_donors d ON d.id = c.donor_id JOIN bb_bag_types bt ON bt.id = c.bag_type_id
                      JOIN inv_stores s ON s.id = c.store_id LEFT JOIN users u ON u.id = c.collected_by
                      LEFT JOIN users gu ON gu.id = c.grouped_by WHERE c.id = ?""", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


def bag_types(db):
    return db.execute("""SELECT bt.*, i.brand_name AS item_name, p.product_code, p.name AS product_name
                         FROM bb_bag_types bt JOIN drug_items i ON i.id = bt.item_id
                         JOIN bb_isbt_products p ON p.id = bt.isbt_product_id
                         WHERE bt.active = 1 AND p.active = 1 ORDER BY bt.name""").fetchall()


def collection_problem(db, e, today=None):
    """Why this donation can't be collected now (None when it can)."""
    if e["status"] != "Exam passed":
        return "Only a donation whose physical exam passed can be collected."
    exam = db.execute("SELECT * FROM bb_physical_exams WHERE donation_id = ? AND result = 'Fit'", (e["id"],)).fetchone()
    if exam is None or exam["examined_at"][:10] != (today or date.today()).isoformat():
        return "The physical exam was not recorded today. Record it again before collecting."
    donor = db.execute("SELECT * FROM bb_donors WHERE id = ?", (e["donor_id"],)).fetchone()
    problems = eligibility_problems(db, donor)
    return " ".join(problems) if problems else None


@bp.route("/")
@requires("bb_collection", "view")
def index():
    db = get_db()
    waiting = db.execute("""SELECT e.*, d.donor_no, d.full_name AS donor_name, d.blood_group, p.product_code,
                                   x.examined_at
                            FROM bb_donations e JOIN bb_donors d ON d.id = e.donor_id
                            JOIN bb_isbt_products p ON p.id = e.isbt_product_id
                            LEFT JOIN bb_physical_exams x ON x.donation_id = e.id
                            WHERE e.status = 'Exam passed' ORDER BY x.examined_at, e.id""").fetchall()
    day = request.args.get("day") or date.today().isoformat()
    try:
        date.fromisoformat(day)
    except ValueError:
        day = date.today().isoformat()
    done = db.execute("""SELECT c.*, d.donor_no, d.full_name AS donor_name, e.donation_no, bt.name AS bag_name
                         FROM bb_collections c JOIN bb_donors d ON d.id = c.donor_id
                         JOIN bb_donations e ON e.id = c.donation_id JOIN bb_bag_types bt ON bt.id = c.bag_type_id
                         WHERE substr(c.started_at, 1, 10) = ? ORDER BY c.started_at DESC""", (day,)).fetchall()
    today = date.today().isoformat()
    return render_template("blood_bank/collection_list.html", waiting=waiting, done=done, day=day, today=today,
                           fin=facility_code(db), placeholder=PLACEHOLDER_FIN, din_display=din_display)


@bp.route("/donation/<int:eid>", methods=("GET", "POST"))
@requires("bb_collection", "create")
def collect(eid):
    db = get_db()
    e = _donation(db, eid)
    back = url_for("bbcollect.index")
    problem = collection_problem(db, e)
    if problem:
        raise RuleError(problem, back=url_for("bbdonor.donation_view", eid=eid))
    bags = bag_types(db)
    stores = blood_bank_stores(db)
    now_hm = datetime.now().strftime("%H:%M")
    current = {"bag_type_id": bags[0]["id"] if len(bags) == 1 else None,
               "store_id": stores[0]["id"] if len(stores) == 1 else None,
               "started": now_hm, "ended": now_hm, "outcome": "Complete", "reaction": "None",
               "volume_ml": bags[0]["volume_ml"] if len(bags) == 1 else ""}
    if request.method == "POST":
        f = request.form
        bag_id = f.get("bag_type_id", type=int)
        store_id = f.get("store_id", type=int)
        started, ended = (f.get("started") or "").strip(), (f.get("ended") or "").strip()
        volume = f.get("volume_ml", type=int)
        outcome = f.get("outcome") or ""
        reaction = f.get("reaction") or "None"
        reaction_note = " ".join((f.get("reaction_note") or "").split())[:300] or None
        note = " ".join((f.get("note") or "").split())[:300] or None
        current = {"bag_type_id": bag_id, "store_id": store_id, "started": started, "ended": ended,
                   "volume_ml": volume if volume is not None else "", "outcome": outcome, "reaction": reaction,
                   "reaction_note": reaction_note, "note": note}
        bag = next((b for b in bags if b["id"] == bag_id), None)
        store = next((s for s in stores if s["id"] == store_id), None)
        errors = []
        if bag is None:
            errors.append("Choose an active blood bag type.")
        if store is None:
            errors.append("Choose the Blood Bank store the bag is taken from.")
        today = date.today().isoformat()
        try:
            t0 = datetime.strptime(f"{today} {started}", "%Y-%m-%d %H:%M")
            t1 = datetime.strptime(f"{today} {ended}", "%Y-%m-%d %H:%M")
        except ValueError:
            t0 = t1 = None
            errors.append("Enter the start and end time of the collection.")
        if t0 and t1:
            if t1 < t0:
                errors.append("The collection cannot end before it started.")
            elif t1 > datetime.now():
                errors.append("The collection end time cannot be in the future.")
        if outcome not in COLLECTION_OUTCOMES:
            errors.append("Choose the collection outcome.")
        if reaction not in DONOR_REACTIONS:
            errors.append("Choose the donor reaction.")
        elif reaction != "None" and not reaction_note:
            errors.append("Describe the donor reaction.")
        if outcome == "Failed":
            if volume is None:
                volume = 0
            if not 0 <= volume <= MAX_VOLUME_ML:
                errors.append(f"Volume must be between 0 and {MAX_VOLUME_ML} mL.")
        elif volume is None or not 1 <= volume <= MAX_VOLUME_ML:
            errors.append(f"Enter the collected volume (1–{MAX_VOLUME_ML} mL).")
        if outcome == "Failed" and not note:
            errors.append("Note why the collection failed.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            din = next_din(db)
            taken = issue_fefo(db, store["id"], bag["item_id"], 1, "Blood collection", din, eid,
                               f"Donation {e['donation_no']}")
            if taken is None:
                raise RuleError(f"No usable {bag['item_name']} in {store['name']}. Receive or transfer bags into "
                                f"the Blood Bank store first.", back=request.path)
            batch = db.execute("SELECT * FROM stock_batches WHERE id = ?", (taken[0][0],)).fetchone()
            cid = db.execute("""INSERT INTO bb_collections (donation_id, donor_id, din, bag_type_id, store_id, bag_batch_id,
                                                            bag_batch_no, started_at, ended_at, volume_ml, outcome,
                                                            reaction, reaction_note, note, collected_by)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (eid, e["donor_id"], din, bag["id"], store["id"], batch["id"], batch["batch_no"],
                              t0.strftime("%Y-%m-%d %H:%M:%S"), t1.strftime("%Y-%m-%d %H:%M:%S"), volume, outcome,
                              reaction, reaction_note if reaction != "None" else None, note, g.user["id"])).lastrowid
            db.execute("UPDATE bb_donations SET status = 'Collected', bag_type_id = ? WHERE id = ?", (bag["id"], eid))
            db.execute("UPDATE bb_donors SET last_donation_at = ?, updated_at = datetime('now', 'localtime'), updated_by = ? "
                       "WHERE id = ?", (t0.strftime("%Y-%m-%d %H:%M:%S"), g.user["id"], e["donor_id"]))
            if outcome != "Failed":
                c = db.execute("SELECT * FROM bb_collections WHERE id = ?", (cid,)).fetchone()
                product = db.execute("SELECT * FROM bb_isbt_products WHERE id = ?", (bag["isbt_product_id"],)).fetchone()
                create_unit(db, c, product, volume, user_id=g.user["id"])
            audit("collect", "bb_collection", cid, f"{din} {outcome}")
            db.commit()
            flash(f"Blood collected: donation number {din_display(din)}." if outcome != "Failed"
                  else f"Collection failed and recorded under donation number {din_display(din)}.",
                  "success" if outcome != "Failed" else "error")
            return redirect(url_for("bbcollect.view", cid=cid))
    exam = db.execute("SELECT * FROM bb_physical_exams WHERE donation_id = ?", (eid,)).fetchone()
    return render_template("blood_bank/collect_form.html", e=e, exam=exam, bags=bags, stores=stores, current=current,
                           outcomes=COLLECTION_OUTCOMES, reactions=DONOR_REACTIONS, back=back,
                           fin=facility_code(db), placeholder=PLACEHOLDER_FIN)


@bp.route("/<int:cid>")
@requires("bb_collection", "view")
def view(cid):
    db = get_db()
    c = collection_row(db, cid)
    units = db.execute("SELECT * FROM bb_units WHERE collection_id = ? ORDER BY id", (cid,)).fetchall()
    return render_template("blood_bank/collection_view.html", c=c, units=units, din_text=din_display(c["din"]),
                           check=iso7064_check(c["din"]))


@bp.route("/<int:cid>/labels")
@requires("bb_collection", "print")
def labels(cid):
    """Bag / sample labels for a collection: DIN barcode (=DIN + flags 00) with the boxed check character (audited)."""
    from ..barcode import code128_svg
    db = get_db()
    c = collection_row(db, cid)
    units = db.execute("SELECT * FROM bb_units WHERE collection_id = ? AND status != 'Processed' ORDER BY id",
                       (cid,)).fetchall()
    copies = max(1, min(request.args.get("copies", 1, type=int), 6))
    audit("print_label", "bb_collection", cid, f"{copies} copies")
    db.commit()
    bar = code128_svg("=" + c["din"] + "00", height=70, module=1.2)
    return render_template("blood_bank/labels.html", c=c, units=units, bar=bar, copies=copies,
                           din_text=din_display(c["din"]), check=iso7064_check(c["din"]), w=LABEL_W, h=LABEL_H,
                           placeholder=PLACEHOLDER_FIN, autoprint=not request.args.get("preview"))
