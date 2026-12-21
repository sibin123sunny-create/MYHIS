"""Dialysis D2: a visit and a bill per session, with sections.

Each session runs on a visit: the patient's admission when admitted (charges go to the IP account), the front office's
open visit of the day when there is one, otherwise the unit opens one at arrival on the *Dialysis* encounter type (no
consultation fee; the ordering nephrologist; the order visit's payer when the policy is still valid). Insured patients
whose payer contract holds the dialysis service need the insurer's block approval (`dialysis_approvals`: approval
number, sessions, validity, optional amount per session); each session uses one, and without one the patient is checked
in as self pay or not at all (fail open: no contract rule = no approval needed).

The session bill (type *Dialysis*, DLB numbers; inpatients: the IP account) has four sections: the session charge
(HD / HDF / acute HD / SLED service by modality, priced by the payer's price list, at the approved amount when the
approval gives one), consumables issued from the dialysis sub-store (kit per modality or single items, first expiry
first), medicines given in the session from unit stock (the standing medicines of the order are copied onto the visit
when due) and the laboratory tests ordered on the session visit. Payment is taken at the front office / cashier.
"""
from datetime import date

from flask import abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires
from .dialysis import bp, SHIFTS, _session, open_visit

ENCOUNTER_TYPE = "Dialysis"
SERVICES = {"HD": ("HD01", "Haemodialysis session", 900), "HDF": ("HD02", "Haemodiafiltration session", 1100),
            "Acute HD": ("HD03", "Acute haemodialysis session", 1200), "SLED": ("HD04", "SLED session", 1500)}
SECTIONS = ["Dialysis session", "Consumables", "Medicines", "Laboratory", "Other"]
SEED_ITEMS = [("HD-DIALYSER", "Dialyser, high-flux 1.8 m²", "Consumable", "Piece", 95),
              ("HD-BLOODLINE", "Blood tubing set (arterial + venous)", "Consumable", "Piece", 45),
              ("HD-NEEDLE", "AV fistula needles 16G (pair)", "Consumable", "Pair", 20),
              ("HD-BICARB", "Bicarbonate concentrate cartridge", "Consumable", "Piece", 35)]
SEED_KIT = [("HD-DIALYSER", 1), ("HD-BLOODLINE", 1), ("HD-NEEDLE", 1), ("HD-BICARB", 1)]
WARN_DAYS, WARN_LEFT = 7, 2


def seed_dialysis_billing(db):
    """Modality services (Service Master → OP Procedures → Dialysis), the Dialysis encounter type, the dialysis
    sub-store with starter consumables and the HD / HDF kits – each only when missing."""
    cat = db.execute("SELECT id FROM service_categories WHERE name = 'OP Procedures'").fetchone()
    if cat:
        sub = db.execute("SELECT id FROM service_subcategories WHERE category_id = ? AND name = 'Dialysis'", (cat["id"],)).fetchone()
        sub_id = sub["id"] if sub else db.execute(
            "INSERT INTO service_subcategories (category_id, name, sort_order) VALUES (?, 'Dialysis', 80)", (cat["id"],)).lastrowid
        for code, name, price in SERVICES.values():
            db.execute("INSERT OR IGNORE INTO services (code, name, category_id, subcategory_id, price) VALUES (?, ?, ?, ?, ?)",
                       (code, name, cat["id"], sub_id, price))
    if not db.execute("SELECT 1 FROM encounter_types WHERE name = ?", (ENCOUNTER_TYPE,)).fetchone():
        db.execute("INSERT INTO encounter_types (name, base_type, follow_up, sort_order) VALUES (?, 'OP', 0, 900)",
                   (ENCOUNTER_TYPE,))
    if db.execute("SELECT 1 FROM inv_stores WHERE is_dialysis = 1").fetchone() is None:
        main = db.execute("SELECT id FROM inv_stores WHERE name = 'General Main Store'").fetchone()
        if main is not None and not db.execute("SELECT 1 FROM inv_stores WHERE name = 'Dialysis Sub-Store'").fetchone():
            db.execute("""INSERT INTO inv_stores (name, code, store_type, main_store_id, is_dialysis)
                          VALUES ('Dialysis Sub-Store', 'HDU', 'Sub', ?, 1)""", (main["id"],))
    ids = {}
    for code, name, kind, uom, price in SEED_ITEMS:
        r = db.execute("SELECT id FROM drug_items WHERE code = ?", (code,)).fetchone()
        ids[code] = r["id"] if r else db.execute(
            """INSERT INTO drug_items (code, brand_name, item_type, uom, pack, price, track_expiry, active)
               VALUES (?, ?, ?, ?, 'Each', ?, 1, 1)""", (code, name, kind, uom, price)).lastrowid
    if not db.execute("SELECT 1 FROM dialysis_kit_items LIMIT 1").fetchone():
        for modality in ("HD", "HDF"):
            db.executemany("INSERT OR IGNORE INTO dialysis_kit_items (modality, item_id, qty) VALUES (?, ?, ?)",
                           [(modality, ids[c], q) for c, q in SEED_KIT])


def dialysis_store(db):
    return db.execute("SELECT * FROM inv_stores WHERE is_dialysis = 1 AND active = 1 ORDER BY id LIMIT 1").fetchone()


def service_for(db, modality):
    code = SERVICES.get(modality or "HD", SERVICES["HD"])[0]
    return db.execute("SELECT * FROM services WHERE code = ? AND active = 1", (code,)).fetchone()


# ---------------- approvals ----------------

def approval_used(db, aid):
    return db.execute("""SELECT COUNT(*) FROM dialysis_sessions WHERE approval_id = ?
                         AND status IN ('Scheduled', 'In progress', 'Completed')""", (aid,)).fetchone()[0]


def usable_approval(db, dp_id, insurance_id, day=None):
    """The approval valid on the day with sessions left (oldest expiring first), or None."""
    day = day or date.today().isoformat()
    for a in db.execute("""SELECT * FROM dialysis_approvals WHERE dp_id = ? AND status = 'Active' AND valid_from <= ?
                           AND valid_to >= ? AND (insurance_id IS NULL OR insurance_id = ?) ORDER BY valid_to, id""",
                        (dp_id, day, day, insurance_id)).fetchall():
        if a["sessions_approved"] - approval_used(db, a["id"]) > 0:
            return a
    return None


def needs_approval(db, e, modality):
    """True when the visit's payer contract holds the session service for approval (fail open)."""
    if e is None or e["payer_type"] != "Insurance" or e["encounter_type"] != "OP":
        return False
    from .contracts import approval_needed
    svc = service_for(db, modality)
    return bool(svc) and approval_needed(db, e, service=svc, amount=svc["price"] or 0)[0] == "Approval required"


# ---------------- the session's visit ----------------

def _payer(db, o, patient_id):
    """(payer_type, insurance_id, corporate_id) for a new session visit: the order visit's payer while its policy is
    valid; else the patient's valid policy; else self pay."""
    today = date.today().isoformat()
    def valid(ins_id):
        pol = db.execute("SELECT * FROM patient_insurance WHERE id = ? AND deleted = 0", (ins_id,)).fetchone() if ins_id else None
        return pol is not None and (not pol["ins_valid_to"] or pol["ins_valid_to"] >= today) and \
            (not pol["ins_valid_from"] or pol["ins_valid_from"] <= today)
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (o["encounter_id"],)).fetchone() if o and o["encounter_id"] else None
    if e is not None and e["payer_type"] == "Insurance" and valid(e["insurance_id"]):
        return "Insurance", e["insurance_id"], None
    if e is not None and e["payer_type"] == "Corporate" and e["corporate_id"]:
        return "Corporate", None, e["corporate_id"]
    if e is None or e["payer_type"] == "Insurance":
        for pol in db.execute("SELECT id FROM patient_insurance WHERE patient_id = ? AND deleted = 0 ORDER BY id DESC",
                              (patient_id,)).fetchall():
            if valid(pol["id"]):
                return "Insurance", pol["id"], None
    return "Self pay", None, None


def copy_standing_meds(db, s, e):
    """Copy the order's standing session medicines that are due onto the session visit (given from unit stock: not
    sent to the pharmacy). Returns the names."""
    from .dialysis_orders import MED_GAP_DAYS
    from .emr import insert_medication
    if not s["dorder_id"]:
        return []
    names = []
    for m in db.execute("SELECT * FROM dialysis_order_meds WHERE order_id = ? AND active = 1", (s["dorder_id"],)).fetchall():
        last = db.execute("""SELECT MAX(g.given_at) FROM dialysis_session_meds g JOIN dialysis_order_meds om ON om.id = g.order_med_id
                             WHERE om.drug = ? AND g.session_id IN (SELECT id FROM dialysis_sessions WHERE dp_id = ?)""",
                          (m["drug"], s["dp_id"])).fetchone()[0]
        gap = MED_GAP_DAYS.get(m["schedule"], 0)
        if last and gap and (date.today() - date.fromisoformat(last[:10])).days < gap:
            continue
        if db.execute("SELECT 1 FROM medications WHERE encounter_id = ? AND dialysis_order_med_id = ? AND deleted = 0",
                      (e["id"], m["id"])).fetchone():
            continue
        mid = insert_medication(db, s["patient_id"], e, {
            "drug": m["drug"], "generic_id": m["generic_id"], "dose_id": m["dose_id"], "item_id": m["item_id"],
            "dose": m["dose"], "route": m["route"], "frequency": None, "duration": None,
            "instructions": f"Dialysis session {s['session_no']} ({m['schedule']})" + (f" – {m['instructions']}" if m["instructions"] else ""),
            "start_date": date.today().isoformat()})
        db.execute("""UPDATE medications SET dispense_status = NULL, supply = 'Dialysis unit', dialysis_order_med_id = ?,
                      verify_status = 'Verified' WHERE id = ?""", (m["id"], mid))
        audit("create", "medication", mid, m["drug"])
        names.append(m["drug"])
    return names


def session_visit(db, s, self_pay=False, required=True):
    """The session's visit, opened or linked now (see the module notes). Raises RuleError when it can't be; with
    required=False a missing ordering doctor only leaves the session without a visit (charged later)."""
    from .ipd import current_admission
    back = url_for("dialysis.session", sid=s["id"])
    if s["encounter_id"]:
        return db.execute("SELECT * FROM encounters WHERE id = ?", (s["encounter_id"],)).fetchone()
    o = db.execute("SELECT * FROM dialysis_orders WHERE id = ?", (s["dorder_id"],)).fetchone() if s["dorder_id"] else None
    if o is None:
        from .dialysis_orders import active_order
        o = active_order(db, s["patient_id"])
    adm = current_admission(db, s["patient_id"])
    created = 0
    if adm is not None:
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (adm["encounter_id"],)).fetchone()
    else:
        e = open_visit(db, s["patient_id"])
    if e is None:
        from .encounters import create_encounter
        dp = db.execute("SELECT * FROM dialysis_patients WHERE id = ?", (s["dp_id"],)).fetchone()
        doctor = (o["doctor_id"] if o else None) or dp["presc_doctor_id"]
        if not doctor:
            if not required:
                flash("The session is not linked to a visit (no ordering nephrologist): check the patient in at the front office to charge it.", "warning")
                return None
            raise RuleError("No ordering nephrologist: the doctor signs a dialysis order from the EMR first.", back=back)
        payer, ins_id, corp_id = ("Self pay", None, None) if self_pay else _payer(db, o, s["patient_id"])
        t = db.execute("SELECT id FROM encounter_types WHERE name = ?", (ENCOUNTER_TYPE,)).fetchone()
        data = {"doctor_id": doctor, "encounter_type": "OP", "visit_type": "Follow-up", "payer_type": payer,
                "insurance_id": ins_id, "corporate_id": corp_id,
                "encounter_type_id": t["id"] if t else None, "encounter_type_name": ENCOUNTER_TYPE,
                "chief_complaint": f"{(o['modality'] if o else None) or s['modality'] or 'HD'} session {s['session_no']}"}
        eid = create_encounter(db, s["patient_id"], data, bill=False)
        e = db.execute("SELECT * FROM encounters WHERE id = ?", (eid,)).fetchone()
        created = 1
    modality = s["modality"] or (o["modality"] if o else None) or "HD"
    approval_id = None
    if needs_approval(db, e, modality):
        a = usable_approval(db, s["dp_id"], e["insurance_id"])
        if a is None:
            raise RuleError("The insurer's approval for dialysis sessions is missing or used up: record the approval "
                            "(Dialysis → Insurance approvals) or check the patient in as self pay.", back=back)
        approval_id = a["id"]
    db.execute("""UPDATE dialysis_sessions SET encounter_id = ?, visit_created = ?, approval_id = ?, modality = ?,
                  dorder_id = COALESCE(dorder_id, ?) WHERE id = ?""",
               (e["id"], created, approval_id, modality, o["id"] if o else None, s["id"]))
    s2 = db.execute("SELECT * FROM dialysis_sessions WHERE id = ?", (s["id"],)).fetchone()
    copied = copy_standing_meds(db, s2, e)
    if copied:
        flash("Session medicines due: " + ", ".join(copied), "info")
    return e


# ---------------- the session bill ----------------

def session_bill(db, s, e):
    """(bill id, bill no) the session's charges go on: the IP account for an admitted patient, else the session's own
    Dialysis bill (made now if missing or cancelled)."""
    from .billing import new_bill
    if e["encounter_type"] == "IP":
        from .ipd import admission_of, can_order
        ok, why = can_order(db, e)
        if not ok:
            raise RuleError(why, back=url_for("dialysis.session", sid=s["id"]))
        a = admission_of(db, e["id"])
        return a["bill_id"], a["bill_no"]
    cur = db.execute("SELECT bill_id FROM dialysis_sessions WHERE id = ?", (s["id"],)).fetchone()["bill_id"]  # s may be stale
    if cur:
        b = db.execute("SELECT * FROM bills WHERE id = ?", (cur,)).fetchone()
        if b and b["status"] != "Cancelled":
            return b["id"], b["bill_no"]
    bid = new_bill(db, s["patient_id"], e, "Dialysis")
    db.execute("UPDATE dialysis_sessions SET bill_id = ? WHERE id = ?", (bid, s["id"]))
    audit("create", "bill", bid)
    return bid, db.execute("SELECT bill_no FROM bills WHERE id = ?", (bid,)).fetchone()[0]


def bill_order(db, bid, oid):
    o = db.execute("SELECT o.*, s.sbs_code FROM service_orders o LEFT JOIN services s ON s.id = o.service_id WHERE o.id = ?",
                   (oid,)).fetchone()
    db.execute("""INSERT INTO bill_items (bill_id, service, description, qty, rate, amount, order_id, code_system, item_code)
                  VALUES (?, 'order', ?, ?, ?, ?, ?, ?, ?)""",
               (bid, f"{o['category_name']} – {o['service_name']} ({o['service_code']})", o["qty"], o["rate"], o["amount"], oid,
                "SBS" if o["sbs_code"] else None, o["sbs_code"]))
    db.execute("UPDATE service_orders SET bill_id = ? WHERE id = ?", (bid, oid))


def charge_session(db, sid):
    """Charge a completed session once (see the module notes). Returns a note when not (fully) charged."""
    from .billing import recalc
    from .contracts import HELD
    from .orders import place_services
    s = db.execute("SELECT * FROM dialysis_sessions WHERE id = ?", (sid,)).fetchone()
    if s["order_id"]:
        return None
    svc = service_for(db, s["modality"])
    if svc is None:
        return "Not charged: the dialysis service of this modality is missing or inactive in the Service Master."
    e = db.execute("SELECT * FROM encounters WHERE id = ? AND status != 'Cancelled'", (s["encounter_id"],)).fetchone() \
        if s["encounter_id"] else open_visit(db, s["patient_id"])
    if e is None:
        return "Not charged: the patient has no open visit today. Check the patient in at the front office, then post the charge from the session."
    _no, placed, problems = place_services(db, e, [(svc["id"], 1, "Routine", s["session_no"])], repeat=True)
    if not placed:
        return "Not charged: " + "; ".join(problems)
    oid = placed[0]
    db.execute("UPDATE dialysis_sessions SET order_id = ?, encounter_id = ? WHERE id = ?", (oid, e["id"], sid))
    audit("charge", "dialysis_session", sid)
    if s["approval_id"]:
        a = db.execute("SELECT * FROM dialysis_approvals WHERE id = ?", (s["approval_id"],)).fetchone()
        db.execute("UPDATE service_orders SET approval_status = 'Approved', approval_no = ? WHERE id = ?", (a["approval_no"], oid))
        if a["amount_per_session"]:
            db.execute("UPDATE service_orders SET rate = ?, amount = ? WHERE id = ?", (a["amount_per_session"], a["amount_per_session"], oid))
    o = db.execute("SELECT * FROM service_orders WHERE id = ?", (oid,)).fetchone()
    if e["encounter_type"] == "IP":
        from .ipd import post_orders
        post_orders(db, e, [oid])
        return None
    if e["payer_type"] == "Insurance" and o["approval_status"] in HELD:
        return "The session charge needs the insurer's approval: it waits at Billing → New invoice."
    bid, _bno = session_bill(db, s, e)
    bill_order(db, bid, oid)
    if s["visit_created"]:  # laboratory tests ordered on the session visit go on the same bill
        for x in db.execute("""SELECT id, approval_status FROM service_orders WHERE encounter_id = ? AND bill_id IS NULL
                               AND status = 'Ordered' AND id != ?""", (e["id"], oid)).fetchall():
            if not (e["payer_type"] == "Insurance" and x["approval_status"] in HELD):
                bill_order(db, bid, x["id"])
    recalc(db, bid)
    return None


def issue_item(db, s, e, item_id, qty, kind, medication_id=None):
    """Issue a consumable / medicine from the dialysis sub-store onto the session bill (first expiry first)."""
    from .billing import recalc
    from .pharmacy import issue_line
    back = url_for("dialysis.session", sid=s["id"]) + "#items"
    store = dialysis_store(db)
    if store is None:
        raise RuleError("No dialysis sub-store is set up (Master → Stores & Taxes).", back=back)
    item = db.execute("SELECT * FROM drug_items WHERE id = ? AND active = 1", (item_id,)).fetchone()
    if item is None:
        raise RuleError("Choose an item.", back=back)
    if qty is None or not 0 < qty <= 100:
        raise RuleError("Quantity must be more than 0 and at most 100.", back=back)
    bid, bno = session_bill(db, s, e)
    mrn = db.execute("SELECT mrn FROM patients WHERE id = ?", (s["patient_id"],)).fetchone()[0]
    line = issue_line(db, bid, bno, store["id"], item, qty, f"{item['brand_name']} – dialysis {s['session_no']}", mrn,
                      medication_id=medication_id)
    if line is False:
        raise RuleError(f"Not enough {item['brand_name']} in {store['name']}: request it from the main store.", back=back)
    db.execute("""INSERT INTO dialysis_session_items (session_id, kind, item_id, qty, bill_id, bill_item_id, medication_id, issued_by)
                  VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (s["id"], kind, item_id, qty, bid, line, medication_id, g.user["id"]))
    recalc(db, bid)
    audit("issue", "dialysis_session", s["id"], f"{item['brand_name']} × {qty:g}")


def store_items(db):
    """Items with usable stock in the dialysis sub-store (for the pickers)."""
    st = dialysis_store(db)
    if st is None:
        return []
    return db.execute("""SELECT i.id, i.code, i.brand_name, i.item_type, i.uom, SUM(b.qty) AS on_hand FROM stock_batches b
                         JOIN drug_items i ON i.id = b.item_id WHERE b.store_id = ? AND b.qty > 0 AND i.active = 1
                         AND (b.expiry_date IS NULL OR b.expiry_date >= date('now', 'localtime'))
                         GROUP BY i.id ORDER BY i.brand_name""", (st["id"],)).fetchall()


def bill_sections(db, s):
    """{section: [lines]} of the session's bill (or the session's lines on the IP account)."""
    secs = {k: [] for k in SECTIONS}
    if s["encounter_id"] is None:
        return secs, None
    if s["bill_id"]:
        b = db.execute("SELECT * FROM bills WHERE id = ?", (s["bill_id"],)).fetchone()
        lines = db.execute("""SELECT i.*, o.category_name, o.service_code FROM bill_items i LEFT JOIN service_orders o ON o.id = i.order_id
                              WHERE i.bill_id = ? ORDER BY i.id""", (b["id"],)).fetchall()
    else:  # inpatient: only this session's lines on the IP account
        b = None
        lines = db.execute("""SELECT i.*, o.category_name, o.service_code FROM bill_items i LEFT JOIN service_orders o ON o.id = i.order_id
                              WHERE i.id IN (SELECT bill_item_id FROM dialysis_session_items WHERE session_id = ?)
                                 OR (i.order_id IS NOT NULL AND i.order_id = ?) ORDER BY i.id""",
                           (s["id"], s["order_id"] or 0)).fetchall()
    kinds = {r["bill_item_id"]: r["kind"] for r in db.execute(
        "SELECT bill_item_id, kind FROM dialysis_session_items WHERE session_id = ?", (s["id"],))}
    for ln in lines:
        if ln["order_id"] and ln["order_id"] == s["order_id"]:
            secs["Dialysis session"].append(ln)
        elif ln["id"] in kinds:
            secs["Consumables" if kinds[ln["id"]] == "Consumable" else "Medicines"].append(ln)
        elif ln["order_id"] and ln["category_name"] == "Laboratory":
            secs["Laboratory"].append(ln)
        elif ln["medication_id"]:
            secs["Medicines"].append(ln)
        else:
            secs["Other"].append(ln)
    return secs, b


# ---------------- routes ----------------

@bp.route("/today")
@requires(("dialysis", "encounters"), "view")
def today():
    """Today's dialysis patients by shift (front office and unit): arrival, payer, approval left, check-in."""
    db = get_db()
    day = date.today().isoformat()
    rows = db.execute("""SELECT s.*, p.full_name AS patient_name, p.mrn, c.code AS chair_code, e.encounter_no, e.payer_type,
                                b.bill_no, b.status AS bill_status
                         FROM dialysis_sessions s JOIN patients p ON p.id = s.patient_id JOIN dialysis_chairs c ON c.id = s.chair_id
                         LEFT JOIN encounters e ON e.id = s.encounter_id LEFT JOIN bills b ON b.id = s.bill_id
                         WHERE s.session_date = ? AND s.status != 'Cancelled' AND p.deleted = 0
                         ORDER BY CASE s.shift WHEN 'Morning' THEN 1 WHEN 'Afternoon' THEN 2 ELSE 3 END, c.code""", (day,)).fetchall()
    by_shift = {sh: [r for r in rows if r["shift"] == sh] for sh in SHIFTS}
    return render_template("dialysis/today.html", by_shift=by_shift, shifts=SHIFTS, day=day,
                           can_arrive=can("dialysis", "create") or can("encounters", "create"))


@bp.route("/session/<int:sid>/arrive", methods=("POST",))
@requires(("dialysis", "encounters"), "create")
def arrive(sid):
    """Check the patient in for the session: opens / links the session's visit (approval checked)."""
    db = get_db()
    s = db.execute("SELECT * FROM dialysis_sessions WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    back = request.form.get("back") == "today" and url_for("dialysis.today") or url_for("dialysis.session", sid=sid)
    if s["status"] != "Scheduled" or s["arrived_at"]:
        raise RuleError("The patient is already checked in, or the session is closed.", back=back)
    if s["session_date"] != date.today().isoformat():
        raise RuleError("Patients are checked in on the day of the session.", back=back)
    dp = db.execute("SELECT presc_signed_at FROM dialysis_patients WHERE id = ?", (s["dp_id"],)).fetchone()
    if not dp["presc_signed_at"]:
        raise RuleError("The nephrologist must sign the dialysis prescription before the first session.", back=back)
    e = session_visit(db, s, self_pay=bool(request.form.get("self_pay")))
    db.execute("UPDATE dialysis_sessions SET arrived_at = datetime('now', 'localtime'), arrived_by = ? WHERE id = ?",
               (g.user["id"], sid))
    audit("arrive", "dialysis_session", sid, e["encounter_no"])
    db.commit()
    flash(f"Checked in on visit {e['encounter_no']} ({e['payer_type'] or 'Self pay'}).", "success")
    return redirect(back)


@bp.route("/approvals", methods=("GET", "POST"))
@requires(("dialysis", "billing", "ins_preauth"), "create")
def approvals():
    """Insurer block approvals of dialysis sessions (per patient and policy)."""
    db = get_db()
    if request.method == "POST":
        f = request.form
        back = url_for("dialysis.approvals")
        if f.get("cancel_id"):
            a = db.execute("SELECT * FROM dialysis_approvals WHERE id = ? AND status = 'Active'", (f.get("cancel_id", type=int),)).fetchone()
            if a is None:
                raise RuleError("This approval is not active.", back=back)
            if approval_used(db, a["id"]):
                raise RuleError("Sessions already use this approval: it can't be cancelled.", back=back)
            db.execute("UPDATE dialysis_approvals SET status = 'Cancelled' WHERE id = ?", (a["id"],))
            audit("cancel", "dialysis_approval", a["id"])
            db.commit()
            flash("Approval cancelled.", "success")
            return redirect(back)
        dp = db.execute("""SELECT d.*, p.full_name FROM dialysis_patients d JOIN patients p ON p.id = d.patient_id
                           WHERE d.id = ? AND p.deleted = 0""", (f.get("dp_id", type=int),)).fetchone()
        problems = []
        if dp is None:
            problems.append("Choose the dialysis patient.")
        ins_id = f.get("insurance_id", type=int)
        if dp and ins_id and not db.execute("SELECT 1 FROM patient_insurance WHERE id = ? AND patient_id = ? AND deleted = 0",
                                            (ins_id, dp["patient_id"])).fetchone():
            problems.append("Choose one of the patient's policies.")
        no = (f.get("approval_no") or "").strip()[:60]
        if not no:
            problems.append("Enter the insurer's approval number.")
        n = f.get("sessions_approved", type=int)
        if n is None or not 1 <= n <= 60:
            problems.append("Approved sessions must be between 1 and 60.")
        vf, vt = (f.get("valid_from") or "")[:10], (f.get("valid_to") or "")[:10]
        try:
            if date.fromisoformat(vt) < date.fromisoformat(vf):
                problems.append("The approval cannot end before it starts.")
        except ValueError:
            problems.append("Enter the approval's validity dates.")
        amount = f.get("amount_per_session", type=finite_float)
        if (f.get("amount_per_session") or "").strip() and (amount is None or amount <= 0):
            problems.append("The approved amount per session must be more than 0.")
        if problems:
            for m in problems[1:]:
                flash(m, "error")
            raise RuleError(problems[0], back=back)
        aid = db.execute("""INSERT INTO dialysis_approvals (dp_id, patient_id, insurance_id, approval_no, sessions_approved, valid_from,
                                valid_to, amount_per_session, note, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (dp["id"], dp["patient_id"], ins_id, no, n, vf, vt, amount,
                          (f.get("note") or "").strip()[:300] or None, g.user["id"])).lastrowid
        audit("create", "dialysis_approval", aid, no)
        db.commit()
        flash(f"Approval {no} recorded: {n} sessions.", "success")
        return redirect(back)
    rows = db.execute("""SELECT a.*, p.full_name AS patient_name, p.mrn, i.ins_company, i.ins_policy_number
                         FROM dialysis_approvals a JOIN patients p ON p.id = a.patient_id
                         LEFT JOIN patient_insurance i ON i.id = a.insurance_id
                         WHERE p.deleted = 0 ORDER BY a.status = 'Active' DESC, a.valid_to DESC, a.id DESC LIMIT 300""").fetchall()
    today_s = date.today().isoformat()
    shown = []
    for a in rows:
        used = approval_used(db, a["id"])
        left = a["sessions_approved"] - used
        days_left = (date.fromisoformat(a["valid_to"]) - date.today()).days
        state = ("Cancelled" if a["status"] == "Cancelled" else "Expired" if a["valid_to"] < today_s else
                 "Used up" if left <= 0 else "Running out" if left <= WARN_LEFT or days_left <= WARN_DAYS else "Active")
        shown.append({"a": a, "used": used, "left": left, "state": state})
    patients = db.execute("""SELECT d.id, p.full_name, p.mrn, d.patient_id FROM dialysis_patients d JOIN patients p ON p.id = d.patient_id
                             WHERE d.status IN ('Active', 'On hold') AND p.deleted = 0 ORDER BY p.full_name""").fetchall()
    policies = db.execute("""SELECT i.id, i.patient_id, i.ins_company, i.ins_policy_number FROM patient_insurance i
                             WHERE i.deleted = 0 AND i.patient_id IN (SELECT patient_id FROM dialysis_patients)
                             ORDER BY i.id DESC""").fetchall()
    return render_template("dialysis/approvals.html", rows=shown, patients=patients, policies=policies, today=today_s)


@bp.route("/kits", methods=("GET", "POST"))
@requires("dialysis", "view")
def kits():
    """Consumables kit per modality (issued in one go from the dialysis sub-store)."""
    from .dialysis_orders import MODALITIES
    db = get_db()
    if request.method == "POST":
        if not can("dialysis", "edit"):
            abort(403)
        f = request.form
        back = url_for("dialysis.kits")
        if f.get("remove_id"):
            db.execute("DELETE FROM dialysis_kit_items WHERE id = ?", (f.get("remove_id", type=int),))
            audit("delete", "dialysis_kit_item", f.get("remove_id", type=int))
            db.commit()
            flash("Removed from the kit.", "success")
            return redirect(back)
        modality, qty = f.get("modality"), f.get("qty", type=finite_float)
        item = db.execute("SELECT * FROM drug_items WHERE id = ? AND active = 1", (f.get("item_id", type=int),)).fetchone()
        if modality not in MODALITIES or item is None:
            raise RuleError("Choose the modality and the item.", back=back)
        if qty is None or not 0 < qty <= 100:
            raise RuleError("Quantity must be more than 0 and at most 100.", back=back)
        db.execute("""INSERT INTO dialysis_kit_items (modality, item_id, qty) VALUES (?, ?, ?)
                      ON CONFLICT (modality, item_id) DO UPDATE SET qty = excluded.qty""", (modality, item["id"], qty))
        audit("edit", "dialysis_kit", None, f"{modality}: {item['brand_name']} × {qty:g}")
        db.commit()
        flash("Kit saved.", "success")
        return redirect(back)
    rows = db.execute("""SELECT k.*, i.code, i.brand_name, i.uom FROM dialysis_kit_items k JOIN drug_items i ON i.id = k.item_id
                         ORDER BY k.modality, i.brand_name""").fetchall()
    items = db.execute("""SELECT id, code, brand_name FROM drug_items WHERE active = 1 AND item_type IN ('Consumable', 'Medicine', 'Surgical', 'General')
                          ORDER BY brand_name""").fetchall()
    return render_template("dialysis/kits.html", rows=rows, items=items, modalities=MODALITIES, store=dialysis_store(db))


@bp.route("/session/<int:sid>/items", methods=("POST",))
@requires("dialysis", "edit")
def issue(sid):
    """Issue the modality's kit or one item to the session (consumables section of the bill)."""
    db = get_db()
    s = db.execute("SELECT * FROM dialysis_sessions WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    back = url_for("dialysis.session", sid=sid) + "#items"
    if s["status"] not in ("In progress", "Completed") or not s["encounter_id"]:
        raise RuleError("Consumables are issued once the session has started.", back=back)
    if s["status"] == "Completed" and s["session_date"] != date.today().isoformat():
        raise RuleError("Consumables of an earlier day's session are corrected at billing.", back=back)
    e = db.execute("SELECT * FROM encounters WHERE id = ?", (s["encounter_id"],)).fetchone()
    if request.form.get("kit"):
        kit = db.execute("SELECT * FROM dialysis_kit_items WHERE modality = ?", (s["modality"] or "HD",)).fetchall()
        if not kit:
            raise RuleError("No kit is set up for this modality (Dialysis → Kits).", back=back)
        if db.execute("SELECT 1 FROM dialysis_session_items WHERE session_id = ? AND kind = 'Consumable'", (sid,)).fetchone():
            raise RuleError("Consumables are already issued to this session: add single items instead.", back=back)
        for k in kit:
            issue_item(db, s, e, k["item_id"], k["qty"], "Consumable")
        db.commit()
        flash("Kit issued.", "success")
        return redirect(back)
    issue_item(db, s, e, request.form.get("item_id", type=int), request.form.get("qty", type=finite_float), "Consumable")
    db.commit()
    flash("Item issued.", "success")
    return redirect(back)


@bp.route("/session/<int:sid>/bill-print")
@requires("dialysis", "print")
def bill_print(sid):
    """The session bill with its sections (patient print)."""
    db = get_db()
    s = _session(db, sid)
    secs, b = bill_sections(db, s)
    audit("print_bill", "dialysis_session", sid, s["session_no"])
    db.commit()
    return render_template("dialysis/bill_print.html", s=s, secs=secs, b=b, sections=SECTIONS)
