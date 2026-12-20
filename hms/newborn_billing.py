"""Newborn IP referral billing: the baby's own account, no admission.

A live-born baby referred to Neonatal / Pediatrics gets a visit (encounter, no consultation charge). While the baby is
covered under the mother's policy (Saudi Insurance Authority: a newborn's treatment is covered under the mother's
policy for up to 30 days from birth, until added to a policy of its own) – through a dependent policy row on the baby
copied from the mother's, valid until the earlier of her policy end and birth + 30 days – each ordered service the
insurance covers is posted straight onto the baby's **insurance account** (a running Services bill; the lab / imaging
can start). A service is not covered when the insurer's price list in force has no price for it. A cash baby, or a
service that isn't covered, is billed **at the front office like an OPD service** (Billing → New invoice on the visit,
which stays Self pay) and doesn't start until billed; the doctor / nurse ordering it is told so. Nothing is billed when
nothing is ordered; a posted line is removed again when its order is cancelled before work starts.
"""
from datetime import date, timedelta

from flask import g

from .db import audit, get_db

COVER_DAYS = 30


def referral_of(db, eid):
    return db.execute("SELECT * FROM nb_referrals WHERE encounter_id = ?", (eid,)).fetchone() if eid else None


def is_account(db, bill_id):
    """Whether the bill is a newborn insurance account (its lines are unposted when an order is cancelled)."""
    return bill_id is not None and db.execute(
        "SELECT 1 FROM nb_referrals WHERE ins_bill_id = ?", (bill_id,)).fetchone() is not None


def covered(ref, today=None):
    return bool(ref["baby_insurance_id"]) and bool(ref["cover_until"]) and \
        (today or date.today()).isoformat() <= ref["cover_until"]


def mother_policy(db, mother_id, today=None):
    """The mother's insurance policy valid today (latest first), or None."""
    today = (today or date.today()).isoformat()
    return db.execute("""SELECT * FROM patient_insurance WHERE patient_id = ?
                         AND (ins_valid_from IS NULL OR ins_valid_from = '' OR ins_valid_from <= ?)
                         AND (ins_valid_to IS NULL OR ins_valid_to = '' OR ins_valid_to >= ?)
                         ORDER BY id DESC LIMIT 1""", (mother_id, today, today)).fetchone()


def dependent_policy(db, baby_pid, mother_pol, born, sex):
    """Copy the mother's policy onto the baby as a dependent, valid from birth for up to 30 days. Returns
    (insurance id, cover until)."""
    until = (date.fromisoformat(born[:10]) + timedelta(days=COVER_DAYS)).isoformat()
    if mother_pol["ins_valid_to"]:
        until = min(until, mother_pol["ins_valid_to"])
    have = {r["name"] for r in db.execute("PRAGMA table_info(patient_insurance)")}
    vals = {k: mother_pol[k] for k in ("ins_tpa", "ins_company", "ins_plan", "ins_code", "ins_policy_number",
                                       "ins_membership_no", "ins_employee_no") if k in have}
    vals.update({"patient_id": baby_pid, "ins_valid_from": born[:10], "ins_valid_to": until,
                 "ins_relation": "Son" if sex == "Male" else "Daughter" if sex == "Female" else None,
                 "ins_dep_mem_no": None})
    vals = {k: v for k, v in vals.items() if k in have}
    iid = db.execute(f"INSERT INTO patient_insurance ({', '.join(vals)}) VALUES ({', '.join('?' * len(vals))})",
                     list(vals.values())).lastrowid
    audit("create", "patient_insurance", iid, "newborn dependent of the mother's policy")
    return iid, until


def _insurance_list(db, ref):
    from .price_lists import resolve
    return resolve(db, "Insurance", ref["baby_insurance_id"])


def service_covered(db, ref, service_id, pl=None):
    """Whether the mother's insurance covers this service for the baby today: the baby is within the cover period and
    the insurer's price list in force (if any) has a price for it."""
    if not covered(ref):
        return False
    pl = pl if pl is not None else _insurance_list(db, ref)
    if not pl:
        return True
    from .price_lists import list_price
    return list_price(db, pl["id"], service_id=service_id) is not None


def _account(db, ref):
    """The baby's insurance account, created when first needed (a Services bill on the visit under the dependent
    policy)."""
    from .billing import new_bill
    if ref["ins_bill_id"]:
        return ref["ins_bill_id"]
    payer = {"id": ref["encounter_id"], "payer_type": "Insurance", "insurance_id": ref["baby_insurance_id"]}
    bid = new_bill(db, ref["patient_id"], payer, "Services")
    db.execute("UPDATE nb_referrals SET ins_bill_id = ? WHERE id = ?", (bid, ref["id"]))
    audit("create", "bill", bid, "newborn insurance account")
    return bid


def _post(db, bill_id, o, pl=None):
    from .billing import recalc
    from .price_lists import list_price
    p = list_price(db, pl["id"], service_id=o["service_id"]) if pl else None
    if p is not None and abs(p - (o["rate"] or 0)) > 0.005:  # the insurer's price, not the cash price of the visit
        amount = round(p * (o["qty"] or 1), 2)
        db.execute("UPDATE service_orders SET rate = ?, amount = ?, price_list_id = ? WHERE id = ?",
                   (p, amount, pl["id"], o["id"]))
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (o["id"],)).fetchone()
    sbs = db.execute("SELECT sbs_code FROM services WHERE id = ?", (o["service_id"],)).fetchone()
    sbs = sbs["sbs_code"] if sbs else None
    db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id, code_system, item_code)
                  VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?)""",
               (bill_id, f"{o['category_name']} – {o['service_name']} ({o['service_code']})", o["qty"], o["rate"],
                o["amount"], o["id"], "SBS" if sbs else None, sbs))
    db.execute("UPDATE service_orders SET bill_id = ? WHERE id = ?", (bill_id, o["id"]))
    recalc(db, bill_id)


def route_orders(db, e, order_ids):
    """Post the visit's new orders the mother's insurance covers onto the baby's insurance account; the rest wait for
    the front office. Returns {'insurance': [names], 'front_office': [names]} (empty for other visits)."""
    out = {"insurance": [], "front_office": []}
    ref = referral_of(db, e["id"])
    if ref is None or not order_ids:
        return out
    pl = _insurance_list(db, ref) if covered(ref) else None
    for oid in order_ids:
        o = db.execute("SELECT * FROM service_orders WHERE id = ?", (oid,)).fetchone()
        if service_covered(db, ref, o["service_id"], pl):
            ref = db.execute("SELECT * FROM nb_referrals WHERE id = ?", (ref["id"],)).fetchone()
            _post(db, _account(db, ref), o, pl)
            out["insurance"].append(o["service_name"])
        else:
            out["front_office"].append(o["service_name"])  # billed at the front office first, like OPD
    return out

def unpost(db, o):
    """Take a cancelled order's line off the newborn account (before work starts)."""
    from .billing import recalc
    db.execute("DELETE FROM bill_items WHERE order_id = ? AND bill_id = ?", (o["id"], o["bill_id"]))
    db.execute("UPDATE service_orders SET bill_id = NULL WHERE id = ?", (o["id"],))
    recalc(db, o["bill_id"])


def summary(db, eid):
    """The referral's coverage, insurance account and orders waiting for the front office (None for other visits)."""
    ref = referral_of(db, eid)
    if ref is None:
        return None
    ins = db.execute("SELECT id, bill_no, net, status FROM bills WHERE id = ?", (ref["ins_bill_id"],)).fetchone() \
        if ref["ins_bill_id"] else None
    waiting = db.execute("""SELECT o.service_name, o.amount FROM service_orders o LEFT JOIN bills b ON b.id = o.bill_id
                            WHERE o.encounter_id = ? AND o.status = 'Ordered'
                              AND (o.bill_id IS NULL OR b.status = 'Cancelled') ORDER BY o.id""", (eid,)).fetchall()
    return {"ref": ref, "covered": covered(ref), "ins": ins, "waiting": waiting,
            "waiting_amount": round(sum(w["amount"] or 0 for w in waiting), 2)}


def cover_for(eid):
    """Jinja `newborn_cover(eid)`: the newborn referral summary of a visit, or None (cached per request)."""
    cache = g.setdefault("_nb_cover", {})
    if eid not in cache:
        cache[eid] = summary(get_db(), eid)
    return cache[eid]
