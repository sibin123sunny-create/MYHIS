"""Patient identifiers (master patient index) and practitioner licences.

Patient identifiers – the identification document rows of registration (`patient_documents`):
- Saudi types carry rules (`RULES`): *Saudi National ID* (10 digits, starts with 1, Luhn check digit), *Iqama* (10
  digits, starts with 2, check digit), *Border Number* (digits only – no published check digit) and *GCC ID* (no format
  rule). Their numbers are stored normalised (upper case, no spaces or dashes) and are unique across patients: a
  number already on another patient's record is refused, naming that MRN (merge the records instead). Other document
  types (generic National ID, Passport, Aadhaar, …) have no format rule; a number already on another patient asks for
  confirmation (passport numbers can repeat across countries).
- A row left unchanged on an edit is not checked again, so an old record with a badly typed number stays editable.
- A document whose *valid to* date has passed is a warning only: care is never blocked by an expired Iqama.
- Matching compares normalised numbers against other patients' documents (deleted rows and deleted / merged patients
  excluded). The same checks run on registration, edit and ER *Identify*.

Practitioner licences (`practitioner_licences`, one row per licence period on an employee – doctors, nurses and other
licensed staff): authority (SCFHS by default), number, classification, specialty, valid from / to, verified by. The
licence of a doctor's login (`users.doctor_id`) is checked by `licence_problem(db, doctor_id, day)` when a visit is
opened (`encounters.create_encounter`: walk-in, check-in, ER, IVF), an appointment is booked and a patient is admitted:
an expired licence on that day refuses the action; a missing licence is allowed unless *Licence required for doctors*
is set (Personnel → Employees → Licences, `compliance_settings`). A licence specialty that differs from the doctor's
specialization is shown as a warning only. Personnel → Employees → *Licences* lists expired, expiring (within the
warning days) and missing licences.
"""
import re
from datetime import date, timedelta

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .db import audit, get_db
from .errors import RuleError
from .modules import requires

# document type → (format, label of the format); these types are unique across patients
RULES = {"Saudi National ID": "nid", "Iqama": "iqama", "Border Number": "digits", "GCC ID": None}
SAUDI_TYPES = list(RULES)
FORMAT_TEXT = {"nid": "10 digits starting with 1", "iqama": "10 digits starting with 2", "digits": "digits only"}
LICENCE_AUTHORITIES = ["SCFHS", "MOH", "Other"]
LICENCE_CLASSES = ["Consultant", "Senior Registrar", "Registrar", "Resident", "General Practitioner", "Specialist",
                   "Nurse Specialist", "Nurse Technician", "Pharmacist", "Technician", "Other"]
LICENSED_TYPES = ("Doctor", "Non MD", "Nurse")


def normalise(value):
    return re.sub(r"[\s\-]", "", (value or "").upper())


def luhn_ok(digits):
    """The Luhn check used by Saudi National ID and Iqama numbers (digits at odd positions doubled)."""
    total = 0
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == 0:
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return total % 10 == 0


def format_problem(doc_type, value):
    """Why the number doesn't fit its type's format, or None."""
    rule = RULES.get(doc_type)
    art = "an" if doc_type[:1] in "AEIOU" else "a"
    if rule in ("nid", "iqama"):
        first = "1" if rule == "nid" else "2"
        if not re.fullmatch(r"\d{10}", value) or value[0] != first:
            return f"{art} {doc_type} number has {FORMAT_TEXT[rule]}"
        if not luhn_ok(value):
            return f"this {doc_type} number fails its check digit – check it was typed correctly"
    elif rule == "digits" and not value.isdigit():
        return f"{art} {doc_type} has {FORMAT_TEXT[rule]}"
    return None


def holder_of(db, doc_type, value, pid=None):
    """Another (not deleted) patient holding this document number: row (id, mrn, full_name) or None."""
    return db.execute("""SELECT p.id, p.mrn, p.full_name FROM patient_documents d JOIN patients p ON p.id = d.patient_id
                         WHERE d.deleted = 0 AND p.deleted = 0 AND d.doc_type = ? AND p.id != ?
                           AND REPLACE(REPLACE(UPPER(TRIM(d.doc_value)), ' ', ''), '-', '') = ?
                         ORDER BY p.id LIMIT 1""", (doc_type, pid or 0, value)).fetchone()


def check_documents(db, rows, pid=None, today=None):
    """Check the identification rows of a patient being saved (`rows`: dicts with doc_type, doc_value, doc_valid_to,
    optional id of a stored row). Normalises Saudi-type numbers in place. Returns (errors, confirms, warnings):
    errors refuse the save; confirms need 'Register anyway'; warnings are shown after saving."""
    today = (today or date.today()).isoformat()
    stored = {}
    if pid:
        stored = {r["id"]: (r["doc_type"], normalise(r["doc_value"])) for r in
                  db.execute("SELECT id, doc_type, doc_value FROM patient_documents WHERE patient_id = ? AND deleted = 0",
                             (pid,))}
    errors, confirms, warnings, seen = [], [], [], set()
    for i, r in enumerate(rows, 1):
        t, raw = r.get("doc_type"), r.get("doc_value")
        if not t or not raw:
            continue
        value = normalise(raw)
        if t in RULES:
            r["doc_value"] = value
        if (t, value) in seen:
            errors.append(f"{t} {value} is entered twice.")
            continue
        seen.add((t, value))
        if r.get("doc_valid_to") and r["doc_valid_to"] < today:
            warnings.append(f"{t} {value} expired on {r['doc_valid_to']}.")
        if r.get("id") in stored and stored[r["id"]] == (t, value):
            continue  # unchanged: not checked again
        problem = format_problem(t, value)
        if problem:
            errors.append(f"Identification row {i}: {problem}.")
            continue
        other = holder_of(db, t, value, pid)
        if other is not None:
            msg = f"{t} {value} is already on {other['full_name']} ({other['mrn']})"
            if t in RULES:
                errors.append(msg + ": the same person can't be registered twice – open that record, or merge the two "
                                    "records (Front Office → Merge Records).")
            else:
                confirms.append(msg + ".")
    return errors, confirms, warnings


# ---------------------------------------------------------------- practitioner licences

def settings(db):
    r = db.execute("SELECT * FROM compliance_settings WHERE id = 1").fetchone()
    return r or {"require_doctor_licence": 0, "licence_warn_days": 60, "require_cssd_licence": 0}


def current_licence(db, user_id, day=None):
    """The licence in force on the day (latest valid_to), else the latest one; None if none recorded."""
    day = (day or date.today()).isoformat() if not isinstance(day, str) else day
    rows = db.execute("""SELECT * FROM practitioner_licences WHERE user_id = ? AND active = 1
                         ORDER BY (valid_from IS NULL OR valid_from <= ?) AND (valid_to IS NULL OR valid_to >= ?) DESC,
                                  COALESCE(valid_to, '9999') DESC, id DESC""", (user_id, day, day)).fetchall()
    return rows[0] if rows else None


def licence_problem(db, doctor_id, day=None):
    """Why the doctor can't see patients on the day (licence expired / not yet valid / missing when required),
    or None. Doctors without a login are checked only when licences are required."""
    if not doctor_id:
        return None
    day = str(day or date.today().isoformat())[:10]
    doc = db.execute("SELECT full_name FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
    user = db.execute("SELECT id FROM users WHERE doctor_id = ? ORDER BY active DESC, id LIMIT 1", (doctor_id,)).fetchone()
    lic = current_licence(db, user["id"], day) if user else None
    name = doc["full_name"] if doc else "The doctor"
    if lic is None:
        if settings(db)["require_doctor_licence"]:
            return (f"{name} has no practising licence recorded: add it on the employee record (Personnel → Employees) "
                    "before booking or seeing patients.")
        return None
    if lic["valid_to"] and lic["valid_to"] < day:
        return (f"{name}'s licence ({lic['authority']} {lic['licence_no']}) expired on {lic['valid_to']}: record the "
                "renewed licence on the employee record before booking or seeing patients.")
    if lic["valid_from"] and lic["valid_from"] > day:
        return f"{name}'s licence ({lic['authority']} {lic['licence_no']}) starts on {lic['valid_from']}."
    return None


def staff_licence_problem(db, user_id, day=None):
    """Why an employee's practising licence is not valid on the day (EMS crew and other licensed staff), or None."""
    user = db.execute("SELECT full_name FROM users WHERE id = ?", (user_id,)).fetchone()
    name = user["full_name"] if user else "The employee"
    day = str(day or date.today().isoformat())[:10]
    lic = current_licence(db, user_id, day)
    if lic is None:
        return f"{name} has no practising licence recorded: add it on the employee record before rostering."
    if lic["valid_to"] and lic["valid_to"] < day:
        return (f"{name}'s licence ({lic['authority']} {lic['licence_no']}) expired on {lic['valid_to']}: record the "
                "renewed licence on the employee record before rostering.")
    if lic["valid_from"] and lic["valid_from"] > day:
        return f"{name}'s licence ({lic['authority']} {lic['licence_no']}) starts on {lic['valid_from']}."
    return None


def require_licence(db, doctor_id, day=None, back=None):
    p = licence_problem(db, doctor_id, day)
    if p:
        raise RuleError(p, back=back)


def specialty_note(db, doctor_id):
    """A warning when the licence specialty differs from the doctor's specialization, else None."""
    row = db.execute("""SELECT d.specialization, u.id AS user_id FROM doctors d LEFT JOIN users u ON u.doctor_id = d.id
                        WHERE d.id = ?""", (doctor_id,)).fetchone()
    if not row or not row["user_id"] or not row["specialization"]:
        return None
    lic = current_licence(db, row["user_id"])
    if lic and lic["specialty"] and lic["specialty"].strip().lower() != row["specialization"].strip().lower():
        return f"Licence specialty {lic['specialty']} differs from the doctor's specialization {row['specialization']}."
    return None


def licence_status(lic, warn_days, today=None):
    today = today or date.today()
    if lic is None:
        return "Missing"
    if lic["valid_to"] and lic["valid_to"] < today.isoformat():
        return "Expired"
    if lic["valid_to"] and lic["valid_to"] <= (today + timedelta(days=warn_days)).isoformat():
        return "Expiring"
    return "Valid"


bp = Blueprint("licences", __name__, url_prefix="/employees/licences")


@bp.route("/")
@requires("employees", "view")
def index():
    db = get_db()
    st = settings(db)
    rows = []
    for u in db.execute(f"""SELECT u.id, u.full_name, u.user_type, u.designation, u.employee_no, d.specialization
                            FROM users u LEFT JOIN doctors d ON d.id = u.doctor_id
                            WHERE u.active = 1 AND u.user_type IN ({', '.join('?' * len(LICENSED_TYPES))})
                            ORDER BY u.full_name""", LICENSED_TYPES):
        lic = current_licence(db, u["id"])
        rows.append({"u": u, "lic": lic, "status": licence_status(lic, st["licence_warn_days"])})
    order = {"Expired": 0, "Missing": 1, "Expiring": 2, "Valid": 3}
    show = request.args.get("show", "attention")
    if show == "attention":
        rows = [r for r in rows if r["status"] != "Valid"]
    rows.sort(key=lambda r: (order[r["status"]], r["lic"]["valid_to"] if r["lic"] and r["lic"]["valid_to"] else "", r["u"]["full_name"]))
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return render_template("employees/licences.html", rows=rows, show=show, st=st, counts=counts)


def _read_licence(f, back):
    d = {"authority": f.get("authority") if f.get("authority") in LICENCE_AUTHORITIES else None,
         "licence_no": normalise(f.get("licence_no"))[:40],
         "classification": f.get("classification") if f.get("classification") in LICENCE_CLASSES else None,
         "specialty": " ".join(f.get("specialty", "").split())[:80] or None,
         "valid_from": f.get("valid_from") or None, "valid_to": f.get("valid_to") or None}
    if not d["authority"] or not d["licence_no"]:
        raise RuleError("Enter the licensing authority and the licence number.", back=back)
    if not d["valid_to"]:
        raise RuleError("Enter the licence's expiry date (valid to).", back=back)
    for k in ("valid_from", "valid_to"):
        if d[k]:
            try:
                date.fromisoformat(d[k])
            except ValueError:
                raise RuleError("Enter valid licence dates.", back=back)
    if d["valid_from"] and d["valid_to"] < d["valid_from"]:
        raise RuleError("The licence ends before it starts.", back=back)
    return d


@bp.route("/employee/<int:uid>", methods=("POST",))
@requires("employees", "edit")
def add(uid):
    db = get_db()
    back = url_for("employees.edit", eid=uid) + "#licences"
    u = db.execute("SELECT id, full_name FROM users WHERE id = ?", (uid,)).fetchone()
    if u is None:
        raise RuleError("No such employee.", back=url_for("employees.index"))
    d = _read_licence(request.form, back)
    clash = db.execute("""SELECT u.full_name FROM practitioner_licences l JOIN users u ON u.id = l.user_id
                          WHERE l.active = 1 AND l.authority = ? AND l.licence_no = ? AND l.user_id != ?""",
                       (d["authority"], d["licence_no"], uid)).fetchone()
    if clash:
        raise RuleError(f"{d['authority']} licence {d['licence_no']} is already recorded for {clash['full_name']}.", back=back)
    lid = db.execute("""INSERT INTO practitioner_licences (user_id, authority, licence_no, classification, specialty,
                        valid_from, valid_to, verified_by, verified_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now', 'localtime'))""",
                     (uid, *d.values(), g.user["id"])).lastrowid
    audit("licence_add", "employee", uid)
    db.commit()
    flash(f"Licence {d['authority']} {d['licence_no']} recorded for {u['full_name']} (valid to {d['valid_to']}).", "success")
    return redirect(back)


@bp.route("/<int:lid>/remove", methods=("POST",))
@requires("employees", "edit")
def remove(lid):
    db = get_db()
    lic = db.execute("SELECT * FROM practitioner_licences WHERE id = ?", (lid,)).fetchone()
    if lic is None:
        raise RuleError("No such licence.", back=url_for("employees.index"))
    db.execute("UPDATE practitioner_licences SET active = 0 WHERE id = ?", (lid,))
    audit("licence_remove", "employee", lic["user_id"])
    db.commit()
    flash(f"Licence {lic['authority']} {lic['licence_no']} removed (entered in error).", "success")
    return redirect(url_for("employees.edit", eid=lic["user_id"]) + "#licences")


@bp.route("/settings", methods=("POST",))
@requires("employees", "edit")
def save_settings():
    db = get_db()
    f = request.form
    days = f.get("licence_warn_days", type=int)
    if days is None or not 7 <= days <= 365:
        raise RuleError("Warn about expiring licences 7 to 365 days ahead.", back=url_for("licences.index"))
    req = 1 if f.get("require_doctor_licence") else 0
    cssd = 1 if f.get("require_cssd_licence") else 0
    db.execute("""INSERT INTO compliance_settings (id, require_doctor_licence, licence_warn_days, require_cssd_licence)
                  VALUES (1, ?, ?, ?)
                  ON CONFLICT(id) DO UPDATE SET require_doctor_licence = excluded.require_doctor_licence,
                                                licence_warn_days = excluded.licence_warn_days,
                                                require_cssd_licence = excluded.require_cssd_licence""", (req, days, cssd))
    audit("licence_settings", "compliance_settings", 1)
    db.commit()
    flash("Licence settings saved." + (" Doctors without a licence on record can no longer be booked or see patients."
                                       if req else ""), "success")
    return redirect(url_for("licences.index", show="all"))
