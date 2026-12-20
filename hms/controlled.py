"""Controlled drugs (CP3): register, witnessed wastage and shift counts.

The controlled class is on the Generic Master (`drug_generics.controlled`: Narcotic / Psychotropic / Controlled, the SFDA
schedules). The register is read from the `stock_moves` ledger (no parallel balance that could drift): every receipt,
transfer, dispense, return and adjustment of a controlled item in a store, with the running balance, checked against the
batches on hand. What the ledger lacks is recorded here: wastage of a part dose with a witness (the stock had already
left the store), and shift counts signed by two people with a note when the count differs. Dispensing a controlled
medicine and giving a high-alert or controlled dose on the MAR need a second person (`pharmacy.dispense_page`,
`mar.record`).
"""
from datetime import datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import requires

bp = Blueprint("controlled", __name__, url_prefix="/pharmacy/controlled")

CLASSES = ["Narcotic", "Psychotropic", "Controlled"]
WASTE_REASONS = ["Part dose not used", "Dose prepared, not given", "Broken / spilled", "Expired", "Other"]
SHIFTS = ["Morning", "Evening", "Night"]


def is_controlled(db, item_id=None, generic_id=None):
    """The controlled class of an item or generic (None when not controlled)."""
    if item_id:
        r = db.execute("""SELECT gen.controlled FROM drug_items i JOIN drug_doses d ON d.id = i.dose_id
                          JOIN drug_generics gen ON gen.id = d.generic_id WHERE i.id = ?""", (item_id,)).fetchone()
    elif generic_id:
        r = db.execute("SELECT controlled FROM drug_generics WHERE id = ?", (generic_id,)).fetchone()
    else:
        return None
    return r["controlled"] if r and r["controlled"] else None


def controlled_items(db):
    return db.execute("""SELECT i.id, i.brand_name, i.uom, gen.name AS generic, gen.controlled FROM drug_items i
                         JOIN drug_doses d ON d.id = i.dose_id JOIN drug_generics gen ON gen.id = d.generic_id
                         WHERE gen.controlled IS NOT NULL AND gen.controlled != '' ORDER BY i.brand_name""").fetchall()


def on_hand(db, store_id, item_id):
    return db.execute("SELECT COALESCE(SUM(qty), 0) FROM stock_batches WHERE store_id = ? AND item_id = ?",
                      (store_id, item_id)).fetchone()[0]


def register(db, store_id, item_id):
    """The ledger moves with the running balance, the ledger total and the batches on hand."""
    rows, bal = [], 0.0
    for m in db.execute("""SELECT m.*, u.full_name AS user_name FROM stock_moves m LEFT JOIN users u ON u.id = m.user_id
                           WHERE m.store_id = ? AND m.item_id = ? ORDER BY m.at, m.id""", (store_id, item_id)):
        bal += m["qty"]
        rows.append({"m": m, "balance": round(bal, 3)})
    return rows, round(bal, 3), round(on_hand(db, store_id, item_id), 3)


def _users(db):
    return db.execute("""SELECT id, full_name FROM users WHERE active = 1 AND username IS NOT NULL AND id != ?
                         ORDER BY full_name""", (g.user["id"],)).fetchall()


def witness_problem(db, witness_id):
    """Why the witness can't be accepted (None when it can): another active user."""
    if not witness_id or witness_id == g.user["id"]:
        return "Choose the witness (another user)."
    if not db.execute("SELECT 1 FROM users WHERE id = ? AND active = 1", (witness_id,)).fetchone():
        return "Choose the witness (another user)."
    return None


@bp.route("/")
@requires("controlled_drugs", "view")
def index():
    """Register of one store and item; the latest wastage and counts."""
    db = get_db()
    stores = db.execute("SELECT id, name FROM inv_stores WHERE active = 1 ORDER BY name").fetchall()
    items = controlled_items(db)
    store_id = request.args.get("store_id", type=int) or (stores[0]["id"] if stores else None)
    item_id = request.args.get("item_id", type=int) or (items[0]["id"] if items else None)
    rows, ledger, hand = register(db, store_id, item_id) if store_id and item_id else ([], 0, 0)
    waste = db.execute("""SELECT w.*, i.brand_name, u.full_name AS by_name, wu.full_name AS witness_name, p.full_name AS patient_name
                          FROM cd_wastage w JOIN drug_items i ON i.id = w.item_id LEFT JOIN users u ON u.id = w.recorded_by
                          LEFT JOIN users wu ON wu.id = w.witness_id LEFT JOIN patients p ON p.id = w.patient_id
                          ORDER BY w.id DESC LIMIT 50""").fetchall()
    counts = db.execute("""SELECT c.*, i.brand_name, s.name AS store, u.full_name AS by_name, wu.full_name AS witness_name
                           FROM cd_counts c JOIN drug_items i ON i.id = c.item_id JOIN inv_stores s ON s.id = c.store_id
                           LEFT JOIN users u ON u.id = c.counted_by LEFT JOIN users wu ON wu.id = c.witness_id
                           ORDER BY c.id DESC LIMIT 50""").fetchall()
    return render_template("controlled/index.html", stores=stores, items=items, store_id=store_id, item_id=item_id,
                           rows=rows, ledger=ledger, hand=hand, waste=waste, counts=counts, users=_users(db),
                           reasons=WASTE_REASONS, shifts=SHIFTS, now=datetime.now().strftime("%Y-%m-%dT%H:%M"))


@bp.route("/wastage", methods=("POST",))
@requires("controlled_drugs", "create")
def wastage():
    """Witnessed wastage of a controlled medicine already issued (part dose not used, broken …)."""
    db = get_db()
    f = request.form
    errors = []
    item_id = f.get("item_id", type=int)
    if not item_id or not is_controlled(db, item_id=item_id):
        errors.append("Choose a controlled medicine.")
    amount = (f.get("amount") or "").strip()[:40]
    if not amount:
        errors.append("Enter the amount wasted (with the unit, e.g. 8 mg).")
    reason = f.get("reason")
    if reason not in WASTE_REASONS:
        errors.append("Choose the reason.")
    w = witness_problem(db, f.get("witness_id", type=int))
    if w:
        errors.append(w)
    pid = None
    mrn = (f.get("mrn") or "").strip()
    if mrn:
        p = db.execute("SELECT id FROM patients WHERE mrn = ? AND deleted = 0", (mrn,)).fetchone()
        if p is None:
            errors.append("No patient with this MRN.")
        else:
            pid = p["id"]
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("controlled.index", item_id=item_id))
    wid = db.execute("""INSERT INTO cd_wastage (item_id, patient_id, amount, reason, note, witness_id, recorded_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (item_id, pid, amount, reason, (f.get("note") or "").strip()[:300] or None,
                      f.get("witness_id", type=int), g.user["id"])).lastrowid
    audit("create", "cd_wastage", wid)
    db.commit()
    flash("Wastage recorded with the witness.", "success")
    return redirect(url_for("controlled.index", item_id=item_id))


@bp.route("/count", methods=("POST",))
@requires("controlled_drugs", "create")
def count():
    """A shift count of a controlled item in a store, signed by two people; a difference from the stock on hand needs
    a note (adjust the stock through Stock Adjustments after the investigation)."""
    db = get_db()
    f = request.form
    errors = []
    store_id, item_id = f.get("store_id", type=int), f.get("item_id", type=int)
    if not store_id or not db.execute("SELECT 1 FROM inv_stores WHERE id = ?", (store_id,)).fetchone():
        errors.append("Choose the store.")
    if not item_id or not is_controlled(db, item_id=item_id):
        errors.append("Choose a controlled medicine.")
    shift = f.get("shift")
    if shift not in SHIFTS:
        errors.append("Choose the shift.")
    try:
        counted = float(f.get("counted") or "")
        if counted < 0:
            raise ValueError
    except ValueError:
        counted = None
        errors.append("Enter the quantity counted.")
    w = witness_problem(db, f.get("witness_id", type=int))
    if w:
        errors.append(w)
    note = (f.get("note") or "").strip()[:300] or None
    system = on_hand(db, store_id, item_id) if not errors else 0
    if not errors and abs(counted - system) > 0.0005 and not note:
        errors.append(f"The count ({counted:g}) differs from the stock on hand ({system:g}): enter a note.")
    if errors:
        for m in errors:
            flash(m, "error")
        return redirect(url_for("controlled.index", store_id=store_id, item_id=item_id))
    cid = db.execute("""INSERT INTO cd_counts (store_id, item_id, shift, counted, system_qty, note, counted_by, witness_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                     (store_id, item_id, shift, counted, system, note, g.user["id"], f.get("witness_id", type=int))).lastrowid
    audit("create", "cd_count", cid)
    db.commit()
    if abs(counted - system) > 0.0005:
        flash(f"Count recorded with a difference of {counted - system:+g}.", "error")
    else:
        flash("Count recorded: it matches the stock on hand.", "success")
    return redirect(url_for("controlled.index", store_id=store_id, item_id=item_id))
