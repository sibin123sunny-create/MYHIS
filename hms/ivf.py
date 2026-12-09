"""IVF Management → Couples. Each partner is registered as a patient of their own (own MRN, demographics,
insurance, history); a couple record links the female partner (the treatment patient) with the male partner and gets
a couple number (CPL2026000001). A patient is in one active couple at a time; unlinking (separation, entered in error)
keeps the record and its visits, and either partner can then be linked again.

Couple visits: an encounter type marked *Couple visit* (the starter type "IVF", Master → Encounter Types) opens one
encounter for each partner when the front office opens it for either of them. Both encounters have the same doctor,
type and token and point at each other (`partner_encounter_id`) and at the couple (`couple_id`), so each partner's
orders (hormone tests for her, semen analysis for him), vitals, notes and results stay on their own record, while the
consultation fee is billed once, on the female partner's encounter. Editing the doctor or type changes both;
cancelling one cancels both."""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .modules import require, requires

bp = Blueprint("ivf", __name__, url_prefix="/ivf")

COUPLE_TYPE = "IVF"  # starter encounter type for couple visits


def seed_type(db):
    """The starter couple-visit type, once (when the couples table first appears): an existing type named IVF becomes
    the couple type, else one is added. Doctors are not mapped to it; each doctor gets it with a fee on the doctor form."""
    if db.execute("SELECT 1 FROM encounter_types WHERE couple_visit = 1").fetchone():
        return
    row = db.execute("SELECT id FROM encounter_types WHERE lower(name) = lower(?)", (COUPLE_TYPE,)).fetchone()
    if row:
        db.execute("UPDATE encounter_types SET couple_visit = 1, base_type = 'OP' WHERE id = ?", (row["id"],))
    else:
        order = db.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM encounter_types").fetchone()[0]
        db.execute("""INSERT INTO encounter_types (name, base_type, follow_up, sort_order, couple_visit)
                      VALUES (?, 'OP', 0, ?, 1)""", (COUPLE_TYPE, order))


def next_couple_no(db):
    prefix = f"CPL{date.today().year}"
    row = db.execute("SELECT couple_no FROM ivf_couples WHERE couple_no LIKE ? ORDER BY couple_no DESC LIMIT 1",
                     (prefix + "%",)).fetchone()
    seq = int(row["couple_no"][len(prefix):]) + 1 if row else 1
    return f"{prefix}{seq:06d}"


COUPLE_COLS = """c.*, f.full_name AS female_name, f.mrn AS female_mrn, f.date_of_birth AS female_dob,
                 f.phone AS female_phone, m.full_name AS male_name, m.mrn AS male_mrn, m.date_of_birth AS male_dob,
                 m.phone AS male_phone, u.full_name AS created_by_name, uu.full_name AS unlinked_by_name"""
COUPLE_FROM = """ivf_couples c JOIN patients f ON f.id = c.female_id JOIN patients m ON m.id = c.male_id
                 LEFT JOIN users u ON u.id = c.created_by LEFT JOIN users uu ON uu.id = c.unlinked_by"""


def active_couple(db, patient_id):
    """The patient's active couple (either partner), with both partners' names; None if not linked."""
    if not patient_id:
        return None
    return db.execute(f"""SELECT {COUPLE_COLS} FROM {COUPLE_FROM}
                          WHERE c.status = 'Active' AND (c.female_id = ? OR c.male_id = ?)""",
                      (patient_id, patient_id)).fetchone()


def partner_id(couple, patient_id):
    return couple["male_id"] if couple["female_id"] == patient_id else couple["female_id"]


def couple_for_patient(patient_id):
    """Jinja: the patient's active couple (patient page)."""
    return active_couple(get_db(), patient_id)


def encounter_partner(e):
    """Jinja: for a couple visit, the couple number and the partner's encounter (id, number, patient, status)."""
    if not e or not e["couple_id"]:
        return None
    db = get_db()
    c = db.execute("SELECT couple_no FROM ivf_couples WHERE id = ?", (e["couple_id"],)).fetchone()
    pe = db.execute("""SELECT x.id, x.encounter_no, x.status, x.patient_id, p.full_name, p.mrn, p.gender
                       FROM encounters x JOIN patients p ON p.id = x.patient_id WHERE x.id = ?""",
                    (e["partner_encounter_id"],)).fetchone() if e["partner_encounter_id"] else None
    return {"couple_no": c["couple_no"] if c else None, "couple_id": e["couple_id"], "enc": pe}


def couple_visit_error(db, patient_id):
    """Why a couple visit can't be opened for this patient (None when it can)."""
    c = active_couple(db, patient_id)
    if c is None:
        return ("This encounter type is a couple visit: the patient is not linked to a partner. Link the couple in "
                "IVF Management → Couples first.")
    other = db.execute("SELECT deleted FROM patients WHERE id = ?", (partner_id(c, patient_id),)).fetchone()
    if other is None or other["deleted"]:
        return f"The partner in couple {c['couple_no']} has been deleted: unlink the couple and link it again."
    return None


def open_couple_visit(db, patient_id, data, appt, create_encounter):
    """Open a couple visit asked for `patient_id`: one encounter per partner. The female partner's encounter carries
    the consultation bill; the male partner's has none. Returns (patient's encounter id, partner's encounter id)."""
    from .encounters import next_token, patient_insurance
    c = active_couple(db, patient_id)
    other = partner_id(c, patient_id)
    token = next_token(db, data["doctor_id"])
    own = {**data, "couple_id": c["id"], "token_no": token}
    theirs = {k: v for k, v in data.items() if k not in ("doctor_note", "doctor_note_by", "doctor_note_at")}
    theirs.update(couple_id=c["id"], token_no=token, insurance_id=None)
    if data["payer_type"] == "Insurance":  # the partner's own policy, else self pay
        ins = patient_insurance(db, other)
        if ins:
            theirs["insurance_id"] = ins[0]["id"]
        else:
            theirs["payer_type"] = "Self pay"
    female_first = c["female_id"] == patient_id
    eid = create_encounter(db, patient_id, own, appt, bill=female_first)
    pid2 = create_encounter(db, other, theirs, None, bill=not female_first)
    db.execute("UPDATE encounters SET partner_encounter_id = ? WHERE id = ?", (pid2, eid))
    db.execute("UPDATE encounters SET partner_encounter_id = ? WHERE id = ?", (eid, pid2))
    return eid, pid2


def couple_visits(db, couple_id):
    return db.execute(
        """SELECT e.*, p.full_name AS patient_name, p.mrn, p.gender, d.full_name AS doctor_name,
                  (SELECT b.net FROM bills b WHERE b.encounter_id = e.id AND b.bill_type = 'Consultation'
                   AND b.status != 'Cancelled' ORDER BY b.id DESC LIMIT 1) AS fee
           FROM encounters e JOIN patients p ON p.id = e.patient_id JOIN doctors d ON d.id = e.doctor_id
           WHERE e.couple_id = ? ORDER BY e.encounter_at DESC, p.gender""", (couple_id,)).fetchall()


def get_couple(cid):
    c = get_db().execute(f"SELECT {COUPLE_COLS} FROM {COUPLE_FROM} WHERE c.id = ?", (cid,)).fetchone()
    if c is None:
        abort(404)
    return c


@bp.route("/couples")
@requires("ivf_couples", "view")
def index():
    db = get_db()
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "Active")
    where, params = [], []
    if status in ("Active", "Unlinked"):
        where.append("c.status = ?")
        params.append(status)
    if q:
        where.append("(c.couple_no LIKE ? OR f.full_name LIKE ? OR m.full_name LIKE ? OR f.mrn LIKE ? OR m.mrn LIKE ?)")
        params += [f"%{q}%"] * 5
    rows = db.execute(
        f"""SELECT {COUPLE_COLS}, (SELECT COUNT(*) FROM encounters e WHERE e.couple_id = c.id
                                   AND e.patient_id = c.female_id AND e.status != 'Cancelled') AS visits
            FROM {COUPLE_FROM} {'WHERE ' + ' AND '.join(where) if where else ''}
            ORDER BY c.created_at DESC LIMIT 300""", params).fetchall()
    return render_template("ivf/index.html", rows=rows, q=q, status=status)


def _patient(db, pid):
    return db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone() if pid else None


def _search(db, q, gender):
    """Patients of one gender matching a name, phone or MRN (partner picker)."""
    if len(q) < 2:
        return []
    return db.execute("""SELECT p.*, (SELECT c.couple_no FROM ivf_couples c WHERE c.status = 'Active'
                                      AND (c.female_id = p.id OR c.male_id = p.id)) AS linked_to
                         FROM patients p WHERE p.deleted = 0 AND p.gender = ?
                         AND (p.full_name LIKE ? OR p.mrn LIKE ? OR p.phone LIKE ?)
                         ORDER BY p.full_name LIMIT 20""", (gender, f"%{q}%", f"%{q}%", f"%{q}%")).fetchall()


def link_errors(db, female, male):
    errors = []
    for p, want, role in ((female, "Female", "female partner"), (male, "Male", "male partner")):
        if p is None:
            errors.append(f"Choose the {role}.")
            continue
        if p["gender"] != want:
            errors.append(f"{p['full_name']} ({p['mrn']}) is registered as {p['gender'] or 'no gender'}: the "
                          f"{role} must be {want} (correct the registration if it is wrong).")
        c = active_couple(db, p["id"])
        if c:
            errors.append(f"{p['full_name']} ({p['mrn']}) is already linked in couple {c['couple_no']}: unlink "
                          "that couple first.")
    return errors


@bp.route("/couples/new", methods=("GET", "POST"))
@requires("ivf_couples", "create")
def create():
    """Link two registered patients. Either partner can be given (?female_id= / ?male_id= / ?patient_id=);
    the other is searched by name, phone or MRN among patients of the other gender."""
    db = get_db()
    v = request.values
    fid, mid = v.get("female_id", type=int), v.get("male_id", type=int)
    start = _patient(db, v.get("patient_id", type=int))
    if start is not None:
        if start["gender"] == "Female":
            fid = fid or start["id"]
        elif start["gender"] == "Male":
            mid = mid or start["id"]
        else:
            flash(f"{start['full_name']} is registered as {start['gender'] or 'no gender'}: a couple needs a female "
                  "and a male partner.", "error")
    female, male = _patient(db, fid), _patient(db, mid)
    form = {"married_since": v.get("married_since", ""), "notes": v.get("notes", "")}
    if request.method == "POST":
        errors = link_errors(db, female, male)
        married = form["married_since"].strip() or None
        if married:
            try:
                if date.fromisoformat(married) > date.today():
                    errors.append("The marriage date cannot be in the future.")
            except ValueError:
                errors.append("Enter a valid marriage date.")
        if errors:
            for msg in errors:
                flash(msg, "error")
        else:
            cid = db.execute(
                """INSERT INTO ivf_couples (couple_no, female_id, male_id, married_since, notes, created_by)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (next_couple_no(db), female["id"], male["id"], married, form["notes"].strip()[:500] or None,
                 g.user["id"])).lastrowid
            audit("link", "ivf_couple", cid)
            db.commit()
            c = get_couple(cid)
            flash(f"Couple {c['couple_no']} linked: {female['full_name']} and {male['full_name']}.", "success")
            return redirect(url_for("ivf.view", cid=cid))
    q = v.get("q", "").strip()
    need = "Male" if female is not None and male is None else "Female" if male is not None and female is None else \
        v.get("gender") if v.get("gender") in ("Female", "Male") else "Female"
    results = _search(db, q, need) if (female is None or male is None) else []
    return render_template("ivf/new.html", female=female, male=male, form=form, q=q, need=need, results=results)


@bp.route("/couples/<int:cid>", methods=("GET", "POST"))
@requires("ivf_couples", "view")
def view(cid):
    db = get_db()
    c = get_couple(cid)
    if request.method == "POST":  # marriage date and notes
        require("ivf_couples", "edit")
        married = request.form.get("married_since", "").strip() or None
        try:
            if married and date.fromisoformat(married) > date.today():
                raise ValueError
        except ValueError:
            flash("Enter a valid marriage date (not in the future).", "error")
            return redirect(url_for("ivf.view", cid=cid))
        db.execute("UPDATE ivf_couples SET married_since = ?, notes = ? WHERE id = ?",
                   (married, request.form.get("notes", "").strip()[:500] or None, cid))
        audit("update", "ivf_couple", cid)
        db.commit()
        flash("Couple details saved.", "success")
        return redirect(url_for("ivf.view", cid=cid))
    female = db.execute("SELECT * FROM patients WHERE id = ?", (c["female_id"],)).fetchone()
    male = db.execute("SELECT * FROM patients WHERE id = ?", (c["male_id"],)).fetchone()
    return render_template("ivf/view.html", c=c, female=female, male=male, visits=couple_visits(db, cid))


@bp.route("/couples/<int:cid>/unlink", methods=("POST",))
@requires("ivf_couples", "edit")
def unlink(cid):
    db = get_db()
    c = get_couple(cid)
    reason = request.form.get("reason", "").strip()[:200]
    if c["status"] != "Active":
        flash("This couple is already unlinked.", "error")
    elif not reason:
        flash("Give a reason for unlinking the couple.", "error")
    elif db.execute("SELECT 1 FROM encounters WHERE couple_id = ? AND status = 'Open'", (cid,)).fetchone():
        flash("The couple has an open couple visit: close or cancel it before unlinking.", "error")
    elif db.execute("""SELECT 1 FROM ivf_cycles WHERE couple_id = ?
                       AND status NOT IN ('Completed', 'Cancelled')""", (cid,)).fetchone():
        flash("The couple has an open treatment cycle: complete or cancel it before unlinking.", "error")
    else:
        db.execute("""UPDATE ivf_couples SET status = 'Unlinked', unlinked_at = datetime('now', 'localtime'),
                      unlinked_by = ?, unlink_reason = ? WHERE id = ?""", (g.user["id"], reason, cid))
        audit("unlink", "ivf_couple", cid)
        db.commit()
        flash(f"Couple {c['couple_no']} unlinked. Its visits are kept; each partner can be linked again.", "success")
    return redirect(url_for("ivf.view", cid=cid))
