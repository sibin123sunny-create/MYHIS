"""IVF Management → Packages and cycle billing. A package (per cycle type, e.g. "ICSI standard") prices the stages
of a treatment cycle, the way fertility centres bill a cycle in instalments:

  Start      – when the package is put on the cycle (stimulation, monitoring scans, consultations)
  Retrieval  – when the egg retrieval is recorded (theatre, anaesthesia, embryology lab)
  Transfer   – when the embryo transfer (IUI: insemination) is recorded
  Freezing   – when embryos are frozen: once per cycle, or per embryo
  Thaw       – when an FET cycle thaws embryos: once, or per embryo

Charges go onto one IVF bill per cycle (bill_type 'IVF', IVB2026000001) on the female partner, paid in Front Office →
Billing like any bill. `post_due()` runs after every cycle step and posts whatever is due and not yet posted
(`ivf_charges` remembers each posting, so nothing is charged twice). Medicines are billed by the pharmacy and other
services through Billing as usual. Cancelling the IVF bill frees its charges: the next cycle step posts them again on
a new bill. Package prices on posted lines never change."""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import require, requires

bp = Blueprint("ivfpkg", __name__, url_prefix="/ivf/packages")

STAGES = {"Start": "Cycle start (stimulation and monitoring)", "Retrieval": "Egg retrieval",
          "Transfer": "Embryo transfer / insemination", "Freezing": "Embryo freezing", "Thaw": "Embryo thaw"}
PER_EMBRYO = ("Freezing", "Thaw")


def packages(db, cycle_type=None, active_only=True):
    where, params = [], []
    if active_only:
        where.append("active = 1")
    if cycle_type:
        where.append("cycle_type = ?")
        params.append(cycle_type)
    return db.execute(f"SELECT * FROM ivf_packages {'WHERE ' + ' AND '.join(where) if where else ''} ORDER BY name",
                      params).fetchall()


def package_items(db, pid):
    return {r["stage"]: r for r in db.execute("SELECT * FROM ivf_package_items WHERE package_id = ?", (pid,))}


def cycle_bill(db, c, create=True):
    """The cycle's IVF bill (not cancelled); a new one when there is none and `create`."""
    if c["bill_id"]:
        b = db.execute("SELECT * FROM bills WHERE id = ? AND status != 'Cancelled'", (c["bill_id"],)).fetchone()
        if b:
            return b
    if not create:
        return None
    from .billing import next_bill_no
    pl = cycle_price_list(db, c)
    bid = db.execute("""INSERT INTO bills (bill_no, patient_id, payer_type, insurance_id, created_by, bill_type, price_list_id)
                        VALUES (?, ?, ?, ?, ?, 'IVF', ?)""",
                     (next_bill_no(db, bill_type="IVF"), c["female_id"], c["payer_type"] or "Self pay", c["insurance_id"],
                      g.user["id"], pl["id"] if pl else None)).lastrowid
    audit("create", "bill", bid)
    db.execute("UPDATE ivf_cycles SET bill_id = ? WHERE id = ?", (bid, c["id"]))
    return db.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone()


def cycle_price_list(db, c, day=None):
    """The price list in force for the cycle's payer (female partner's policy), or None (package amounts)."""
    from . import price_lists
    return price_lists.resolve(db, c["payer_type"] or "Self pay", c["insurance_id"], day)


def due_charges(db, c):
    """[(package item, embryo id or None, qty label)] the cycle's state makes due under its package."""
    if not c["package_id"]:
        return []
    items = package_items(db, c["package_id"])
    due = []
    if "Start" in items:
        due.append((items["Start"], None))
    if "Retrieval" in items and c["opu_at"]:
        due.append((items["Retrieval"], None))
    if "Transfer" in items and c["et_at"]:
        due.append((items["Transfer"], None))
    for stage, sql in (("Freezing", "SELECT id FROM ivf_embryos WHERE cycle_id = ? AND frozen_at IS NOT NULL ORDER BY id"),
                       ("Thaw", "SELECT id FROM ivf_embryos WHERE current_cycle_id = ? AND thawed_at IS NOT NULL ORDER BY id")):
        if stage in items:
            ids = [r[0] for r in db.execute(sql, (c["id"],))]
            if ids:
                due += [(items[stage], i) for i in ids] if items[stage]["per_embryo"] else [(items[stage], None)]
    return due


def post_due(db, cid):
    """Post the cycle's due package charges that are not on a live bill yet. Returns the amount posted."""
    from .billing import recalc
    c = db.execute("SELECT * FROM ivf_cycles WHERE id = ?", (cid,)).fetchone()
    if c is None or c["status"] == "Cancelled":
        return 0
    from .price_lists import package_price
    total, bill, pl = 0, None, cycle_price_list(db, c)
    for item, embryo in due_charges(db, c):
        if db.execute("""SELECT 1 FROM ivf_charges WHERE cycle_id = ? AND package_item_id = ?
                         AND COALESCE(embryo_id, 0) = ?""", (cid, item["id"], embryo or 0)).fetchone():
            continue
        bill = bill or cycle_bill(db, c)
        desc = f"IVF {c['cycle_no']} – {item['description']}"
        if embryo:
            e = db.execute("SELECT embryo_no, cycle_id FROM ivf_embryos WHERE id = ?", (embryo,)).fetchone()
            no = db.execute("SELECT cycle_no FROM ivf_cycles WHERE id = ?", (e["cycle_id"],)).fetchone()[0]
            desc += f" ({no}-E{e['embryo_no']})"
        amount, _ = package_price(db, pl, item)
        line = db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount)
                             VALUES (?, ?, ?, 1, ?, ?)""",
                          (bill["id"], f"ivf_{item['stage'].lower()}", desc, amount, amount)).lastrowid
        db.execute("""INSERT INTO ivf_charges (cycle_id, package_item_id, embryo_id, bill_id, bill_item_id, stage, amount,
                                               posted_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                   (cid, item["id"], embryo, bill["id"], line, item["stage"], amount, g.user["id"]))
        total += amount
    if bill:
        recalc(db, bill["id"])
        audit("ivf_charges", "bill", bill["id"])
    return total


def release(db, bill_id):
    """The IVF bill was cancelled: its charges can be posted again (on a new bill, at the next cycle step)."""
    db.execute("DELETE FROM ivf_charges WHERE bill_id = ?", (bill_id,))
    db.execute("UPDATE ivf_cycles SET bill_id = NULL WHERE bill_id = ?", (bill_id,))


def billing_summary(db, c):
    """Jinja (cycle page): package, its stages with what is posted, the bill."""
    if not c["package_id"]:
        return None
    pkg = db.execute("SELECT * FROM ivf_packages WHERE id = ?", (c["package_id"],)).fetchone()
    from .price_lists import package_price
    pl = cycle_price_list(db, c)
    items = package_items(db, c["package_id"])
    posted = db.execute("""SELECT x.*, b.bill_no, b.status AS bill_status FROM ivf_charges x
                           JOIN bills b ON b.id = x.bill_id WHERE x.cycle_id = ? ORDER BY x.id""", (c["id"],)).fetchall()
    bill = cycle_bill(db, c, create=False)
    stages = []
    for st in STAGES:
        if st in items:
            done = [p for p in posted if p["stage"] == st]
            stages.append({"stage": st, "item": items[st], "posted": done, "amount": sum(p["amount"] for p in done),
                           "price": package_price(db, pl, items[st])[0]})
    return {"package": pkg, "stages": stages, "bill": bill, "total": sum(p["amount"] for p in posted), "price_list": pl}


def package_estimate(db, c):
    """Estimated package total and stage lines for a cycle under its payer's price list (for pre-authorisation)."""
    if not c["package_id"]:
        return None
    pkg = db.execute("SELECT * FROM ivf_packages WHERE id = ?", (c["package_id"],)).fetchone()
    if pkg is None:
        return None
    from .price_lists import package_price
    pl = cycle_price_list(db, c)
    items = package_items(db, c["package_id"])
    lines = []
    for st in STAGES:
        if st in items:
            it = items[st]
            price, _ = package_price(db, pl, it)
            label = f"{it['description']} (per embryo)" if it["per_embryo"] else it["description"]
            lines.append({"stage": st, "description": label, "amount": round(price, 2)})
    return {"package": pkg, "lines": lines, "total": round(sum(x["amount"] for x in lines), 2), "price_list": pl}


# ---------------------------------------------------------------- package master

def read_package(f, db, pid=None):
    from .ivf_cycles import CYCLE_TYPES
    data = {"name": f.get("name", "").strip()[:80], "cycle_type": f.get("cycle_type", ""),
            "active": 1 if f.get("active") else 0, "notes": f.get("notes", "").strip()[:500] or None}
    errors = []
    if not data["name"]:
        errors.append("Name is required.")
    elif db.execute("SELECT 1 FROM ivf_packages WHERE lower(name) = lower(?) AND id != ?", (data["name"], pid or -1)).fetchone():
        errors.append("A package with this name already exists.")
    if data["cycle_type"] not in CYCLE_TYPES:
        errors.append("Choose the cycle type.")
    items = {}
    for st in STAGES:
        raw = (f.get(f"amount_{st}") or "").strip()
        if not raw:
            continue
        amt = finite_float(raw)
        if amt is None or amt < 0:
            errors.append(f"{STAGES[st]}: the amount must be zero or more.")
            continue
        items[st] = {"description": (f.get(f"desc_{st}") or "").strip()[:120] or STAGES[st], "amount": round(amt, 2),
                     "per_embryo": 1 if st in PER_EMBRYO and f.get(f"per_{st}") else 0}
    if not items:
        errors.append("Enter the amount of at least one stage.")
    return data, items, errors


@bp.route("/", methods=("GET", "POST"))
@bp.route("/<int:pid>", methods=("GET", "POST"))
@requires("ivf_packages", "view")
def index(pid=None):
    from .ivf_cycles import CYCLE_TYPES
    db = get_db()
    current = db.execute("SELECT * FROM ivf_packages WHERE id = ?", (pid,)).fetchone() if pid else None
    if pid and current is None:
        abort(404)
    items = package_items(db, pid) if pid else {}
    if request.method == "POST":
        require("ivf_packages", "edit" if pid else "create")
        data, new_items, errors = read_package(request.form, db, pid)
        if errors:
            for e in errors:
                flash(e, "error")
            current = {**(dict(current) if current else {}), **data}
            items = new_items
        else:
            if pid:
                db.execute(f"UPDATE ivf_packages SET {', '.join(k + ' = ?' for k in data)} WHERE id = ?", [*data.values(), pid])
                audit("update", "ivf_package", pid)
            else:
                pid = db.execute(f"INSERT INTO ivf_packages ({', '.join(data)}) VALUES ({', '.join('?' * len(data))})",
                                 list(data.values())).lastrowid
                audit("create", "ivf_package", pid)
            # stages: change in place (posted charges keep their own amount); stages left blank are removed
            # unless already charged, then they stay with amount unchanged
            old = package_items(db, pid)
            for st, it in new_items.items():
                if st in old:
                    db.execute("UPDATE ivf_package_items SET description = ?, amount = ?, per_embryo = ? WHERE id = ?",
                               (it["description"], it["amount"], it["per_embryo"], old[st]["id"]))
                else:
                    db.execute("""INSERT INTO ivf_package_items (package_id, stage, description, amount, per_embryo)
                                  VALUES (?, ?, ?, ?, ?)""", (pid, st, it["description"], it["amount"], it["per_embryo"]))
            for st, it in old.items():
                if st not in new_items and not db.execute("SELECT 1 FROM ivf_charges WHERE package_item_id = ?",
                                                          (it["id"],)).fetchone():
                    db.execute("DELETE FROM ivf_package_items WHERE id = ?", (it["id"],))
            db.commit()
            flash("Package saved. Cycles already charged keep the amounts on their bills.", "success")
            return redirect(url_for("ivfpkg.index"))
    rows = db.execute("""SELECT p.*, (SELECT COALESCE(SUM(i.amount), 0) FROM ivf_package_items i WHERE i.package_id = p.id
                                      AND i.per_embryo = 0) AS fixed_total,
                                (SELECT COUNT(*) FROM ivf_cycles c WHERE c.package_id = p.id) AS cycles
                         FROM ivf_packages p ORDER BY p.active DESC, p.cycle_type, p.name""").fetchall()
    return render_template("ivf/packages.html", rows=rows, current=current or {"active": 1}, items=items, pid=pid,
                           stages=STAGES, per_embryo=PER_EMBRYO, types=CYCLE_TYPES)


def read_payer(db, c, f):
    """payer_type / insurance_id for the cycle from the form: the female partner's valid policy for Insurance."""
    from .encounters import patient_insurance
    from .fields import lookups
    payer = f.get("payer_type") or "Self pay"
    if payer not in lookups()["payer_type"]:
        raise RuleError("Choose a valid payer.")
    ins = None
    if payer == "Insurance":
        ins = f.get("insurance_id", type=int)
        if not any(i["id"] == ins for i in patient_insurance(db, c["female_id"])):
            raise RuleError("Choose the female partner's insurance (add it on her patient record if it's missing).")
    return {"payer_type": payer, "insurance_id": ins}


def default_payer(db, female_id):
    """Insurance with the female partner's first valid policy, else Self pay."""
    from .encounters import patient_insurance
    ins = patient_insurance(db, female_id)
    return {"payer_type": "Insurance", "insurance_id": ins[0]["id"]} if ins else {"payer_type": "Self pay", "insurance_id": None}


def set_package(db, c, package_id):
    """Put a package on a cycle (or change it while nothing is charged). Posts what is already due."""
    if package_id:
        pkg = db.execute("SELECT * FROM ivf_packages WHERE id = ? AND active = 1", (package_id,)).fetchone()
        if pkg is None or pkg["cycle_type"] != c["cycle_type"]:
            raise RuleError(f"Choose an active {c['cycle_type']} package.")
    if c["package_id"] and db.execute("SELECT 1 FROM ivf_charges WHERE cycle_id = ?", (c["id"],)).fetchone():
        raise RuleError("Charges of this package are already on the bill: cancel the IVF bill (Front Office → Billing) "
                        "before changing the package.")
    db.execute("UPDATE ivf_cycles SET package_id = ? WHERE id = ?", (package_id or None, c["id"]))
    return post_due(db, c["id"]) if package_id else 0
