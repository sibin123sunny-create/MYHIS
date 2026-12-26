"""Pharmacy → Outpatient Panel and Inpatient Panel.

Each panel dispenses from a store linked to it in Master → Stores & Taxes (pharmacy panel OP / IP).
A large hospital can have several OP or IP pharmacies: the pharmacist chooses the store when opening
the panel (kept for the session; with a single store it is chosen automatically).

Outpatient Panel: bill (dispense) the medicines doctors prescribed in the EMR.

A medicine prescribed during a visit starts as *Pending*. The pharmacist opens the visit, ticks the
medicines being given, chooses the brand (Item Master; the doctor's brand is preselected) and the
quantity, and saves: one pharmacy invoice (PHM<year><seq>) is made and the medicines
become *Dispensed*. A medicine the patient doesn't take is marked *Not dispensed* (with a reason) and can
be put back to pending. Cancelling a pharmacy invoice puts its medicines back to pending.

Medicines are issued from the panel's store first expiry first, at each batch's selling price (else
the Item Master price); expired batches are never issued and a medicine without enough stock cannot
be billed. The batches used are kept per bill line (dispense_batches) and go back into stock if the
invoice is cancelled.

Inpatient Panel: issue medicines and consumables to a patient from the inpatient pharmacy store on
a pharmacy invoice (until inpatient admissions and orders exist, the pharmacist picks the items)."""
import re
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from .auth import safe_path
from .allergies import allergy_check, describe, generic_of_item, matches, overrides as allergy_overrides, patient_allergies, record_overrides
from .billing import (cancel_bill_view, discount_bill, get_bill, new_bill, pay_bill, print_page, recalc,
                      view_page)
from . import interactions, price_lists
from .db import audit, get_db
from .drugs import ITEM_SQL
from .inventory import (PANELS, available, check_item, check_qty, form_lines, issue_fefo, panel_stores, pick_fefo, r2,
                        sale_rate, usable_batches, with_labels)
from .holds import saves_for
from .modules import can, require, requires

bp = Blueprint("pharmacy", __name__, url_prefix="/pharmacy")
ip = Blueprint("ippharmacy", __name__, url_prefix="/pharmacy/ip")
PANEL_MENU = {"OP": "pharmacy_op", "IP": "pharmacy_ip"}
PANEL_EP = {"OP": "pharmacy", "IP": "ippharmacy"}

MENU = "pharmacy_op"
# the patient's active allergens, for the allergy badge in the panel lists (p = patients)
PENDING_SQL = "SUM(m.dispense_status = 'Pending' AND m.status = 'Active' AND m.deleted = 0)"
ALLERGY_LIST_SQL = """(SELECT GROUP_CONCAT(a.allergen, ', ') FROM patient_allergies a
                       WHERE a.patient_id = p.id AND a.status = 'Active')"""
MAX_QTY = 9999
PER_DAY = {"OD": 1, "BD": 2, "TDS": 3, "QID": 4, "HS": 1, "WEEKLY": 1 / 7}
COUNTABLE = {"Tablet", "Capsule", "Sachet", "Suppository", "Patch"}


def suggest_qty(m):
    """Units to give: dose × times a day × days, for tablets and the like; one pack otherwise."""
    if m["dosage_form"] not in COUNTABLE:
        return 1
    freq = (m["frequency"] or "").split(" ")[0].upper()
    per_dose = re.match(r"\s*(\d+(?:\.\d+)?)", m["dose"] or "")
    per_dose = float(per_dose.group(1)) if per_dose else 1
    if freq == "STAT":
        return max(round(per_dose), 1)
    days = re.match(r"\s*(\d+)\s*(day|week|month)?", (m["duration"] or "").lower())
    if freq not in PER_DAY or not days:
        return max(round(per_dose), 1)
    n = int(days.group(1)) * {"week": 7, "month": 30}.get(days.group(2), 1)
    return min(max(round(per_dose * PER_DAY[freq] * n + 0.49), 1), MAX_QTY)


def get_visit(eid):
    e = get_db().execute(
        """SELECT e.*, p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, p.phone, p.allergies,
                  d.full_name AS doctor_name
           FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
           WHERE e.id = ? AND p.deleted = 0""", (eid,)).fetchone()
    if e is None:
        abort(404)
    return e


def visit_meds(db, eid):
    return db.execute(
        """SELECT m.*, dd.dosage_form, b.bill_no, b.status AS bill_status, u.full_name AS prescriber
           FROM medications m LEFT JOIN drug_doses dd ON dd.id = m.dose_id LEFT JOIN bills b ON b.id = m.bill_id
           LEFT JOIN users u ON u.id = m.created_by
           WHERE m.encounter_id = ? AND m.dispense_status IS NOT NULL ORDER BY m.id""", (eid,)).fetchall()


def back(eid, panel="OP"):
    return redirect(url_for(f"{PANEL_EP[panel]}.dispense", eid=eid))


def ip_account(db, e):
    """(admission, error) for issuing an inpatient's medicines onto the running IP account."""
    from .ipd import admission_of, can_order
    ok, msg = can_order(db, e)
    if not ok:
        return None, msg
    return admission_of(db, e["id"]), None


# ---------------- the store a panel dispenses from ----------------

def current_store(panel):
    """(chosen store or None, the panel's stores). One store is chosen automatically."""
    db = get_db()
    opts = panel_stores(db, panel)
    sid = session.get(f"pharmacy_store_{panel}")
    st = next((x for x in opts if x["id"] == sid), None)
    if st is None and len(opts) == 1:
        st = opts[0]
        session[f"pharmacy_store_{panel}"] = st["id"]
    return st, opts


def chosen_items(panel):
    """The (store, item) pairs a dispensing form takes from (57d-4 rule 13)."""
    st, _opts = current_store(panel)
    return {(st["id"], int(v)) for k in request.form for v in request.form.getlist(k)
            if (k == "item_id" or k.startswith("item_")) and v.isdigit()} if st else ()


def issued_batches(line_id):
    return get_db().execute("""SELECT s.store_id, s.item_id FROM dispense_batches d JOIN stock_batches s ON s.id = d.batch_id
                               WHERE d.bill_item_id = ?""", (line_id,)).fetchall()


def choose_store(panel):
    """Pick the store for the panel (GET lists them; POST remembers the choice for the session)."""
    st, opts = current_store(panel)
    ep = PANEL_EP[panel]
    if request.method == "POST":
        sid = request.form.get("store_id", type=int)
        if any(x["id"] == sid for x in opts):
            session[f"pharmacy_store_{panel}"] = sid
            return redirect(safe_path(request.args.get("next"), url_for(f"{ep}.index")))
        flash("Choose one of the stores.", "error")
    return render_template("pharmacy/choose_store.html", panel=panel, panel_name=PANELS[panel], opts=opts, st=st, ep=ep)


def need_store(panel):
    """A redirect to the store choice when the panel has no store chosen yet, else None."""
    st, opts = current_store(panel)
    if st is None and opts:
        return redirect(url_for(f"{PANEL_EP[panel]}.store", next=request.full_path))
    return None


def price_now(db, store_id, item, list_id=None):
    """The price the next unit will be billed at: the payer's price list, else the selling price of the first
    batch to issue."""
    special = price_lists.item_price(db, list_id, item["id"])
    if special is not None:
        return special
    bs = usable_batches(db, store_id, item["id"]) if store_id else []
    return sale_rate(bs[0], item["price"]) if bs else item["price"]


def issue_line(db, bid, bill_no, store_id, item, qty, description, mrn, medication_id=None):
    """A pharmacy bill line issued from stock first expiry first, priced at the bill's price list (payer), else per
    batch. The bill line's id, or False when short."""
    picks = pick_fefo(db, store_id, item["id"], qty)
    if picks is None:
        return False
    pl = price_lists.for_bill(db, bid)
    special = price_lists.item_price(db, pl["id"] if pl else None, item["id"])
    amount = r2(qty * special) if special is not None else r2(sum(take * sale_rate(b, item["price"]) for b, take in picks))
    sfda = item["sfda_code"] if "sfda_code" in item.keys() and item["sfda_code"] else None
    line_id = db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, medication_id, item_id, code_system, item_code)
                            VALUES (?, 'medicine', ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (bid, description, qty, round(amount / qty, 2), amount, medication_id, item["id"],
                          "SFDA" if sfda else None, sfda)).lastrowid
    taken = issue_fefo(db, store_id, item["id"], qty, "Dispense", bill_no, bid, mrn)
    db.executemany("INSERT INTO dispense_batches (bill_item_id, batch_id, qty) VALUES (?, ?, ?)",
                   [(line_id, b, q) for b, q in taken])
    queue_rsd(db, line_id, item, taken)
    return line_id


def queue_rsd(db, bill_item_id, item, taken):
    """Queue the SFDA Drug Track & Trace (RSD) dispense events of a bill line. The RSD report needs the
    establishment registration, so the rows wait as Queued (Not applicable when the item has no GTIN)."""
    gtin = item["barcode"] if "barcode" in item.keys() else None
    for batch_id, q in taken:
        b = db.execute("SELECT batch_no, expiry_date FROM stock_batches WHERE id = ?", (batch_id,)).fetchone()
        db.execute("""INSERT INTO rsd_events (bill_item_id, item_id, gtin, batch_no, expiry_date, event, qty, status)
                      VALUES (?, ?, ?, ?, ?, 'Dispense', ?, ?)""",
                   (bill_item_id, item["id"], gtin, b["batch_no"], b["expiry_date"], q,
                    "Queued" if gtin else "Not applicable"))


@bp.route("/store", methods=("GET", "POST"))
@requires(MENU, "view")
def store():
    return choose_store("OP")


@bp.route("/")
@requires(MENU, "view")
def index():
    r = need_store("OP")
    if r:
        return r
    day = request.args.get("date", date.today().isoformat())
    q = request.args.get("q", "").strip()
    show = request.args.get("show", "pending")
    where, params = ["p.deleted = 0", "e.status != 'Cancelled'", "e.encounter_type != 'IP'",  # IP: Inpatient Panel
                     "NOT (e.encounter_type = 'ER' AND COALESCE(e.er_disposition, '') = 'Admitted')"], []  # admitted from ER
    if q:
        where.append("(p.mrn LIKE ? OR p.full_name LIKE ? OR p.phone LIKE ? OR e.encounter_no LIKE ?)")
        params += [f"%{q}%"] * 4
    else:
        where.append("date(e.encounter_at) = ?")
        params.append(day)
    having = f"HAVING {PENDING_SQL} > 0" if show == "pending" and not q else ""
    rows = get_db().execute(
        f"""SELECT e.id, e.encounter_no, e.encounter_at, e.token_no, e.status, e.payer_type,
                   p.full_name AS patient_name, p.mrn, p.gender, p.date_of_birth, d.full_name AS doctor_name,
                   p.id AS patient_id, p.allergies, p.allergy_status, {ALLERGY_LIST_SQL} AS allergy_list,
                   {PENDING_SQL} AS pending,
                   SUM(m.dispense_status = 'Dispensed') AS dispensed,
                   SUM(m.dispense_status = 'Not dispensed') AS not_dispensed
            FROM medications m JOIN encounters e ON e.id = m.encounter_id
            JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
            WHERE m.dispense_status IS NOT NULL AND {' AND '.join(where)}
            GROUP BY e.id, p.id, d.id {having} ORDER BY e.encounter_at DESC LIMIT 200""", params).fetchall()
    st, opts = current_store("OP")
    return render_template("pharmacy/index.html", rows=rows, day=day, q=q, show=show, store=st, stores=opts)


@bp.route("/encounter/<int:eid>", methods=("GET", "POST"))
@saves_for("visit", stock=lambda eid: chosen_items("OP"))
@requires(MENU, "view")
def dispense(eid):
    e = get_visit(eid)
    if e["encounter_type"] == "IP":  # inpatients' medicines are issued from the Inpatient Panel
        return redirect(url_for("ippharmacy.dispense", eid=eid))
    if request.method == "POST" and e["encounter_type"] == "ER" and e["er_disposition"] == "Admitted":
        flash("The patient was admitted from this ER visit: continue the medicine on the IP chart (Inpatient Panel).",
              "error")
        return redirect(url_for("pharmacy.dispense", eid=eid))
    return dispense_page(e, "OP")


def dispense_page(e, panel):
    """Dispense a visit's prescribed medicines. OP: one pharmacy invoice; IP: lines on the running IP account."""
    from .clinpharm import dispense_problem
    from .controlled import is_controlled, witness_problem
    db = get_db()
    eid = e["id"]
    menu = PANEL_MENU[panel]
    meds = visit_meds(db, eid)
    pending = [m for m in meds if m["dispense_status"] == "Pending" and m["status"] == "Active" and not m["deleted"]]
    allergies = patient_allergies(db, e["patient_id"])
    alerts = {m["id"]: [describe(a) for a in matches(db, e["patient_id"], m["generic_id"], None if m["generic_id"] else m["drug"],
                                                       allergies=allergies)] for m in pending}
    r = need_store(panel)
    if r:
        return r
    store, stores = current_store(panel)
    adm, acct_error = ip_account(db, e) if panel == "IP" else (None, None)
    brands, stock, prices = {}, {}, {}
    pl = price_lists.for_encounter(db, e)
    for m in pending:
        if m["dose_id"]:
            brands[m["id"]] = db.execute(f"{ITEM_SQL} WHERE i.dose_id = ? AND (i.active = 1 OR i.id = ?) "
                                         "ORDER BY i.brand_name", (m["dose_id"], m["item_id"] or 0)).fetchall()
            for b in brands[m["id"]]:
                if b["id"] not in stock:
                    stock[b["id"]] = available(db, store["id"], b["id"]) if store else 0
                    prices[b["id"]] = price_now(db, store["id"] if store else None, b, pl["id"] if pl else None)
    if request.method == "POST":
        require(menu, "create")
        chosen = {int(x) for x in request.form.getlist("med_id") if x.isdigit()}
        lines, errors, cd_w = [], [], {}
        for m in pending:
            if m["id"] not in chosen:
                continue
            why = dispense_problem(db, m)
            if why:
                errors.append(why)
                continue
            opts = {b["id"]: b for b in brands.get(m["id"], [])}
            item = opts.get(request.form.get(f"item_{m['id']}", type=int))
            qty = request.form.get(f"qty_{m['id']}", type=int)
            if not opts:
                errors.append(f"{m['drug']} is not in the Item Master: mark it not dispensed, or add the brand first.")
            elif item is None:
                errors.append(f"Choose the brand for {m['drug']}.")
            elif not qty or not 1 <= qty <= MAX_QTY:
                errors.append(f"Enter the quantity for {m['drug']}.")
            else:
                found = matches(db, e["patient_id"], generic_of_item(db, item["id"]), allergies=allergies)
                if is_controlled(db, item_id=item["id"]):  # CP3: a second person witnesses a controlled drug's issue
                    cd_w[m["id"]] = request.form.get(f"cd_witness_{m['id']}", type=int)
                    problem = witness_problem(db, cd_w[m["id"]])
                    if problem:
                        errors.append(f"{item['brand_name']} is a controlled medicine: {problem}")
                why = request.form.get(f"allergy_reason_{m['id']}", "").strip()
                if found and not why:
                    errors.append(f"Allergy alert – {item['brand_name']} matches: " + "; ".join(describe(a) for a in found) +
                                  ". Give the reason to dispense it anyway.")
                lines.append((m, item, qty, found, why))
        if e["status"] == "Cancelled":
            errors.append("This encounter is cancelled.")
        if acct_error:
            errors.append(acct_error)
        if store is None:
            errors.append(f"No store is linked to the {PANELS[panel]}: set one up in Master → Stores & Taxes.")
        else:
            need = {}
            for m, item, qty, *_ in lines:
                need[item["id"]] = need.get(item["id"], 0) + qty
            for m, item, qty, *_ in lines:
                have = stock.get(item["id"], 0)
                if need.get(item["id"], 0) > have + 1e-9:
                    errors.append(f"{item['brand_name']}: only {have:g} in {store['name']} (expired stock excluded).")
                    need.pop(item["id"])
        if not chosen:
            errors.append("Tick the medicines to bill.")
        elif chosen - {m["id"] for m in pending}:
            errors.append("Some medicines were billed or changed meanwhile; check the list again.")
        if errors:
            for msg in errors:
                flash(msg, "error")
            return back(eid, panel)
        if adm:  # inpatient: onto the running IP account
            bid = adm["bill_id"]
        else:
            bid = new_bill(db, e["patient_id"], e, "Pharmacy")
            db.execute("UPDATE bills SET store_id = ? WHERE id = ?", (store["id"], bid))
        bill_no = db.execute("SELECT bill_no FROM bills WHERE id = ?", (bid,)).fetchone()[0]
        for m, item, qty, found, why in lines:
            if found:
                record_overrides(db, e["patient_id"], found, "Dispense", item["brand_name"], why, m["id"], bid)
            line_id = issue_line(db, bid, bill_no, store["id"], item, qty, f"{item['brand_name']} ({item['dose_label']})",
                                 e["mrn"], m["id"])
            if not line_id:
                db.rollback()   # stock changed since it was checked
                flash(f"{item['brand_name']}: not enough stock any more; check the quantities again.", "error")
                return back(eid, panel)
            if cd_w.get(m["id"]):
                db.execute("UPDATE bill_items SET cd_witness_id = ? WHERE id = ?", (cd_w[m["id"]], line_id))
                audit("cd_issue", "bill_item", line_id)
            db.execute("UPDATE medications SET dispense_status = 'Dispensed', dispense_note = NULL, bill_id = ? "
                       "WHERE id = ?", (bid, m["id"]))
        recalc(db, bid)
        n = f"{len(lines)} medicine{'s' if len(lines) != 1 else ''}"
        if adm:
            audit("ip_issue", "bill", bid)
            db.commit()
            flash(f"{n} issued and charged to the IP account {bill_no}.", "success")
            return back(eid, panel)
        audit("create", "bill", bid)
        db.commit()
        flash(f"Pharmacy invoice {bill_no} created for {n}.", "success")
        return redirect(url_for("pharmacy.view", bid=bid))
    qty = {m["id"]: suggest_qty(m) for m in pending}
    others = [m for m in meds if m not in pending]
    bills = db.execute("""SELECT * FROM bills WHERE encounter_id = ? AND bill_type = 'Pharmacy'
                          ORDER BY id DESC""", (eid,)).fetchall()
    hc = db.execute("""SELECT id, episode_no FROM hc_enrolments WHERE patient_id = ? AND status = 'Active'
                       ORDER BY id DESC LIMIT 1""", (e["patient_id"],)).fetchone()
    deliveries = {x["bill_id"]: x["id"] for x in db.execute(
        """SELECT d.id, d.bill_id FROM hc_deliveries d JOIN bills b ON b.id = d.bill_id
           WHERE b.encounter_id = ? AND d.status != 'Cancelled'""", (eid,)).fetchall()}
    rsd = db.execute("""SELECT r.*, i.brand_name FROM rsd_events r JOIN drug_items i ON i.id = r.item_id
                        JOIN bill_items bi ON bi.id = r.bill_item_id JOIN bills b ON b.id = bi.bill_id
                        WHERE b.encounter_id = ? ORDER BY r.id DESC LIMIT 50""", (eid,)).fetchall()
    issued = []
    if panel == "IP":  # what was issued onto the IP account, with the lines that can still be returned
        issued = db.execute("""SELECT i.*, m.drug, m.id AS med_id FROM bill_items i JOIN medications m ON m.id = i.medication_id
                               WHERE i.bill_id = (SELECT bill_id FROM admissions WHERE encounter_id = ?)
                               ORDER BY i.id DESC""", (eid,)).fetchall()
    return render_template("pharmacy/dispense.html", e=e, panel=panel, menu=menu, ep=PANEL_EP[panel],
                           panel_name=PANELS[panel], adm=adm, acct_error=acct_error, issued=issued, pending=pending, others=others, brands=brands, qty=qty,
                           bills=bills, billable=any(brands.values()), stock=stock, store=store, prices=prices,
                           stores=stores, allergies=allergies, alerts=alerts, allergy_nka=allergy_check(db, e["patient_id"]),
                           hc=hc, deliveries=deliveries, rsd=rsd,
                           prescribed_overrides=prescribe_overrides(db, [m["id"] for m in pending]),
                           verify={m["id"]: dispense_problem(db, m) for m in pending},
                           cd_meds={m["id"] for m in pending if m["generic_id"] and is_controlled(db, generic_id=m["generic_id"])},
                           cd_users=db.execute("""SELECT id, full_name FROM users WHERE active = 1 AND username IS NOT NULL
                                                  AND id != ? ORDER BY full_name""", (g.user["id"],)).fetchall(),
                           rx_overrides=interactions.overrides(db, med_ids=[m["id"] for m in pending]))


def _prescription_print(eid):
    """Print the visit's prescription from the pharmacy, using the same sheet as the EMR."""
    from . import emr
    e = get_visit(eid)
    meds, diagnoses = emr.prescription_context(get_db(), eid)
    audit("print_prescription", "encounter", eid)
    get_db().commit()
    return render_template("emr/prescription.html", e=e, meds=meds, diagnoses=diagnoses)


@bp.route("/encounter/<int:eid>/prescription")
@requires("pharmacy_op", "print")
def prescription_print(eid):
    return _prescription_print(eid)


@ip.route("/admission/<int:eid>/prescription")
@requires("pharmacy_ip", "print")
def prescription_print(eid):
    return _prescription_print(eid)


def prescribe_overrides(db, med_ids):
    """The doctor's reasons for prescribing despite an allergy, per medication."""
    out = {}
    for r in db.execute(f"""SELECT medication_id, reason FROM allergy_overrides WHERE context = 'Prescribe'
                            AND medication_id IN ({','.join('?' * len(med_ids)) or 'NULL'})""", med_ids):
        out.setdefault(r[0], r[1])
    return out


def get_med(mid):
    m = get_db().execute("SELECT * FROM medications WHERE id = ? AND dispense_status IS NOT NULL", (mid,)).fetchone()
    if m is None:
        abort(404)
    return m


def panel_of(m):
    """OP or IP: the panel that dispenses the medication (by its visit)."""
    t = get_db().execute("SELECT encounter_type FROM encounters WHERE id = ?", (m["encounter_id"],)).fetchone()
    return "IP" if t and t[0] == "IP" else "OP"


def not_dispensed(mid, panel):
    m = get_med(mid)
    if panel_of(m) != panel:
        abort(404)
    reason = request.form.get("reason", "").strip()[:200]
    if m["dispense_status"] != "Pending":
        flash(f"{m['drug']} is not pending.", "error")
    elif not reason:
        flash("Enter the reason it is not dispensed.", "error")
    else:
        db = get_db()
        db.execute("UPDATE medications SET dispense_status = 'Not dispensed', dispense_note = ? WHERE id = ?",
                   (reason, mid))
        audit("not_dispensed", "medication", mid)
        db.commit()
        flash(f"{m['drug']} marked not dispensed.", "success")
    return back(m["encounter_id"], panel)


def to_pending(mid, panel):
    m = get_med(mid)
    if panel_of(m) != panel:
        abort(404)
    if m["dispense_status"] != "Not dispensed":
        flash(f"{m['drug']} can't be put back to pending.", "error")
    else:
        db = get_db()
        db.execute("UPDATE medications SET dispense_status = 'Pending', dispense_note = NULL WHERE id = ?", (mid,))
        audit("to_pending", "medication", mid)
        db.commit()
        flash(f"{m['drug']} is pending again.", "success")
    return back(m["encounter_id"], panel)


for _bp, _panel in ((bp, "OP"), (ip, "IP")):
    _menu = PANEL_MENU[_panel]
    _bp.add_url_rule("/medication/<int:mid>/not-dispensed", "not_dispensed",
                     requires(_menu, "edit")(lambda mid, _p=_panel: not_dispensed(mid, _p)), methods=("POST",))
    _bp.add_url_rule("/medication/<int:mid>/pending", "to_pending",
                     requires(_menu, "edit")(lambda mid, _p=_panel: to_pending(mid, _p)), methods=("POST",))


# ---------------- pharmacy invoices (the Billing screens, with the pharmacy's privileges) ----------------

def pharmacy_bill(bid):
    b = get_bill(bid)
    if b["bill_type"] != "Pharmacy":
        abort(404)
    return b


def bill_routes(blueprint, panel):
    menu, ep = PANEL_MENU[panel], PANEL_EP[panel]

    @blueprint.route("/bill/<int:bid>")
    @requires(menu, "view")
    def view(bid):
        return view_page(pharmacy_bill(bid), ep, menu)

    @blueprint.route("/bill/<int:bid>/pay", methods=("POST",))
    @saves_for("bill")
    @requires(menu, "edit")
    def pay(bid):
        return pay_bill(pharmacy_bill(bid), url_for(f"{ep}.view", bid=bid))

    @blueprint.route("/bill/<int:bid>/discount", methods=("POST",))
    @saves_for("bill")
    @requires(menu, "edit")
    def discount(bid):
        return discount_bill(pharmacy_bill(bid), url_for(f"{ep}.view", bid=bid))

    @blueprint.route("/bill/<int:bid>/cancel", methods=("POST",))
    @requires(menu, "cancel")
    def cancel_view(bid):
        return cancel_bill_view(pharmacy_bill(bid), url_for(f"{ep}.view", bid=bid))

    @blueprint.route("/bill/<int:bid>/print")
    @requires(menu, "print")
    def print_bill(bid):
        return print_page(pharmacy_bill(bid))


def allergies(pid):
    """The patient's allergies, read-only, for the pharmacists (each panel has its own URL and privilege)."""
    db = get_db()
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    return render_template("pharmacy/allergies.html", p=p, allergies=patient_allergies(db, pid, active=False),
                           allergy_nka=allergy_check(db, pid),
                           overrides=allergy_overrides(db, pid), back=request.args.get("back") or "")


bp.add_url_rule("/patient/<int:pid>/allergies", "allergies", requires(MENU, "view")(allergies))
ip.add_url_rule("/patient/<int:pid>/allergies", "allergies", requires("pharmacy_ip", "view")(allergies))
bill_routes(bp, "OP")
bill_routes(ip, "IP")


# ---------------- Inpatient Panel ----------------

@ip.route("/store", methods=("GET", "POST"))
@requires("pharmacy_ip", "view")
def store():
    return choose_store("IP")


@ip.route("/")
@requires("pharmacy_ip", "view")
def index():
    r = need_store("IP")
    if r:
        return r
    st, opts = current_store("IP")
    db = get_db()
    q = request.args.get("q", "").strip()
    patients = []
    if q:
        patients = db.execute(f"""SELECT p.id, mrn, full_name, gender, date_of_birth, phone, allergies, allergy_status,
                                         {ALLERGY_LIST_SQL} AS allergy_list FROM patients p
                                 WHERE deleted = 0 AND (mrn LIKE ? OR full_name LIKE ? OR phone LIKE ?)
                                 ORDER BY full_name LIMIT 50""", (f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()
    day = request.args.get("date", date.today().isoformat())
    bills = db.execute("""SELECT b.*, p.full_name AS patient_name, p.mrn FROM bills b JOIN patients p ON p.id = b.patient_id
                          WHERE b.bill_type = 'Pharmacy' AND b.store_id = ? AND date(b.bill_at) = ?
                          ORDER BY b.id DESC""", (st["id"] if st else -1, day)).fetchall()
    from .ipd import CURRENT
    marks = ",".join("?" * len(CURRENT))
    orders = db.execute(
        f"""SELECT e.id AS encounter_id, e.encounter_no, p.id AS patient_id, p.full_name AS patient_name, p.mrn, p.gender,
                   p.date_of_birth, p.allergies, p.allergy_status, {ALLERGY_LIST_SQL} AS allergy_list,
                   d.full_name AS doctor_name, a.status AS adm_status, a.final_at, bd.bed_no, COALESCE(w.name, 'Room ' || rm.room_no) AS ward,
                   {PENDING_SQL} AS pending,
                   SUM(m.dispense_status = 'Dispensed') AS dispensed,
                   MAX(CASE WHEN m.dispense_status = 'Pending' AND m.status = 'Active' AND m.deleted = 0
                            THEN m.created_at END) AS last_order
            FROM admissions a JOIN encounters e ON e.id = a.encounter_id JOIN patients p ON p.id = a.patient_id
            JOIN doctors d ON d.id = e.doctor_id
            LEFT JOIN bed_stays st ON st.admission_id = a.id AND st.to_at IS NULL
                                     AND COALESCE(st.transfer_type, '') NOT IN ('Held', 'Temporary')
            LEFT JOIN ip_beds bd ON bd.id = st.bed_id LEFT JOIN ip_wards w ON w.id = bd.ward_id
            LEFT JOIN ip_rooms rm ON rm.id = bd.room_id
            LEFT JOIN medications m ON m.encounter_id = e.id AND m.dispense_status IS NOT NULL
            WHERE a.status IN ({marks}) AND p.deleted = 0
            GROUP BY a.id, e.id, p.id, d.id, bd.id, w.id, rm.id ORDER BY {PENDING_SQL} = 0, last_order, w.name, bd.bed_no""", CURRENT).fetchall()
    show = request.args.get("show", "pending")
    if show == "pending":
        orders = [o for o in orders if o["pending"]]
    return render_template("pharmacy/ip_index.html", store=st, stores=opts, q=q, patients=patients, bills=bills, day=day,
                           orders=orders, show=show)


@ip.route("/admission/<int:eid>", methods=("GET", "POST"))
@saves_for("visit", stock=lambda eid: chosen_items("IP"))
@requires("pharmacy_ip", "view")
def dispense(eid):
    """The doctor's medicine orders for an inpatient, issued onto the running IP account."""
    e = get_visit(eid)
    if e["encounter_type"] != "IP":
        return redirect(url_for("pharmacy.dispense", eid=eid))
    return dispense_page(e, "IP")


@ip.route("/line/<int:line_id>/return", methods=("POST",))
@saves_for("bill line", stock=issued_batches)
@requires("pharmacy_ip", "cancel")
def return_line(line_id):
    """Return a medicine issued onto the IP account (before the final bill): stock back, the order pending again."""
    from .billing import recalc
    from .inventory import log_move
    db = get_db()
    line = db.execute("""SELECT i.*, b.bill_no, a.final_at, a.encounter_id FROM bill_items i JOIN bills b ON b.id = i.bill_id
                         JOIN admissions a ON a.bill_id = b.id WHERE i.id = ? AND i.medication_id IS NOT NULL""",
                      (line_id,)).fetchone()
    if line is None:
        abort(404)
    reason = request.form.get("reason", "").strip()[:200]
    if line["final_at"]:
        flash("The final bill is prepared: IP Billing must reopen it before medicines are returned.", "error")
    elif not reason:
        flash("Enter the reason for the return.", "error")
    else:
        for d in db.execute("""SELECT d.*, s.store_id, s.item_id FROM dispense_batches d
                               JOIN stock_batches s ON s.id = d.batch_id WHERE d.bill_item_id = ?""", (line_id,)).fetchall():
            db.execute("UPDATE stock_batches SET qty = qty + ? WHERE id = ?", (d["qty"], d["batch_id"]))
            log_move(db, d["store_id"], d["item_id"], d["batch_id"], d["qty"], "Dispense return", line["bill_no"],
                     line["bill_id"], f"Returned from the ward: {reason}")
            db.execute("DELETE FROM dispense_batches WHERE id = ?", (d["id"],))
        db.execute("DELETE FROM bill_items WHERE id = ?", (line_id,))
        db.execute("UPDATE medications SET dispense_status = 'Pending', bill_id = NULL, dispense_note = ? WHERE id = ?",
                   (f"Returned: {reason}", line["medication_id"]))
        recalc(db, line["bill_id"])
        audit("ip_return", "bill_item", line_id)
        db.commit()
        flash(f"{line['description']} returned to stock and taken off the IP account.", "success")
    return redirect(url_for("ippharmacy.dispense", eid=line["encounter_id"]))


@ip.route("/patient/<int:pid>", methods=("GET", "POST"))
@saves_for("patient", stock=lambda pid: chosen_items("IP"))
@requires("pharmacy_ip", "view")
def issue(pid):
    r = need_store("IP")
    if r:
        return r
    st, opts = current_store("IP")
    db = get_db()
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    rows = [{}]
    show_reason = False
    from .ipd import current_admission
    adm = current_admission(db, pid)  # an admitted patient's items go onto the running IP account
    if request.method == "POST":
        require("pharmacy_ip", "create")
        rows = form_lines(request.form, ["item_id", "qty"])
        errors, lines, need = [], [], {}
        if adm and adm["final_at"]:
            errors.append("The final bill is prepared: IP Billing must reopen it before more items are charged.")
        if st is None:
            errors.append("No store is linked to the Inpatient Panel: set one up in Master → Stores & Taxes.")
        for n, row in enumerate(rows, 1):
            it = check_item(db, row["item_id"], errors, n)
            qty = check_qty(row["qty"], errors, n)
            if it and qty:
                need[it["id"]] = need.get(it["id"], 0) + qty
                lines.append((it, qty))
        if not rows:
            errors.append("Add the items to issue.")
        allergies = patient_allergies(db, pid)
        why = request.form.get("allergy_reason", "").strip()
        alerts = []
        for it, _ in lines:
            found = matches(db, pid, generic_of_item(db, it["id"]), allergies=allergies)
            if found:
                alerts.append((it, found))
        show_reason = bool(alerts)
        if alerts and not why:
            errors.append("Allergy alert – " + " · ".join(f"{it['brand_name']} matches " + "; ".join(describe(a) for a in found)
                                                          for it, found in alerts) + ". Give the reason to issue anyway.")
        if st:
            for iid, q_ in need.items():
                have = available(db, st["id"], iid)
                if q_ > have + 1e-9:
                    name = next(it["brand_name"] for it, _ in lines if it["id"] == iid)
                    errors.append(f"{name}: only {have:g} in {st['name']} (expired stock excluded).")
        if errors:
            for m in errors:
                flash(m, "error")
            rows = with_labels(db, rows)
        else:
            if adm:
                bid = adm["bill_id"]
            else:
                bid = new_bill(db, pid, None, "Pharmacy")
                db.execute("UPDATE bills SET store_id = ? WHERE id = ?", (st["id"], bid))
            bill_no = db.execute("SELECT bill_no FROM bills WHERE id = ?", (bid,)).fetchone()[0]
            for it, found in alerts:
                record_overrides(db, pid, found, "Dispense", it["brand_name"], why, bill_id=bid)
            for it, qty in lines:
                if not issue_line(db, bid, bill_no, st["id"], it, qty, it["brand_name"], p["mrn"]):
                    db.rollback()
                    flash(f"{it['brand_name']}: not enough stock any more; check the quantities again.", "error")
                    return redirect(request.url)
            recalc(db, bid)
            n = f"{len(lines)} item{'s' if len(lines) != 1 else ''}"
            if adm:
                audit("ip_issue", "bill", bid)
                db.commit()
                flash(f"{n} issued and charged to the IP account {bill_no}.", "success")
                return redirect(url_for("ippharmacy.dispense", eid=adm["encounter_id"]))
            audit("create", "bill", bid)
            db.commit()
            flash(f"Pharmacy invoice {bill_no} created for {n}.", "success")
            return redirect(url_for("ippharmacy.view", bid=bid))
    return render_template(
        "inv/doc_form.html", title=f"Issue to {p['full_name']} ({p['mrn']})", back=url_for("ippharmacy.index"),
        help=f"Items are issued from {st['name'] if st else '—'} first expiry first and billed at the batch selling price "
             + (f"onto the IP account of the admission {adm['encounter_no']}." if adm else "on a pharmacy invoice."),
        fields=[{"type": "static", "label": "Patient", "value": f"{p['full_name']} · {p['mrn']}"
                 + (f" · admitted, bed {adm['bed_no']} ({adm['ward']})" if adm else "")},
                {"type": "static", "label": "Store", "value": st["name"] if st else "—"}] +
               ([{"name": "allergy_reason", "label": "Reason to issue despite the allergy alert", "type": "textarea",
                  "value": request.form.get("allergy_reason"), "max": 300}] if show_reason else []),
        allergies=patient_allergies(db, pid), legacy_allergy=p["allergies"], allergy_nka=allergy_check(db, pid),
        allergy_details=url_for("ippharmacy.allergies", pid=pid, back=request.full_path),
        cols=[{"name": "item_id", "label": "Item", "type": "item"}, {"name": "uom", "label": "Unit", "type": "static", "fill": "uom"},
              {"name": "stock", "label": "In store", "type": "static", "fill": "stock", "cls": "right"},
              {"name": "sale", "label": "Price", "type": "static", "fill": "sale", "cls": "right"},
              {"name": "qty", "label": "Quantity", "type": "num"}],
        rows=rows, taxes=[], store_value=st["id"] if st else None,
        buttons=[("save", "Issue and bill", "primary")] if can("pharmacy_ip", "create") else [])
