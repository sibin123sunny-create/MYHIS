"""Patient privacy under the Saudi PDPL (plan phase 56a): the privacy notice, the patient's record of it and the
patient's own copy of their data.

**Privacy notice** (`privacy_notices`, menu `privacy_notice` view / edit): what the hospital tells patients about the
data it keeps, in English and Arabic. Versioned – publishing new text makes a new version and patients informed under
an older one show as *needs updating*. The **purposes** (`privacy_purposes`) list what data is used for and on what
legal basis: care, insurance / NPHIES and national reporting need no consent (the patient is informed); reminders,
research and marketing are *optional* – the patient gives or declines consent and may withdraw it.

**Consent record** (`patient_privacy_consents`, menu `privacy_consents` view / record / print / export): recording the
notice for a patient writes one row per active purpose (Informed / Given / Declined, how – signed form, verbal,
electronic – and by whom: the patient or a guardian); recording again supersedes the earlier rows. Withdrawing an
optional consent keeps the row with the time and reason. Registration is never blocked (ER and unknown patients): the
patient record shows *privacy notice not recorded* instead. The bilingual form prints with the patient's decisions.

**Data export** (`export` action, granted by hand): every row that belongs to the patient – the tables listed in
`merge.MOVE`, which a test keeps complete – as one JSON file; incident reports are left out (quality-review records,
which name staff). Each export is audited."""
import json
from datetime import datetime

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .dbapi import columns
from .modules import can, requires

bp = Blueprint("privacy", __name__, url_prefix="/privacy")

LEGAL_BASES = ["Healthcare provision", "Legal obligation", "Contract", "Consent"]
METHODS = ["Signed form", "Verbal", "Electronic"]
GIVEN_BY = ["Patient", "Guardian"]
# Rows of these tables are not the patient's to receive: quality-review records naming staff.
EXPORT_SKIP = {"incidents"}

SEED_PURPOSES = [
    ("care", "Diagnosis, treatment and care", "التشخيص والعلاج والرعاية", "Healthcare provision", 0),
    ("insurance", "Insurance eligibility, approvals and claims (NPHIES)", "أهلية التأمين والموافقات والمطالبات (نفيس)",
     "Legal obligation", 0),
    ("reporting", "Reporting required by law (Ministry of Health, public health)",
     "التبليغ الذي يفرضه النظام (وزارة الصحة، الصحة العامة)", "Legal obligation", 0),
    ("reminders", "Appointment and result reminders by SMS / WhatsApp", "تذكير المواعيد والنتائج عبر الرسائل النصية / واتساب",
     "Consent", 1),
    ("research", "Use of de-identified data for research and quality studies",
     "استخدام البيانات غير المعرِّفة في البحث ودراسات الجودة", "Consent", 1),
    ("marketing", "News and offers from the hospital", "الأخبار والعروض من المستشفى", "Consent", 1),
]
SEED_NOTICE = """DRAFT – the hospital must review this text with its data protection officer before use.

We collect and keep your personal and health information (identity, contact details, medical history, examinations, results, treatment, billing and insurance details) to provide your care. We keep it confidential and share it only with the people caring for you, your insurer (through NPHIES), and the authorities where the law requires.

You may ask to see a copy of your data, to correct it, or to withdraw a consent you gave for an optional use below. Withdrawing consent does not affect your care. Medical records are kept for the period the regulations require.

Questions or requests: the hospital's data protection officer, through the patient relations office."""
SEED_NOTICE_AR = """مسودة – على المستشفى مراجعة هذا النص مع مسؤول حماية البيانات قبل استخدامه.

نجمع معلوماتك الشخصية والصحية (الهوية، بيانات التواصل، التاريخ المرضي، الفحوصات، النتائج، العلاج، الفواتير والتأمين) ونحتفظ بها لتقديم الرعاية لك. نحافظ على سريتها ولا نشاركها إلا مع القائمين على رعايتك، وشركة التأمين (عبر نفيس)، والجهات الرسمية حيث يفرض النظام ذلك.

يحق لك طلب نسخة من بياناتك أو تصحيحها أو سحب موافقة قدمتها لاستخدام اختياري أدناه، ولا يؤثر سحب الموافقة في رعايتك. تُحفظ السجلات الطبية للمدة التي تحددها الأنظمة.

للاستفسارات أو الطلبات: مسؤول حماية البيانات في المستشفى عن طريق مكتب علاقات المرضى."""


def seed(db):
    """The first notice (a draft) and the starter purposes, when empty."""
    if db.execute("SELECT 1 FROM privacy_notices").fetchone() is None:
        db.execute("""INSERT INTO privacy_notices (version, title, body, body_ar, active)
                      VALUES (1, 'Patient privacy notice', ?, ?, 1)""", (SEED_NOTICE, SEED_NOTICE_AR))
    if db.execute("SELECT 1 FROM privacy_purposes").fetchone() is None:
        for i, (code, name, name_ar, basis, optional) in enumerate(SEED_PURPOSES):
            db.execute("""INSERT INTO privacy_purposes (code, name, name_ar, legal_basis, optional, sort)
                          VALUES (?, ?, ?, ?, ?, ?)""", (code, name, name_ar, basis, optional, (i + 1) * 10))


def notice(db):
    return db.execute("SELECT * FROM privacy_notices WHERE active = 1 ORDER BY version DESC LIMIT 1").fetchone()


def purposes(db, active_only=True):
    return db.execute(f"SELECT * FROM privacy_purposes {'WHERE active = 1' if active_only else ''} ORDER BY sort, id").fetchall()


def current(db, pid):
    """The patient's rows in force, one per purpose (latest, not superseded)."""
    return db.execute(
        """SELECT c.*, u.full_name AS recorded_by_name, w.full_name AS withdrawn_by_name, p.optional
           FROM patient_privacy_consents c JOIN privacy_purposes p ON p.id = c.purpose_id
           LEFT JOIN users u ON u.id = c.recorded_by LEFT JOIN users w ON w.id = c.withdrawn_by
           WHERE c.patient_id = ? AND c.superseded_at IS NULL ORDER BY p.sort, p.id""", (pid,)).fetchall()


def status(db, pid):
    """{'state': 'none' | 'old' | 'current', 'version', 'declined': [purpose names]} for the patient record."""
    rows = current(db, pid)
    n = notice(db)
    if not rows:
        return {"state": "none", "version": None, "declined": [], "notice_version": n["version"] if n else None}
    version = max(r["notice_version"] for r in rows)
    covered = {r["purpose_id"] for r in rows}
    missing = [p for p in purposes(db) if p["id"] not in covered]
    state = "current" if n and version >= n["version"] and not missing else "old"
    declined = [r["purpose_name"] for r in rows if r["decision"] == "Declined" or r["withdrawn_at"]]
    return {"state": state, "version": version, "declined": declined, "notice_version": n["version"] if n else None}


def consented(db, pid, code):
    """True when the patient gave (and hasn't withdrawn) consent for an optional purpose, e.g. 'reminders'."""
    return db.execute(
        """SELECT 1 FROM patient_privacy_consents c JOIN privacy_purposes p ON p.id = c.purpose_id
           WHERE c.patient_id = ? AND p.code = ? AND c.superseded_at IS NULL AND c.withdrawn_at IS NULL
           AND c.decision IN ('Given', 'Informed')""", (pid, code)).fetchone() is not None


@bp.app_context_processor
def helpers():
    return {"privacy_status": lambda pid: status(get_db(), pid)}


def _patient(db, pid):
    p = db.execute("SELECT * FROM patients WHERE id = ? AND deleted = 0", (pid,)).fetchone()
    if p is None:
        abort(404)
    return p


# ---------------- consents ----------------

@bp.route("/")
@requires("privacy_consents", "view")
def index():
    db = get_db()
    mrn = request.args.get("mrn", "").strip()
    if mrn:
        p = db.execute("SELECT id FROM patients WHERE mrn = ? COLLATE NOCASE AND deleted = 0", (mrn,)).fetchone()
        if p:
            return redirect(url_for("privacy.patient", pid=p["id"]))
        flash(f"No patient with MRN {mrn}.", "error")
    n = notice(db)
    counts = db.execute(
        """SELECT COUNT(*) AS patients,
                  SUM(EXISTS (SELECT 1 FROM patient_privacy_consents c WHERE c.patient_id = p.id AND c.superseded_at IS NULL
                              AND c.notice_version >= ?)) AS current,
                  SUM(NOT EXISTS (SELECT 1 FROM patient_privacy_consents c WHERE c.patient_id = p.id)) AS never
           FROM patients p WHERE p.deleted = 0""", (n["version"] if n else 0,)).fetchone()
    recent = db.execute(
        """SELECT c.patient_id, p.full_name, p.mrn, c.notice_version, c.method, c.given_by, c.recorded_at,
                  u.full_name AS recorded_by_name,
                  SUM(c.decision = 'Declined') AS declined
           FROM patient_privacy_consents c JOIN patients p ON p.id = c.patient_id LEFT JOIN users u ON u.id = c.recorded_by
           WHERE p.deleted = 0
           GROUP BY c.patient_id, c.recorded_at, p.id, c.notice_version, c.method, c.given_by, u.id
           ORDER BY c.recorded_at DESC, MAX(c.id) DESC LIMIT 30""").fetchall()
    withdrawn = db.execute(
        """SELECT c.*, p.full_name, p.mrn, w.full_name AS withdrawn_by_name FROM patient_privacy_consents c
           JOIN patients p ON p.id = c.patient_id LEFT JOIN users w ON w.id = c.withdrawn_by
           WHERE c.withdrawn_at IS NOT NULL AND c.withdrawn_at >= datetime('now', 'localtime', '-90 days')
           ORDER BY c.withdrawn_at DESC""").fetchall()
    return render_template("privacy/index.html", n=n, counts=counts, recent=recent, withdrawn=withdrawn)


@bp.route("/patient/<int:pid>")
@requires("privacy_consents", "view")
def patient(pid):
    db = get_db()
    p = _patient(db, pid)
    history = db.execute(
        """SELECT c.*, u.full_name AS recorded_by_name, w.full_name AS withdrawn_by_name FROM patient_privacy_consents c
           LEFT JOIN users u ON u.id = c.recorded_by LEFT JOIN users w ON w.id = c.withdrawn_by
           WHERE c.patient_id = ? AND c.superseded_at IS NOT NULL ORDER BY c.recorded_at DESC, c.id DESC""", (pid,)).fetchall()
    return render_template("privacy/patient.html", p=p, n=notice(db), purposes=purposes(db), rows=current(db, pid),
                           st=status(db, pid), history=history, METHODS=METHODS, GIVEN_BY=GIVEN_BY)


@bp.route("/patient/<int:pid>/record", methods=("POST",))
@requires("privacy_consents", "record")
def record(pid):
    db = get_db()
    p = _patient(db, pid)
    n = notice(db)
    f = request.form
    method, given_by = f.get("method"), f.get("given_by", "Patient")
    guardian = f.get("guardian_name", "").strip()[:120]
    back = redirect(url_for("privacy.patient", pid=pid))
    if n is None:
        flash("There is no active privacy notice. Publish one in Privacy Notice first.", "error")
        return back
    if method not in METHODS or given_by not in GIVEN_BY:
        flash("Choose how the notice was given and who received it.", "error")
        return back
    if given_by == "Guardian" and not guardian:
        flash("Enter the guardian's name.", "error")
        return back
    decisions = {}
    for pu in purposes(db):
        if pu["optional"]:
            d = f.get(f"decision_{pu['id']}")
            if d not in ("Given", "Declined"):
                flash(f"Choose Given or Declined for “{pu['name']}”.", "error")
                return back
            decisions[pu["id"]] = (pu["name"], d)
        else:
            decisions[pu["id"]] = (pu["name"], "Informed")
    if f.get("confirm") != "1":
        flash("Tick that the patient (or guardian) received the privacy notice.", "error")
        return back
    db.execute("""UPDATE patient_privacy_consents SET superseded_at = datetime('now', 'localtime')
                  WHERE patient_id = ? AND superseded_at IS NULL""", (pid,))
    for purpose_id, (name, d) in decisions.items():
        db.execute(
            """INSERT INTO patient_privacy_consents (patient_id, notice_id, notice_version, purpose_id, purpose_name,
                   decision, method, given_by, guardian_name, recorded_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (pid, n["id"], n["version"], purpose_id, name, d, method, given_by,
             guardian if given_by == "Guardian" else None, g.user["id"]))
    declined = [name for name, d in decisions.values() if d == "Declined"]
    audit("privacy_record", "patient", pid, f"notice v{n['version']}, {method}"
          + (f"; declined: {', '.join(declined)}" if declined else ""))
    db.commit()
    flash(f"Privacy notice v{n['version']} recorded for {p['full_name']}.", "success")
    return back


@bp.route("/consent/<int:cid>/withdraw", methods=("POST",))
@requires("privacy_consents", "record")
def withdraw(cid):
    db = get_db()
    c = db.execute("""SELECT c.*, p.optional FROM patient_privacy_consents c JOIN privacy_purposes p ON p.id = c.purpose_id
                      WHERE c.id = ?""", (cid,)).fetchone()
    if c is None:
        abort(404)
    back = redirect(url_for("privacy.patient", pid=c["patient_id"]))
    reason = request.form.get("reason", "").strip()[:200]
    if not c["optional"] or c["decision"] != "Given" or c["withdrawn_at"] or c["superseded_at"]:
        flash("Only a consent the patient gave for an optional use, still in force, can be withdrawn.", "error")
        return back
    if not reason:
        flash("Enter how the patient asked to withdraw (e.g. in person, by letter).", "error")
        return back
    db.execute("""UPDATE patient_privacy_consents SET withdrawn_at = datetime('now', 'localtime'), withdrawn_by = ?,
                  withdraw_reason = ? WHERE id = ?""", (g.user["id"], reason, cid))
    audit("privacy_withdraw", "patient", c["patient_id"], f"{c['purpose_name']}: {reason}")
    db.commit()
    flash(f"Consent withdrawn: {c['purpose_name']}.", "success")
    return back


@bp.route("/patient/<int:pid>/print")
@requires("privacy_consents", "print")
def print_form(pid):
    """The bilingual notice with the purposes – blank boxes, or the decisions on record."""
    db = get_db()
    p = _patient(db, pid)
    n = notice(db)
    if n is None:
        abort(404)
    rows = {r["purpose_id"]: r for r in current(db, pid)}
    audit("print", "privacy_notice", pid, f"v{n['version']}")
    db.commit()
    return render_template("privacy/print.html", p=p, n=n, purposes=purposes(db), rows=rows)


# ---------------- the patient's data ----------------

def export_data(db, pid):
    """Every row of the patient's data, by table (`merge.MOVE`, less EXPORT_SKIP)."""
    from .merge import MOVE
    p = db.execute("SELECT * FROM patients WHERE id = ?", (pid,)).fetchone()
    out = {"patient": dict(p), "sections": {}}
    for table, col, label in MOVE:
        if table in EXPORT_SKIP:
            continue
        cols = columns(db, table)
        where = f"{col} = ?" + (" AND deleted = 0" if "deleted" in cols else "")
        rows = [dict(r) for r in db.execute(f"SELECT * FROM {table} WHERE {where} ORDER BY id", (pid,))]
        if rows:
            out["sections"].setdefault(label, []).extend(rows)
    return out


@bp.route("/patient/<int:pid>/export")
@requires("privacy_consents", "export")
def export(pid):
    db = get_db()
    p = _patient(db, pid)
    data = export_data(db, pid)
    data = {"hospital_information_system": "Ḥayāh", "generated_at": datetime.now().isoformat(timespec="seconds"),
            "generated_by": g.user["full_name"],
            "note": "A copy of the personal data the hospital keeps about this patient (PDPL access request). "
                    "Staff quality-review records are not included.", **data}
    audit("privacy_export", "patient", pid, f"{sum(len(v) for v in data['sections'].values())} rows")
    db.commit()
    body = json.dumps(data, ensure_ascii=False, indent=2, default=str)
    return Response(body, mimetype="application/json",
                    headers={"Content-Disposition": f"attachment; filename=patient-data-{p['mrn']}.json"})


# ---------------- the notice and purposes ----------------

@bp.route("/notice")
@requires("privacy_notice", "view")
def notice_view():
    db = get_db()
    versions = db.execute("""SELECT n.*, u.full_name AS created_by_name,
                                    (SELECT COUNT(DISTINCT patient_id) FROM patient_privacy_consents c WHERE c.notice_id = n.id) AS patients
                             FROM privacy_notices n LEFT JOIN users u ON u.id = n.created_by ORDER BY n.version DESC""").fetchall()
    return render_template("privacy/notice.html", n=notice(db), versions=versions, purposes=purposes(db, False),
                           LEGAL_BASES=LEGAL_BASES)


@bp.route("/notice/publish", methods=("POST",))
@requires("privacy_notice", "edit")
def publish():
    db = get_db()
    f = request.form
    title, body, body_ar = f.get("title", "").strip()[:150], f.get("body", "").strip(), f.get("body_ar", "").strip()
    if not title or not body:
        flash("Enter the title and the English text.", "error")
        return redirect(url_for("privacy.notice_view"))
    cur = notice(db)
    if cur and (cur["title"], cur["body"], cur["body_ar"] or "") == (title, body, body_ar):
        flash("The text is unchanged; no new version was made.", "warning")
        return redirect(url_for("privacy.notice_view"))
    version = (db.execute("SELECT MAX(version) FROM privacy_notices").fetchone()[0] or 0) + 1
    db.execute("UPDATE privacy_notices SET active = 0")
    db.execute("""INSERT INTO privacy_notices (version, title, body, body_ar, active, created_by)
                  VALUES (?, ?, ?, ?, 1, ?)""", (version, title, body, body_ar or None, g.user["id"]))
    audit("privacy_notice_publish", "privacy_notice", version)
    db.commit()
    flash(f"Version {version} is now the notice given to patients. Patients informed under an older version show as "
          "needing an update.", "success")
    return redirect(url_for("privacy.notice_view"))


@bp.route("/purposes", methods=("POST",))
@requires("privacy_notice", "edit")
def save_purposes():
    db = get_db()
    f = request.form
    changed = 0
    for pu in purposes(db, False):
        name = f.get(f"name_{pu['id']}", "").strip()[:150]
        basis = f.get(f"basis_{pu['id']}")
        if not name or basis not in LEGAL_BASES:
            continue
        values = (name, f.get(f"name_ar_{pu['id']}", "").strip()[:150] or None, basis,
                  1 if basis == "Consent" else 0, 1 if f.get(f"active_{pu['id']}") else 0)
        if values != (pu["name"], pu["name_ar"], pu["legal_basis"], pu["optional"], pu["active"]):
            db.execute("UPDATE privacy_purposes SET name = ?, name_ar = ?, legal_basis = ?, optional = ?, active = ? WHERE id = ?",
                       (*values, pu["id"]))
            changed += 1
    new = f.get("new_name", "").strip()[:150]
    if new:
        basis = f.get("new_basis")
        if basis not in LEGAL_BASES:
            flash("Choose the legal basis of the new purpose.", "error")
            return redirect(url_for("privacy.notice_view"))
        code = f"p{(db.execute('SELECT MAX(id) FROM privacy_purposes').fetchone()[0] or 0) + 1}"
        sort = (db.execute("SELECT MAX(sort) FROM privacy_purposes").fetchone()[0] or 0) + 10
        db.execute("""INSERT INTO privacy_purposes (code, name, name_ar, legal_basis, optional, sort)
                      VALUES (?, ?, ?, ?, ?, ?)""", (code, new, f.get("new_name_ar", "").strip()[:150] or None,
                                                     basis, 1 if basis == "Consent" else 0, sort))
        changed += 1
    if changed:
        audit("privacy_purposes", "privacy_purpose", None, f"{changed} changed")
    db.commit()
    flash(f"{changed} purpose(s) saved." if changed else "Nothing changed.", "success" if changed else "warning")
    return redirect(url_for("privacy.notice_view"))
