"""Finance follow-ups: monthly end-of-service provision and budgets with a budget-vs-actual report.

End-of-service provision (Saudi Labour Law art. 84; IAS 19 / SOCPA – the liability is accrued as it is earned): a
monthly run computes, for every active employee with an HR file, the full award at the month end as if the employer
ended the contract (half a month's wage for each of the first 5 years, a full month after; wage = basic + housing +
transport + other on that day). The run is prepared (rebuilt while Draft) and approved by another user
(`gl_journals:approve`); the ledger sweep then posts expense (5200) against the end-of-service liability (2600) for
the change: closing liability − the previous approved run's liability + awards paid in the month from the provision.
Once a run exists, a paid settlement's award is taken from the liability instead of the expense (gl_post).
Budgets: per year, account and optional cost centre, twelve monthly amounts (or an annual amount spread evenly);
the report compares them with the ledger (expense: debit − credit; revenue: credit − debit; a cost centre budget
counts only lines of that cost centre) – variance, % used, over-budget flag.
"""
from calendar import monthrange
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .modules import can, requires

bp = Blueprint("glx", __name__, url_prefix="/finance/x")


def month_end(period):
    y, m = map(int, period.split("-"))
    return f"{period}-{monthrange(y, m)[1]:02d}"


def build_provision(db, run):
    from .hr import salary_on
    from .hr_exit import eos_award
    end = month_end(run["period"])
    db.execute("DELETE FROM hr_eos_provision_lines WHERE run_id = ?", (run["id"],))
    total = 0.0
    for p in db.execute("""SELECT p.* FROM hr_profiles p WHERE p.status = 'Active' AND p.join_date IS NOT NULL AND p.join_date <= ?""", (end,)):
        sal = salary_on(db, p["user_id"], end)
        if not sal:
            continue
        wage = sal["basic"] + sal["housing"] + sal["transport"] + sal["other"]
        years = ((date.fromisoformat(end) - date.fromisoformat(p["join_date"])).days + 1) / 365.25
        award = eos_award("Termination", years, wage)[0]
        db.execute("INSERT INTO hr_eos_provision_lines (run_id, user_id, years, wage, liability) VALUES (?, ?, ?, ?, ?)",
                   (run["id"], p["user_id"], round(years, 2), round(wage, 2), award))
        total += award
    prev = db.execute("""SELECT total_liability FROM hr_eos_provisions WHERE status = 'Approved' AND period < ? ORDER BY period DESC LIMIT 1""",
                      (run["period"],)).fetchone()
    paid = db.execute("""SELECT COALESCE(SUM(award), 0) FROM hr_settlements WHERE status = 'Paid' AND substr(paid_on, 1, 7) = ?""",
                      (run["period"],)).fetchone()[0] if prev else 0
    opening = prev["total_liability"] if prev else 0.0
    expense = round(total - opening + paid, 2)
    db.execute("UPDATE hr_eos_provisions SET total_liability = ?, opening_liability = ?, awards_paid = ?, expense = ? WHERE id = ?",
               (round(total, 2), opening, round(paid, 2), expense, run["id"]))


@bp.route("/eos", methods=("GET", "POST"))
@requires("gl_journals", "view")
def eos():
    db = get_db()
    if request.method == "POST":
        from .modules import require
        f = request.form
        rid = f.get("run_id", type=int)
        if rid:
            run = db.execute("SELECT * FROM hr_eos_provisions WHERE id = ?", (rid,)).fetchone()
            if run is None:
                abort(404)
            if f.get("action") == "approve":
                require("gl_journals", "approve")
                if run["status"] != "Draft":
                    flash("Only a draft provision can be approved.", "error")
                elif run["prepared_by"] == g.user["id"]:
                    flash("The provision is approved by someone other than the person who prepared it.", "error")
                elif db.execute("SELECT 1 FROM hr_eos_provisions WHERE status = 'Draft' AND period < ?", (run["period"],)).fetchone():
                    flash("Approve the earlier months first.", "error")
                else:
                    build_provision(db, run)
                    db.execute("UPDATE hr_eos_provisions SET status = 'Approved', approved_by = ?, approved_at = datetime('now', 'localtime') WHERE id = ?",
                               (g.user["id"], rid))
                    audit("approve", "hr_eos_provision", rid)
                    db.commit()
                    flash("Provision approved: the ledger posting follows with the next posting run.", "success")
            else:
                require("gl_journals", "create")
                if run["status"] != "Draft":
                    flash("An approved provision can't be recalculated.", "error")
                else:
                    build_provision(db, run)
                    audit("rebuild", "hr_eos_provision", rid)
                    db.commit()
                    flash("Provision recalculated.", "success")
            return redirect(url_for("glx.eos"))
        require("gl_journals", "create")
        period = (f.get("period") or "")[:7]
        try:
            date.fromisoformat(period + "-01")
        except ValueError:
            period = ""
        if not period or month_end(period) > date.today().isoformat():
            flash("Choose a month that has ended.", "error")
        elif db.execute("SELECT 1 FROM hr_eos_provisions WHERE period = ?", (period,)).fetchone():
            flash("A provision for this month exists.", "error")
        else:
            rid = db.execute("INSERT INTO hr_eos_provisions (period, prepared_by) VALUES (?, ?)", (period, g.user["id"])).lastrowid
            build_provision(db, db.execute("SELECT * FROM hr_eos_provisions WHERE id = ?", (rid,)).fetchone())
            audit("create", "hr_eos_provision", rid, period)
            db.commit()
            flash("Provision calculated.", "success")
        return redirect(url_for("glx.eos"))
    runs = db.execute("SELECT * FROM hr_eos_provisions ORDER BY period DESC LIMIT 36").fetchall()
    sel = request.args.get("run", type=int) or (runs[0]["id"] if runs else None)
    lines = db.execute("""SELECT l.*, u.full_name FROM hr_eos_provision_lines l JOIN users u ON u.id = l.user_id WHERE l.run_id = ?
                          ORDER BY l.liability DESC""", (sel,)).fetchall() if sel else []
    return render_template("finance/eos.html", runs=runs, lines=lines, sel=sel)


# ---------------- budgets ----------------

def _year(v):
    try:
        y = int(v)
    except (TypeError, ValueError):
        return date.today().year
    return y if 2000 <= y <= 2100 else date.today().year


@bp.route("/budgets", methods=("GET", "POST"))
@requires("gl_reports", "view")
def budgets():
    db = get_db()
    year = _year(request.values.get("year"))
    if request.method == "POST":
        if not can("gl_accounts", "edit"):
            abort(403)
        f = request.form
        acc = db.execute("SELECT * FROM gl_accounts WHERE id = ? AND postable = 1", (f.get("account_id", type=int),)).fetchone()
        cc = f.get("cost_centre_id", type=int) or None
        try:
            annual = f.get("annual", type=finite_float)
            months = [f.get(f"m{i}", type=finite_float) for i in range(1, 13)]
        except ValueError:
            annual, months = None, [None] * 12
        back = redirect(url_for("glx.budgets", year=year))
        if acc is None or acc["type"] not in ("Revenue", "Expense"):
            flash("Choose a revenue or expense account.", "error")
            return back
        if cc and not db.execute("SELECT 1 FROM gl_cost_centres WHERE id = ?", (cc,)).fetchone():
            abort(404)
        if all(m is None for m in months):
            if annual is None or annual < 0:
                flash("Enter the annual amount or the twelve monthly amounts.", "error")
                return back
            each = round(annual / 12, 2)
            months = [each] * 11 + [round(annual - each * 11, 2)]
        if any(m is None or m < 0 for m in months):
            flash("Enter all twelve monthly amounts (zero or more).", "error")
            return back
        for i, amt in enumerate(months, 1):
            db.execute("""INSERT INTO gl_budgets (period, account_id, cost_centre_id, amount, updated_by) VALUES (?, ?, ?, ?, ?)
                          ON CONFLICT (period, account_id, cost_centre_key) DO UPDATE SET amount = excluded.amount, updated_by = excluded.updated_by""",
                       (f"{year}-{i:02d}", acc["id"], cc, amt, g.user["id"]))
        audit("budget", "gl_account", acc["id"], f"{year} {sum(months):.2f}")
        db.commit()
        flash("Budget saved.", "success")
        return back
    end = (request.args.get("to") or f"{year}-12")[:7]
    start = (request.args.get("from") or f"{year}-01")[:7]
    rows = report(db, start, end)
    accounts = db.execute("SELECT id, code, name, type AS kind FROM gl_accounts WHERE postable = 1 AND type IN ('Revenue', 'Expense') ORDER BY code").fetchall()
    centres = db.execute("SELECT id, code, name FROM gl_cost_centres WHERE active = 1 ORDER BY code").fetchall()
    return render_template("finance/budgets.html", rows=rows, year=year, start=start, end=end, accounts=accounts, centres=centres)


def report(db, start, end):
    """Budget vs actual per account and cost centre for periods start..end (YYYY-MM)."""
    out = []
    for b in db.execute("""SELECT b.account_id, b.cost_centre_id, a.code, a.name, a.type AS kind, c.code AS cc_code, c.name AS cc_name,
                                  SUM(b.amount) AS budget FROM gl_budgets b JOIN gl_accounts a ON a.id = b.account_id
                                  LEFT JOIN gl_cost_centres c ON c.id = b.cost_centre_id
                           WHERE b.period BETWEEN ? AND ? GROUP BY b.account_id, b.cost_centre_id, a.id, c.id ORDER BY a.code, c.code""", (start, end)):
        sign = "l.debit - l.credit" if b["kind"] == "Expense" else "l.credit - l.debit"
        actual = db.execute(f"""SELECT COALESCE(SUM({sign}), 0) FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id
                                WHERE l.account_id = ? AND j.status IN ('Posted', 'Reversed') AND substr(j.entry_date, 1, 7) BETWEEN ? AND ?
                                {'AND l.cost_centre_id = ?' if b['cost_centre_id'] else ''}""",
                            (b["account_id"], start, end, *([b["cost_centre_id"]] if b["cost_centre_id"] else []))).fetchone()[0]
        variance = round(b["budget"] - actual, 2) if b["kind"] == "Expense" else round(actual - b["budget"], 2)
        out.append({**dict(b), "actual": round(actual, 2), "variance": variance,
                    "used_pct": round(actual * 100 / b["budget"], 1) if b["budget"] else None,
                    "over": b["kind"] == "Expense" and actual > b["budget"]})
    return out
