"""Blood Bank → Blood Stock (phase 58b-2): released units by product and group, quarantine, expiring soon, expired,
discard with a reason, and a unit's label and history.

Expiry is read, not stored by a job: a unit whose `expires_at` has passed shows as expired and can only be discarded.

Blueprint `bbstock` (/blood-bank/stock, menu `bb_stock` view / discard / print).
"""
from datetime import datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..modules import requires
from . import ABO_GROUPS, DISCARD_REASONS, PLACEHOLDER_FIN, din_display, iso7064_check, now_str

bp = Blueprint("bbstock", __name__, url_prefix="/blood-bank/stock")

EXPIRING_HOURS = 72
GROUPS = [f"{a}{s}" for a in ABO_GROUPS for s in ("+", "-")]
TABS = {"available": "Available", "expiring": "Expiring soon", "quarantine": "Quarantine", "expired": "Expired",
        "discarded": "Discarded"}


def _unit(db, uid):
    u = db.execute("""SELECT u.*, c.id AS cid, d.donor_no, d.full_name AS donor_name, ru.full_name AS released_name,
                             xu.full_name AS discarded_name, p.temp_min, p.temp_max
                      FROM bb_units u JOIN bb_collections c ON c.id = u.collection_id
                      JOIN bb_donors d ON d.id = c.donor_id JOIN bb_isbt_products p ON p.id = u.isbt_product_id
                      LEFT JOIN users ru ON ru.id = u.released_by LEFT JOIN users xu ON xu.id = u.discarded_by
                      WHERE u.id = ?""", (uid,)).fetchone()
    if u is None:
        abort(404)
    return u


@bp.route("/")
@requires("bb_stock", "view")
def index():
    db = get_db()
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "available"
    now = now_str()
    soon = (datetime.now() + timedelta(hours=EXPIRING_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    where = {"available": ("u.status = 'Available' AND u.expires_at >= ?", [now]),
             "expiring": ("u.status = 'Available' AND u.expires_at >= ? AND u.expires_at < ?", [now, soon]),
             "quarantine": ("u.status = 'Quarantine' AND u.expires_at >= ?", [now]),
             "expired": ("u.status IN ('Available', 'Quarantine', 'Reserved') AND u.expires_at < ?", [now]),
             "discarded": ("u.status = 'Discarded'", [])}[tab]
    product = request.args.get("product", type=int)
    group = request.args.get("group") or ""
    sql, params = where
    if product:
        sql += " AND u.isbt_product_id = ?"
        params = params + [product]
    if group in GROUPS:
        sql += " AND u.abo_group || CASE u.rh_d WHEN 'Positive' THEN '+' ELSE '-' END = ?"
        params = params + [group]
    rows = db.execute(f"""SELECT u.* FROM bb_units u WHERE {sql}
                          ORDER BY {'u.discarded_at DESC' if tab == 'discarded' else 'u.expires_at'} LIMIT 500""",
                      params).fetchall()
    # Available units by product and group (the stock grid)
    grid = {}
    for r in db.execute("""SELECT isbt_product_id, product_code, product_name,
                                  abo_group || CASE rh_d WHEN 'Positive' THEN '+' ELSE '-' END AS grp, COUNT(*) AS n
                           FROM bb_units WHERE status = 'Available' AND expires_at >= ?
                           GROUP BY isbt_product_id, product_code, product_name, grp ORDER BY product_code""", (now,)):
        grid.setdefault((r["isbt_product_id"], r["product_code"], r["product_name"]), {})[r["grp"]] = r["n"]
    counts = {k: db.execute(f"SELECT COUNT(*) FROM bb_units u WHERE {w}", p).fetchone()[0]
              for k, (w, p) in {"expiring": (
                  "u.status = 'Available' AND u.expires_at >= ? AND u.expires_at < ?", [now, soon]),
                  "expired": ("u.status IN ('Available', 'Quarantine', 'Reserved') AND u.expires_at < ?", [now])}.items()}
    products = db.execute("SELECT id, product_code, name FROM bb_isbt_products ORDER BY sort_order, product_code").fetchall()
    return render_template("blood_bank/stock.html", rows=rows, tab=tab, tabs=TABS, grid=grid, groups=GROUPS,
                           counts=counts, products=products, product=product, group=group, now=now, soon=soon,
                           reasons=DISCARD_REASONS, din_display=din_display)


@bp.route("/unit/<int:uid>")
@requires("bb_stock", "view")
def unit(uid):
    db = get_db()
    u = _unit(db, uid)
    family = db.execute("""SELECT * FROM bb_units WHERE collection_id = ? AND id != ? ORDER BY id""",
                        (u["collection_id"], uid)).fetchall()
    return render_template("blood_bank/unit_view.html", u=u, family=family, din_text=din_display(u["din"]),
                           check=iso7064_check(u["din"]), now=now_str(), reasons=DISCARD_REASONS)


@bp.route("/unit/<int:uid>/discard", methods=("POST",))
@requires("bb_stock", "discard")
def discard(uid):
    db = get_db()
    u = _unit(db, uid)
    back = request.form.get("back") == "list" and url_for("bbstock.index", tab="expired") or url_for("bbstock.unit", uid=uid)
    if u["status"] not in ("Available", "Quarantine", "Reserved"):
        raise RuleError("Only a unit in stock or in quarantine can be discarded.", back=back)
    reason = request.form.get("reason") or ""
    note = " ".join((request.form.get("note") or "").split())[:200]
    if reason not in DISCARD_REASONS:
        raise RuleError("Choose the discard reason.", back=back)
    if reason == "Other" and not note:
        raise RuleError("Describe the reason for discarding.", back=back)
    text = reason + (f": {note}" if note else "")
    db.execute("""UPDATE bb_crossmatches SET status = 'Cancelled', note = 'Unit discarded'
                  WHERE unit_id = ? AND status IN ('Pending', 'Entered', 'Authorised')""", (uid,))
    db.execute("""UPDATE bb_units SET status = 'Discarded', discarded_at = ?, discarded_by = ?, discard_reason = ?
                  WHERE id = ?""", (now_str(), g.user["id"], text, uid))
    audit("discard", "bb_unit", uid, text)
    db.commit()
    flash(f"Unit {din_display(u['din'])} {u['product_code']} discarded.", "success")
    return redirect(back)


@bp.route("/unit/<int:uid>/label")
@requires("bb_stock", "print")
def label(uid):
    """One unit's label (after release it carries the ABO / Rh group); audited."""
    from ..barcode import code128_svg
    from .collection import LABEL_H, LABEL_W, collection_row
    db = get_db()
    u = _unit(db, uid)
    if u["status"] in ("Discarded", "Processed"):
        raise RuleError("A discarded or processed unit gets no label.", back=url_for("bbstock.unit", uid=uid))
    c = collection_row(db, u["collection_id"])
    copies = max(1, min(request.args.get("copies", 1, type=int), 6))
    audit("print_label", "bb_unit", uid, f"{copies} copies")
    db.commit()
    return render_template("blood_bank/labels.html", c=c, units=[u], bar=code128_svg("=" + u["din"] + "00", height=70,
                                                                                         module=1.2),
                           copies=copies, din_text=din_display(u["din"]), check=iso7064_check(u["din"]), w=LABEL_W,
                           h=LABEL_H, placeholder=PLACEHOLDER_FIN, autoprint=not request.args.get("preview"))
