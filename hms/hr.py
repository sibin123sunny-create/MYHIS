"""Human resources – staff file, approvals and leave (HR1).

Built on Personnel → Employees (`users` rows): one `hr_profiles` row per employee with the Saudi HR details (nationality,
ID / Iqama and passport with expiry, join date, department / cost centre, contract, GOSI number and track, IBAN),
salary history (`hr_salaries`, the latest effective row applies), leave types (Saudi Labour Law defaults, editable) and
leave requests: every signed-in employee asks for their own leave (*My leave*); the approvals engine sends it to the
line manager (*My team*) and then HR – nobody decides their own request.
Annual leave entitlement: 21 days a year, 30 once the employee has 5 years of service (Art. 109), plus adjustments
(carried over / corrections) per year. Expiring documents (Iqama, passport, contract) within 60 days are listed.
"""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("hr", __name__, url_prefix="/hr")

ID_TYPES = ["National ID", "Iqama", "GCC ID", "Passport"]
CONTRACT_TYPES = ["Indefinite", "Fixed term", "Part time", "Training"]
STATUSES = ["Active", "Suspended", "Terminated"]
LEAVE_STATUSES = ["Pending", "Approved", "Rejected", "Cancelled"]
GENDERS = ["Male", "Female"]
# (code, name, days a year – None = no yearly limit, paid %, counts against the annual balance)
SEED_LEAVE_TYPES = [
    ("ANNUAL", "Annual leave", None, 100, 1),
    ("SICK", "Sick leave", 120, 100, 0),  # pay tiers (30 full, 60 at 75 %, 30 unpaid) are applied by payroll
    ("MATERNITY", "Maternity leave", 84, 100, 0),
    ("PATERNITY", "Paternity leave", 3, 100, 0),
    ("MARRIAGE", "Marriage leave", 5, 100, 0),
    ("BEREAVEMENT", "Bereavement leave", 5, 100, 0),
    ("HAJJ", "Hajj leave", 10, 100, 0),
    ("EXAM", "Exam leave", None, 100, 0),
    ("UNPAID", "Unpaid leave", None, 0, 0),
]
EXPIRY_DAYS = 60
APPROVAL_ROLES = ["Line manager", "HR", "Finance", "Medical director"]
# role → (menu, action) whose holders decide that level ("Line manager" = the employee's manager in the HR file)
ROLE_PRIVILEGE = {"HR": ("hr_leave", "approve"), "Finance": ("hr_budget", "approve"), "Medical director": ("hr_recruit", "approve")}
# request kind → approval levels in order (a Line manager level is skipped when the employee has none)
APPROVAL_FLOWS = {"leave": ["Line manager", "HR"], "budget": ["HR", "Finance"],
                  "requisition": ["Line manager", "HR", "Finance"], "offer": ["HR", "Finance"],
                  "payroll": ["HR", "Finance"], "loan": ["Line manager", "HR", "Finance"],
                  "separation": ["HR"]}  # line managers are informed on My team (no access to the separation screen)


# ---------------- approvals engine (reused by recruitment, offers, payroll, separation) ----------------

def start_approvals(db, kind, ref_id, subject_uid):
    """Create the levels of `kind` for a record; returns True when nothing needs approval."""
    p = db.execute("SELECT manager_id FROM hr_profiles WHERE user_id = ?", (subject_uid,)).fetchone()
    manager = p["manager_id"] if p and p["manager_id"] and p["manager_id"] != subject_uid else None
    level = 0
    for role in APPROVAL_FLOWS[kind]:
        if role == "Line manager" and not manager:
            continue
        level += 1
        db.execute("""INSERT INTO hr_approvals (kind, ref_id, level, role, approver_id, status) VALUES (?, ?, ?, ?, ?, ?)""",
                   (kind, ref_id, level, role, manager if role == "Line manager" else None, "Pending" if level == 1 else "Waiting"))
    return level == 0


def current_step(db, kind, ref_id):
    return db.execute("SELECT * FROM hr_approvals WHERE kind = ? AND ref_id = ? AND status = 'Pending' ORDER BY level LIMIT 1",
                      (kind, ref_id)).fetchone()


def may_decide(step, user, subject_uid):
    """Can `user` decide this level? Never for their own request."""
    if step is None or user["id"] == subject_uid:
        return False
    if step["role"] == "Line manager":
        return step["approver_id"] == user["id"]
    menu, action = ROLE_PRIVILEGE.get(step["role"], (None, None))
    return bool(menu) and can(menu, action)


def decide_step(db, step, approve, note):
    """Record the decision; returns 'Approved' when the last level approved, 'Rejected', or None while more levels wait."""
    db.execute("""UPDATE hr_approvals SET status = ?, decided_by = ?, decided_at = datetime('now', 'localtime'), note = ? WHERE id = ?""",
               ("Approved" if approve else "Rejected", g.user["id"], note or None, step["id"]))
    if not approve:
        db.execute("UPDATE hr_approvals SET status = 'Cancelled' WHERE kind = ? AND ref_id = ? AND status = 'Waiting'",
                   (step["kind"], step["ref_id"]))
        return "Rejected"
    nxt = db.execute("SELECT id FROM hr_approvals WHERE kind = ? AND ref_id = ? AND status = 'Waiting' ORDER BY level LIMIT 1",
                     (step["kind"], step["ref_id"])).fetchone()
    if nxt is None:
        return "Approved"
    db.execute("UPDATE hr_approvals SET status = 'Pending' WHERE id = ?", (nxt["id"],))
    return None


def approvals_trail(db, kind, ref_id):
    return db.execute("""SELECT a.*, u.full_name AS approver_name, d.full_name AS decided_by_name FROM hr_approvals a
                         LEFT JOIN users u ON u.id = a.approver_id LEFT JOIN users d ON d.id = a.decided_by
                         WHERE a.kind = ? AND a.ref_id = ? ORDER BY a.level""", (kind, ref_id)).fetchall()


def seed_hr(db):
    for code, name, days, paid, annual in SEED_LEAVE_TYPES:
        db.execute("""INSERT OR IGNORE INTO hr_leave_types (code, name, days_per_year, paid_pct, annual) VALUES (?, ?, ?, ?, ?)""",
                   (code, name, days, paid, annual))


def salary_on(db, uid, day=None):
    """The salary row in force on `day` (None when none)."""
    return db.execute("""SELECT * FROM hr_salaries WHERE user_id = ? AND effective_from <= ? ORDER BY effective_from DESC, id DESC LIMIT 1""",
                      (uid, (day or date.today().isoformat())[:10])).fetchone()


def service_years(profile, day=None):
    if not profile or not profile["join_date"]:
        return 0.0
    d = date.fromisoformat((day or date.today().isoformat())[:10])
    return max((d - date.fromisoformat(profile["join_date"])).days / 365.25, 0.0)


def leave_days(start, end):
    """Calendar days of a leave (Saudi annual leave counts calendar days)."""
    return (date.fromisoformat(end) - date.fromisoformat(start)).days + 1


def annual_balance(db, uid, year=None, exclude_id=0):
    """{entitlement, adjust, taken, pending, balance} of annual leave for the year."""
    year = year or date.today().year
    p = db.execute("SELECT * FROM hr_profiles WHERE user_id = ?", (uid,)).fetchone()
    ent = 30 if service_years(p, f"{year}-01-01") >= 5 else 21
    if p and p["join_date"] and p["join_date"][:4] == str(year):  # pro rata in the joining year
        ent = round(ent * (date(year, 12, 31) - date.fromisoformat(p["join_date"])).days / 365, 1)
    adj = db.execute("SELECT COALESCE(SUM(days), 0) FROM hr_leave_adjustments WHERE user_id = ? AND year = ?", (uid, year)).fetchone()[0]
    taken = db.execute("""SELECT COALESCE(SUM(days), 0) FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code
                          WHERE l.user_id = ? AND t.annual = 1 AND l.status = 'Approved' AND substr(l.start_date, 1, 4) = ? AND l.id != ?""",
                       (uid, str(year), exclude_id)).fetchone()[0]
    pending = db.execute("""SELECT COALESCE(SUM(days), 0) FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code
                            WHERE l.user_id = ? AND t.annual = 1 AND l.status = 'Pending' AND substr(l.start_date, 1, 4) = ? AND l.id != ?""",
                         (uid, str(year), exclude_id)).fetchone()[0]
    return {"entitlement": ent, "adjust": adj, "taken": taken, "pending": pending, "balance": round(ent + adj - taken, 1)}


def leave_problem(db, uid, type_code, start, end, ignore_id=0):
    """Why a leave request can't be made (None when it can)."""
    t = db.execute("SELECT * FROM hr_leave_types WHERE code = ? AND active = 1", (type_code,)).fetchone()
    if t is None:
        return "Choose the type of leave."
    try:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError):
        return "Enter the first and last day of the leave."
    if e < s:
        return "The last day is before the first day."
    if db.execute("""SELECT 1 FROM hr_leaves WHERE user_id = ? AND id != ? AND status IN ('Pending', 'Approved')
                     AND start_date <= ? AND end_date >= ?""", (uid, ignore_id, end, start)).fetchone():
        return "The dates overlap another leave request."
    days = leave_days(start, end)
    if t["annual"]:
        b = annual_balance(db, uid, s.year, exclude_id=ignore_id)
        if days > b["balance"] - b["pending"] + 0.0001:
            return f"Only {b['balance'] - b['pending']:g} days of annual leave are left this year."
    elif t["days_per_year"]:
        used = db.execute("""SELECT COALESCE(SUM(days), 0) FROM hr_leaves WHERE user_id = ? AND type_code = ? AND id != ?
                             AND status IN ('Pending', 'Approved') AND substr(start_date, 1, 4) = ?""",
                          (uid, type_code, ignore_id, str(s.year))).fetchone()[0]
        if used + days > t["days_per_year"]:
            return f"{t['name']} is up to {t['days_per_year']} days a year; {t['days_per_year'] - used} left."
    if type_code == "MATERNITY":
        p = db.execute("SELECT gender FROM hr_profiles WHERE user_id = ?", (uid,)).fetchone()
        if p and p["gender"] == "Male":
            return "Maternity leave is for female employees."
    return None


def expiring(db, within=EXPIRY_DAYS):
    """Employees whose Iqama / ID, passport or fixed-term contract ends within `within` days (or has ended)."""
    limit = (date.today() + timedelta(days=within)).isoformat()
    out_ = []
    for p in db.execute("""SELECT p.*, u.full_name, u.employee_no FROM hr_profiles p JOIN users u ON u.id = p.user_id
                           WHERE p.status != 'Terminated' ORDER BY u.full_name""").fetchall():
        for label, col in (("ID / Iqama", "id_expiry"), ("Passport", "passport_expiry"), ("Contract", "contract_end"),
                           ("Probation", "probation_end")):
            if p[col] and p[col] <= limit:
                out_.append({"p": p, "what": label, "date": p[col], "expired": p[col] < date.today().isoformat()})
    return sorted(out_, key=lambda x: x["date"])


@bp.route("/")
@requires("hr_staff", "view")
def index():
    db = get_db()
    q = (request.args.get("q") or "").strip()
    where, params = "", []
    if q:
        where, params = " AND (u.full_name LIKE ? OR u.employee_no LIKE ?)", [f"%{q}%", f"%{q}%"]
    rows = db.execute(f"""SELECT u.id, u.full_name, u.employee_no, u.designation, u.user_type, p.status, p.nationality, p.join_date,
                                 d.name AS department
                          FROM users u LEFT JOIN hr_profiles p ON p.user_id = u.id LEFT JOIN departments d ON d.id = p.department_id
                          WHERE u.user_type IS NOT NULL{where} ORDER BY (p.user_id IS NULL), u.full_name""", params).fetchall()
    pending = db.execute("SELECT COUNT(*) FROM hr_leaves WHERE status = 'Pending'").fetchone()[0]
    return render_template("hr/index.html", rows=rows, q=q, pending=pending, expiring=expiring(db))


@bp.route("/staff/<int:uid>", methods=("GET", "POST"))
@requires("hr_staff", "view")
def staff(uid):
    db = get_db()
    u = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if u is None:
        abort(404)
    back = url_for("hr.staff", uid=uid)
    if request.method == "POST":
        if not can("hr_staff", "edit"):
            abort(403)
        f = request.form
        what = f.get("what")
        if what == "profile":
            d = {k: (f.get(k) or "").strip() or None for k in ("nationality", "id_type", "id_number", "id_expiry", "passport_no",
                                                                "passport_expiry", "birth_date", "gender", "join_date", "contract_type",
                                                                "contract_end", "gosi_number", "iban", "bank_name", "status",
                                                                "probation_end", "religion")}
            d["is_saudi"] = 1 if f.get("is_saudi") else 0
            d["gosi_new_track"] = 1 if f.get("gosi_new_track") else 0
            d["department_id"] = f.get("department_id", type=int) or None
            d["cost_centre_id"] = f.get("cost_centre_id", type=int) or None
            d["manager_id"] = f.get("manager_id", type=int) or None
            d["position_id"] = f.get("position_id", type=int) or None
            d["status"] = d["status"] or "Active"
            problems = []
            if not d["join_date"]:
                problems.append("Enter the joining date.")
            if d["id_type"] not in ID_TYPES or not d["id_number"]:
                problems.append("Enter the ID type and number.")
            elif d["id_type"] in ("National ID", "Iqama") and not (d["id_number"].isdigit() and len(d["id_number"]) == 10
                                                                    and d["id_number"][0] == ("1" if d["id_type"] == "National ID" else "2")):
                problems.append("A National ID has 10 digits starting with 1, an Iqama 10 digits starting with 2.")
            if d["is_saudi"] and d["id_type"] == "Iqama":
                problems.append("A Saudi employee has a National ID, not an Iqama.")
            if d["iban"]:
                d["iban"] = d["iban"].replace(" ", "").upper()
                if not (d["iban"].startswith("SA") and len(d["iban"]) == 24 and d["iban"][2:].isdigit()):
                    problems.append("A Saudi IBAN has 24 characters and starts with SA.")
            if d["gender"] and d["gender"] not in GENDERS:
                problems.append("Choose the gender.")
            if d["religion"] and d["religion"] not in ("Muslim", "Non-Muslim"):
                problems.append("Choose the religion (used for Ramadan working hours).")
            if d["contract_type"] and d["contract_type"] not in CONTRACT_TYPES:
                problems.append("Choose the contract type.")
            if d["contract_type"] == "Fixed term" and not d["contract_end"]:
                problems.append("A fixed-term contract needs its end date.")
            if d["status"] not in STATUSES:
                problems.append("Choose the status.")
            if d["position_id"]:
                pos = db.execute("SELECT department_id FROM hr_positions WHERE id = ? AND active = 1", (d["position_id"],)).fetchone()
                if pos is None:
                    problems.append("Choose an open position.")
                elif d["department_id"] and pos["department_id"] != d["department_id"]:
                    problems.append("The position belongs to another department.")
                elif not d["department_id"]:
                    d["department_id"] = pos["department_id"]
            if d["manager_id"] == uid:
                problems.append("An employee can't be their own line manager.")
            if d["probation_end"] and d["join_date"] and d["probation_end"] > (date.fromisoformat(d["join_date"]) + timedelta(days=180)).isoformat():
                problems.append("Probation can't be longer than 180 days (Labour Law Art. 53).")
            if problems:
                for p in problems:
                    flash(p, "error")
                return redirect(back)
            cols = list(d)
            db.execute(f"""INSERT INTO hr_profiles (user_id, {", ".join(cols)}) VALUES (?, {", ".join("?" * len(cols))})
                           ON CONFLICT (user_id) DO UPDATE SET {", ".join(c + " = excluded." + c for c in cols)},
                           updated_at = datetime('now', 'localtime')""", (uid, *d.values()))
            audit("update", "hr_profile", uid)
            flash("HR details saved.", "success")
        elif what == "salary":
            vals = {k: f.get(k, type=finite_float) for k in ("basic", "housing", "transport", "other")}
            frm = (f.get("effective_from") or "")[:10]
            try:
                date.fromisoformat(frm)
            except ValueError:
                raise RuleError("Enter the date the salary takes effect.", back=back)
            if not vals["basic"] or vals["basic"] <= 0 or any(v is not None and v < 0 for v in vals.values()):
                raise RuleError("Enter the basic salary (and allowances, not negative).", back=back)
            db.execute("""INSERT INTO hr_salaries (user_id, effective_from, basic, housing, transport, other, note, created_by)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                       (uid, frm, round(vals["basic"], 2), round(vals["housing"] or 0, 2), round(vals["transport"] or 0, 2),
                        round(vals["other"] or 0, 2), (f.get("note") or "").strip()[:200] or None, g.user["id"]))
            audit("salary", "hr_profile", uid, frm)
            flash("Salary recorded.", "success")
        elif what == "adjust":
            days = f.get("days", type=finite_float)
            reason = (f.get("note") or "").strip()[:200]
            if not days or not reason:
                raise RuleError("Enter the days and the reason for the adjustment.", back=back)
            db.execute("INSERT INTO hr_leave_adjustments (user_id, year, days, note, created_by) VALUES (?, ?, ?, ?, ?)",
                       (uid, f.get("year", type=int) or date.today().year, days, reason, g.user["id"]))
            audit("leave_adjust", "hr_profile", uid, f"{days:g}")
            flash("Leave balance adjusted.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    p = db.execute("SELECT * FROM hr_profiles WHERE user_id = ?", (uid,)).fetchone()
    return render_template("hr/staff.html", u=u, p=p, sal=salary_on(db, uid),
                           salaries=db.execute("SELECT * FROM hr_salaries WHERE user_id = ? ORDER BY effective_from DESC, id DESC", (uid,)).fetchall(),
                           leaves=db.execute("""SELECT l.*, t.name AS type_name FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code
                                                WHERE l.user_id = ? ORDER BY l.start_date DESC LIMIT 50""", (uid,)).fetchall(),
                           bal=annual_balance(db, uid), years=round(service_years(p), 1),
                           departments=db.execute("SELECT * FROM departments ORDER BY name").fetchall(),
                           centres=db.execute("SELECT * FROM gl_cost_centres WHERE active = 1 ORDER BY code").fetchall(),
                           id_types=ID_TYPES, contract_types=CONTRACT_TYPES, statuses=STATUSES, genders=GENDERS,
                           positions=db.execute("""SELECT p.id, p.title, p.grade, d.name AS department FROM hr_positions p
                                                   JOIN departments d ON d.id = p.department_id WHERE p.active = 1 ORDER BY d.name, p.title""").fetchall(),
                           managers=db.execute("SELECT id, full_name FROM users WHERE active = 1 AND user_type IS NOT NULL AND id != ? ORDER BY full_name",
                                               (uid,)).fetchall(),
                           today_iso=date.today().isoformat())


def decide_leave(db, lid, approve, note, back):
    """A line manager or HR decides the leave's current approval level."""
    lv = db.execute("SELECT * FROM hr_leaves WHERE id = ? AND status = 'Pending'", (lid,)).fetchone()
    if lv is None:
        raise RuleError("This request is no longer pending.", back=back)
    step = current_step(db, "leave", lid)
    if lv["user_id"] == g.user["id"]:
        raise RuleError("Another person must decide your own leave.", back=back)
    if not may_decide(step, g.user, lv["user_id"]):
        raise RuleError("This request is waiting for another approver.", back=back)
    if not approve and not note:
        raise RuleError("Enter the reason for rejecting.", back=back)
    if approve:
        prob = leave_problem(db, lv["user_id"], lv["type_code"], lv["start_date"], lv["end_date"], ignore_id=lv["id"])
        if prob:
            raise RuleError(prob, back=back)
    result = decide_step(db, step, approve, note)
    if result:
        db.execute("""UPDATE hr_leaves SET status = ?, decided_by = ?, decided_at = datetime('now', 'localtime'), decision_note = ?
                      WHERE id = ?""", (result, g.user["id"], note or None, lid))
    audit("approve" if approve else "reject", "hr_leave", lid, step["role"])
    db.commit()
    if result == "Approved":
        flash("Leave approved.", "success")
    elif result == "Rejected":
        flash("Leave rejected.", "success")
    else:
        flash("Approved at this level: the request goes to the next approver.", "success")


@bp.route("/my-team", methods=("GET", "POST"))
def my_team():
    """Line managers: their team's requests waiting for them, the team and who is on leave."""
    db = get_db()
    back = url_for("hr.my_team")
    if request.method == "POST":
        decide_leave(db, request.form.get("id", type=int), request.form.get("what") == "approve",
                     (request.form.get("note") or "").strip()[:300], back)
        return redirect(back)
    waiting = db.execute("""SELECT l.*, t.name AS type_name, u.full_name FROM hr_approvals a JOIN hr_leaves l ON l.id = a.ref_id
                            JOIN hr_leave_types t ON t.code = l.type_code JOIN users u ON u.id = l.user_id
                            WHERE a.kind = 'leave' AND a.status = 'Pending' AND a.role = 'Line manager' AND a.approver_id = ?
                            ORDER BY l.start_date""", (g.user["id"],)).fetchall()
    team = db.execute("""SELECT u.id, u.full_name, u.designation,
                                (SELECT t.name FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code WHERE l.user_id = u.id
                                 AND l.status = 'Approved' AND date('now', 'localtime') BETWEEN l.start_date AND l.end_date) AS on_leave
                         FROM hr_profiles p JOIN users u ON u.id = p.user_id WHERE p.manager_id = ? AND p.status != 'Terminated'
                         ORDER BY u.full_name""", (g.user["id"],)).fetchall()
    leaving = db.execute("""SELECT s.*, u.full_name FROM hr_separations s JOIN hr_profiles p ON p.user_id = s.user_id JOIN users u ON u.id = s.user_id
                            WHERE p.manager_id = ? AND s.status IN ('Pending', 'Approved') ORDER BY s.last_day""", (g.user["id"],)).fetchall()
    return render_template("hr/my_team.html", waiting=[{"l": l, "bal": annual_balance(db, l["user_id"])} for l in waiting], team=team, leaving=leaving)


def _request_leave(db, uid, back):
    f = request.form
    code, start, end = f.get("type_code"), (f.get("start_date") or "")[:10], (f.get("end_date") or "")[:10]
    prob = leave_problem(db, uid, code, start, end)
    if prob:
        raise RuleError(prob, back=back)
    lid = db.execute("""INSERT INTO hr_leaves (user_id, type_code, start_date, end_date, days, reason, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                     (uid, code, start, end, leave_days(start, end), (f.get("reason") or "").strip()[:300] or None, g.user["id"])).lastrowid
    start_approvals(db, "leave", lid, uid)
    audit("create", "hr_leave", lid)
    db.commit()
    flash("Leave request sent for approval.", "success")


@bp.route("/my-leave", methods=("GET", "POST"))
def my_leave():
    """Every signed-in employee: own leave requests and annual balance."""
    db = get_db()
    uid = g.user["id"]
    back = url_for("hr.my_leave")
    if request.method == "POST":
        if request.form.get("what") == "cancel":
            lv = db.execute("SELECT * FROM hr_leaves WHERE id = ? AND user_id = ? AND status = 'Pending'",
                            (request.form.get("id", type=int), uid)).fetchone()
            if lv is None:
                raise RuleError("Only a pending request of your own can be cancelled.", back=back)
            db.execute("UPDATE hr_leaves SET status = 'Cancelled' WHERE id = ?", (lv["id"],))
            db.execute("UPDATE hr_approvals SET status = 'Cancelled' WHERE kind = 'leave' AND ref_id = ? AND status IN ('Pending', 'Waiting')", (lv["id"],))
            audit("cancel", "hr_leave", lv["id"])
            db.commit()
            flash("Leave request cancelled.", "success")
        else:
            _request_leave(db, uid, back)
        return redirect(back)
    rows = db.execute("""SELECT l.*, t.name AS type_name FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code
                         WHERE l.user_id = ? ORDER BY l.start_date DESC LIMIT 50""", (uid,)).fetchall()
    return render_template("hr/my_leave.html", bal=annual_balance(db, uid), trails={l["id"]: approvals_trail(db, "leave", l["id"]) for l in rows},
                           types=db.execute("SELECT * FROM hr_leave_types WHERE active = 1 ORDER BY name").fetchall(),
                           leaves=db.execute("""SELECT l.*, t.name AS type_name FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code
                                                WHERE l.user_id = ? ORDER BY l.start_date DESC LIMIT 50""", (uid,)).fetchall())


@bp.route("/leave", methods=("GET", "POST"))
@requires("hr_leave", "view")
def leave():
    """HR: requests waiting, decide (not your own), record leave for an employee, leave types."""
    db = get_db()
    back = url_for("hr.leave")
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what in ("approve", "reject"):
            decide_leave(db, f.get("id", type=int), what == "approve", (f.get("note") or "").strip()[:300], back)
        elif what == "record":
            if not can("hr_leave", "create"):
                abort(403)
            uid = f.get("user_id", type=int)
            if not db.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone():
                raise RuleError("Choose the employee.", back=back)
            _request_leave(db, uid, back)
        elif what == "type":
            if not can("hr_leave", "approve"):
                abort(403)
            code = (f.get("code") or "").strip().upper()[:20]
            if not db.execute("SELECT 1 FROM hr_leave_types WHERE code = ?", (code,)).fetchone():
                abort(404)
            db.execute("UPDATE hr_leave_types SET days_per_year = ?, paid_pct = ?, active = ? WHERE code = ?",
                       (f.get("days_per_year", type=int), max(0, min(100, f.get("paid_pct", type=int) or 0)), 1 if f.get("active") else 0, code))
            audit("update", "hr_leave_type", None, code)
            db.commit()
            flash("Saved.", "success")
        else:
            abort(400)
        return redirect(back)
    pending = db.execute("""SELECT l.*, t.name AS type_name, u.full_name, u.employee_no, a.role AS step_role, m.full_name AS step_person
                            FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code JOIN users u ON u.id = l.user_id
                            JOIN hr_approvals a ON a.kind = 'leave' AND a.ref_id = l.id AND a.status = 'Pending'
                            LEFT JOIN users m ON m.id = a.approver_id
                            WHERE l.status = 'Pending' ORDER BY (a.role != 'HR'), l.start_date""").fetchall()
    on_leave = db.execute("""SELECT l.*, t.name AS type_name, u.full_name FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code
                             JOIN users u ON u.id = l.user_id WHERE l.status = 'Approved' AND l.end_date >= date('now', 'localtime')
                             ORDER BY l.start_date LIMIT 100""").fetchall()
    return render_template("hr/leave.html", pending=[{"l": l, "bal": annual_balance(db, l["user_id"])} for l in pending], on_leave=on_leave,
                           types=db.execute("SELECT * FROM hr_leave_types ORDER BY name").fetchall(),
                           staff=db.execute("SELECT id, full_name FROM users WHERE active = 1 AND user_type IS NOT NULL ORDER BY full_name").fetchall())
