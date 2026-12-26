import json
import os
import re
import secrets
from datetime import date

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request,
                   send_from_directory, url_for)

from . import fields as F
from .auth import login_required
from .db import audit, get_db, next_mrn, parallel_save
from .modules import can, requires
from .recycle import delete_photo, soft_delete

bp = Blueprint("patients", __name__, url_prefix="/patients")
PAGE_SIZE = 25
PHOTO_EXT = {"jpg", "jpeg", "png", "webp"}
PHONE_RE = re.compile(r"[+\d][\d\s()-]{4,19}")
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


def get_patient(pid):
    p = get_db().execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    return p


def get_rows(list_key, pid):
    table = F.LIST_TABLES[list_key]
    return [dict(r) for r in get_db().execute(
        f"SELECT * FROM {table} WHERE patient_id = ? AND deleted = 0 ORDER BY sort, id", (pid,))]


def check_value(f, val, label, allowed_extra=()):
    """Type validation for one non-empty value. Returns an error message or None."""
    if f.type == "date":
        try:
            d = date.fromisoformat(val)
        except ValueError:
            return f"{label} is not a valid date."
        if f.key == "date_of_birth" and d > date.today():
            return "Date of birth can't be in the future."
        if f.key == "date_of_birth" and d.year < 1880:
            return "Date of birth looks wrong."
    elif f.type == "tel" and not PHONE_RE.fullmatch(val):
        return ("Enter the mobile number in digits, e.g. 05XXXXXXXX" if f.key == "mobile" else
                f"{label} must be digits (e.g. 05XXXXXXXX).")
    elif f.type == "email" and not EMAIL_RE.fullmatch(val):
        return f"{label} doesn't look like an email address."
    elif f.type == "select" and val not in F.lookups()[f.lookup] and val not in allowed_extra:
        return f"Choose a valid {label.lower()}."
    if len(val) > 2000:
        return f"{label} is too long."
    return None


def read_form(cfg, existing=None):
    """Validate the posted form against the field settings.
    Returns (columns dict, {list_key: rows}, errors dict keyed by field)."""
    existing = dict(existing or {})
    data, errors, lists = {}, {}, {}
    for f in F.PATIENT_COLUMNS:
        c = cfg[f.key]
        if not c.visible or f.type == "photo":
            continue  # hidden fields keep whatever is stored
        raw = request.form.get(f.key)
        if f.type == "checkbox":
            data[f.key] = 1 if raw else 0
            continue
        val = (raw or "").strip() or None
        if val is None and c.mandatory:
            errors[f.key] = f"{c.label} is required."
        elif val is not None:
            err = check_value(f, val, c.label, allowed_extra=[existing.get(f.key)])
            if err:
                errors[f.key] = err
        data[f.key] = val

    for list_key in F.LIST_TABLES:
        c = cfg[list_key]
        if not c.visible:
            continue
        try:
            rows = json.loads(request.form.get(list_key + "_json") or "[]")
            assert isinstance(rows, list) and all(isinstance(r, dict) for r in rows)
        except (ValueError, AssertionError):
            errors[list_key] = f"{c.label}: couldn't read the rows. Reload and try again."
            continue
        clean = []
        sub = F.list_fields(list_key)
        for i, row in enumerate(rows, 1):
            out = {}
            for sf in sub:
                v = row.get(sf.key)
                v = str(v).strip() if v not in (None, "") else None
                sc = cfg[sf.key]
                if sc.visible:
                    if v is None and sc.mandatory:
                        errors[list_key] = f"{c.label} row {i}: {sc.label} is required."
                    elif v is not None and sf.type != "select":
                        err = check_value(sf, v, sc.label)
                        if err:
                            errors[list_key] = f"{c.label} row {i}: {err}"
                out[sf.key] = v
            frm = out.get("doc_valid_from") or out.get("ins_valid_from")
            to = out.get("doc_valid_to") or out.get("ins_valid_to")
            if frm and to and to < frm:
                errors[list_key] = f"{c.label} row {i}: 'valid to' is before 'valid from'."
            if any(out.values()):
                if str(row.get("id", "")).isdigit():
                    out["id"] = int(row["id"])  # existing row: updated in place, not re-created
                clean.append(out)
        if c.mandatory and not clean:
            errors[list_key] = f"Add at least one entry under {c.label}."
        lists[list_key] = clean

    pc = cfg["photo"]
    upload = request.files.get("photo")
    if pc.visible and pc.mandatory and not (upload and upload.filename) and not existing.get("photo"):
        errors["photo"] = "A photo is required."
    if upload and upload.filename:
        from .uploads import check
        if check(upload, PHOTO_EXT)[1]:  # extension and content (a script renamed .png is refused)
            errors["photo"] = "Photo must be a JPG, PNG or WEBP image."
    return data, lists, errors


def id_checks(db, lists, errors, pid=None):
    """Identity document rules (`identity.check_documents`): errors refuse, a number on another patient's record needs
    'Register anyway' (Saudi ID types: refused), expired documents are returned as warnings."""
    from .identity import check_documents
    if "documents" not in lists or errors.get("documents"):
        return []
    errs, confirms, warnings = check_documents(db, lists["documents"], pid)
    if errs:
        errors["documents"] = " ".join(errs)
    elif confirms and not request.form.get("confirm_duplicate"):
        errors["_dup"] = " ".join(confirms) + " Tick 'Register anyway' if this is a different person."
    return warnings


def hold_identity(db, lists, phone):
    """Two desks registering one person: the second waits here and then finds the first one's record (57d-4 rule 6)."""
    from .identity import normalise
    keys = {f"{r['doc_type']} {normalise(r['doc_value'])}" for r in lists.get("documents") or () if r.get("doc_type") and r.get("doc_value")}
    for key in sorted(keys | ({f"phone {phone}"} if phone else set())):
        db.lock("patient", key)


def save_photo(pid):
    upload = request.files.get("photo")
    if not (upload and upload.filename) or not get_cfg()["photo"].visible:
        return None
    from .uploads import IMAGES, check
    ext, why = check(upload, IMAGES)
    if why:
        flash(f"Photo not saved: {why}", "warning")
        return None
    name = f"patient-{pid}-{secrets.token_hex(4)}.{ext}"
    upload.save(os.path.join(current_app.config["UPLOAD_DIR"], name))
    return name


LIST_KINDS = {"documents": "patient_document", "insurance": "patient_insurance"}


def save_lists(db, pid, lists):
    """Update kept rows, insert new ones, and soft-delete rows removed on the form."""
    for list_key, rows in lists.items():
        table = F.LIST_TABLES[list_key]
        keys = [f.key for f in F.list_fields(list_key)]
        existing = {r["id"] for r in db.execute(
            f"SELECT id FROM {table} WHERE patient_id = ? AND deleted = 0", (pid,))}
        kept = set()
        for i, r in enumerate(rows):
            rid = r.get("id")
            if rid in existing and rid not in kept:
                db.execute(f"UPDATE {table} SET sort = ?, {', '.join(k + ' = ?' for k in keys)} WHERE id = ?",
                           [i] + [r.get(k) for k in keys] + [rid])
                kept.add(rid)
            else:
                db.execute(
                    f"INSERT INTO {table} (patient_id, sort, {', '.join(keys)}) "
                    f"VALUES (?, ?, {', '.join('?' * len(keys))})", [pid, i] + [r.get(k) for k in keys])
        for rid in existing - kept:
            soft_delete(db, LIST_KINDS[list_key], rid)


def get_cfg():
    return F.config()


def form_context(p, lists, errors, editing):
    cfg = get_cfg()
    sub_cfg = {
        lk: [{"key": f.key, "label": cfg[f.key].label, "type": f.type}
             for f in F.list_fields(lk) if cfg[f.key].visible]
        for lk in F.LIST_TABLES
    }
    return dict(p=p, lists=lists, errors=errors, editing=editing, cfg=cfg, F=F,
                lookups=F.lookups(), sub_cfg=sub_cfg)


@bp.route("/")
@login_required
def index():
    q = request.args.get("q", "").strip()
    page = max(request.args.get("page", 1, type=int), 1)
    sql, params = "FROM patients p WHERE p.deleted = 0", []
    if q:
        like = f"%{q}%"
        sql += """ AND (p.mrn LIKE ? OR p.phone LIKE ? OR p.full_name LIKE ? OR p.full_name_ar LIKE ?
                   OR p.id IN (SELECT patient_id FROM patient_documents WHERE doc_value LIKE ? AND deleted = 0)
                   OR p.id IN (SELECT patient_id FROM patient_identifiers WHERE identifier LIKE ? AND deleted = 0)
                   OR p.id IN (SELECT merged_into_id FROM patients WHERE mrn LIKE ? AND merged_into_id IS NOT NULL))"""
        params = [like] * 7
    db = get_db()
    total = db.execute(f"SELECT COUNT(*) {sql}", params).fetchone()[0]
    rows = db.execute(
        f"SELECT p.* {sql} ORDER BY p.created_at DESC, p.id DESC LIMIT ? OFFSET ?",
        params + [PAGE_SIZE, (page - 1) * PAGE_SIZE],
    ).fetchall()
    pages = max((total + PAGE_SIZE - 1) // PAGE_SIZE, 1)
    bookings = unregistered_bookings() if can("patients", "create") and not q and page == 1 else []
    return render_template("patients/index.html", patients=rows, q=q, page=page, pages=pages, total=total,
                           bookings=bookings)


def _check_eligibility(db, pid):
    """PC: check the patient's policies after the save (never inside its write transaction, never blocking)."""
    from .contracts import check_patient
    for res in check_patient(db, pid):
        if res:
            status, note = res
            flash(f"Insurance eligibility: {status}.", "warning" if status != "Eligible" else "info")
    db.commit()


@bp.route("/new", methods=("GET", "POST"))
@parallel_save
@requires("patients", "create")
def create():
    cfg = get_cfg()
    p = {f.key: cfg[f.key].default for f in F.PATIENT_COLUMNS if cfg[f.key].default}
    lists, errors = {k: [] for k in F.LIST_TABLES}, {}
    appt, matches = booking_to_register(request.values.get("appt_id", type=int))
    checkin = bool(appt and request.values.get("checkin"))
    family_of = request.values.get("family_of", type=int)
    family_relation = request.values.get("relation") or ""
    if family_of:  # FO-4: registering a family member starts from the linked patient's address / phone / nationality
        from .frontdesk import prefill_from_family
        p.update(prefill_from_family(get_db(), family_of))
    if appt:  # registering someone who was booked without registration: start from the booking
        first, _, last = (appt["guest_name"] or "").partition(" ")
        p.update({k: v for k, v in {"first_name": first, "last_name": last, "phone": appt["guest_phone"],
                                    "gender": appt["guest_gender"]}.items() if v})
    if request.method == "POST":
        data, lists, errors = read_form(cfg)
        db = get_db()
        hold_identity(db, lists, data.get("phone"))
        if family_of:
            db.lock_row("patients", family_of)
        if appt:
            db.lock_row("appointments", appt["id"])
            if db.execute("SELECT patient_id FROM appointments WHERE id = ?", (appt["id"],)).fetchone()["patient_id"]:
                flash("This appointment already has a registered patient.", "error")
                return redirect(url_for("appointments.view", aid=appt["id"]))
        id_warnings = id_checks(db, lists, errors)
        if not errors and data.get("phone") and not request.form.get("confirm_duplicate"):
            dup = db.execute(
                """SELECT mrn, full_name FROM patients
                   WHERE phone = ? AND lower(first_name) = lower(?) AND deleted = 0""",
                (data["phone"], data.get("first_name")),
            ).fetchone()
            if dup:
                errors["_dup"] = (f"A patient with this name and mobile already exists "
                                  f"({dup['mrn']} – {dup['full_name']}).")
        if errors:
            flash(errors.get("_dup") or errors.get("documents") or f"Please correct {len(errors)} highlighted field(s).",
                  "error")
            p = {**p, **data}
        else:
            full, full_ar = F.full_names(data)
            cols = list(data) + ["mrn", "full_name", "full_name_ar", "created_by"]
            vals = list(data.values()) + [next_mrn(db), full, full_ar, g.user["id"]]
            cur = db.execute(
                f"INSERT INTO patients ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
            pid = cur.lastrowid
            photo = save_photo(pid)
            if photo:
                db.execute("UPDATE patients SET photo = ? WHERE id = ?", (photo, pid))
            save_lists(db, pid, lists)
            audit("create", "patient", pid)
            from .hl7 import emit
            emit(db, "A28", pid)
            for w in id_warnings:
                flash(w, "warning")
            if appt:
                from .appointments import link_patient
                link_patient(db, appt["id"], pid)
            if family_of:
                from .frontdesk import link_after_register
                link_after_register(db, family_of, pid, family_relation)
            db.commit()
            flash("Patient registered.", "success")
            _check_eligibility(db, pid)
            if appt and checkin and can("encounters", "create"):
                return redirect(url_for("encounters.create", appointment_id=appt["id"]))
            if appt:
                return redirect(url_for("appointments.view", aid=appt["id"]))
            if request.form.get("then") == "encounter":
                return redirect(url_for("encounters.create", patient_id=pid))
            if request.form.get("then") == "book":
                return redirect(url_for("appointments.create", patient_id=pid))
            return redirect(url_for("patients.view", pid=pid))
    return render_template("patients/form.html", appt=appt, matches=matches, checkin=checkin, family_of=family_of,
                           family_relation=family_relation,
                           bookings=[] if appt else unregistered_bookings(),
                           **form_context(p, lists, errors, editing=False))


def unregistered_bookings():
    """Scheduled appointments booked without registration, today first: one can be picked to register."""
    sql = """SELECT a.id, a.appt_date, a.appt_time, a.guest_name, a.guest_phone, a.guest_gender, a.guest_age,
                    d.full_name AS doctor_name
             FROM appointments a JOIN doctors d ON d.id = a.doctor_id
             WHERE a.patient_id IS NULL AND a.status = 'Scheduled' AND a.appt_date >= date('now', 'localtime')"""
    params = []
    if g.user["role"] == "doctor":
        sql += " AND a.doctor_id = ?"
        params.append(g.user["doctor_id"])
    return get_db().execute(sql + " ORDER BY a.appt_date, a.appt_time LIMIT 300", params).fetchall()


def booking_to_register(aid):
    """An unregistered appointment being registered, and registered patients with its mobile."""
    if not aid:
        return None, []
    from .appointments import registered_with_phone
    a = get_db().execute(
        """SELECT a.*, d.full_name AS doctor_name FROM appointments a JOIN doctors d ON d.id = a.doctor_id
           WHERE a.id = ? AND a.patient_id IS NULL""", (aid,)).fetchone()
    if a is None:
        return None, []
    if g.user["role"] == "doctor" and a["doctor_id"] != g.user["doctor_id"]:
        abort(403)
    return a, registered_with_phone(a["guest_phone"])


@bp.route("/<int:pid>/edit", methods=("GET", "POST"))
@requires("patients", "edit")
def edit(pid):
    row = get_patient(pid)
    cfg = get_cfg()
    p = dict(row)
    lists = {k: get_rows(k, pid) for k in F.LIST_TABLES}
    errors = {}
    if request.method == "POST":
        data, new_lists, errors = read_form(cfg, existing=row)
        id_warnings = id_checks(get_db(), new_lists, errors, pid)
        if errors:
            flash(errors.get("_dup") or errors.get("documents") or f"Please correct {len(errors)} highlighted field(s).",
                  "error")
            p = {**p, **data}
            lists = {**lists, **new_lists}
        else:
            db = get_db()
            merged = {**p, **data}
            full, full_ar = F.full_names(merged)
            sets = {**data, "full_name": full, "full_name_ar": full_ar}
            photo = save_photo(pid)
            if photo:
                sets["photo"] = photo
                delete_photo(db, pid, row["photo"])
            elif request.form.get("remove_photo"):
                sets["photo"] = None
                delete_photo(db, pid, row["photo"])
            db.execute(
                f"UPDATE patients SET {', '.join(k + ' = ?' for k in sets)}, updated_at = datetime('now', 'localtime') WHERE id = ?",
                list(sets.values()) + [pid],
            )
            save_lists(db, pid, new_lists)
            audit("update", "patient", pid)
            from .hl7 import emit
            emit(db, "A31", pid)
            for w in id_warnings:
                flash(w, "warning")
            db.commit()
            flash("Patient details saved.", "success")
            _check_eligibility(db, pid)
            return redirect(url_for("patients.view", pid=pid))
    return render_template("patients/form.html", **form_context(p, lists, errors, editing=True))


@bp.route("/<int:pid>/photo")
@login_required
def photo(pid):
    p = get_patient(pid)
    if not p["photo"]:
        abort(404)
    from .uploads import IMAGES, send
    return send(p["photo"], IMAGES)


@bp.route("/<int:pid>")
@login_required
def view(pid):
    gone = get_db().execute("SELECT merged_into_id, mrn FROM patients WHERE id = ? AND merged_into_id IS NOT NULL",
                            (pid,)).fetchone()
    if gone:  # a merged duplicate: its record lives on in the one kept
        flash(f"{gone['mrn']} was merged into this record.", "warning")
        return redirect(url_for("patients.view", pid=gone["merged_into_id"]))
    p = get_patient(pid)
    appts = get_db().execute(
        """SELECT a.*, d.full_name AS doctor_name FROM appointments a
           JOIN doctors d ON d.id = a.doctor_id
           WHERE a.patient_id = ? ORDER BY a.appt_date DESC, a.appt_time DESC""",
        (pid,),
    ).fetchall()
    lists = {k: get_rows(k, pid) for k in F.LIST_TABLES}
    encounters = get_db().execute(
        """SELECT e.*, d.full_name AS doctor_name FROM encounters e JOIN doctors d ON d.id = e.doctor_id
           WHERE e.patient_id = ? ORDER BY e.encounter_at DESC""", (pid,)).fetchall()
    from .nphies import eligibilities_for
    eligibilities = eligibilities_for(get_db(), pid, limit=5)
    from .nafath import PURPOSES as NAFATH_PURPOSES, OUTCOMES as NAFATH_OUTCOMES
    nafath_rows = get_db().execute("""SELECT n.*, u.full_name AS by_name FROM nafath_requests n
                                     LEFT JOIN users u ON u.id = n.requested_by
                                     WHERE n.patient_id = ? ORDER BY n.id DESC LIMIT 10""", (pid,)).fetchall()
    bb_donor = get_db().execute(
        "SELECT id, donor_no, status FROM bb_donors WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)
    ).fetchone()
    return render_template("patients/view.html", p=p, appts=appts, lists=lists, cfg=get_cfg(), F=F,
                           encounters=encounters, eligibilities=eligibilities, bb_donor=bb_donor,
                           nafath_rows=nafath_rows, nafath_purposes=NAFATH_PURPOSES, nafath_outcomes=NAFATH_OUTCOMES)


@bp.route("/<int:pid>/nafath", methods=("POST",))
@requires("patients", "edit")
def nafath_request(pid):
    """Open a Nafath identity verification request (confirmed by the patient in the Nafath app)."""
    get_patient(pid)
    from .nafath import request_verification
    db = get_db()
    rid, no, tid = request_verification(db, pid, request.form.get("purpose"), g.user["id"])
    db.commit()
    flash(f"Nafath request {no} opened (transaction {tid}). The patient confirms it in the Nafath app; until the "
          "SSO integration is live the identity desk records the outcome.", "success")
    return redirect(url_for("patients.view", pid=pid))


@bp.route("/nafath/<int:rid>/outcome", methods=("POST",))
@requires("patients", "edit")
def nafath_outcome(rid):
    from .nafath import record_outcome
    db = get_db()
    row = db.execute("SELECT patient_id FROM nafath_requests WHERE id = ?", (rid,)).fetchone()
    if row is None:
        abort(404)
    note = record_outcome(db, rid, request.form.get("status"), (request.form.get("note") or "").strip()[:300],
                          g.user["id"])
    if note:
        db.rollback()
        flash(note, "error")
    else:
        db.commit()
        flash("Nafath outcome recorded.", "success")
    return redirect(url_for("patients.view", pid=row["patient_id"]))


@bp.route("/<int:pid>/delete", methods=("POST",))
@requires("patients", "delete")
def delete(pid):
    """Soft delete: the record, its appointments and photo stay in the database with
    deleted = 1 and are hidden in the application. Set deleted = 0 to bring them back."""
    p = get_patient(pid)
    db = get_db()
    upcoming = db.execute(
        """SELECT COUNT(*) FROM appointments WHERE patient_id = ? AND status IN ('Scheduled', 'Checked-in')
           AND appt_date >= date('now', 'localtime')""", (pid,)).fetchone()[0]
    if upcoming:
        flash(f"{p['full_name']} has {upcoming} upcoming appointment(s). Cancel them before deleting the patient.",
              "error")
        return redirect(url_for("patients.view", pid=pid))
    soft_delete(db, "patient", pid)
    db.commit()
    flash(f"Patient {p['mrn']} – {p['full_name']} was deleted.", "success")
    return redirect(url_for("patients.index"))


@bp.route("/<int:pid>/print")
@requires("patients", "print")
def print_card(pid):
    """Printable registration sheet."""
    p = get_patient(pid)
    audit("print", "patient", pid)
    get_db().commit()
    return render_template("patients/print.html", p=p, cfg=get_cfg(), F=F,
                           lists={k: get_rows(k, pid) for k in F.LIST_TABLES})
