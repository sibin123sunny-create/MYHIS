"""OT charges: the final surgery charge from the operation record, implants and consumables, and OT reports.

Operation Theatre → *OT Charges* (menu `ot_billing` view / edit, blueprint `otbill` /ot/billing). After the sign out,
the charge is worked out by the same engine as the estimate (`ot_tariff.compute`) from what happened: the procedures
done (`ot_case_procedures`), the anaesthesia given, the theatre, the minutes in theatre, the assistant, the ASA grade,
an emergency booking (urgency Emergency) and – when the patient is admitted – the bed category of the current bed,
under the payer's price list. Billing may change a line's amount (with a reason), then posts the lines once
(`ot_charges`, request unique): onto the running IP account when the patient is admitted (not after the final bill),
else onto a day-case bill (bill_type Services) of the request's visit. Implants and consumables are then issued from a
store onto the same bill (`pharmacy.issue_line`, first expiry first, `ot_charge_items`).

Surgery services are no longer ordered as plain services (`orders.service_lines` refuses the Surgery category): they
are requested from the chart and charged here.

*OT Reports* (menu `ot_reports`): operations per theatre and surgeon for a period (cases, minutes in theatre),
postponed / cancelled with reasons, OT charges.
"""
import json
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import require, requires

bp = Blueprint("otbill", __name__, url_prefix="/ot/billing")
reports = Blueprint("otreport", __name__, url_prefix="/ot/reports")


def target(db, r):
    """(bill row or None, kind, admission or None): the IP account of a current admission, else the day-case bill
    already made for this operation, else None (made when posting)."""
    from .ipd import current_admission
    a = current_admission(db, r["patient_id"])
    if a is not None:
        return db.execute("SELECT * FROM bills WHERE id = ?", (a["bill_id"],)).fetchone(), "IP", a
    ch = db.execute("SELECT * FROM ot_charges WHERE request_id = ?", (r["id"],)).fetchone()
    if ch:
        return db.execute("SELECT * FROM bills WHERE id = ?", (ch["bill_id"],)).fetchone(), "Day case", None
    return None, "Day case", None


def final_charge(db, r, c):
    """The charge lines from the operation record (as the estimate, with actual values)."""
    from .ot_case import actual_minutes
    from .ot_tariff import compute
    from .price_lists import for_encounter
    bill, kind, a = target(db, r)
    services = [(db.execute("SELECT * FROM services WHERE id = ?", (p["service_id"],)).fetchone(), p["side"])
                for p in db.execute("SELECT * FROM ot_case_procedures WHERE case_id = ? ORDER BY id", (c["id"],))]
    one = lambda t, i: db.execute(f"SELECT * FROM {t} WHERE id = ?", (i,)).fetchone() if i else None
    room = db.execute("SELECT * FROM ip_bed_categories WHERE name = ?", (a["category"],)).fetchone() if a else None
    enc = db.execute("SELECT * FROM encounters WHERE id = ?", (a["encounter_id"] if a else r["encounter_id"],)).fetchone()
    return compute(db, services, anaesthesia=one("ot_anaesthesia_types", c["anaesthesia_type_id"]),
                   theatre=one("ot_theatres", r["theatre_id"]), minutes=actual_minutes(c),
                   assistant=bool(r["assistant_id"]), recovery=True, emergency=r["urgency"] == "Emergency",
                   asa=r["asa"], room_category=room, price_list=for_encounter(db, enc)), kind, a


def _case(db, rid):
    from .ot import get_request
    r = get_request(rid)
    c = db.execute("SELECT * FROM ot_cases WHERE request_id = ?", (rid,)).fetchone()
    return r, c


@bp.route("/")
@requires("ot_billing", "view")
def index():
    from .ot import REQ_SQL
    db = get_db()
    rows = db.execute(f"""{REQ_SQL} WHERE r.status IN ('Recovery', 'Completed') ORDER BY r.scheduled_start DESC LIMIT 200""").fetchall()
    charges = {x["request_id"]: x for x in db.execute("""SELECT ch.*, b.bill_no FROM ot_charges ch
                                                         JOIN bills b ON b.id = ch.bill_id""")}
    return render_template("ot/charges.html", todo=[r for r in rows if r["id"] not in charges],
                           done=[r for r in rows if r["id"] in charges], charges=charges)


@bp.route("/<int:rid>", methods=("GET", "POST"))
@requires("ot_billing", "view")
def charge(rid):
    db = get_db()
    r, c = _case(db, rid)
    back = url_for("otbill.charge", rid=rid)
    if c is None or not c["out_of_room_at"]:
        raise RuleError("The operation is charged after the sign out.", back=url_for("otbill.index"))
    posted = db.execute("SELECT ch.*, b.bill_no FROM ot_charges ch JOIN bills b ON b.id = ch.bill_id WHERE request_id = ?",
                        (rid,)).fetchone()
    if request.method == "POST":
        require("ot_billing", "edit")
        if posted:
            raise RuleError("The operation is already charged.", back=back)
        est, kind, a = final_charge(db, r, c)
        if a is not None and a["final_at"]:
            raise RuleError("The IP final bill is prepared: IP Billing must reopen it first.", back=back)
        f = request.form
        lines, changed = [], False
        for i, line in enumerate(est["lines"]):
            raw = (f.get(f"amount_{i}") or "").strip()
            amt = finite_float(raw) if raw else line["amount"]
            if amt is None or amt < 0:
                raise RuleError("Amounts must be numbers of 0 or more.", back=back)
            amt = round(amt, 2)
            if abs(amt - line["amount"]) > 0.004:
                changed = True
            lines.append({**line, "computed": line["amount"], "amount": amt})
        reason = f.get("reason", "").strip()[:300]
        if changed and not reason:
            raise RuleError("A line differs from the tariff: give the reason for the change.", back=back)
        from .billing import new_bill, recalc
        if a is not None:
            bid = a["bill_id"]
        else:
            e = db.execute("SELECT * FROM encounters WHERE id = ?", (r["encounter_id"],)).fetchone()
            bid = new_bill(db, r["patient_id"], e, "Services")
        for line in lines:
            sbs = line.get("sbs_code")
            line["bill_item_id"] = db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, code_system, item_code)
                                                  VALUES (?, 'surgery', ?, 1, ?, ?, ?, ?)""",
                                               (bid, f"{r['request_no']} · {line['description']}", line["amount"],
                                                line["amount"], "SBS" if sbs else None, sbs)).lastrowid
        recalc(db, bid)
        total = round(sum(x["amount"] for x in lines), 2)
        db.execute("""INSERT INTO ot_charges (request_id, bill_id, total, computed_total, lines, snapshot, adjust_reason, posted_by)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                   (rid, bid, total, est["total"], json.dumps(lines), json.dumps(est["snapshot"]), reason or None, g.user["id"]))
        audit("ot_charge", "ot_request", rid)
        db.commit()
        bill_no = db.execute("SELECT bill_no FROM bills WHERE id = ?", (bid,)).fetchone()[0]
        flash(f"Surgery charged {total:.2f} on {'the IP account ' if a else 'day-case bill '}{bill_no}.", "success")
        return redirect(back)
    est, kind, a = final_charge(db, r, c)
    from .ot_case import actual_minutes
    items = db.execute("""SELECT x.*, i.brand_name, s.name AS store FROM ot_charge_items x JOIN drug_items i ON i.id = x.item_id
                          JOIN inv_stores s ON s.id = x.store_id WHERE x.request_id = ? ORDER BY x.id""", (rid,)).fetchall()
    estimate = json.loads(r["estimate_json"]) if r["estimate_json"] else None
    return render_template("ot/charge.html", r=r, c=c, est=est, kind=kind, a=a, posted=posted,
                           posted_lines=json.loads(posted["lines"]) if posted else [], minutes=actual_minutes(c),
                           estimate=estimate, items=items,
                           done=db.execute("SELECT * FROM ot_case_procedures WHERE case_id = ? ORDER BY id", (c["id"],)).fetchall(),
                           stores=db.execute("SELECT * FROM inv_stores WHERE active = 1 ORDER BY name").fetchall(),
                           item_list=db.execute("""SELECT id, brand_name, item_type FROM drug_items WHERE active = 1
                                                   AND item_type IN ('Implant', 'Surgical', 'Consumable', 'Medicine')
                                                   ORDER BY item_type != 'Implant', brand_name""").fetchall())


@bp.route("/<int:rid>/item", methods=("POST",))
@requires("ot_billing", "edit")
def add_item(rid):
    from .drugs import ITEM_SQL
    from .pharmacy import issue_line
    db = get_db()
    r, c = _case(db, rid)
    back = url_for("otbill.charge", rid=rid) + "#items"
    ch = db.execute("SELECT * FROM ot_charges WHERE request_id = ?", (rid,)).fetchone()
    if ch is None:
        raise RuleError("Post the surgery charge first; implants and consumables go on the same bill.", back=back)
    bill = db.execute("SELECT * FROM bills WHERE id = ?", (ch["bill_id"],)).fetchone()
    if bill["status"] == "Cancelled":
        raise RuleError("That bill is cancelled.", back=back)
    a = db.execute("SELECT * FROM admissions WHERE bill_id = ?", (bill["id"],)).fetchone()
    if a is not None and a["final_at"]:
        raise RuleError("The IP final bill is prepared: IP Billing must reopen it first.", back=back)
    f = request.form
    store = db.execute("SELECT * FROM inv_stores WHERE id = ? AND active = 1", (f.get("store_id", type=int),)).fetchone()
    item = db.execute(f"{ITEM_SQL} WHERE i.id = ? AND i.active = 1", (f.get("item_id", type=int),)).fetchone()
    qty = f.get("qty", type=int)
    if store is None or item is None:
        raise RuleError("Choose the store and the item.", back=back)
    if not qty or not 1 <= qty <= 999:
        raise RuleError("Quantity: 1 to 999.", back=back)
    note = f.get("note", "").strip()[:100]
    desc = f"{r['request_no']} · {item['brand_name']}" + (f" ({note})" if note else "")
    line = issue_line(db, bill["id"], bill["bill_no"], store["id"], item, qty, desc, r["mrn"])
    if not line:
        raise RuleError(f"Not enough {item['brand_name']} in {store['name']} (unexpired stock).", back=back)
    db.execute("""INSERT INTO ot_charge_items (request_id, bill_item_id, item_id, store_id, qty, note, issued_by)
                  VALUES (?, ?, ?, ?, ?, ?, ?)""", (rid, line, item["id"], store["id"], qty, note or None, g.user["id"]))
    from .billing import recalc
    recalc(db, bill["id"])
    audit("ot_item", "ot_request", rid)
    db.commit()
    flash(f"{qty} × {item['brand_name']} issued from {store['name']} onto {bill['bill_no']}.", "success")
    return redirect(back)


# ---------------------------------------------------------------- reports

@reports.route("/")
@requires("ot_reports", "view")
def index():
    from .ot_case import actual_minutes
    db = get_db()
    today = date.today()
    frm = request.args.get("from") or today.replace(day=1).isoformat()
    to = request.args.get("to") or today.isoformat()
    try:
        date.fromisoformat(frm), date.fromisoformat(to)
    except ValueError:
        frm, to = today.replace(day=1).isoformat(), today.isoformat()
    done = db.execute("""SELECT r.*, c.in_room_at, c.out_of_room_at, t.name AS theatre, d.full_name AS surgeon,
                                ch.total AS charged
                         FROM ot_requests r JOIN ot_cases c ON c.request_id = r.id LEFT JOIN ot_theatres t ON t.id = r.theatre_id
                         JOIN doctors d ON d.id = r.surgeon_id LEFT JOIN ot_charges ch ON ch.request_id = r.id
                         WHERE c.out_of_room_at IS NOT NULL AND date(c.in_room_at) BETWEEN ? AND ?""", (frm, to)).fetchall()
    def group(key):
        out = {}
        for x in done:
            g_ = out.setdefault(x[key] or "—", {"name": x[key] or "—", "cases": 0, "minutes": 0, "emergency": 0, "charged": 0.0})
            g_["cases"] += 1
            g_["minutes"] += actual_minutes(x) or 0
            g_["emergency"] += x["urgency"] == "Emergency"
            g_["charged"] += x["charged"] or 0
        return sorted(out.values(), key=lambda v: -v["cases"])
    lost = db.execute("""SELECT r.*, p.full_name AS patient_name FROM ot_requests r JOIN patients p ON p.id = r.patient_id
                         WHERE r.status IN ('Postponed', 'Cancelled') AND r.planned_date BETWEEN ? AND ?
                         ORDER BY r.planned_date""", (frm, to)).fetchall()
    return render_template("ot/reports.html", frm=frm, to=to, theatres=group("theatre"), surgeons=group("surgeon"),
                           total=len(done), minutes=sum(actual_minutes(x) or 0 for x in done),
                           charged=sum(x["charged"] or 0 for x in done), lost=lost)
