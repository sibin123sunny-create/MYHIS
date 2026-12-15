"""Blood Bank → Donors & Screening: donor registration, e-Questionnaire link / manual fill, verification,
permanent & temporary blocking, and physical examination.

Blueprints:
- `bbdonor` (/blood-bank/donors, menu `bb_donors` view / create / edit / verify)
- `bbeq`    (/blood-bank/eq, public expiring token endpoint for donor e-Questionnaire)
"""
import secrets
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..db import audit, get_db
from ..errors import RuleError
from ..fields import lookups
from ..i18n import lang as current_lang
from ..identity import RULES as ID_RULES, format_problem, normalise as norm_id
from ..inventory import num
from ..modules import require, requires
from . import (
    ARM_INSPECTIONS, DONOR_STATUSES, DONOR_TYPES, apply_block, din_display, doc_no,
    eligibility_problems, evaluate_exam, refresh_donor_block, unblock_donor,
)

bp = Blueprint("bbdonor", __name__, url_prefix="/blood-bank/donors")
eq_bp = Blueprint("bbeq", __name__, url_prefix="/blood-bank/eq")

EQ_EXPIRY_HOURS = 24
DONOR_ID_TYPES = ["Saudi National ID", "Iqama", "Border Number", "GCC ID", "Passport"]


def _donor(db, did):
    r = db.execute("""SELECT d.*, p.mrn AS patient_mrn
                      FROM bb_donors d LEFT JOIN patients p ON p.id = d.patient_id
                      WHERE d.id = ?""", (did,)).fetchone()
    if r is None:
        abort(404)
    refresh_donor_block(db, did)
    return db.execute("""SELECT d.*, p.mrn AS patient_mrn
                         FROM bb_donors d LEFT JOIN patients p ON p.id = d.patient_id
                         WHERE d.id = ?""", (did,)).fetchone()


def _donation(db, eid):
    r = db.execute("""SELECT e.*, d.donor_no, d.full_name AS donor_name, d.full_name_ar AS donor_name_ar,
                             d.gender, d.date_of_birth, d.blood_group, d.status AS donor_status,
                             d.block_reason, d.blocked_until, d.id_type, d.id_number, d.phone,
                             p.product_code, p.name AS product_name, p.name_ar AS product_name_ar
                      FROM bb_donations e JOIN bb_donors d ON d.id = e.donor_id
                      JOIN bb_isbt_products p ON p.id = e.isbt_product_id
                      WHERE e.id = ?""", (eid,)).fetchone()
    if r is None:
        abort(404)
    return r


def _questions_tree(db, product_id):
    """Main questions for `product_id` each carrying `.sub_questions`."""
    rows = db.execute("""SELECT * FROM bb_questions WHERE isbt_product_id = ? AND active = 1
                         ORDER BY sort_order, id""", (product_id,)).fetchall()
    mains, subs = [], {}
    for r in rows:
        item = dict(r)
        if item["parent_question_id"] is None:
            item["sub_questions"] = []
            mains.append(item)
        else:
            subs.setdefault(item["parent_question_id"], []).append(item)
    for m in mains:
        m["sub_questions"] = subs.get(m["id"], [])
    return mains


def _read_donor(db, f, did=None):
    id_type = (f.get("id_type") or "").strip()
    raw_num = (f.get("id_number") or "").strip()
    id_num = norm_id(raw_num) if id_type in ID_RULES else raw_num.upper()[:40]
    d = {
        "id_type": id_type, "id_number": id_num,
        "full_name": " ".join((f.get("full_name") or "").split())[:120],
        "full_name_ar": " ".join((f.get("full_name_ar") or "").split())[:120] or None,
        "gender": f.get("gender") or "",
        "date_of_birth": (f.get("date_of_birth") or "").strip(),
        "phone": " ".join((f.get("phone") or "").split())[:30],
        "email": (f.get("email") or "").strip()[:100] or None,
        "nationality": " ".join((f.get("nationality") or "").split())[:60] or None,
        "blood_group": (f.get("blood_group") or "").strip() or None,
        "donor_type": f.get("donor_type") or "Voluntary",
        "address": " ".join((f.get("address") or "").split())[:200] or None,
        "notes": " ".join((f.get("notes") or "").split())[:300] or None,
        "patient_id": f.get("patient_id", type=int) or None,
    }
    errors = []
    if id_type not in DONOR_ID_TYPES:
        errors.append("Choose a valid identification document type.")
    elif not id_num:
        errors.append("Enter the identification document number.")
    else:
        if id_type in ID_RULES:
            prob = format_problem(id_type, id_num)
            if prob:
                errors.append(prob[0].upper() + prob[1:] + ".")
        dup = db.execute("SELECT donor_no, full_name FROM bb_donors WHERE id_type = ? AND id_number = ? AND id != ?",
                         (id_type, id_num, did or -1)).fetchone()
        if dup:
            errors.append(f"This {id_type} is already registered to donor {dup['donor_no']} ({dup['full_name']}).")
    if not d["full_name"]:
        errors.append("Enter the donor's full name.")
    if d["gender"] not in ("Male", "Female"):
        errors.append("Choose Male or Female.")
    try:
        dob = date.fromisoformat(d["date_of_birth"])
        if dob > date.today():
            errors.append("Date of birth cannot be in the future.")
    except ValueError:
        errors.append("Enter a valid date of birth.")
    if not d["phone"]:
        errors.append("Enter the donor's phone number.")
    if d["blood_group"] and d["blood_group"] not in lookups()["blood_group"]:
        errors.append("Choose a valid blood group.")
    if d["donor_type"] not in DONOR_TYPES:
        errors.append("Choose a valid donor type.")
    if d["patient_id"] and not db.execute("SELECT 1 FROM patients WHERE id = ? AND deleted = 0",
                                          (d["patient_id"],)).fetchone():
        errors.append("Linked patient record was not found.")
    return d, errors


def _valid_answer(q, val):
    """True when `val` (if non-empty) matches the configured options for Yes/No or Choice questions."""
    if not val:
        return True
    if q["answer_type"] == "Yes/No":
        return val in ("Yes", "No")
    if q["answer_type"] == "Choice":
        choices = [c.strip() for c in (q["choices"] or "").split("|") if c.strip()]
        return val in choices
    return True


def _save_questionnaire(db, e, f, mode, user_id=None, link_id=None):
    """Validate and save answers for main + triggered sub-questions; returns (qid, errors)."""
    if e["status"] in ("Questionnaire verified", "Exam passed", "Deferred", "Collected", "Cancelled"):
        return None, ["This donation's questionnaire can no longer be edited."]
    tree = _questions_tree(db, e["isbt_product_id"])
    if not tree:
        return None, ["No active questions are configured for this ISBT product."]
    errors = []
    if not f.get("pdpl_consent"):
        errors.append("Donor consent for blood donation, PDPL data processing and infectious disease testing is required.")
    answers = []
    worst_type = "None"
    worst_days = 0
    flagged_reasons = []

    def eval_q(q, val):
        nonlocal worst_type, worst_days
        trig = "None"
        days = None
        reason = None
        if q["deferral_type"] != "None" and q["deferral_answer"] and val and val.lower() == q["deferral_answer"].lower():
            trig = q["deferral_type"]
            days = q["deferral_days"]
            reason = q["deferral_reason"]
            if trig == "Permanent":
                worst_type = "Permanent"
            elif trig == "Temporary" and worst_type != "Permanent":
                worst_type = "Temporary"
                worst_days = max(worst_days, days or 1)
            if reason:
                flagged_reasons.append(reason)
        answers.append((q, val, trig, days, reason))

    def check_q(q):
        val = (f.get(f"q_{q['id']}") or "").strip()[:300]
        if q["required"] and not val:
            errors.append(f"Answer required: {q['question_text']}")
        elif not _valid_answer(q, val):
            errors.append(f"Choose a valid answer for: {q['question_text']}")
        eval_q(q, val)
        return val

    for m in tree:
        val = check_q(m)
        for sub in m["sub_questions"]:
            if val and sub["trigger_answer"] and val.lower() == sub["trigger_answer"].lower():
                check_q(sub)

    if errors:
        return None, errors

    db.execute("DELETE FROM bb_questionnaire_answers WHERE questionnaire_id IN (SELECT id FROM bb_questionnaires WHERE donation_id = ?)",
               (e["id"],))
    db.execute("DELETE FROM bb_questionnaires WHERE donation_id = ?", (e["id"],))
    qid = db.execute("""INSERT INTO bb_questionnaires
                        (donation_id, donor_id, isbt_product_id, mode, pdpl_consent, flagged_block_type,
                         flagged_days, flagged_reasons, submitted_by, status)
                        VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, 'Pending verification')""",
                     (e["id"], e["donor_id"], e["isbt_product_id"], mode, worst_type,
                      worst_days if worst_type == "Temporary" else None,
                      "; ".join(flagged_reasons) or None, user_id)).lastrowid
    for q, val, trig, days, reason in answers:
        db.execute("""INSERT INTO bb_questionnaire_answers
                      (questionnaire_id, question_id, question_text, answer, triggered_deferral, deferral_days, deferral_reason)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   (qid, q["id"], q["question_text"], val or None, trig, days, reason))
    db.execute("UPDATE bb_donations SET status = 'Questionnaire filled' WHERE id = ?", (e["id"],))
    if link_id:
        db.execute("UPDATE bb_questionnaire_links SET used_at = datetime('now', 'localtime') WHERE id = ?", (link_id,))
    return qid, []


@bp.route("/")
@requires("bb_donors", "view")
def index():
    db = get_db()
    today_s = date.today().isoformat()
    # Keep temporary deferrals up to date
    for row in db.execute("SELECT id FROM bb_donors WHERE status = 'Temporary block' AND blocked_until < ?",
                          (today_s,)).fetchall():
        refresh_donor_block(db, row["id"], today_s)
    f = {k: (request.args.get(k) or "").strip() for k in ("q", "status", "blood_group")}
    where, params = ["1 = 1"], []
    if f["q"]:
        where.append("(d.donor_no LIKE ? OR d.full_name LIKE ? OR d.id_number LIKE ? OR d.phone LIKE ?)")
        like = f"%{f['q']}%"
        params += [like, like, like, like]
    if f["status"] in DONOR_STATUSES:
        where.append("d.status = ?")
        params.append(f["status"])
    if f["blood_group"]:
        where.append("d.blood_group = ?")
        params.append(f["blood_group"])
    donors = db.execute(f"""SELECT d.*, p.mrn AS patient_mrn
                            FROM bb_donors d LEFT JOIN patients p ON p.id = d.patient_id
                            WHERE {' AND '.join(where)} ORDER BY d.id DESC LIMIT 100""", params).fetchall()
    queue = db.execute("""SELECT e.*, d.donor_no, d.full_name AS donor_name, d.blood_group, p.product_code, p.name AS product_name
                          FROM bb_donations e JOIN bb_donors d ON d.id = e.donor_id
                          JOIN bb_isbt_products p ON p.id = e.isbt_product_id
                          WHERE e.status IN ('Registered', 'Questionnaire sent', 'Questionnaire filled', 'Questionnaire verified', 'Exam passed')
                          ORDER BY e.id DESC LIMIT 50""").fetchall()
    return render_template("blood_bank/donors.html", donors=donors, queue=queue, f=f,
                           statuses=DONOR_STATUSES, blood_groups=lookups()["blood_group"])


@bp.route("/new", methods=("GET", "POST"))
@requires("bb_donors", "create")
def create():
    db = get_db()
    pid = request.args.get("patient_id", type=int)
    current = {"donor_type": "Voluntary", "id_type": "Saudi National ID"}
    if pid:
        existing = db.execute("SELECT id FROM bb_donors WHERE patient_id = ? ORDER BY id DESC LIMIT 1", (pid,)).fetchone()
        if existing and request.method == "GET":
            return redirect(url_for("bbdonor.view", did=existing["id"]))
        pat = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
        if pat:
            current.update({"patient_id": pat["id"], "full_name": pat["full_name"], "full_name_ar": pat["full_name_ar"],
                            "gender": pat["gender"], "date_of_birth": pat["date_of_birth"], "phone": pat["phone"],
                            "email": pat["email"], "nationality": pat["nationality"], "blood_group": pat["blood_group"]})
            doc = db.execute("""SELECT doc_type, doc_value FROM patient_documents
                                WHERE patient_id = ? AND deleted = 0 ORDER BY sort, id""", (pid,)).fetchall()
            for r in doc:
                if r["doc_type"] in DONOR_ID_TYPES:
                    current.update({"id_type": r["doc_type"], "id_number": r["doc_value"]})
                    break
    if request.method == "POST":
        d, errors = _read_donor(db, request.form)
        if errors:
            for m in errors:
                flash(m, "error")
            current = {**current, **d}
        else:
            d["donor_no"] = doc_no(db, "bb_donors", "donor_no", "BBD")
            d["created_by"] = g.user["id"]
            did = db.execute(f"INSERT INTO bb_donors ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})",
                             list(d.values())).lastrowid
            audit("create", "bb_donor", did)
            db.commit()
            flash(f"Donor {d['donor_no']} registered.", "success")
            return redirect(url_for("bbdonor.view", did=did))
    return render_template("blood_bank/donor_form.html", current=current, did=None,
                           id_types=DONOR_ID_TYPES, donor_types=DONOR_TYPES, blood_groups=lookups()["blood_group"])


@bp.route("/<int:did>", methods=("GET", "POST"))
@requires("bb_donors", "view")
def view(did):
    db = get_db()
    d = _donor(db, did)
    edit = request.args.get("edit") == "1"
    if request.method == "POST":
        require("bb_donors", "edit")
        upd, errors = _read_donor(db, request.form, did=did)
        if errors:
            for m in errors:
                flash(m, "error")
            d = {**dict(d), **upd}
            edit = True
        else:
            upd["updated_by"] = g.user["id"]
            db.execute(f"UPDATE bb_donors SET {', '.join(k + ' = ?' for k in upd)}, updated_at = datetime('now', 'localtime') WHERE id = ?",
                       [*upd.values(), did])
            audit("update", "bb_donor", did)
            db.commit()
            flash("Donor record updated.", "success")
            return redirect(url_for("bbdonor.view", did=did))
    blocks = db.execute("""SELECT b.*, u1.full_name AS blocked_name, u2.full_name AS unblocked_name
                           FROM bb_donor_blocks b LEFT JOIN users u1 ON u1.id = b.blocked_by
                           LEFT JOIN users u2 ON u2.id = b.unblocked_by
                           WHERE b.donor_id = ? ORDER BY b.id DESC""", (did,)).fetchall()
    donations = db.execute("""SELECT e.*, p.product_code, p.name AS product_name
                              FROM bb_donations e JOIN bb_isbt_products p ON p.id = e.isbt_product_id
                              WHERE e.donor_id = ? ORDER BY e.id DESC""", (did,)).fetchall()
    products_list = db.execute("""SELECT id, product_code, name FROM bb_isbt_products WHERE active = 1
                                  ORDER BY is_whole_blood DESC, sort_order, product_code""").fetchall()
    problems = eligibility_problems(db, d)
    return render_template("blood_bank/donor_view.html", d=d, edit=edit, blocks=blocks, donations=donations,
                           products=products_list, problems=problems,
                           id_types=DONOR_ID_TYPES, donor_types=DONOR_TYPES, blood_groups=lookups()["blood_group"])


@bp.route("/<int:did>/block", methods=("POST",))
@requires("bb_donors", "edit")
def block(did):
    db = get_db()
    d = _donor(db, did)
    f = request.form
    btype = f.get("block_type") or ""
    reason = " ".join((f.get("reason") or "").split())[:200]
    days = f.get("days", type=int)
    back = url_for("bbdonor.view", did=did)
    if btype not in ("Temporary", "Permanent"):
        raise RuleError("Choose Temporary or Permanent block.", back=back)
    if not reason:
        raise RuleError("Enter the reason for blocking this donor.", back=back)
    if btype == "Temporary" and (not days or not 1 <= days <= 3650):
        raise RuleError("Enter temporary block duration in days (1 to 3650).", back=back)
    _, until = apply_block(db, d["id"], btype, reason, days=days, source="Manual", user_id=g.user["id"])
    audit("block", "bb_donor", d["id"], f"{btype}: {reason}")
    db.commit()
    flash(f"Donor {d['donor_no']} placed on {btype.lower()} block" + (f" until {until}." if until else "."), "success")
    return redirect(back)


@bp.route("/<int:did>/unblock", methods=("POST",))
@requires("bb_donors", "edit")
def unblock(did):
    db = get_db()
    d = _donor(db, did)
    reason = " ".join((request.form.get("reason") or "").split())[:200]
    back = url_for("bbdonor.view", did=did)
    if not reason:
        raise RuleError("Enter the reason for removing the donor block.", back=back)
    if d["status"] == "Eligible":
        raise RuleError("This donor has no active block.", back=back)
    unblock_donor(db, d["id"], reason, user_id=g.user["id"])
    audit("unblock", "bb_donor", d["id"], reason)
    db.commit()
    flash(f"Block cleared for donor {d['donor_no']}.", "success")
    return redirect(back)


@bp.route("/<int:did>/screen", methods=("POST",))
@requires("bb_donors", "create")
def start_screening(did):
    db = get_db()
    d = _donor(db, did)
    back = url_for("bbdonor.view", did=did)
    problems = eligibility_problems(db, d)
    if problems:
        raise RuleError(" ".join(problems), back=back)
    pid = request.form.get("isbt_product_id", type=int)
    prod = db.execute("SELECT * FROM bb_isbt_products WHERE id = ? AND active = 1", (pid,)).fetchone() if pid else None
    if prod is None:
        raise RuleError("Choose an active ISBT product for donation.", back=back)
    dno = doc_no(db, "bb_donations", "donation_no", "DON")
    eid = db.execute("""INSERT INTO bb_donations (donation_no, donor_id, isbt_product_id, status, created_by)
                        VALUES (?, ?, ?, 'Registered', ?)""",
                     (dno, did, prod["id"], g.user["id"])).lastrowid
    audit("create", "bb_donation", eid)
    db.commit()
    flash(f"Donation screening {dno} started.", "success")
    return redirect(url_for("bbdonor.donation_view", eid=eid))


@bp.route("/donation/<int:eid>")
@requires("bb_donors", "view")
def donation_view(eid):
    db = get_db()
    e = _donation(db, eid)
    q = db.execute("""SELECT q.*, u1.full_name AS submitted_name, u2.full_name AS verified_name
                      FROM bb_questionnaires q LEFT JOIN users u1 ON u1.id = q.submitted_by
                      LEFT JOIN users u2 ON u2.id = q.verified_by WHERE q.donation_id = ?""", (eid,)).fetchone()
    answers = db.execute("SELECT * FROM bb_questionnaire_answers WHERE questionnaire_id = ? ORDER BY id",
                         (q["id"],)).fetchall() if q else []
    link = db.execute("SELECT * FROM bb_questionnaire_links WHERE donation_id = ? ORDER BY id DESC LIMIT 1",
                      (eid,)).fetchone()
    exam = db.execute("""SELECT x.*, u.full_name AS examiner_name FROM bb_physical_exams x
                         LEFT JOIN users u ON u.id = x.examined_by WHERE x.donation_id = ?""", (eid,)).fetchone()
    eq_url = url_for("bbeq.fill", token=link["token"], _external=True) if link else None
    collection = db.execute("SELECT id, din, outcome FROM bb_collections WHERE donation_id = ?", (eid,)).fetchone()
    return render_template("blood_bank/donation.html", e=e, q=q, answers=answers, link=link, eq_url=eq_url, exam=exam,
                           now_str=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), collection=collection,
                           din_display=din_display)


@bp.route("/donation/<int:eid>/eq-link", methods=("POST",))
@requires("bb_donors", "edit")
def send_eq_link(eid):
    db = get_db()
    e = _donation(db, eid)
    back = url_for("bbdonor.donation_view", eid=eid)
    if e["status"] in ("Questionnaire verified", "Exam passed", "Deferred", "Collected", "Cancelled"):
        raise RuleError("Cannot send an e-Questionnaire link at this stage.", back=back)
    if not db.execute("SELECT 1 FROM bb_questions WHERE isbt_product_id = ? AND active = 1 LIMIT 1",
                      (e["isbt_product_id"],)).fetchone():
        raise RuleError("Configure questions for this ISBT product in Master → Blood Bank Setup first.", back=back)
    tok = secrets.token_urlsafe(24)
    exp = (datetime.now() + timedelta(hours=EQ_EXPIRY_HOURS)).strftime("%Y-%m-%d %H:%M:%S")
    db.execute("INSERT INTO bb_questionnaire_links (donation_id, token, expires_at, created_by) VALUES (?, ?, ?, ?)",
               (eid, tok, exp, g.user["id"]))
    if e["status"] == "Registered":
        db.execute("UPDATE bb_donations SET status = 'Questionnaire sent' WHERE id = ?", (eid,))
    audit("send_eq", "bb_donation", eid)
    db.commit()
    flash("e-Questionnaire link generated. Share it with the donor (valid for 24 hours).", "success")
    return redirect(back)


@bp.route("/donation/<int:eid>/questionnaire", methods=("GET", "POST"))
@requires("bb_donors", "edit")
def fill_questionnaire(eid):
    db = get_db()
    e = _donation(db, eid)
    tree = _questions_tree(db, e["isbt_product_id"])
    posted = {}
    if request.method == "POST":
        posted = dict(request.form)
        qid, errors = _save_questionnaire(db, e, request.form, mode="Manual", user_id=g.user["id"])
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            audit("fill_questionnaire", "bb_donation", eid, f"q={qid}")
            db.commit()
            flash("Questionnaire saved. Proceed to verification.", "success")
            return redirect(url_for("bbdonor.donation_view", eid=eid))
    return render_template("blood_bank/questionnaire_form.html", e=e, tree=tree, posted=posted, public=False,
                           ui_lang=current_lang())


@bp.route("/donation/<int:eid>/verify", methods=("POST",))
@requires("bb_donors", "verify")
def verify_questionnaire(eid):
    db = get_db()
    e = _donation(db, eid)
    back = url_for("bbdonor.donation_view", eid=eid)
    q = db.execute("SELECT * FROM bb_questionnaires WHERE donation_id = ?", (eid,)).fetchone()
    if q is None:
        raise RuleError("Fill or collect the donor questionnaire before verification.", back=back)
    if e["status"] not in ("Questionnaire filled", "Questionnaire verified"):
        raise RuleError("Questionnaire verification is not open in the current stage.", back=back)
    decision = request.form.get("decision") or ""
    note = " ".join((request.form.get("note") or "").split())[:200] or None
    if decision == "pass":
        if q["flagged_block_type"] == "Permanent":
            raise RuleError(f"Permanent deferral rule triggered ({q['flagged_reasons']}): defer the donor instead.",
                            back=back)
        if q["flagged_block_type"] == "Temporary" and not note:
            raise RuleError("Enter a verification note to override a temporary deferral flag.", back=back)
        db.execute("""UPDATE bb_questionnaires SET status = 'Verified', verified_at = datetime('now', 'localtime'),
                      verified_by = ?, verification_note = ? WHERE id = ?""", (g.user["id"], note, q["id"]))
        db.execute("UPDATE bb_donations SET status = 'Questionnaire verified' WHERE id = ?", (eid,))
        audit("verify_questionnaire", "bb_donation", eid, "Verified")
        db.commit()
        flash("Questionnaire verified. Proceed to physical examination.", "success")
    elif decision == "defer":
        btype = request.form.get("deferral_type") or (q["flagged_block_type"] if q["flagged_block_type"] != "None" else "Temporary")
        if btype not in ("Temporary", "Permanent"):
            raise RuleError("Choose Temporary or Permanent deferral.", back=back)
        if q["flagged_block_type"] == "Permanent" and btype != "Permanent":
            raise RuleError(
                f"Permanent deferral rule triggered ({q['flagged_reasons']}): cannot downgrade to temporary deferral.",
                back=back,
            )
        days = request.form.get("deferral_days", type=int) or q["flagged_days"]
        reason = " ".join((request.form.get("deferral_reason") or "").split())[:200] or q["flagged_reasons"] or "Questionnaire deferral"
        if btype == "Temporary" and (not days or not 1 <= days <= 3650):
            raise RuleError("Enter temporary deferral days (1 to 3650).", back=back)
        _, until = apply_block(db, e["donor_id"], btype, reason, days=days, source="Questionnaire",
                               donation_id=eid, user_id=g.user["id"])
        db.execute("""UPDATE bb_questionnaires SET status = 'Deferred', verified_at = datetime('now', 'localtime'),
                      verified_by = ?, verification_note = ? WHERE id = ?""", (g.user["id"], note or reason, q["id"]))
        db.execute("""UPDATE bb_donations SET status = 'Deferred', deferral_type = ?, deferral_until = ?,
                      deferral_reason = ? WHERE id = ?""", (btype, until, reason, eid))
        audit("defer_donor", "bb_donation", eid, f"{btype}: {reason}")
        db.commit()
        flash(f"Donor deferred ({btype.lower()}" + (f" until {until}" if until else "") + ").", "success")
    else:
        raise RuleError("Choose Verify & pass or Defer.", back=back)
    return redirect(back)


@bp.route("/donation/<int:eid>/cancel", methods=("POST",))
@requires("bb_donors", "edit")
def cancel_donation(eid):
    db = get_db()
    e = _donation(db, eid)
    back = url_for("bbdonor.donation_view", eid=eid)
    if e["status"] in ("Deferred", "Collected", "Cancelled"):
        raise RuleError("Only open screening episodes before collection or deferral can be cancelled.", back=back)
    reason = " ".join((request.form.get("cancel_reason") or "").split())[:200]
    if not reason:
        raise RuleError("Enter the reason for cancelling this donation screening.", back=back)
    db.execute("UPDATE bb_donations SET status = 'Cancelled', cancel_reason = ? WHERE id = ?", (reason, eid))
    audit("cancel", "bb_donation", eid, reason)
    db.commit()
    flash(f"Donation screening {e['donation_no']} cancelled.", "success")
    return redirect(back)


@bp.route("/donation/<int:eid>/exam", methods=("GET", "POST"))
@requires("bb_donors", "edit")
def physical_exam(eid):
    db = get_db()
    e = _donation(db, eid)
    back = url_for("bbdonor.donation_view", eid=eid)
    if e["status"] not in ("Questionnaire verified", "Exam passed"):
        raise RuleError("Verify the questionnaire before recording the physical examination.", back=back)
    existing = db.execute("SELECT * FROM bb_physical_exams WHERE donation_id = ?", (eid,)).fetchone()
    current = dict(existing) if existing else {"arm_inspection": "Clear"}
    if request.method == "POST":
        f = request.form
        bp_sys = f.get("bp_systolic", type=int)
        bp_dia = f.get("bp_diastolic", type=int)
        pulse = f.get("pulse", type=int)
        temp = num(f.get("temperature"))
        weight = num(f.get("weight_kg"))
        hb = num(f.get("hemoglobin"))
        hct = num(f.get("hematocrit"))
        arm = f.get("arm_inspection") or "Clear"
        notes = " ".join((f.get("notes") or "").split())[:300] or None
        current = {"bp_systolic": bp_sys, "bp_diastolic": bp_dia, "pulse": pulse,
                   "temperature": temp if temp is not False else "", "weight_kg": weight if weight is not False else "",
                   "hemoglobin": hb if hb is not False else "", "hematocrit": hct if hct is not False else "",
                   "arm_inspection": arm, "notes": notes}
        errors = []
        if not bp_sys or not 40 <= bp_sys <= 300 or not bp_dia or not 20 <= bp_dia <= 200:
            errors.append("Enter valid blood pressure values.")
        if not pulse or not 20 <= pulse <= 250:
            errors.append("Enter a valid pulse rate.")
        if temp is None or temp is False or not 30 <= temp <= 45:
            errors.append("Enter a valid temperature in °C.")
        if weight is None or weight is False or not 10 <= weight <= 300:
            errors.append("Enter a valid weight in kg.")
        if hb is None or hb is False or not 2 <= hb <= 25:
            errors.append("Enter a valid haemoglobin in g/dL.")
        if hct is False or (hct is not None and not 5 <= hct <= 80):
            errors.append("Enter a valid haematocrit %.")
        if arm not in ARM_INSPECTIONS:
            errors.append("Choose a valid arm inspection finding.")
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            fit, fail_reasons, sug_days = evaluate_exam(e["gender"], bp_sys, bp_dia, pulse, temp, weight, hb, arm)
            manual_defer = f.get("force_defer") == "1"
            if fit and not manual_defer:
                db.execute("DELETE FROM bb_physical_exams WHERE donation_id = ?", (eid,))
                db.execute("""INSERT INTO bb_physical_exams
                              (donation_id, donor_id, bp_systolic, bp_diastolic, pulse, temperature, weight_kg,
                               hemoglobin, hematocrit, arm_inspection, notes, result, examined_by)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Fit', ?)""",
                           (eid, e["donor_id"], bp_sys, bp_dia, pulse, temp, weight, hb, hct, arm, notes, g.user["id"]))
                db.execute("UPDATE bb_donations SET status = 'Exam passed' WHERE id = ?", (eid,))
                audit("exam_pass", "bb_donation", eid)
                db.commit()
                flash("Physical examination passed. Donor is eligible for blood collection.", "success")
                return redirect(back)
            def_type = f.get("deferral_type") or "Temporary"
            if def_type not in ("Temporary", "Permanent"):
                def_type = "Temporary"
            def_days = f.get("deferral_days", type=int) or sug_days or 14
            def_reason = " ".join((f.get("deferral_reason") or "").split())[:200] or "; ".join(fail_reasons) or "Deferred on physical examination"
            _, until = apply_block(db, e["donor_id"], def_type, def_reason, days=def_days, source="Physical exam",
                                   donation_id=eid, user_id=g.user["id"])
            db.execute("DELETE FROM bb_physical_exams WHERE donation_id = ?", (eid,))
            db.execute("""INSERT INTO bb_physical_exams
                          (donation_id, donor_id, bp_systolic, bp_diastolic, pulse, temperature, weight_kg,
                           hemoglobin, hematocrit, arm_inspection, notes, result, deferral_type, deferral_days,
                           deferral_reason, examined_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Deferred', ?, ?, ?, ?)""",
                       (eid, e["donor_id"], bp_sys, bp_dia, pulse, temp, weight, hb, hct, arm, notes,
                        def_type, def_days if def_type == "Temporary" else None, def_reason, g.user["id"]))
            db.execute("""UPDATE bb_donations SET status = 'Deferred', deferral_type = ?, deferral_until = ?,
                          deferral_reason = ? WHERE id = ?""", (def_type, until, def_reason, eid))
            audit("exam_defer", "bb_donation", eid, def_reason)
            db.commit()
            flash(f"Donor deferred on physical examination: {def_reason}", "error")
            return redirect(back)
    return render_template("blood_bank/exam_form.html", e=e, current=current, arms=ARM_INSPECTIONS)


@eq_bp.route("/<token>", methods=("GET", "POST"))
def fill(token):
    """Public tokenised e-Questionnaire for the donor (no staff login; invalid/expired/used tokens return 404)."""
    db = get_db()
    now_s = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    link = db.execute("SELECT * FROM bb_questionnaire_links WHERE token = ?", (token,)).fetchone()
    if link is None or link["used_at"] is not None or link["expires_at"] < now_s:
        abort(404)
    e = _donation(db, link["donation_id"])
    if e["status"] in ("Questionnaire verified", "Exam passed", "Deferred", "Collected", "Cancelled"):
        abort(404)
    tree = _questions_tree(db, e["isbt_product_id"])
    posted = {}
    if request.method == "POST":
        posted = dict(request.form)
        _, errors = _save_questionnaire(db, e, request.form, mode="e-Questionnaire", user_id=None, link_id=link["id"])
        if errors:
            for m in errors:
                flash(m, "error")
        else:
            db.commit()
            return render_template("blood_bank/eq_done.html", e=e)
    return render_template("blood_bank/eq_public.html", e=e, tree=tree, posted=posted, token=token)
