"""Workforce plan and department budget (HR2).

Positions per department (title, grade, budgeted headcount, salary range, budgeted monthly cost per post, Saudi
required); employees are placed on a position in their HR file. The yearly salary budget per department goes through
the approvals engine (HR → Finance). Budget vs committed cost: the salaries in force (×12) plus the employer's GOSI
(Saudi 11.75 % – 12.75 % on the new track –, non-Saudi 2 %, on basic + housing capped at SAR 45,000); payroll actuals
are added by HR4. Vacancies = budgeted headcount − employees on the position. Saudization (Nitaqat) view: Saudis count
1, a Saudi with a total wage below SAR 4,000 counts half (Qiwa); by department and overall.
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .hr import approvals_trail, current_step, decide_step, may_decide, start_approvals
from .modules import can, requires

bp = Blueprint("hrplan", __name__, url_prefix="/hr/workforce")

GOSI_CAP = 45000.0
NITAQAT_FULL_WAGE = 4000.0
BUDGET_STATUSES = ["Draft", "Pending", "Approved", "Rejected"]


def employer_gosi_rate(profile):
    if not profile or not profile["is_saudi"]:
        return 0.02
    return 0.1275 if profile["gosi_new_track"] else 0.1175


def monthly_cost(sal, profile):
    """Salary total + employer GOSI for one month."""
    if not sal:
        return 0.0
    total = sal["basic"] + sal["housing"] + sal["transport"] + sal["other"]
    base = min(sal["basic"] + sal["housing"], GOSI_CAP)
    return round(total + base * employer_gosi_rate(profile), 2)


def department_figures(db, year):
    """Per department: posts, filled, vacancies, budget (approved), committed yearly cost, Saudization."""
    from .hr import salary_on
    depts = db.execute("SELECT * FROM departments ORDER BY name").fetchall()
    staff = db.execute("""SELECT p.*, u.full_name FROM hr_profiles p JOIN users u ON u.id = p.user_id
                          WHERE p.status = 'Active'""").fetchall()
    out_ = []
    for d in depts:
        people = [p for p in staff if p["department_id"] == d["id"]]
        posts = db.execute("SELECT COALESCE(SUM(fte), 0) FROM hr_positions WHERE department_id = ? AND active = 1", (d["id"],)).fetchone()[0]
        if not posts and not people:
            continue
        cost = 0.0
        saudi_weight = 0.0
        for p in people:
            sal = salary_on(db, p["user_id"])
            cost += monthly_cost(sal, p) * 12
            if p["is_saudi"]:
                total = (sal["basic"] + sal["housing"] + sal["transport"] + sal["other"]) if sal else 0
                saudi_weight += 1 if total >= NITAQAT_FULL_WAGE else 0.5
        b = db.execute("SELECT * FROM hr_budgets WHERE department_id = ? AND year = ?", (d["id"], year)).fetchone()
        actual = db.execute("""SELECT COALESCE(SUM(s.gross + s.gosi_employer), 0) FROM hr_payslips s JOIN hr_payroll_runs r ON r.id = s.run_id
                               WHERE s.department_id = ? AND r.status IN ('Approved', 'Paid') AND substr(r.period, 1, 4) = ?""",
                            (d["id"], str(year))).fetchone()[0]
        filled = len(people)
        out_.append({"d": d, "posts": posts, "filled": filled, "vacant": max(posts - filled, 0), "budget": b, "actual": round(actual, 2),
                     "cost": round(cost, 2), "saudi": round(saudi_weight, 1),
                     "saudi_pct": round(100 * saudi_weight / filled, 1) if filled else 0.0,
                     "over": bool(b and b["status"] == "Approved" and cost > b["amount"] + 0.004)})
    return out_


@bp.route("/", methods=("GET", "POST"))
@requires("hr_budget", "view")
def index():
    db = get_db()
    year = request.values.get("year", type=int) or date.today().year
    back = url_for("hrplan.index", year=year)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "position":
            if not can("hr_budget", "create"):
                abort(403)
            dept = db.execute("SELECT id FROM departments WHERE id = ?", (f.get("department_id", type=int),)).fetchone()
            title = (f.get("title") or "").strip()[:100]
            fte = f.get("fte", type=finite_float)
            lo, hi = f.get("min_salary", type=finite_float), f.get("max_salary", type=finite_float)
            if dept is None or not title or not fte or fte <= 0:
                raise RuleError("Enter the department, the job title and the budgeted headcount.", back=back)
            if lo is not None and hi is not None and lo > hi:
                raise RuleError("The lowest salary of the range is above the highest.", back=back)
            db.execute("""INSERT INTO hr_positions (department_id, title, grade, fte, min_salary, max_salary, monthly_cost, saudi_required)
                          VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                       (dept["id"], title, (f.get("grade") or "").strip()[:20] or None, fte, lo, hi, f.get("monthly_cost", type=finite_float),
                        1 if f.get("saudi_required") else 0))
            audit("create", "hr_position", None, title)
            flash("Position added.", "success")
        elif what == "position_off":
            if not can("hr_budget", "create"):
                abort(403)
            pid = f.get("id", type=int)
            if db.execute("SELECT 1 FROM hr_profiles WHERE position_id = ? AND status = 'Active'", (pid,)).fetchone():
                raise RuleError("Employees hold this position: move them first.", back=back)
            db.execute("UPDATE hr_positions SET active = 0 WHERE id = ?", (pid,))
            audit("deactivate", "hr_position", pid)
            flash("Position closed.", "success")
        elif what == "budget":
            if not can("hr_budget", "create"):
                abort(403)
            dept = f.get("department_id", type=int)
            amount = f.get("amount", type=finite_float)
            if not db.execute("SELECT 1 FROM departments WHERE id = ?", (dept,)).fetchone() or not amount or amount <= 0:
                raise RuleError("Enter the department and the yearly salary budget.", back=back)
            old = db.execute("SELECT * FROM hr_budgets WHERE department_id = ? AND year = ?", (dept, year)).fetchone()
            if old and old["status"] in ("Pending", "Approved"):
                raise RuleError("This budget is already sent for approval or approved.", back=back)
            if old:
                db.execute("UPDATE hr_budgets SET amount = ?, note = ?, status = 'Pending' WHERE id = ?",
                           (round(amount, 2), (f.get("note") or "").strip()[:300] or None, old["id"]))
                bid = old["id"]
                db.execute("UPDATE hr_approvals SET status = 'Cancelled' WHERE kind = 'budget' AND ref_id = ? AND status IN ('Pending', 'Waiting')", (bid,))
            else:
                bid = db.execute("""INSERT INTO hr_budgets (department_id, year, amount, note, status, created_by) VALUES (?, ?, ?, ?, 'Pending', ?)""",
                                 (dept, year, round(amount, 2), (f.get("note") or "").strip()[:300] or None, g.user["id"])).lastrowid
            start_approvals(db, "budget", bid, g.user["id"])
            audit("create", "hr_budget", bid, f"{year} {amount:.2f}")
            flash("Budget sent for approval (HR, then Finance).", "success")
        elif what in ("approve", "reject"):
            b = db.execute("SELECT * FROM hr_budgets WHERE id = ? AND status = 'Pending'", (f.get("id", type=int),)).fetchone()
            if b is None:
                raise RuleError("This budget is not waiting for approval.", back=back)
            step = current_step(db, "budget", b["id"])
            if not may_decide(step, g.user, b["created_by"]):
                raise RuleError("This budget is waiting for another approver.", back=back)
            note = (f.get("note") or "").strip()[:300]
            if what == "reject" and not note:
                raise RuleError("Enter the reason for rejecting.", back=back)
            result = decide_step(db, step, what == "approve", note)
            if result:
                db.execute("UPDATE hr_budgets SET status = ? WHERE id = ?", (result, b["id"]))
            audit(what, "hr_budget", b["id"], step["role"])
            flash("Budget approved." if result == "Approved" else "Budget rejected." if result == "Rejected"
                  else "Approved at this level: the budget goes to the next approver.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    figs = department_figures(db, year)
    totals = {k: round(sum(x[k] for x in figs), 2) for k in ("posts", "filled", "vacant", "cost", "saudi", "actual")}
    totals["budget"] = round(sum(x["budget"]["amount"] for x in figs if x["budget"] and x["budget"]["status"] == "Approved"), 2)
    totals["saudi_pct"] = round(100 * totals["saudi"] / totals["filled"], 1) if totals["filled"] else 0.0
    budgets = db.execute("""SELECT b.*, d.name AS department FROM hr_budgets b JOIN departments d ON d.id = b.department_id
                            WHERE b.year = ? ORDER BY d.name""", (year,)).fetchall()
    steps = {b["id"]: current_step(db, "budget", b["id"]) for b in budgets}
    return render_template("hr/workforce.html", year=year, figs=figs, totals=totals, budgets=budgets, steps=steps,
                           trails={b["id"]: approvals_trail(db, "budget", b["id"]) for b in budgets},
                           can_decide={b["id"]: may_decide(steps[b["id"]], g.user, b["created_by"]) for b in budgets},
                           positions=db.execute("""SELECT p.*, d.name AS department,
                                                          (SELECT COUNT(*) FROM hr_profiles h WHERE h.position_id = p.id AND h.status = 'Active') AS filled
                                                   FROM hr_positions p JOIN departments d ON d.id = p.department_id WHERE p.active = 1
                                                   ORDER BY d.name, p.title""").fetchall(),
                           departments=db.execute("SELECT * FROM departments ORDER BY name").fetchall())
