"""Blood Bank → Blood Requests (phase 58c-1): the doctor's blood request for a patient, the patient's sample
(ABO / Rh, antibody screen), unit selection and cross-match, reservation.

- Request (`bb_requests` + `bb_request_items`): from the EMR chart (`bbreqdoc`, emr_patients consult) or the
  surgery request (`ot_request_id`, red cells prefilled from its blood units); priority, indication, Hb, required
  by, consent confirmed.
- Sample (`bb_patient_samples`): received by the blood bank with when / by whom it was taken; group and antibody
  screen entered on this page (setting *Blood Bank*, saved as authorised) or on the Laboratory → Cross-match
  worklist (setting *Laboratory*, a second user authorises). A group that differs from the patient's earlier
  authorised group is refused (wrong blood in tube); the sample is valid for `bb_settings.sample_valid_hours`.
- Units (`bb_crossmatches`): released, unexpired units the patient may receive (`unit_allowed`: compatibility and the
  two-sample rule) are selected and **reserved** at once (guarded update, so two users can't take one unit). Red
  cells and whole blood need a cross-match (Immediate spin / IAT / Electronic; IAT when the antibody screen is
  positive); plasma, platelets and cryoprecipitate are group-selected (no cross-match). An incompatible result or a
  cancelled cross-match frees the unit.

Blueprints `bbreq` (/blood-bank/requests, menu `bb_requests` view / edit / issue / override) and `bbreqdoc`
(/emr/blood, menu `emr_patients`; `bbreqdoc.view` and `bbreqdoc.label` are shared with the blood bank).
"""
from datetime import date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..diagnostics import next_no
from ..errors import RuleError
from ..modules import can, requires
from . import (
    ABO_GROUPS, ANTIBODY_SCREENS, REQUEST_CATEGORIES, REQUEST_PRIORITIES, RH_TYPES, XM_METHODS, XM_RESULTS,
    bb_setting, din_display, donor_group_text, now_str, patient_group, release_expired_reservations, result_source,
    selection_group, unit_allowed,
)

bp = Blueprint("bbreq", __name__, url_prefix="/blood-bank/requests")
doc = Blueprint("bbreqdoc", __name__, url_prefix="/emr/blood")

TABS = {"open": "Open", "completed": "Completed", "cancelled": "Cancelled"}
NEEDS_XM = ("Red Cells", "Whole Blood")
MAX_UNITS = 20

REQ_SQL = """SELECT r.*, p.full_name AS patient_name, p.full_name_ar AS patient_name_ar, p.mrn, p.gender,
                    p.date_of_birth, p.blood_group AS registered_group, e.encounter_no, e.encounter_type,
                    d.full_name AS doctor_name, o.request_no AS ot_request_no, u.full_name AS created_name
             FROM bb_requests r JOIN patients p ON p.id = r.patient_id LEFT JOIN encounters e ON e.id = r.encounter_id
             LEFT JOIN doctors d ON d.id = r.doctor_id LEFT JOIN ot_requests o ON o.id = r.ot_request_id
             LEFT JOIN users u ON u.id = r.created_by"""


def get_request(db, rid):
    r = db.execute(f"{REQ_SQL} WHERE r.id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    return r


def sample_valid(db, s):
    """Is the sample still valid for cross-matching (taken within the validity period)?"""
    hours = bb_setting(db, "sample_valid_hours") or 72
    return db.execute("SELECT datetime(?, ?) >= datetime('now', 'localtime')",
                      (s["taken_at"], f"+{int(hours)} hours")).fetchone()[0] == 1


def request_state(db, r):
    """Items with reserved counts, samples, the current valid authorised sample, cross-matches."""
    items = db.execute("SELECT * FROM bb_request_items WHERE request_id = ? ORDER BY id", (r["id"],)).fetchall()
    samples = db.execute("""SELECT s.*, ru.full_name AS received_name, eu.full_name AS entered_name,
                                   au.full_name AS authorised_name
                            FROM bb_patient_samples s LEFT JOIN users ru ON ru.id = s.received_by
                            LEFT JOIN users eu ON eu.id = s.entered_by LEFT JOIN users au ON au.id = s.authorised_by
                            WHERE s.request_id = ? ORDER BY s.id DESC""", (r["id"],)).fetchall()
    current = next((s for s in samples if s["status"] == "Authorised" and sample_valid(db, s)), None)
    xms = db.execute("""SELECT x.*, u.unit_no, u.din, u.product_code, u.product_name, u.abo_group AS unit_abo,
                               u.rh_d AS unit_rh, u.status AS unit_status, u.expires_at, u.untested, p.category,
                               eu.full_name AS entered_name, au.full_name AS authorised_name
                        FROM bb_crossmatches x JOIN bb_units u ON u.id = x.unit_id
                        JOIN bb_isbt_products p ON p.id = u.isbt_product_id
                        LEFT JOIN users eu ON eu.id = x.entered_by LEFT JOIN users au ON au.id = x.authorised_by
                        WHERE x.request_id = ? ORDER BY x.id""", (r["id"],)).fetchall()
    active = [x for x in xms if x["status"] != "Cancelled" and not (x["status"] == "Authorised" and x["result"] == "Incompatible")]
    out_items = []
    for it in items:
        held = [x for x in active if x["category"] == it["category"]]
        ready = [x for x in held if x["status"] == "Authorised" and x["result"] == "Compatible"]
        out_items.append(dict(it, held=len(held), ready=len(ready)))
    return {"items": out_items, "samples": samples, "current": current, "xms": xms, "active": active}


def candidates(db, r, st):
    """Released, unexpired units the patient may receive, for the request's categories not yet fully held."""
    if not st["current"]:
        return []
    cats = [it["category"] for it in st["items"] if it["held"] < it["units"]]
    if not cats:
        return []
    rows = db.execute(f"""SELECT u.*, p.category FROM bb_units u JOIN bb_isbt_products p ON p.id = u.isbt_product_id
                          WHERE u.status = 'Available' AND u.expires_at >= ? AND p.category IN ({','.join('?' * len(cats))})
                          ORDER BY p.category, u.expires_at""", (now_str(), *cats)).fetchall()
    out = []
    for u in rows:
        ok, warn = unit_allowed(db, r["patient_id"], u["category"], u["abo_group"], u["rh_d"])
        if ok:
            out.append(dict(u, warning=warn))
    return out


def history_conflict(db, patient_id, abo, rh, exclude_sample=None):
    """Message when (abo, rh) differs from the patient's earlier authorised group, else None."""
    from ..sites import everywhere
    with everywhere(db):
        prev = db.execute("""SELECT sample_no, abo_group, rh_d FROM bb_patient_samples
                             WHERE patient_id = ? AND status = 'Authorised' AND abo_group IS NOT NULL AND id != ?
                             ORDER BY taken_at DESC LIMIT 1""", (patient_id, exclude_sample or -1)).fetchone()
    if prev and (prev["abo_group"], prev["rh_d"]) != (abo, rh):
        return (f"Group {donor_group_text(abo, rh)} differs from the patient's earlier group "
                f"{donor_group_text(prev['abo_group'], prev['rh_d'])} (sample {prev['sample_no']}). Possible wrong blood "
                f"in tube: reject this sample and take a new one.")
    return None


def page_context(db, r):
    release_expired_reservations(db)
    db.commit()
    st = request_state(db, r)
    pg = patient_group(db, r["patient_id"])
    abo, rh, universal = selection_group(db, r["patient_id"])
    from .issue import emergency_units
    issues = db.execute("""SELECT i.*, u.din, u.product_code, u.product_name, u.recall_at, u.recall_reason,
                                  iu.full_name AS issued_name,
                                  (SELECT COUNT(*) FROM bb_reactions x WHERE x.issue_id = i.id) AS reactions
                           FROM bb_issues i JOIN bb_units u ON u.id = i.unit_id LEFT JOIN users iu ON iu.id = i.issued_by
                           WHERE i.request_id = ? ORDER BY i.id""", (r["id"],)).fetchall()
    issuable = [x for x in st["xms"] if x["status"] == "Authorised" and x["result"] == "Compatible"
                and x["unit_status"] == "Reserved"]
    return {"issues": issues, "issuable": issuable,
            "emergency_units": emergency_units(db, r) if r["priority"] == "Emergency" and r["status"] == "Open" else [],
            "return_minutes": bb_setting(db, "return_minutes") or 30,
            "r": r, "st": st, "pg": pg, "universal": universal, "cands": candidates(db, r, st),
            "source": result_source(db), "valid_hours": bb_setting(db, "sample_valid_hours") or 72,
            "abo_groups": ABO_GROUPS, "rh_types": RH_TYPES, "screens": ANTIBODY_SCREENS, "methods": XM_METHODS,
            "xm_results": XM_RESULTS, "din_display": din_display, "donor_group_text": donor_group_text,
            "needs_xm": NEEDS_XM, "now": now_str()}


def for_patient(pid):
    """Jinja: the patient's open blood requests (EMR chart panel)."""
    return get_db().execute(f"{REQ_SQL} WHERE r.patient_id = ? AND r.status = 'Open' ORDER BY r.id DESC",
                            (pid,)).fetchall()


# ---------------- doctor side (EMR) ----------------

def _read_request(db, f, e, back):
    items = []
    for cat in REQUEST_CATEGORIES:
        n = f.get(f"units_{cat}", type=int) or 0
        if not 0 <= n <= MAX_UNITS:
            raise RuleError(f"Units of {cat}: 0 to {MAX_UNITS}.", back=back)
        if n:
            items.append((cat, n))
    if not items:
        raise RuleError("Ask for at least one unit.", back=back)
    priority = f.get("priority") or ""
    if priority not in REQUEST_PRIORITIES:
        raise RuleError("Choose the priority.", back=back)
    indication = " ".join((f.get("indication") or "").split())[:300]
    if not indication:
        raise RuleError("Enter the indication for transfusion.", back=back)
    hb = f.get("hb", type=float)
    if hb is not None and not 1 <= hb <= 25:
        raise RuleError("Haemoglobin: 1 to 25 g/dL.", back=back)
    required = (f.get("required_by") or "").replace("T", " ").strip()
    if required:
        try:
            required = datetime.strptime(required[:16], "%Y-%m-%d %H:%M").strftime("%Y-%m-%d %H:%M:00")
        except ValueError:
            raise RuleError("Enter when the blood is needed.", back=back)
    doctor = db.execute("SELECT id FROM doctors WHERE id = ? AND active = 1", (f.get("doctor_id", type=int),)).fetchone()
    if doctor is None:
        raise RuleError("Choose the requesting doctor.", back=back)
    consent = 1 if f.get("consent_confirmed") == "1" else 0
    if not consent and priority != "Emergency":
        raise RuleError("Confirm that the patient (or guardian) consented to the transfusion.", back=back)
    return items, {"priority": priority, "indication": indication, "hb": hb, "required_by": required or None,
                   "doctor_id": doctor["id"], "consent_confirmed": consent}


@doc.route("/request/new", methods=("GET", "POST"))
@requires("emr_patients", "consult")
def new():
    from ..encounters import get_encounter
    db = get_db()
    e = get_encounter(request.values.get("eid", type=int) or 0)
    if e["status"] == "Cancelled":
        raise RuleError("This visit is cancelled.", back=url_for("emr.chart", pid=e["patient_id"]))
    otr = None
    ot_id = request.values.get("ot_request_id", type=int)
    if ot_id:
        otr = db.execute("SELECT * FROM ot_requests WHERE id = ? AND patient_id = ?", (ot_id, e["patient_id"])).fetchone()
        if otr is None:
            abort(404)
    back = url_for("bbreqdoc.new", eid=e["id"], ot_request_id=ot_id) if ot_id else url_for("bbreqdoc.new", eid=e["id"])
    if request.method == "POST":
        items, cols = _read_request(db, request.form, e, back)
        rid = db.execute("""INSERT INTO bb_requests (request_no, patient_id, encounter_id, ot_request_id, doctor_id, priority,
                                                     indication, hb, required_by, consent_confirmed, created_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         (next_no(db, "bb_requests", "request_no", "BRQ"), e["patient_id"], e["id"],
                          otr["id"] if otr else None, cols["doctor_id"], cols["priority"], cols["indication"],
                          cols["hb"], cols["required_by"], cols["consent_confirmed"], g.user["id"])).lastrowid
        for cat, n in items:
            db.execute("INSERT INTO bb_request_items (request_id, category, units) VALUES (?, ?, ?)", (rid, cat, n))
        audit("create", "bb_request", rid, ", ".join(f"{n} {c}" for c, n in items))
        db.commit()
        flash("Blood requested. Send the patient's sample to the blood bank with the printed label.", "success")
        return redirect(url_for("bbreqdoc.view", rid=rid))
    p = db.execute("SELECT * FROM patients WHERE id = ?", (e["patient_id"],)).fetchone()
    doctors = db.execute("SELECT id, full_name FROM doctors WHERE active = 1 ORDER BY full_name").fetchall()
    blood_consent = otr is not None and db.execute(
        "SELECT 1 FROM ot_consents WHERE request_id = ? AND kind = 'blood' AND status = 'Signed'", (otr["id"],)).fetchone()
    return render_template("blood_bank/request_form.html", e=e, p=p, otr=otr, doctors=doctors,
                           categories=REQUEST_CATEGORIES, priorities=REQUEST_PRIORITIES, blood_consent=blood_consent)


def _can_see():
    if not (can("emr_patients") or can("bb_requests")):
        abort(403)


@doc.route("/request/<int:rid>")
def view(rid):
    """The request page: shared by the EMR (doctor) and the blood bank (actions by privilege)."""
    _can_see()
    db = get_db()
    r = get_request(db, rid)
    return render_template("blood_bank/request_view.html", **page_context(db, r))


@doc.route("/request/<int:rid>/label")
def label(rid):
    """Sample tube label: patient name, MRN, date of birth and the request number as a barcode (audited)."""
    _can_see()
    from ..barcode import code128_svg
    db = get_db()
    r = get_request(db, rid)
    copies = max(1, min(request.args.get("copies", 1, type=int), 4))
    audit("print_label", "bb_request", rid)
    db.commit()
    return render_template("blood_bank/request_label.html", r=r, copies=copies,
                           bar=code128_svg(r["request_no"], height=36, module=1.0),
                           autoprint=not request.args.get("preview"))


@doc.route("/request/<int:rid>/cancel", methods=("POST",))
def cancel(rid):
    """Cancel an open request (the doctor from the EMR or the blood bank); reservations are freed."""
    if not (can("emr_patients", "consult") or can("bb_requests", "edit")):
        abort(403)
    db = get_db()
    r = get_request(db, rid)
    back = url_for("bbreqdoc.view", rid=rid)
    if r["status"] != "Open":
        raise RuleError("Only an open request can be cancelled.", back=back)
    if db.execute("""SELECT 1 FROM bb_crossmatches x JOIN bb_units u ON u.id = x.unit_id
                     WHERE x.request_id = ? AND u.status IN ('Issued', 'Transfused')""", (rid,)).fetchone():
        raise RuleError("Blood was already issued for this request; it can't be cancelled.", back=back)
    reason = " ".join((request.form.get("reason") or "").split())[:200]
    if not reason:
        raise RuleError("Give the reason for cancelling.", back=back)
    _free_units(db, rid, "Request cancelled")
    db.execute("""UPDATE bb_requests SET status = 'Cancelled', cancel_reason = ?, closed_at = ?, closed_by = ? WHERE id = ?""",
               (reason, now_str(), g.user["id"], rid))
    audit("cancel", "bb_request", rid, reason)
    db.commit()
    flash("Blood request cancelled; reserved units are back in stock.", "success")
    return redirect(back)


def _free_units(db, rid, note):
    for x in db.execute("""SELECT id, unit_id FROM bb_crossmatches WHERE request_id = ?
                           AND status IN ('Pending', 'Entered', 'Authorised')""", (rid,)).fetchall():
        db.execute("UPDATE bb_crossmatches SET status = 'Cancelled', note = ? WHERE id = ?", (note, x["id"]))
        db.execute("UPDATE bb_units SET status = 'Available' WHERE id = ? AND status = 'Reserved'", (x["unit_id"],))


# ---------------- blood bank side ----------------

@bp.route("/")
@requires("bb_requests", "view")
def index():
    db = get_db()
    release_expired_reservations(db)
    db.commit()
    tab = request.args.get("tab") if request.args.get("tab") in TABS else "open"
    status = {"open": "Open", "completed": "Completed", "cancelled": "Cancelled"}[tab]
    rows = []
    for r in db.execute(f"""{REQ_SQL} WHERE r.status = ?
                            ORDER BY CASE r.priority WHEN 'Emergency' THEN 0 WHEN 'Urgent' THEN 1 ELSE 2 END,
                                     COALESCE(r.required_by, r.created_at) LIMIT 300""", (status,)).fetchall():
        st = request_state(db, r)
        rows.append(dict(r, items=st["items"], sample=st["samples"][0] if st["samples"] else None,
                         current=st["current"]))
    return render_template("blood_bank/requests_list.html", rows=rows, tab=tab, tabs=TABS)


@bp.route("/<int:rid>")
@requires("bb_requests", "view")
def bb_view(rid):
    return redirect(url_for("bbreqdoc.view", rid=rid))


def _open_request(db, rid):
    r = get_request(db, rid)
    if r["status"] != "Open":
        raise RuleError("This request is closed.", back=url_for("bbreqdoc.view", rid=rid))
    return r


@bp.route("/<int:rid>/sample", methods=("POST",))
@requires("bb_requests", "edit")
def receive_sample(rid):
    db = get_db()
    r = _open_request(db, rid)
    back = url_for("bbreqdoc.view", rid=rid)
    f = request.form
    if f.get("label_checked") != "1":
        raise RuleError("Check that the tube label matches the request (name, MRN, date of birth) before receiving it.",
                        back=back)
    try:
        taken = datetime.strptime((f.get("taken_at") or "").replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        raise RuleError("Enter when the sample was taken.", back=back)
    if taken > datetime.now():
        raise RuleError("The sample can't be taken in the future.", back=back)
    who = " ".join((f.get("taken_by_name") or "").split())[:80]
    if not who:
        raise RuleError("Enter who took the sample.", back=back)
    sid = db.execute("""INSERT INTO bb_patient_samples (sample_no, patient_id, request_id, taken_at, taken_by_name, received_by)
                        VALUES (?, ?, ?, ?, ?, ?)""",
                     (next_no(db, "bb_patient_samples", "sample_no", "BBS"), r["patient_id"], rid,
                      taken.strftime("%Y-%m-%d %H:%M:00"), who, g.user["id"])).lastrowid
    audit("receive_sample", "bb_request", rid, str(sid))
    db.commit()
    flash("Sample received.", "success")
    return redirect(back)


@bp.route("/sample/<int:sid>/reject", methods=("POST",))
@requires("bb_requests", "edit")
def reject_sample(sid):
    db = get_db()
    s = db.execute("SELECT * FROM bb_patient_samples WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    back = url_for("bbreqdoc.view", rid=s["request_id"])
    if s["status"] == "Rejected":
        raise RuleError("The sample is already rejected.", back=back)
    reason = " ".join((request.form.get("reason") or "").split())[:200]
    if not reason:
        raise RuleError("Give the reason for rejecting the sample.", back=back)
    _free_units_of_sample(db, sid)
    db.execute("UPDATE bb_patient_samples SET status = 'Rejected', note = ? WHERE id = ?", (reason, sid))
    audit("reject_sample", "bb_request", s["request_id"], reason)
    db.commit()
    flash("Sample rejected. Ask the ward for a new sample.", "success")
    return redirect(back)


def _free_units_of_sample(db, sid):
    for x in db.execute("""SELECT id, unit_id FROM bb_crossmatches WHERE sample_id = ?
                           AND status IN ('Pending', 'Entered', 'Authorised')""", (sid,)).fetchall():
        db.execute("UPDATE bb_crossmatches SET status = 'Cancelled', note = 'Sample rejected' WHERE id = ?", (x["id"],))
        db.execute("UPDATE bb_units SET status = 'Available' WHERE id = ? AND status = 'Reserved'", (x["unit_id"],))


def save_sample_result(db, s, f, authorised, back):
    """Group and antibody screen of a sample (both modes): checks the patient's earlier group."""
    abo, rh, screen = f.get("abo_group") or "", f.get("rh_d") or "", f.get("antibody_screen") or ""
    if abo not in ABO_GROUPS or rh not in RH_TYPES:
        raise RuleError("Choose the ABO group and the Rh D type.", back=back)
    if screen not in ANTIBODY_SCREENS:
        raise RuleError("Choose the antibody screen result.", back=back)
    conflict = history_conflict(db, s["patient_id"], abo, rh, s["id"])
    if conflict:
        raise RuleError(conflict, back=back)
    now = now_str()
    db.execute("""UPDATE bb_patient_samples SET abo_group = ?, rh_d = ?, antibody_screen = ?, status = ?,
                  entered_by = ?, entered_at = ?, authorised_by = ?, authorised_at = ? WHERE id = ?""",
               (abo, rh, screen, "Authorised" if authorised else "Entered", g.user["id"], now,
                g.user["id"] if authorised else None, now if authorised else None, s["id"]))


@bp.route("/sample/<int:sid>/result", methods=("POST",))
@requires("bb_requests", "edit")
def sample_result(sid):
    """Blood Bank entry (setting *Blood Bank*): the sample's group and antibody screen, saved as authorised."""
    db = get_db()
    s = db.execute("SELECT * FROM bb_patient_samples WHERE id = ?", (sid,)).fetchone()
    if s is None:
        abort(404)
    back = url_for("bbreqdoc.view", rid=s["request_id"])
    if result_source(db) != "Blood Bank":
        raise RuleError("Results are entered and authorised in the Laboratory (Cross-match).", back=back)
    if s["status"] not in ("Received", "Returned"):
        raise RuleError("This sample already has a result.", back=back)
    save_sample_result(db, s, request.form, True, back)
    audit("sample_result", "bb_request", s["request_id"], str(sid))
    db.commit()
    flash("Blood group and antibody screen saved.", "success")
    return redirect(back)


@bp.route("/<int:rid>/select", methods=("POST",))
@requires("bb_requests", "edit")
def select_units(rid):
    """Reserve chosen units: red cells / whole blood wait for a cross-match, other components are group-selected."""
    db = get_db()
    r = _open_request(db, rid)
    back = url_for("bbreqdoc.view", rid=rid)
    release_expired_reservations(db)
    st = request_state(db, r)
    if not st["current"]:
        raise RuleError("A valid, authorised sample of the patient is needed first.", back=back)
    allowed = {c["id"]: c for c in candidates(db, r, st)}
    ids = [int(x) for x in request.form.getlist("unit_id") if x.isdigit()]
    if not ids:
        raise RuleError("Tick the units to reserve.", back=back)
    room = {it["category"]: it["units"] - it["held"] for it in st["items"]}
    taken = 0
    for uid in ids:
        u = allowed.get(uid)
        if u is None:
            raise RuleError("A chosen unit can't be given to this patient or is no longer available.", back=back)
        if room.get(u["category"], 0) <= 0:
            raise RuleError(f"More {u['category'].lower()} chosen than requested.", back=back)
        room[u["category"]] -= 1
        if db.execute("UPDATE bb_units SET status = 'Reserved' WHERE id = ? AND status = 'Available'", (uid,)).rowcount != 1:
            db.rollback()
            raise RuleError(f"Unit {din_display(u['din'])} {u['product_code']} was just taken by someone else.", back=back)
        if u["category"] in NEEDS_XM:
            db.execute("""INSERT INTO bb_crossmatches (request_id, sample_id, unit_id, selected_by)
                          VALUES (?, ?, ?, ?)""", (rid, st["current"]["id"], uid, g.user["id"]))
        else:  # group-selected component: no cross-match needed
            now = now_str()
            db.execute("""INSERT INTO bb_crossmatches (request_id, sample_id, unit_id, result, status, selected_by,
                                                       entered_by, entered_at, authorised_by, authorised_at, note)
                          VALUES (?, ?, ?, 'Compatible', 'Authorised', ?, ?, ?, ?, ?, 'Group-selected, no cross-match')""",
                       (rid, st["current"]["id"], uid, g.user["id"], g.user["id"], now, g.user["id"], now))
        taken += 1
    audit("reserve_units", "bb_request", rid, f"{taken} units")
    db.commit()
    flash(f"{taken} units reserved.", "success")
    return redirect(back)


def check_xm_values(s, method, result, back):
    if method not in XM_METHODS or result not in XM_RESULTS:
        raise RuleError("Choose the cross-match method and result.", back=back)
    if s["antibody_screen"] == "Positive" and method != "IAT":
        raise RuleError("The antibody screen is positive: cross-match by IAT (antiglobulin).", back=back)


def finish_xm(db, x, result):
    """An incompatible authorised cross-match frees the unit."""
    if result == "Incompatible":
        db.execute("UPDATE bb_units SET status = 'Available' WHERE id = ? AND status = 'Reserved'", (x["unit_id"],))


@bp.route("/<int:rid>/crossmatch", methods=("POST",))
@requires("bb_requests", "edit")
def crossmatch(rid):
    """Blood Bank entry (setting *Blood Bank*): cross-match results of the pending units, saved as authorised."""
    db = get_db()
    _open_request(db, rid)
    back = url_for("bbreqdoc.view", rid=rid)
    if result_source(db) != "Blood Bank":
        raise RuleError("Results are entered and authorised in the Laboratory (Cross-match).", back=back)
    pend = db.execute("""SELECT x.*, s.antibody_screen FROM bb_crossmatches x JOIN bb_patient_samples s ON s.id = x.sample_id
                         WHERE x.request_id = ? AND x.status = 'Pending'""", (rid,)).fetchall()
    n = 0
    for x in pend:
        method, result = request.form.get(f"method_{x['id']}") or "", request.form.get(f"result_{x['id']}") or ""
        if not method and not result:
            continue
        check_xm_values(x, method, result, back)
        now = now_str()
        db.execute("""UPDATE bb_crossmatches SET method = ?, result = ?, status = 'Authorised', entered_by = ?, entered_at = ?,
                      authorised_by = ?, authorised_at = ? WHERE id = ?""",
                   (method, result, g.user["id"], now, g.user["id"], now, x["id"]))
        finish_xm(db, x, result)
        n += 1
    if not n:
        raise RuleError("Enter at least one cross-match result.", back=back)
    audit("crossmatch", "bb_request", rid, f"{n} results")
    db.commit()
    flash(f"{n} cross-match results saved.", "success")
    return redirect(back)


@bp.route("/crossmatch/<int:xid>/cancel", methods=("POST",))
@requires("bb_requests", "edit")
def cancel_xm(xid):
    db = get_db()
    x = db.execute("SELECT * FROM bb_crossmatches WHERE id = ?", (xid,)).fetchone()
    if x is None:
        abort(404)
    back = url_for("bbreqdoc.view", rid=x["request_id"])
    if x["status"] == "Cancelled":
        raise RuleError("Already cancelled.", back=back)
    if db.execute("SELECT status FROM bb_units WHERE id = ?", (x["unit_id"],)).fetchone()[0] != "Reserved" \
            and not (x["status"] == "Authorised" and x["result"] == "Incompatible"):
        raise RuleError("The unit is no longer reserved for this request.", back=back)
    db.execute("UPDATE bb_crossmatches SET status = 'Cancelled', note = 'Released by the blood bank' WHERE id = ?", (xid,))
    db.execute("UPDATE bb_units SET status = 'Available' WHERE id = ? AND status = 'Reserved'", (x["unit_id"],))
    audit("release_unit", "bb_request", x["request_id"], str(x["unit_id"]))
    db.commit()
    flash("Unit released back to stock.", "success")
    return redirect(back)
