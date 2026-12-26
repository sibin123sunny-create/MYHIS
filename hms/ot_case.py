"""The operation in theatre: WHO Surgical Safety Checklist, anaesthesia record, operation note, recovery.

Operation Theatre → *Theatre Cases* (menu `ot_case` view / edit, blueprint `otcase` /ot/case): one `ot_cases` row per
scheduled request, filled in order (each step needs the one before; times may be charted afterwards, in order):

1. *Sign in* (WHO, before anaesthesia): needs the ward pre-op sent (or an emergency booking); every check confirmed →
   request *In OT*, `in_room_at`.
2. *Time out* (WHO, before incision): team introduced, patient / site / procedure confirmed, antibiotic prophylaxis
   (time, or not applicable), critical events reviewed, imaging → `incision_at`.
   Anaesthesia record alongside: anaesthesia actually given (`anaesthesia_type_id`), start / end, airway, agents and
   drugs, timed vitals (`ot_case_vitals`, phase Intra-op), fluids, blood, blood loss, urine.
3. *Operation note*: the procedures actually done (`ot_case_procedures`, Surgery services with side – the final
   charge uses these), findings, details, complications, implants, specimens, drains, `surgery_end_at`.
4. *Sign out* (WHO): procedure recorded, counts correct (or the discrepancy and what was done), specimens labelled,
   equipment problems, recovery concerns → `out_of_room_at`, request *Recovery*.
5. *Recovery*: vitals with pain and Aldrete scores (`ot_case_vitals`, phase Recovery); discharge to Ward / ICU /
   Home / Day-care ward needs Aldrete ≥ 9 on the last entry (ICU excepted) → request *Completed*.
"""
import json
from datetime import datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import require, requires
from .site_masters import applies, place

bp = Blueprint("otcase", __name__, url_prefix="/ot/case")

TS = "%Y-%m-%d %H:%M:%S"
SIGN_IN = [("identity", "Patient has confirmed identity, site, procedure and consent"),
           ("site", "Site marked (or not applicable)"),
           ("machine", "Anaesthesia machine and medication check complete"),
           ("oximeter", "Pulse oximeter on the patient and working"),
           ("allergy", "Known allergies reviewed"),
           ("airway", "Difficult airway / aspiration risk assessed; equipment and help available if needed"),
           ("blood_loss", "Risk of blood loss > 500 mL (7 mL/kg in children) assessed; IV access and fluids planned")]
TIME_OUT = [("team", "All team members introduced by name and role"),
            ("confirm", "Surgeon, anaesthetist and nurse confirm patient, site and procedure"),
            ("critical", "Anticipated critical events reviewed (surgeon, anaesthetist, nursing: sterility, equipment)"),
            ("imaging", "Essential imaging displayed (or not applicable)")]
SIGN_OUT = [("recorded", "Name of the procedure recorded"),
            ("specimens", "Specimens labelled with the patient's name (or none)"),
            ("equipment", "Equipment problems addressed (or none)"),
            ("recovery", "Key concerns for recovery and management reviewed")]
AIRWAYS = ["Endotracheal tube", "Laryngeal mask", "Face mask", "Nasal cannula / none (regional or local)", "Tracheostomy"]
DESTINATIONS = ["Ward", "ICU", "Home", "Day-care ward"]
STEPS = ["sign_in", "time_out", "op_note", "sign_out", "recovery"]


def get_case(db, rid):
    return db.execute("SELECT * FROM ot_cases WHERE request_id = ?", (rid,)).fetchone()


def _time(f, key, back, label, default_now=True):
    raw = (f.get(key) or "").strip()
    if not raw:
        if default_now:
            return datetime.now().replace(second=0, microsecond=0)
        raise RuleError(f"Enter the {label}.", back=back)
    try:
        t = datetime.fromisoformat(raw)
    except ValueError:
        raise RuleError(f"Enter a valid {label}.", back=back)
    if t > datetime.now().replace(second=59):
        raise RuleError(f"The {label} can't be in the future.", back=back)
    return t


def _after(earlier, later, back, what):
    if earlier and later < datetime.strptime(earlier, TS):
        raise RuleError(f"The {what} can't be before {earlier[11:16]}.", back=back)


def _checks(f, items, back, step):
    missing = [label for k, label in items if not f.get(k)]
    if missing:
        raise RuleError(f"{step}: confirm every item – " + "; ".join(missing) + ".", back=back)
    return json.dumps({k: True for k, _ in items})


def actual_minutes(c):
    if c and c["in_room_at"] and c["out_of_room_at"]:
        return max(1, int((datetime.strptime(c["out_of_room_at"], TS) - datetime.strptime(c["in_room_at"], TS)).total_seconds() // 60))
    return None


@bp.route("/")
@requires("ot_case", "view")
def index():
    from .ot import REQ_SQL
    db = get_db()
    rows = db.execute(f"""{REQ_SQL} WHERE r.status IN ('Scheduled', 'In OT', 'Recovery')
                          OR (r.status = 'Completed' AND date(r.scheduled_start) = date('now', 'localtime'))
                          ORDER BY r.scheduled_start""").fetchall()
    cases = {x["request_id"]: x for x in db.execute("SELECT * FROM ot_cases")}
    preop = {x["request_id"]: x for x in db.execute("SELECT * FROM ot_preop")}
    return render_template("ot/cases.html", rows=rows, cases=cases, preop=preop)


@bp.route("/<int:rid>")
@requires("ot_case", "view")
def case(rid):
    from .allergies import patient_allergies
    from .ot import get_request, procedures
    from .ot_pac import latest_pac
    from .ot_tariff import anaesthesia_types, surgery_services
    db = get_db()
    r = get_request(rid)
    c = get_case(db, rid)
    preop = db.execute("SELECT * FROM ot_preop WHERE request_id = ?", (rid,)).fetchone()
    done = [dict(x) for x in db.execute("SELECT * FROM ot_case_procedures WHERE case_id = ? ORDER BY id", (c["id"],))] if c else []
    return render_template("ot/case.html", r=r, c=c, preop=preop, pac=latest_pac(db, rid), procs=procedures(db, rid),
                           done=done or [dict(p) for p in procedures(db, rid)],
                           vitals=db.execute("SELECT * FROM ot_case_vitals WHERE case_id = ? ORDER BY phase DESC, at",
                                             (c["id"],)).fetchall() if c else [],
                           allergies=patient_allergies(db, r["patient_id"]), sign_in=SIGN_IN, time_out=TIME_OUT,
                           sign_out=SIGN_OUT, airways=AIRWAYS, destinations=DESTINATIONS,
                           anaesthesia=anaesthesia_types(db), services=surgery_services(db),
                           sides=["N/A", "Left", "Right", "Bilateral"], minutes=actual_minutes(c),
                           now=datetime.now().strftime("%Y-%m-%dT%H:%M"), cssd_packs=cssd_packs(db, rid),
                           histo_services=db.execute(f"""SELECT v.id, v.code, v.name FROM services v
                               JOIN service_subcategories sc ON sc.id = v.subcategory_id
                               WHERE v.active = 1 AND sc.name IN ('Histopathology', 'Cytology')
                                   AND {applies('services', 'v', place(db))} ORDER BY v.name""").fetchall(),
                           implants=implant_uses(db, rid),
                           loaners=db.execute("SELECT id, loaner_no, name FROM cssd_loaners WHERE ot_request_id = ?",
                                              (rid,)).fetchall())


def cssd_packs(db, rid):
    """Sterile packs CSSD issued for this surgery (59a)."""
    return db.execute("""SELECT k.*, c.barcode, s.name AS set_name, s.implant FROM cssd_packs k
                         JOIN cssd_copies c ON c.id = k.copy_id JOIN cssd_sets s ON s.id = k.set_id
                         WHERE k.ot_request_id = ? ORDER BY s.name, c.barcode""", (rid,)).fetchall()


@bp.route("/<int:rid>/cssd", methods=("POST",))
@requires("ot_case", "edit")
def cssd_use(rid):
    """The theatre nurse confirms which issued packs were opened on the patient (traceability for recalls)."""
    from .cssd import log, now_str
    db = get_db()
    back = url_for("otcase.case", rid=rid)
    c = get_case(db, rid)
    if c is None:
        raise RuleError("Open the theatre case first.", back=back)
    used = {int(x) for x in request.form.getlist("pack_id") if x.isdigit()}
    issued = [k for k in cssd_packs(db, rid) if k["status"] == "Issued"]
    if not issued:
        raise RuleError("No issued packs are waiting to be confirmed.", back=back)
    n = 0
    for k in issued:
        if k["id"] in used:
            db.execute("""UPDATE cssd_packs SET status = 'Used', used_at = ?, used_by = ?, ot_case_id = ? WHERE id = ?""",
                       (now_str(), g.user["id"], c["id"], k["id"]))
            log(db, k["copy_id"], "Used", k["id"], note=f"OT case {c['id']}", user_id=g.user["id"])
            n += 1
        else:
            db.execute("UPDATE cssd_packs SET status = 'Returned unused' WHERE id = ?", (k["id"],))
            log(db, k["copy_id"], "Returned unused", k["id"], user_id=g.user["id"])
    audit("cssd_use", "ot_case", c["id"], f"{n} packs used")
    db.commit()
    flash(f"{n} packs recorded as used on the patient.", "success")
    return redirect(back)


@bp.route("/<int:rid>/note/print")
@requires("ot_case", "view")
def note_print(rid):
    """The operation note, printable for the file."""
    from .ot import get_request
    db = get_db()
    r = get_request(rid)
    c = get_case(db, rid)
    if c is None:
        abort(404)
    done = db.execute("SELECT * FROM ot_case_procedures WHERE case_id = ? ORDER BY id", (c["id"],)).fetchall()
    ana = db.execute("""SELECT c2.anaesthesia_start, c2.anaesthesia_end, c2.anaesthesia_note, c2.agents, c2.airway,
                               c2.airway_detail, t.name AS type_name, u.full_name AS by_name
                        FROM ot_cases c2 LEFT JOIN ot_anaesthesia_types t ON t.id = c2.anaesthesia_type_id
                        LEFT JOIN users u ON u.id = c2.anaesthesia_by WHERE c2.id = ?""", (c["id"],)).fetchone()
    audit("print", "ot_case", c["id"])
    db.commit()
    return render_template("ot/note_print.html", r=r, c=c, done=done, ana=ana, patient_print=True)


@bp.route("/<int:rid>/specimen", methods=("POST",))
@requires("ot_case", "edit")
def send_specimen(rid):
    """Send a surgical specimen to histopathology as a billed laboratory order (the pathology module receives it)."""
    from .orders import place_services
    from .ot import get_request
    db = get_db()
    r = get_request(rid)
    c = get_case(db, rid)
    back = url_for("otcase.case", rid=rid) + "#specimen"
    if c is None:
        raise RuleError("Open the theatre case first.", back=back)
    e = db.execute("SELECT * FROM encounters WHERE id = ? AND status != 'Cancelled'",
                   (r["encounter_id"],)).fetchone() if r["encounter_id"] else None
    if e is None:
        raise RuleError("The surgery request has no open visit: check the patient in first.", back=back)
    sid = request.form.get("service_id", type=int)
    site = request.form.get("site", "").strip()[:120]
    svc = db.execute("""SELECT v.* FROM services v JOIN service_subcategories sc ON sc.id = v.subcategory_id
                        WHERE v.id = ? AND v.active = 1 AND sc.name IN ('Histopathology', 'Cytology')""",
                     (sid,)).fetchone() if sid else None
    if svc is None:
        raise RuleError("Choose a histopathology or cytology service.", back=back)
    if not site:
        raise RuleError("Enter the specimen site.", back=back)
    _no, placed, errors = place_services(db, e, [(svc["id"], 1, "Routine", f"Surgical specimen: {site}")])
    if not placed:
        raise RuleError("; ".join(errors), back=back)
    if e["encounter_type"] == "IP":
        from .ipd import post_orders
        post_orders(db, e, placed)
    else:
        from .billing import bill_order, new_bill, recalc
        bid = new_bill(db, r["patient_id"], e, "Services")
        for oid in placed:
            bill_order(db, bid, oid)
        recalc(db, bid)
    audit("order", "ot_case", c["id"], f"specimen {svc['code']} site={site}")
    db.commit()
    flash(f"{svc['name']} ordered: the laboratory receives the specimen for {site}.", "success")
    return redirect(back)


@bp.route("/<int:rid>/<step>", methods=("POST",))
@requires("ot_case", "edit")
def save(rid, step):
    from .ot import get_request
    if step not in STEPS + ["vitals", "anaesthesia"]:
        abort(404)
    db = get_db()
    r = get_request(rid)
    c = get_case(db, rid)
    back = url_for("otcase.case", rid=rid) + f"#{step}"
    f = request.form
    who = g.user["id"]
    if step == "sign_in":
        if r["status"] != "Scheduled" or c is not None:
            raise RuleError(f"{r['request_no']} is {r['status'].lower()}: sign in is done once, for a scheduled operation.", back=back)
        pre = db.execute("SELECT sent_at FROM ot_preop WHERE request_id = ?", (rid,)).fetchone()
        if not (pre and pre["sent_at"]) and not r["schedule_override"]:
            raise RuleError("The ward hasn't sent the patient yet (Nursing → Pre-op Checklist).", back=back)
        checks = _checks(f, SIGN_IN, back, "Sign in")
        at = _time(f, "in_room_at", back, "time in theatre")
        db.execute("""INSERT INTO ot_cases (request_id, sign_in, sign_in_by, in_room_at, anaesthesia_type_id)
                      VALUES (?, ?, ?, ?, ?)""", (rid, checks, who, at.strftime(TS), r["anaesthesia_type_id"]))
        db.execute("UPDATE ot_requests SET status = 'In OT' WHERE id = ?", (rid,))
        msg = f"Signed in at {at.strftime('%H:%M')}: the patient is in theatre."
    else:
        if c is None:
            raise RuleError("Sign in first.", back=back)
        if step in ("time_out", "anaesthesia", "op_note", "sign_out") and r["status"] != "In OT":
            raise RuleError(f"{r['request_no']} is {r['status'].lower()}: theatre records are closed.", back=back)
        if step == "time_out":
            if c["time_out"]:
                raise RuleError("Time out is already recorded.", back=back)
            checks = json.loads(_checks(f, TIME_OUT, back, "Time out"))
            abx = f.get("antibiotic")
            if abx == "given":
                if not (f.get("antibiotic_detail") or "").strip():
                    raise RuleError("Enter the antibiotic, dose and time given.", back=back)
                checks["antibiotic"] = f.get("antibiotic_detail").strip()[:200]
            elif abx == "na":
                checks["antibiotic"] = "Not applicable"
            else:
                raise RuleError("Antibiotic prophylaxis: given within 60 minutes, or not applicable.", back=back)
            at = _time(f, "incision_at", back, "incision time")
            _after(c["in_room_at"], at, back, "incision")
            db.execute("UPDATE ot_cases SET time_out = ?, time_out_by = ?, incision_at = ? WHERE id = ?",
                       (json.dumps(checks), who, at.strftime(TS), c["id"]))
            msg = f"Time out done; incision at {at.strftime('%H:%M')}."
        elif step == "anaesthesia":
            an = f.get("anaesthesia_type_id", type=int)
            if not db.execute("SELECT 1 FROM ot_anaesthesia_types WHERE id = ?", (an,)).fetchone():
                raise RuleError("Choose the anaesthesia given.", back=back)
            airway = f.get("airway") if f.get("airway") in AIRWAYS else None
            start = _time(f, "anaesthesia_start", back, "anaesthesia start", default_now=False)
            _after(c["in_room_at"], start, back, "anaesthesia start")
            end = None
            if (f.get("anaesthesia_end") or "").strip():
                end = _time(f, "anaesthesia_end", back, "anaesthesia end")
                _after(start.strftime(TS), end, back, "anaesthesia end")
            nums = {}
            for k in ("crystalloid_ml", "colloid_ml", "blood_units_given", "blood_loss_ml", "urine_ml"):
                v = f.get(k, type=int) if (f.get(k) or "").strip() else None
                if v is not None and not 0 <= v <= 50000:
                    raise RuleError("Fluids and losses: whole numbers from 0.", back=back)
                nums[k] = v
            db.execute(f"""UPDATE ot_cases SET anaesthesia_type_id = ?, airway = ?, airway_detail = ?, agents = ?,
                           anaesthesia_start = ?, anaesthesia_end = ?, {', '.join(k + ' = ?' for k in nums)},
                           anaesthesia_note = ?, anaesthesia_by = ? WHERE id = ?""",
                       (an, airway, f.get("airway_detail", "").strip()[:100] or None, f.get("agents", "").strip()[:1000] or None,
                        start.strftime(TS), end.strftime(TS) if end else None, *nums.values(),
                        f.get("anaesthesia_note", "").strip()[:500] or None, who, c["id"]))
            msg = "Anaesthesia record saved."
        elif step == "op_note":
            if not c["time_out"]:
                raise RuleError("Do the time out before the operation note.", back=back)
            from .ot_tariff import SIDES, surgery_services
            svc = {s["id"]: s for s in surgery_services(db)}
            rows, seen = [], set()
            for sid, side in zip(f.getlist("service_id"), f.getlist("side")):
                if not sid:
                    continue
                sid = int(sid) if sid.isdigit() else 0
                if sid not in svc or (sid, side) in seen:
                    raise RuleError("Choose each procedure done once, from the Surgery list.", back=back)
                if side not in SIDES:
                    raise RuleError(f"Side of {svc[sid]['name']}: choose {', '.join(SIDES)}.", back=back)
                seen.add((sid, side))
                rows.append((svc[sid], side))
            if not rows:
                raise RuleError("Record the procedures done.", back=back)
            details = f.get("details", "").strip()[:4000]
            if not details:
                raise RuleError("Describe the operation (approach, steps, closure).", back=back)
            end = _time(f, "surgery_end_at", back, "end of surgery")
            _after(c["incision_at"], end, back, "end of surgery")
            db.execute("DELETE FROM ot_case_procedures WHERE case_id = ?", (c["id"],))
            for s, side in rows:
                db.execute("INSERT INTO ot_case_procedures (case_id, service_id, code, name, side) VALUES (?, ?, ?, ?, ?)",
                           (c["id"], s["id"], s["code"], s["name"], side))
            db.execute("""UPDATE ot_cases SET findings = ?, details = ?, complications = ?, implants = ?, specimens = ?,
                          drains = ?, surgery_end_at = ?, op_note_by = ?, op_note_at = datetime('now', 'localtime') WHERE id = ?""",
                       (f.get("findings", "").strip()[:2000] or None, details, f.get("complications", "").strip()[:1000] or None,
                        f.get("implants", "").strip()[:1000] or None, f.get("specimens", "").strip()[:500] or None,
                        f.get("drains", "").strip()[:300] or None, end.strftime(TS), who, c["id"]))
            msg = f"Operation note saved ({len(rows)} procedure{'s' if len(rows) != 1 else ''})."
        elif step == "sign_out":
            if not c["op_note_at"]:
                raise RuleError("Write the operation note before the sign out.", back=back)
            if not c["anaesthesia_start"]:
                raise RuleError("Complete the anaesthesia record (type and start time) before the sign out.", back=back)
            checks = json.loads(_checks(f, SIGN_OUT, back, "Sign out"))
            if f.get("counts") == "correct":
                checks["counts"] = "Correct"
            elif f.get("counts") == "discrepancy" and (f.get("counts_note") or "").strip():
                checks["counts"] = "Discrepancy: " + f.get("counts_note").strip()[:300]
            else:
                raise RuleError("Instrument, swab and needle counts: correct, or record the discrepancy and what was done.",
                                back=back)
            at = _time(f, "out_of_room_at", back, "time out of theatre")
            _after(c["surgery_end_at"], at, back, "time out of theatre")
            db.execute("UPDATE ot_cases SET sign_out = ?, sign_out_by = ?, out_of_room_at = ?, recovery_in_at = ? WHERE id = ?",
                       (json.dumps(checks), who, at.strftime(TS), at.strftime(TS), c["id"]))
            if not c["anaesthesia_end"]:
                db.execute("UPDATE ot_cases SET anaesthesia_end = ? WHERE id = ?", (at.strftime(TS), c["id"]))
            db.execute("UPDATE ot_requests SET status = 'Recovery' WHERE id = ?", (rid,))
            msg = f"Signed out at {at.strftime('%H:%M')}: the patient is in recovery."
        elif step == "vitals":
            phase = "Recovery" if r["status"] == "Recovery" else "Intra-op"
            if r["status"] not in ("In OT", "Recovery"):
                raise RuleError("Vitals are charted in theatre and in recovery.", back=back)
            at = _time(f, "at", back, "time")
            vals = {}
            for k, lo, hi in (("pulse", 20, 250), ("spo2", 50, 100), ("etco2", 5, 100), ("pain", 0, 10), ("aldrete", 0, 10)):
                v = f.get(k, type=int) if (f.get(k) or "").strip() else None
                if v is not None and not lo <= v <= hi:
                    raise RuleError(f"{k.upper() if k in ('spo2', 'etco2') else k.title()}: {lo}–{hi}.", back=back)
                vals[k] = v
            bp_ = f.get("bp", "").strip()[:15] or None
            if not bp_ and vals["pulse"] is None and vals["spo2"] is None:
                raise RuleError("Enter at least the BP, pulse or SpO2.", back=back)
            if phase == "Recovery" and vals["aldrete"] is None:
                raise RuleError("In recovery, score the Aldrete (0–10) with each entry.", back=back)
            db.execute(f"""INSERT INTO ot_case_vitals (case_id, phase, at, bp, {', '.join(vals)}, note, recorded_by)
                           VALUES (?, ?, ?, ?, {', '.join('?' * len(vals))}, ?, ?)""",
                       (c["id"], phase, at.strftime(TS), bp_, *vals.values(), f.get("note", "").strip()[:200] or None, who))
            msg = f"{phase} vitals at {at.strftime('%H:%M')} saved."
        elif step == "recovery":
            if r["status"] != "Recovery":
                raise RuleError("Discharge from recovery is after the sign out.", back=back)
            dest = f.get("destination")
            if dest not in DESTINATIONS:
                raise RuleError("Choose where the patient goes.", back=back)
            last = db.execute("""SELECT aldrete FROM ot_case_vitals WHERE case_id = ? AND phase = 'Recovery'
                                 ORDER BY at DESC, id DESC LIMIT 1""", (c["id"],)).fetchone()
            if last is None:
                raise RuleError("Chart the recovery vitals with the Aldrete score first.", back=back)
            if dest != "ICU" and (last["aldrete"] or 0) < 9:
                raise RuleError(f"The last Aldrete score is {last['aldrete']}: discharge needs 9 or more (or send to ICU).",
                                back=back)
            at = _time(f, "recovery_out_at", back, "discharge time")
            _after(c["recovery_in_at"], at, back, "discharge from recovery")
            db.execute("""UPDATE ot_cases SET recovery_out_at = ?, destination = ?, recovery_note = ?, recovery_by = ? WHERE id = ?""",
                       (at.strftime(TS), dest, f.get("recovery_note", "").strip()[:500] or None, who, c["id"]))
            db.execute("UPDATE ot_requests SET status = 'Completed' WHERE id = ?", (rid,))
            msg = f"Discharged from recovery to {dest.lower()} at {at.strftime('%H:%M')}: the operation is complete."
    audit(f"ot_{step}", "ot_request", rid)
    db.commit()
    flash(msg, "success")
    return redirect(back)


def implant_uses(db, rid):
    """Implants recorded on this surgery (59c-3), with the loaner set they came from."""
    return db.execute("""SELECT u.*, l.loaner_no, us.full_name AS recorded_name FROM ot_implant_uses u
                         LEFT JOIN cssd_loaners l ON l.id = u.loaner_id LEFT JOIN users us ON us.id = u.recorded_by
                         WHERE u.request_id = ? ORDER BY u.id""", (rid,)).fetchall()


@bp.route("/<int:rid>/implant", methods=("POST",))
@requires("ot_case", "edit")
def implant(rid):
    """Record an implant placed in the patient from its GS1 / UDI barcode (GTIN, lot, expiry, serial) – SFDA
    traceability; matched to Item Master by GTIN, else described by hand; lot or serial required."""
    from .drugs import parse_barcode
    from .ot import get_request
    db = get_db()
    back = url_for("otcase.case", rid=rid) + "#implants"
    r = get_request(rid)
    c = get_case(db, rid)
    if c is None:
        raise RuleError("Open the theatre case first.", back=back)
    f = request.form
    raw = (f.get("udi") or "").strip()
    parsed = parse_barcode(raw) if raw else None
    gtin = (parsed or {}).get("gtin")
    lot = " ".join((f.get("lot") or "").split())[:40] or (parsed or {}).get("lot")
    serial = " ".join((f.get("serial") or "").split())[:40] or (parsed or {}).get("serial")
    expiry = (f.get("expiry") or "")[:10] or (parsed or {}).get("expiry")
    item = None
    if parsed:
        marks = ", ".join("lower(?)" for _ in parsed["variants"])
        item = db.execute(f"SELECT * FROM drug_items WHERE lower(barcode) IN ({marks})", parsed["variants"]).fetchone()
    desc = " ".join((f.get("description") or "").split())[:120] or (item["brand_name"] if item else "")
    if not desc:
        raise RuleError("Scan the implant's barcode (UDI) or describe the implant.", back=back)
    if not lot and not serial:
        raise RuleError("Enter the lot or serial number from the implant package (UDI).", back=back)
    if expiry and expiry < datetime.now().strftime("%Y-%m-%d"):
        raise RuleError("This implant has expired: do not implant it.", back=back)
    qty = f.get("qty", type=int) or 1
    if not 1 <= qty <= 50:
        raise RuleError("Quantity: 1 to 50.", back=back)
    loaner = f.get("loaner_id", type=int) or None
    if loaner and not db.execute("SELECT 1 FROM cssd_loaners WHERE id = ? AND ot_request_id = ?", (loaner, rid)).fetchone():
        raise RuleError("Choose a loaner set of this surgery.", back=back)
    charge = None
    if item:  # the OT charge line of the same item, not yet linked to an implant record
        charge = db.execute("""SELECT x.id FROM ot_charge_items x WHERE x.request_id = ? AND x.item_id = ?
                               AND NOT EXISTS (SELECT 1 FROM ot_implant_uses u WHERE u.charge_item_id = x.id AND u.removed_at IS NULL)
                               ORDER BY x.id LIMIT 1""", (rid, item["id"])).fetchone()
    uid = db.execute("""INSERT INTO ot_implant_uses (request_id, ot_case_id, patient_id, encounter_id, item_id, description, gtin,
                                                    lot, serial, expiry, sfda_code, qty, site, udi_raw, loaner_id,
                                                    charge_item_id, recorded_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (rid, c["id"], r["patient_id"], r["encounter_id"], item["id"] if item else None, desc,
                      gtin or (item["barcode"] if item else None), lot, serial, expiry,
                      item["sfda_code"] if item else None, qty, " ".join((f.get("site") or "").split())[:80] or None,
                      (parsed or {}).get("raw"), loaner, charge["id"] if charge else None, g.user["id"])).lastrowid
    audit("ot_implant", "ot_request", rid, f"{desc} · {gtin or ''} · {lot or ''} · {serial or ''}")
    db.commit()
    flash(f"Implant recorded: {desc}.", "success")
    return redirect(back)


@bp.route("/<int:rid>/implant/<int:uid>/remove", methods=("POST",))
@requires("ot_case", "edit")
def implant_remove(rid, uid):
    """An implant record entered in error is kept with the reason, not deleted."""
    db = get_db()
    back = url_for("otcase.case", rid=rid) + "#implants"
    u = db.execute("SELECT * FROM ot_implant_uses WHERE id = ? AND request_id = ?", (uid, rid)).fetchone()
    if u is None:
        abort(404)
    reason = " ".join((request.form.get("reason") or "").split())[:200]
    if u["removed_at"]:
        raise RuleError("This implant record was already removed.", back=back)
    if len(reason) < 3:
        raise RuleError("Give the reason the implant record was entered in error.", back=back)
    db.execute("UPDATE ot_implant_uses SET removed_at = ?, removed_by = ?, removed_reason = ? WHERE id = ?",
               (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), g.user["id"], reason, uid))
    audit("ot_implant_remove", "ot_request", rid, reason)
    db.commit()
    flash("Implant record removed (kept with the reason).", "success")
    return redirect(back)
