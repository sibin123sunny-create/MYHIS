"""Medication administration record (MAR): nurses record each dose of an inpatient's medicines.

Blueprints: `mar` (/nursing/mar, menu `nursing_mar`) and `martimes` (/master/dose-times, menu `mar_times`).

The schedule is computed, not stored: each IP medication (prescribed on the admission's encounter) gives dose times
from its frequency (`med_frequency_times`: Scheduled times / PRN / STAT, every N days), from when it was prescribed
until its duration ("5 days"), stop or the end of the admission. A dose is stored only when the nurse records it
(`med_administrations`: Given / Held / Refused / Missed, one per medication and time); PRN doses are recorded when
given. Before *Given* the patient's allergies are checked again (going ahead needs a reason, kept in
`allergy_note`); a medicine the IP pharmacy has not issued yet gives a warning only.
"""
import json
import re
from datetime import date, datetime, time, timedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .db import audit, get_db
from .drugs import parse_barcode
from .errors import RuleError, json_endpoint
from .i18n import message as i18n_message
from .holds import saves_for
from .modules import requires

bp = Blueprint("mar", __name__, url_prefix="/nursing/mar")
times_bp = Blueprint("martimes", __name__, url_prefix="/master/dose-times")

TS = "%Y-%m-%d %H:%M:%S"
STATUSES = ["Given", "Held", "Refused", "Missed"]
KINDS = ["Scheduled", "PRN", "STAT"]
GRACE = timedelta(minutes=30)      # a dose time up to 30 min before prescribing still counts (first dose now)
OVERDUE = timedelta(minutes=60)    # a dose not recorded 1 h after its time is overdue
AHEAD = timedelta(hours=2)         # doses can be recorded up to 2 h before their time
DEFAULT_TIMES = {
    "OD (once daily)": ("Scheduled", "08:00", 1), "BD (twice daily)": ("Scheduled", "08:00|20:00", 1),
    "TDS (three times daily)": ("Scheduled", "08:00|14:00|20:00", 1),
    "QID (four times daily)": ("Scheduled", "06:00|12:00|18:00|22:00", 1), "HS (at bedtime)": ("Scheduled", "21:00", 1),
    "SOS (as needed)": ("PRN", None, 1), "Stat (once now)": ("STAT", None, 1), "Weekly": ("Scheduled", "08:00", 7),
}
DUR_RE = re.compile(r"(\d+)\s*(d|day|days|w|wk|wks|week|weeks|m|month|months)\b", re.I)
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def seed_times(db):
    if db.execute("SELECT COUNT(*) FROM med_frequency_times").fetchone()[0] == 0:
        db.executemany("INSERT OR IGNORE INTO med_frequency_times (frequency, kind, times, every_days) VALUES (?, ?, ?, ?)",
                       [(f, k, t, n) for f, (k, t, n) in DEFAULT_TIMES.items()])


def parse(ts):
    return datetime.strptime(ts[:19], TS)


def fmt(dt):
    return dt.strftime(TS)


def duration_days(text):
    """"5 days" → 5, "2 weeks" → 14, "1 month" → 30; None when it can't be read (until stopped)."""
    m = DUR_RE.search(text or "")
    if not m:
        return None
    unit = m[2].lower()[0]
    return int(m[1]) * (7 if unit == "w" else 30 if unit == "m" else 1)


def frequency_specs(db, a=None):
    """{frequency: dose times}; a location's own times (stage SM-2) replace the common ones for the patients admitted there."""
    from . import site_masters
    own = site_masters.texts(db, "med_frequency_times", site_masters.place(db, a))
    return {r["frequency"]: {**dict(r), **own.get(r["id"], {})} for r in db.execute("SELECT * FROM med_frequency_times WHERE active = 1 ORDER BY id")}


def spec_for(specs, frequency):
    """The dose times of a medication's frequency: exact value, else the same code ("TDS" in "TDS (…)")."""
    if not frequency:
        return None
    if frequency in specs:
        return specs[frequency]
    code = frequency.split()[0].upper()
    for f, s in specs.items():
        if f.split()[0].upper() == code:
            return s
    return None


def med_window(m, a):
    """(start, end) of a medication on this admission: prescribing time → duration / stop / end of admission."""
    start = parse(m["created_at"])
    ends = []
    days = duration_days(m["duration"])
    if days:
        ends.append(datetime.combine(start.date() + timedelta(days=days), time()))
    if m["status"] == "Stopped" and m["stopped_at"]:
        ends.append(parse(m["stopped_at"]))
    if a["discharged_at"]:
        ends.append(parse(a["discharged_at"]))
    return start, min(ends) if ends else None


def slots(m, spec, a, frm, to):
    """Scheduled dose times of medication `m` within [frm, to)."""
    if spec is None or spec["kind"] == "PRN":
        return []
    start, end = med_window(m, a)
    if spec["kind"] == "STAT":
        return [start] if frm <= start < to and (end is None or start < end) else []
    out = []
    times = [time(int(h), int(mi)) for h, mi in (t.split(":") for t in (spec["times"] or "").split("|") if TIME_RE.match(t))]
    every = max(spec["every_days"] or 1, 1)
    d = max(frm.date(), start.date())
    while d <= to.date():
        if (d - start.date()).days % every == 0:
            for t in times:
                at = datetime.combine(d, t)
                if frm <= at < to and at >= start - GRACE and (end is None or at < end):
                    out.append(at)
        d += timedelta(days=1)
    return sorted(out)


def ip_medications(db, a):
    return db.execute("""SELECT m.*, u.full_name AS by_name FROM medications m LEFT JOIN users u ON u.id = m.created_by
                         WHERE m.encounter_id = ? AND m.deleted = 0
                           AND NOT EXISTS (SELECT 1 FROM onc_cycle_drugs ocd WHERE ocd.medication_id = m.id)
                         ORDER BY m.status = 'Stopped', m.created_at, m.id""", (a["encounter_id"],)).fetchall()


def records(db, aid, frm, to):
    return db.execute("""SELECT x.*, u.full_name AS by_name, di.brand_name AS scanned_brand
                         FROM med_administrations x
                         LEFT JOIN users u ON u.id = x.recorded_by
                         LEFT JOIN drug_items di ON di.id = x.scanned_item_id
                         WHERE x.admission_id = ? AND x.deleted = 0 AND x.scheduled_at >= ? AND x.scheduled_at < ?
                         ORDER BY x.scheduled_at""", (aid, fmt(frm), fmt(to))).fetchall()


def dispensed_items_map(db, encounter_id):
    """{medication_id: [{item_id, brand_name, barcode, dose_id, generic_id}]} issued by pharmacy."""
    rows = db.execute("""SELECT bi.medication_id, di.id AS item_id, di.brand_name, di.barcode, di.dose_id,
                                dd.generic_id
                         FROM bill_items bi
                         JOIN bills b ON b.id = bi.bill_id
                         JOIN drug_items di ON di.id = bi.item_id
                         LEFT JOIN drug_doses dd ON dd.id = di.dose_id
                         WHERE b.encounter_id = ? AND b.status != 'Cancelled' AND bi.medication_id IS NOT NULL
                           AND bi.item_id IS NOT NULL
                         ORDER BY bi.id""", (encounter_id,)).fetchall()
    out, seen = {}, set()
    for r in rows:
        key = (r["medication_id"], r["item_id"])
        if key not in seen:
            seen.add(key)
            out.setdefault(r["medication_id"], []).append(dict(r))
    return out


def find_item_by_barcode(db, raw):
    """Return (drug_items row with generic/dose label, parsed dict) for a scanned barcode or GTIN."""
    parsed = parse_barcode(raw)
    if not parsed:
        return None, None
    variants = parsed["variants"]
    ph = ", ".join("lower(?)" for _ in variants)
    base = """SELECT i.*, d.generic_id, g.name AS generic,
                     g.name || ' ' || d.strength || ' ' || d.dosage_form AS dose_label
              FROM drug_items i
              LEFT JOIN drug_doses d ON d.id = i.dose_id
              LEFT JOIN drug_generics g ON g.id = d.generic_id"""
    row = db.execute(f"{base} WHERE lower(i.barcode) IN ({ph}) LIMIT 1", variants).fetchone()
    if row is None:
        row = db.execute(
            f"{base} WHERE i.active = 1 AND (lower(i.sfda_code) IN ({ph}) OR lower(i.code) IN ({ph})) LIMIT 1",
            variants + variants,
        ).fetchone()
    return row, parsed


def _med_matches_item(m, item, dispensed):
    """Evaluate Right Drug between prescribed medication `m`, scanned `item`, and dispensed brands."""
    disp = dispensed or []
    disp_ids = {d["item_id"] for d in disp}
    disp_names = ", ".join(d["brand_name"] for d in disp)
    if m["item_id"] and item["id"] == m["item_id"]:
        return True, "Exact brand match", None
    if disp_ids and item["id"] in disp_ids:
        return True, f"Dispensed brand match ({item['brand_name']})", None
    if m["dose_id"] and item["dose_id"] == m["dose_id"]:
        if disp_ids:
            return False, "Brand mismatch", (
                f"Scanned brand {item['brand_name']} differs from the IP pharmacy dispensed brand ({disp_names})."
            )
        if m["item_id"]:
            return False, "Brand mismatch", f"Scanned brand {item['brand_name']} differs from the prescribed brand."
        return True, f"Dose match ({item['brand_name']})", None
    if m["generic_id"] and item["generic_id"] == m["generic_id"]:
        return False, "Strength / dose mismatch", (
            f"Wrong strength or dosage form: scanned {item['brand_name']} ({item['dose_label'] or 'item'}) "
            f"instead of prescribed {m['drug']}."
        )
    if not m["generic_id"]:
        drug_l = (m["drug"] or "").lower()
        brand_head = (item["brand_name"] or "").split()[0].lower() if item["brand_name"] else ""
        gen_l = (item["generic"] or "").lower()
        if (gen_l and gen_l in drug_l) or (brand_head and len(brand_head) >= 4 and brand_head in drug_l):
            return True, f"Name match ({item['brand_name']})", None
    item_desc = f"{item['brand_name']} ({item['generic'] or item['item_type']})"
    return False, "Wrong medicine", f"Wrong medicine scanned: {item_desc} does not match prescribed {m['drug']}."


def five_rights_check(db, a, m, scheduled_at=None, given_at=None, dose=None, route=None,
                      patient_scan=None, med_scan=None, now_=None, dispensed=None):
    """Run closed-loop Five-Rights checks (Patient, Drug, Dose, Route, Time) and collect warnings."""
    now_ = now_ or datetime.now()
    warnings, blocked = [], False
    p_code = (patient_scan or "").strip().upper()[:80] or None
    m_raw = (med_scan or "").strip()[:120] or None

    # 1. Right Patient (wristband MRN)
    patient_scanned = False
    if p_code:
        if p_code == (a["mrn"] or "").upper():
            patient_scanned = True
            r_patient = {"ok": True, "status": "Verified", "detail": f"{a['patient_name']} ({a['mrn']})"}
        else:
            blocked = True
            other = db.execute("SELECT full_name, mrn FROM patients WHERE mrn = ? COLLATE NOCASE", (p_code,)).fetchone()
            who = f"{other['full_name']} ({other['mrn']})" if other else "unknown patient"
            msg = f"Wrong patient wristband: scanned {p_code} ({who}) instead of {a['patient_name']} ({a['mrn']})."
            warnings.append(msg)
            r_patient = {"ok": False, "status": "Wrong patient", "detail": msg}
    else:
        r_patient = {"ok": False, "status": "Not scanned", "detail": "Patient wristband was not scanned."}
        if m_raw:
            warnings.append("Patient wristband was not scanned (Right Patient unverified).")

    # 2. Right Drug (Item Master barcode / GTIN)
    item, parsed = find_item_by_barcode(db, m_raw) if m_raw else (None, None)
    med_scanned = bool(m_raw)
    if m_raw:
        if item is None:
            msg = f"Medicine barcode {parsed['code'] if parsed else m_raw} was not found in Item Master."
            warnings.append(msg)
            r_drug = {"ok": False, "status": "Unknown barcode", "detail": msg}
        else:
            ok, st, msg = _med_matches_item(m, item, dispensed)
            if msg:
                warnings.append(msg)
            r_drug = {"ok": ok, "status": st, "detail": item["brand_name"]}
            if parsed and parsed["expiry"] and parsed["expiry"] < now_.date().isoformat():
                exp_msg = f"Scanned medicine pack is expired (expiry {parsed['expiry']})."
                warnings.append(exp_msg)
                r_drug = {"ok": False, "status": "Expired pack", "detail": exp_msg}
    else:
        r_drug = {"ok": False, "status": "Not scanned", "detail": "Medicine barcode was not scanned."}

    # 3. Right Dose
    entered_dose = (dose if dose is not None else m["dose"] or "").strip()
    presc_dose = (m["dose"] or "").strip()
    if entered_dose and presc_dose and entered_dose.lower() != presc_dose.lower():
        msg = f"Dose entered ({entered_dose}) differs from prescribed dose ({presc_dose})."
        warnings.append(msg)
        r_dose = {"ok": False, "status": "Changed", "detail": f"{entered_dose} vs {presc_dose}"}
    else:
        r_dose = {"ok": True, "status": "Verified", "detail": entered_dose or presc_dose or "As prescribed"}

    # 4. Right Route
    entered_route = (route if route is not None else m["route"] or "").strip()
    presc_route = (m["route"] or "").strip()
    if entered_route and presc_route and entered_route.lower() != presc_route.lower():
        msg = f"Route selected ({entered_route}) differs from prescribed route ({presc_route})."
        warnings.append(msg)
        r_route = {"ok": False, "status": "Changed", "detail": f"{entered_route} vs {presc_route}"}
    else:
        r_route = {"ok": True, "status": "Verified", "detail": entered_route or presc_route or "As prescribed"}

    # 5. Right Time
    chk_at = given_at or now_
    if scheduled_at:
        if chk_at < scheduled_at - GRACE:
            msg = f"Time warning: {chk_at:%H:%M} is more than 30 min early for the {scheduled_at:%H:%M} dose."
            warnings.append(msg)
            r_time = {"ok": False, "status": "Early", "detail": f"{chk_at:%H:%M} vs {scheduled_at:%H:%M}"}
        elif chk_at > scheduled_at + OVERDUE:
            msg = f"Time warning: {scheduled_at:%H:%M} dose is overdue (recording at {chk_at:%H:%M})."
            warnings.append(msg)
            r_time = {"ok": False, "status": "Overdue", "detail": f"{chk_at:%H:%M} vs {scheduled_at:%H:%M}"}
        else:
            r_time = {"ok": True, "status": "On time", "detail": f"{scheduled_at:%H:%M}"}
    else:
        r_time = {"ok": True, "status": "PRN / Now", "detail": f"{chk_at:%H:%M}"}

    rights = {"patient": r_patient, "drug": r_drug, "dose": r_dose, "route": r_route, "time": r_time}
    return {
        "rights": rights,
        "warnings": warnings,
        "blocked": blocked,
        "patient_scanned": patient_scanned,
        "patient_scan_code": p_code,
        "med_scanned": med_scanned,
        "med_scan_code": parsed["code"] if parsed else m_raw,
        "scanned_item": dict(item) if item is not None else None,
        "scanned_item_id": item["id"] if item is not None else None,
        "lot": parsed["lot"] if parsed else None,
        "expiry": parsed["expiry"] if parsed else None,
    }


def _log_scan(db, aid, patient_id, stage, outcome, *, medication_id=None, administration_id=None,
              wristband_code=None, medicine_code=None, matched_item_id=None, warnings=None,
              override_reason=None):
    return db.execute(
        """INSERT INTO mar_scan_logs
           (admission_id, patient_id, medication_id, med_administration_id, scan_stage, wristband_code,
            medicine_code, matched_item_id, outcome, warnings, override_reason, scanned_by)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (aid, patient_id, medication_id, administration_id, stage, wristband_code, medicine_code,
         matched_item_id, outcome, "; ".join(warnings) if warnings else None, override_reason, g.user["id"]),
    ).lastrowid


def scan_logs_for(db, aid, limit=25):
    return db.execute(
        """SELECT l.*, m.drug AS med_drug, di.brand_name AS item_brand, u.full_name AS by_name
           FROM mar_scan_logs l
           LEFT JOIN medications m ON m.id = l.medication_id
           LEFT JOIN drug_items di ON di.id = l.matched_item_id
           LEFT JOIN users u ON u.id = l.scanned_by
           WHERE l.admission_id = ?
           ORDER BY l.id DESC LIMIT ?""",
        (aid, limit),
    ).fetchall()


def state(at, rec, now_):
    if rec:
        return rec["status"]
    if at < now_ - OVERDUE:
        return "Overdue"
    return "Due" if at <= now_ + AHEAD else "Later"


def chart(db, a, frm, to):
    """[{med, spec, kind, doses: [{at, rec, state}], prn: [records]}] for [frm, to)."""
    specs = frequency_specs(db, a)
    recs = {}
    for r in records(db, a["id"], frm, to):
        recs.setdefault(r["medication_id"], []).append(r)
    now_ = datetime.now()
    out = []
    for m in ip_medications(db, a):
        spec = spec_for(specs, m["frequency"])
        kind = spec["kind"] if spec else "PRN"
        mine = recs.get(m["id"], [])
        by_time = {r["scheduled_at"]: r for r in mine}
        doses = [{"at": at, "rec": by_time.pop(fmt(at), None)} for at in slots(m, spec, a, frm, to)]
        for d in doses:
            d["state"] = state(d["at"], d["rec"], now_)
        extra = sorted(by_time.values(), key=lambda r: r["scheduled_at"])  # PRN doses (and any off-schedule record)
        start, end = med_window(m, a)
        active = m["status"] == "Active" and (end is None or end > now_)
        if doses or extra or active:
            out.append({"med": m, "spec": spec, "kind": kind, "doses": doses, "prn": extra, "active": active,
                        "ends": end})
    return out


def _admission(aid):
    from .ipd import get_admission
    return get_admission(aid)


def _day(value):
    try:
        return date.fromisoformat(value) if value else date.today()
    except ValueError:
        return date.today()


# ---------------- patient MAR ----------------
@bp.route("/<int:aid>")
@requires("nursing_mar", "view")
def patient(aid):
    from .allergies import allergy_check, patient_allergies
    from .ipd import stay_days
    db = get_db()
    a = _admission(aid)
    day = _day(request.args.get("date"))
    frm = datetime.combine(day, time())
    rows = chart(db, a, frm, frm + timedelta(days=1))
    from .fields import lookups
    routes = lookups()["med_route"]
    return render_template("mar/patient.html", a=a, rows=rows, day=day, prev=day - timedelta(days=1),
                           next=day + timedelta(days=1), today=date.today(), days=stay_days, statuses=STATUSES,
                           routes=routes, allergies=patient_allergies(db, a["patient_id"]),
                           allergy_nka=allergy_check(db, a["patient_id"]),
                           allergy_meds=_allergy_meds(db, a, rows), now_hm=datetime.now().strftime("%H:%M"),
                           dispensed=dispensed_items_map(db, a["encounter_id"]),
                           scan_logs=scan_logs_for(db, aid))


def _allergy_meds(db, a, rows):
    """{medication id: [matching allergies described]} for the chart's medicines."""
    from .allergies import describe, matches, patient_allergies
    al = patient_allergies(db, a["patient_id"])
    out = {}
    for r in rows:
        found = matches(db, a["patient_id"], r["med"]["generic_id"], r["med"]["drug"], allergies=al)
        if found:
            out[r["med"]["id"]] = [describe(x) for x in found]
    return out


@bp.route("/<int:aid>/scan-check", methods=("POST",))
@saves_for("admission")
@requires("nursing_mar", "create")
@json_endpoint
def scan_check(aid):
    """Verify wristband MRN or medicine barcode/GTIN against the patient's MAR and log every scan/warning."""
    from .ipd import CURRENT
    db = get_db()
    a = _admission(aid)
    if a["status"] not in CURRENT:
        raise RuleError("The patient is not admitted.")
    data = request.get_json(silent=True) or request.form
    stage = (data.get("stage") or "").strip()
    if stage not in ("Wristband", "Medicine"):
        raise RuleError("Choose Wristband or Medicine scan.")
    w_code = (data.get("wristband_code") or "").strip().upper()[:80] or None
    if stage == "Wristband":
        if not w_code:
            raise RuleError("Scan or enter the patient wristband MRN barcode.")
        if w_code == (a["mrn"] or "").upper():
            _log_scan(db, aid, a["patient_id"], "Wristband", "Verified", wristband_code=w_code)
            db.commit()
            return jsonify({
                "ok": True, "stage": "Wristband", "outcome": "Verified", "right_patient": True,
                "mrn": a["mrn"], "patient_name": a["patient_name"], "warnings": [],
                "message": f"Right Patient verified: {a['patient_name']} ({a['mrn']}).",
            })
        other = db.execute("SELECT full_name, mrn FROM patients WHERE mrn = ? COLLATE NOCASE", (w_code,)).fetchone()
        who = f"{other['full_name']} ({other['mrn']})" if other else "unknown patient"
        warn = f"Wrong patient wristband: scanned {w_code} ({who}) instead of {a['patient_name']} ({a['mrn']})."
        _log_scan(db, aid, a["patient_id"], "Wristband", "Blocked", wristband_code=w_code, warnings=[warn])
        audit("mar_scan_block", "admission", aid)
        db.commit()
        return jsonify({
            "ok": True, "stage": "Wristband", "outcome": "Blocked", "right_patient": False,
            "warnings": [i18n_message(warn)], "message": i18n_message(warn),
        })

    m_code = (data.get("medicine_code") or "").strip()[:120]
    if not m_code:
        raise RuleError("Scan or enter the medicine barcode or GTIN.")
    item, parsed = find_item_by_barcode(db, m_code)
    day = _day(data.get("day"))
    frm = datetime.combine(day, time())
    rows = chart(db, a, frm, frm + timedelta(days=1))
    disp_map = dispensed_items_map(db, a["encounter_id"])
    req_mid = data.get("medication_id")
    target_row, target_dose = None, None
    if req_mid:
        try:
            req_mid = int(req_mid)
            target_row = next((r for r in rows if r["med"]["id"] == req_mid), None)
        except (TypeError, ValueError):
            req_mid = None
    if target_row is None and item is not None:
        # Match against the chart, prioritising medicines with due/overdue doses today.
        def _rank(r):
            ok, _st, _msg = _med_matches_item(r["med"], item, disp_map.get(r["med"]["id"]))
            has_due = any(d["state"] in ("Overdue", "Due") and not d["rec"] for d in r["doses"])
            return (0 if ok else 1, 0 if has_due else (1 if r["active"] else 2), r["med"]["id"])
        if rows:
            target_row = min(rows, key=_rank)
    if target_row is None and rows:
        target_row = next((r for r in rows if r["active"]), rows[0])

    if target_row is None:
        norm_m = parsed["code"] if parsed else m_code.upper()
        warn = "No medicines are active on this admission to match the scanned barcode."
        _log_scan(db, aid, a["patient_id"], "Medicine", "Blocked", wristband_code=w_code,
                  medicine_code=norm_m, matched_item_id=item["id"] if item else None, warnings=[warn])
        audit("mar_scan_warn", "admission", aid)
        db.commit()
        return jsonify({"ok": True, "stage": "Medicine", "outcome": "Blocked", "warnings": [i18n_message(warn)],
                        "message": i18n_message(warn)})

    m = target_row["med"]
    sched_at = None
    if data.get("scheduled_at"):
        try:
            sched_at = parse(data["scheduled_at"])
        except ValueError:
            sched_at = None
    if sched_at is None:
        due_doses = [d for d in target_row["doses"] if not d["rec"] and d["state"] in ("Due", "Overdue")]
        next_doses = [d for d in target_row["doses"] if not d["rec"]]
        target_dose = (due_doses or next_doses or [None])[0]
        sched_at = target_dose["at"] if target_dose else None
    given_at = None
    if data.get("given_time") and TIME_RE.match(str(data["given_time"]).strip()):
        hh, mm = map(int, str(data["given_time"]).strip().split(":"))
        given_at = datetime.combine(day, time(hh, mm))
    fr = five_rights_check(
        db, a, m, scheduled_at=sched_at, given_at=given_at,
        dose=data.get("dose"), route=data.get("route"),
        patient_scan=w_code, med_scan=m_code, dispensed=disp_map.get(m["id"]),
    )
    outcome = "Blocked" if fr["blocked"] else ("Warning" if fr["warnings"] else "Verified")
    _log_scan(
        db, aid, a["patient_id"], "Medicine", outcome,
        medication_id=m["id"], wristband_code=fr["patient_scan_code"],
        medicine_code=fr["med_scan_code"], matched_item_id=fr["scanned_item_id"],
        warnings=fr["warnings"],
    )
    if outcome != "Verified":
        audit("mar_scan_block" if outcome == "Blocked" else "mar_scan_warn", "admission", aid)
    db.commit()
    return jsonify({
        "ok": True, "stage": "Medicine", "outcome": outcome,
        "medication_id": m["id"], "drug": m["drug"],
        "kind": target_row["kind"],
        "scheduled_at": fmt(sched_at) if sched_at else None,
        "item": {"id": item["id"], "brand_name": item["brand_name"], "dose_label": item["dose_label"],
                 "barcode": item["barcode"]} if item is not None else None,
        "five_rights": fr["rights"],
        "warnings": [i18n_message(w) for w in fr["warnings"]],
        "message": i18n_message(fr["warnings"][0] if fr["warnings"]
                                else f"Five Rights verified for {m['drug']} ({item['brand_name']})."),
    })


def needs_double_check(db, m):
    """CP3: a high-alert or controlled medicine needs an independent double-check by a second person when given."""
    if not m["generic_id"]:
        return False
    r = db.execute("SELECT high_alert, controlled FROM drug_generics WHERE id = ?", (m["generic_id"],)).fetchone()
    return bool(r and (r["high_alert"] or r["controlled"]))


@bp.app_context_processor
def _double_check_helpers():
    def double_check_needed(m):
        return needs_double_check(get_db(), m) if "generic_id" in m.keys() else False

    def double_check_users():
        if "_dc_users" not in g:
            g._dc_users = get_db().execute("""SELECT id, full_name FROM users WHERE active = 1 AND username IS NOT NULL
                                              AND id != ? ORDER BY full_name""", (g.user["id"],)).fetchall()
        return g._dc_users
    return {"double_check_needed": double_check_needed, "double_check_users": double_check_users}


@bp.route("/<int:aid>/record", methods=("POST",))
@saves_for("admission")
@requires("nursing_mar", "create")
def record(aid):
    from .allergies import describe, matches
    from .ipd import CURRENT
    db = get_db()
    a = _admission(aid)
    f = request.form
    day = (f.get("scheduled_at") or f.get("day") or "")[:10]
    back = url_for("mar.patient", aid=aid, date=day or None)
    if (f.get("next") or "").startswith("/m/"):  # the staff mobile page returns to itself
        back = f.get("next")
    m = db.execute("SELECT * FROM medications WHERE id = ? AND encounter_id = ? AND deleted = 0",
                   (f.get("medication_id", type=int), a["encounter_id"])).fetchone()
    status = f.get("status")
    if a["status"] not in CURRENT:
        raise RuleError("The patient is not admitted.", back=back)
    if m is None:
        raise RuleError("Choose a medicine of this admission.", back=back)
    if db.execute("SELECT 1 FROM onc_cycle_drugs WHERE medication_id = ?", (m["id"],)).fetchone():
        raise RuleError("Chemotherapy is given on the oncology cycle page with the two-person bedside check.", back=back)
    if status not in STATUSES:
        raise RuleError("Choose what happened: given, held, refused or missed.", back=back)
    now_ = datetime.now()
    spec = spec_for(frequency_specs(db, a), m["frequency"])
    given_time = (f.get("given_time") or "").strip()
    if f.get("scheduled_at"):  # a scheduled dose: it must be one of the medicine's dose times
        try:
            at = parse(f["scheduled_at"])
        except ValueError:
            raise RuleError("Unknown dose time.", back=back)
        if at not in slots(m, spec, a, at - timedelta(minutes=1), at + timedelta(minutes=1)):
            raise RuleError(f"{m['drug']} has no dose at {at:%d %b %H:%M} (stopped, or not scheduled then).", back=back)
        if at > now_ + AHEAD:
            raise RuleError(f"The {at:%H:%M} dose is not due yet.", back=back)
    else:  # PRN / off-schedule: the dose is when it was given
        if status != "Given":
            raise RuleError("An as-needed dose is recorded when it is given.", back=back)
        if m["status"] != "Active":
            raise RuleError(f"{m['drug']} is stopped.", back=back)
        if not TIME_RE.match(given_time):
            raise RuleError("Enter the time it was given (HH:MM).", back=back)
        at = datetime.combine(_day(f.get("day")), time(*map(int, given_time.split(":"))))
        if at > now_ + timedelta(minutes=5):
            raise RuleError("The time given is in the future.", back=back)
    given_at = None
    if status == "Given":
        t = given_time or now_.strftime("%H:%M")
        if not TIME_RE.match(t):
            raise RuleError("Enter the time it was given (HH:MM).", back=back)
        given_at = datetime.combine(at.date() if f.get("scheduled_at") else at.date(), time(*map(int, t.split(":"))))
        if f.get("scheduled_at") and abs(given_at - at) > timedelta(hours=12):
            given_at = datetime.combine(now_.date(), given_at.time())
        if given_at > now_ + timedelta(minutes=5):
            raise RuleError("The time given is in the future.", back=back)
    reason = f.get("reason", "").strip()[:300] or None
    if status in ("Held", "Refused") and not reason:
        raise RuleError(f"Enter why the dose was {status.lower()}.", back=back)
    allergy_note = None
    if status == "Given":
        found = matches(db, a["patient_id"], m["generic_id"], m["drug"])
        if found:
            why = f.get("allergy_reason", "").strip()
            if not why:
                raise RuleError(f"{m['drug']} matches the patient's allergy ({'; '.join(describe(x) for x in found)}): "
                                "enter the reason to give it anyway.", back=back)
            allergy_note = f"{'; '.join(describe(x) for x in found)} – given because: {why[:300]}"
    unverified_reason, double_check = None, None
    if status == "Given" and needs_double_check(db, m):  # CP3: independent double-check by a second person
        from .controlled import witness_problem
        double_check = f.get("double_check_by", type=int)
        problem = witness_problem(db, double_check)
        if problem:
            raise RuleError(f"{m['drug']} is a high-alert or controlled medicine – independent double-check: {problem}",
                            back=back)
    if status == "Given":  # CP1: pharmacist verification
        from .clinpharm import required
        if m["verify_status"] == "Rejected":
            raise RuleError(f"{m['drug']} was rejected by the pharmacist: it can't be given. Ask the prescriber.", back=back)
        if required(db) and m["verify_status"] != "Verified":
            why = f.get("unverified_reason", "").strip()
            if not why:
                raise RuleError(f"{m['drug']} is waiting for pharmacist verification: enter the reason to give it now "
                                "(emergency or STAT first dose).", back=back)
            unverified_reason = why[:300]
    if db.execute("SELECT 1 FROM med_administrations WHERE medication_id = ? AND scheduled_at = ? AND deleted = 0",
                  (m["id"], fmt(at))).fetchone():
        raise RuleError(f"The {at:%H:%M} dose of {m['drug']} is already recorded.", back=back)
    dose_val = ((f.get("dose") or m["dose"] or "").strip()[:60] or None) if given_at else None
    route_val = ((f.get("route") or m["route"] or "").strip()[:40] or None) if given_at else None
    p_scan = (f.get("patient_scan_code") or "").strip()
    m_scan = (f.get("med_scan_code") or "").strip()
    override_reason = (f.get("override_reason") or "").strip()[:300] or None
    disp_map = dispensed_items_map(db, a["encounter_id"])
    scan_used = bool(p_scan or m_scan)
    fr = five_rights_check(
        db, a, m, scheduled_at=at if f.get("scheduled_at") else None, given_at=given_at,
        dose=dose_val, route=route_val, patient_scan=p_scan, med_scan=m_scan,
        now_=now_, dispensed=disp_map.get(m["id"]),
    ) if scan_used else None
    if fr and fr["blocked"]:
        _log_scan(db, aid, a["patient_id"], "Record", "Blocked", medication_id=m["id"],
                  wristband_code=fr["patient_scan_code"], medicine_code=fr["med_scan_code"],
                  matched_item_id=fr["scanned_item_id"], warnings=fr["warnings"])
        audit("mar_scan_block", "admission", aid)
        db.commit()
        flash(fr["warnings"][0], "error")
        return redirect(back)
    barcode_warnings = None
    if fr and status == "Given" and fr["warnings"]:
        if not override_reason:
            _log_scan(db, aid, a["patient_id"], "Record", "Blocked", medication_id=m["id"],
                      wristband_code=fr["patient_scan_code"], medicine_code=fr["med_scan_code"],
                      matched_item_id=fr["scanned_item_id"], warnings=fr["warnings"])
            audit("mar_scan_warn", "admission", aid)
            db.commit()
            flash(" ".join(fr["warnings"]) + " Enter a barcode override reason to give it anyway.", "error")
            return redirect(back)
        barcode_warnings = "; ".join(fr["warnings"])
    five_rights_json = json.dumps(fr["rights"], separators=(",", ":")) if fr else None
    xid = db.execute("""INSERT INTO med_administrations
                        (medication_id, admission_id, scheduled_at, status, given_at, dose, route, reason,
                         allergy_note, patient_scanned, patient_scan_code, med_scanned, med_scan_code,
                         scanned_item_id, five_rights, barcode_warnings, override_reason, recorded_by, recorded_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (m["id"], aid, fmt(at), status, fmt(given_at) if given_at else None,
                      dose_val, route_val, reason, allergy_note,
                      1 if (fr and fr["patient_scanned"]) else 0,
                      fr["patient_scan_code"] if fr else None,
                      1 if (fr and fr["med_scanned"]) else 0,
                      fr["med_scan_code"] if fr else None,
                      fr["scanned_item_id"] if fr else None,
                      five_rights_json,
                      barcode_warnings,
                      override_reason if barcode_warnings else None,
                      g.user["id"], fmt(now_))).lastrowid
    if double_check:
        db.execute("UPDATE med_administrations SET double_check_by = ? WHERE id = ?", (double_check, xid))
    if unverified_reason:
        db.execute("UPDATE med_administrations SET unverified_reason = ? WHERE id = ?", (unverified_reason, xid))
        audit("mar_unverified", "med_administration", xid)
    if fr:
        outcome = "Overridden" if barcode_warnings else "Verified"
        _log_scan(db, aid, a["patient_id"], "Record", outcome, medication_id=m["id"],
                  administration_id=xid, wristband_code=fr["patient_scan_code"],
                  medicine_code=fr["med_scan_code"], matched_item_id=fr["scanned_item_id"],
                  warnings=fr["warnings"], override_reason=override_reason if barcode_warnings else None)
        if barcode_warnings:
            audit("mar_override", "med_administration", xid)
    audit("record", "med_administration", xid)
    db.commit()
    msg = f"{m['drug']} {at:%H:%M}: {status.lower()}."
    if barcode_warnings:
        flash(msg + " Barcode warning overridden and logged.", "warning")
    elif status == "Given" and m["dispense_status"] != "Dispensed" and m["supply"] != "Patient's own":
        flash(msg + " Note: the IP pharmacy has not issued this medicine yet.", "warning")
    else:
        flash(msg, "success")
    return redirect(back)


@bp.route("/entry/<int:xid>/delete", methods=("POST",))
@requires("nursing_mar", "delete")
def delete(xid):
    from .recycle import soft_delete
    db = get_db()
    x = db.execute("SELECT * FROM med_administrations WHERE id = ? AND deleted = 0", (xid,)).fetchone()
    if x is None:
        abort(404)
    soft_delete(db, "med_administration", xid)
    db.commit()
    flash("Dose entry removed (entered in error). It can be restored from Master → Deleted Records.", "success")
    return redirect(url_for("mar.patient", aid=x["admission_id"], date=x["scheduled_at"][:10]))


@bp.route("/<int:aid>/print")
@requires("nursing_mar", "print")
def print_day(aid):
    from .allergies import describe, patient_allergies
    from .ipd import stay_days
    db = get_db()
    a = _admission(aid)
    day = _day(request.args.get("date"))
    frm = datetime.combine(day, time())
    audit("print_mar", "admission", aid)
    db.commit()
    return render_template("mar/print.html", a=a, rows=chart(db, a, frm, frm + timedelta(days=1)), day=day,
                           days=stay_days, allergies=[describe(x) for x in patient_allergies(db, a["patient_id"])],
                           printed_at=fmt(datetime.now()))


# ---------------- station: doses due now ----------------
@bp.route("/")
@requires("nursing_mar", "view")
def station():
    from .ipd import inpatients, stations
    from .nursing_shift import _station, assignments
    db = get_db()
    st = _station(db)
    now_ = datetime.now()
    frm, to = now_ - timedelta(hours=12), now_ + timedelta(hours=4)
    rows = inpatients(db, "AND sn.id = ?", [st["id"]]) if st else []
    assigned = assignments(db, [r["id"] for r in rows])
    out = []
    for a in rows:
        doses = [(r, d) for r in chart(db, a, frm, to) for d in r["doses"] if d["state"] in ("Overdue", "Due")]
        out.append({"a": a, "doses": doses, "nurse": assigned.get(a["id"])})
    out.sort(key=lambda x: (x["nurse"] is None or x["nurse"]["nurse_id"] != g.user["id"], x["a"]["bed_no"]))
    return render_template("mar/station.html", rows=out, station=st, stations=stations(db), now=now_,
                           overdue=sum(1 for x in out for _r, d in x["doses"] if d["state"] == "Overdue"),
                           due=sum(1 for x in out for _r, d in x["doses"] if d["state"] == "Due"))


# ---------------- Master → Dose Times ----------------
@times_bp.route("/")
@requires("mar_times", "view")
def index():
    db = get_db()
    freqs = [r[0] for r in db.execute("""SELECT value FROM lookups WHERE category = 'med_frequency' AND active = 1
                                         ORDER BY sort, id""")]
    specs = {r["frequency"]: r for r in db.execute("SELECT * FROM med_frequency_times")}
    for f_ in specs:
        if f_ not in freqs:
            freqs.append(f_)
    return render_template("mar/times.html", freqs=freqs, specs=specs, kinds=KINDS)


def _read_times(freq, kind, text, every):
    """(times 'HH:MM|HH:MM' or None, every N days, error or None)."""
    raw = [t.strip() for t in re.split(r"[|,; ]+", text or "") if t.strip()]
    every = max(min(every or 1, 31), 1)
    bad = [t for t in raw if not TIME_RE.match(t)]
    if bad:
        return None, every, f"{freq}: write times as HH:MM (not {', '.join(bad)})."
    if kind == "Scheduled" and not raw:
        return None, every, f"{freq}: enter at least one time, or make it PRN."
    return "|".join(sorted({f"{int(t.split(':')[0]):02d}:{t.split(':')[1]}" for t in raw})) if kind == "Scheduled" else None, every, None


@times_bp.route("/<int:rid>/locations", methods=("GET", "POST"))
@requires("mar_times", "view")
def locations(rid):
    """One frequency's times at chosen locations (stage SM-2)."""
    from . import site_masters
    from .i18n import tr
    db = get_db()
    r = db.execute("SELECT * FROM med_frequency_times WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)

    def read(f):
        kind = f.get("kind") if f.get("kind") in KINDS else "Scheduled"
        times, every, error = _read_times(r["frequency"], kind, f.get("times", ""), f.get("every_days", type=int))
        return {"kind": kind, "times": times, "every_days": every}, [error] if error else []

    def show(v):
        text = (v["times"] or "").replace("|", ", ") if v["kind"] == "Scheduled" else v["kind"]
        return text + (" · " + tr("every %(n)s days", n=v["every_days"]) if v["every_days"] > 1 else "")
    inputs = [{"name": "kind", "label": "Kind", "options": KINDS, "value": r["kind"]},
              {"name": "times", "label": "Times", "value": (r["times"] or "").replace("|", ", "), "placeholder": "08:00, 20:00"},
              {"name": "every_days", "label": "Every … days", "type": "number", "value": r["every_days"]}]
    return site_masters.texts_page(db, "med_frequency_times", rid, inputs, read, dict(r), show, "mar_times",
                                   tr("Dose times per location: %(name)s", name=r["frequency"]),
                                   tr("The chart of a patient follows the times of the location of the admission. Doses already recorded stay as they are."),
                                   url_for("martimes.index"), "med_frequency_times")


@times_bp.route("/", methods=("POST",))
@requires("mar_times", "edit")
def save():
    db = get_db()
    back = url_for("martimes.index")
    n = 0
    for i, freq in enumerate(request.form.getlist("frequency")):
        freq = freq.strip()[:80]
        kind = request.form.get(f"kind_{i}", "Scheduled")
        if not freq or kind not in KINDS:
            continue
        times, every, error = _read_times(freq, kind, request.form.get(f"times_{i}", ""), request.form.get(f"every_{i}", type=int))
        if error:
            raise RuleError(error, back=back)
        db.execute("""INSERT INTO med_frequency_times (frequency, kind, times, every_days, active) VALUES (?, ?, ?, ?, 1)
                      ON CONFLICT (frequency) DO UPDATE SET kind = excluded.kind, times = excluded.times,
                      every_days = excluded.every_days, active = 1""", (freq, kind, times, every))
        n += 1
    audit("update", "med_frequency_times")
    db.commit()
    flash(f"Dose times saved ({n} frequencies).", "success")
    return redirect(back)
