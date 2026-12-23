"""Payroll (HR4): monthly run, GOSI, leave deductions, overtime, loans, payslips, WPS file, ledger.

A run per month (Draft → Pending → Approved → Paid; approvals engine kind `payroll`: HR → Finance). Each active
employee with a salary in force gets a payslip:
- pay for the days employed in the month (joining mid-month: from the joining day; monthly ÷ 30 a day);
- unpaid leave deducted at the daily wage; other leave types by their paid %; sick leave by the Labour Law tiers
  (Art. 117, per calendar year: 30 days full pay, 60 days at 75 %, 30 days unpaid);
- overtime (Art. 107): hours × (hourly wage + 50 % of the hourly basic), hourly = monthly ÷ 30 ÷ 8;
- loan instalments; other earnings / deductions per payslip (entered while Draft);
- GOSI on basic + housing (Saudis: floor SAR 1,500, ceiling 45,000; employee 9.75 % or 10.75 % on the new track,
  employer 11.75 % / 12.75 %; non-Saudis: employer 2 % occupational hazards, floor 400).
Payslips print bilingually; employees see their own (*My payslips*) once approved. WPS file (CSV for the bank /
Mudad: ID, name, IBAN, basic, housing, other earnings, deductions, net). Ledger through the GL2 sweep (sources
`payroll`, `payroll_paid`, `hr_loan`).
"""
import csv
import io
from calendar import monthrange
from datetime import date

from flask import Blueprint, Response, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .security import csv_writer as safe_csv_writer
from .errors import RuleError
from .hr import approvals_trail, current_step, decide_step, may_decide, salary_on, start_approvals
from .modules import can, requires

bp = Blueprint("hrpay", __name__, url_prefix="/hr/payroll")

RUN_STATUSES = ["Draft", "Pending", "Approved", "Paid", "Rejected"]
LOAN_STATUSES = ["Pending", "Approved", "Disbursed", "Settled", "Rejected"]
GOSI_CAP, GOSI_FLOOR, OH_FLOOR = 45000.0, 1500.0, 400.0


def gosi(profile, basic, housing):
    """(employee, employer) GOSI of one month."""
    wage = basic + housing
    if profile and profile["is_saudi"]:
        base = min(max(wage, GOSI_FLOOR), GOSI_CAP)
        emp, er = (0.1075, 0.1275) if profile["gosi_new_track"] else (0.0975, 0.1175)
        return round(base * emp, 2), round(base * er, 2)
    return 0.0, round(min(max(wage, OH_FLOOR), GOSI_CAP) * 0.02, 2)


def _overlap(a1, a2, b1, b2):
    s, e = max(a1, b1), min(a2, b2)
    return max((date.fromisoformat(e) - date.fromisoformat(s)).days + 1, 0) if s <= e else 0


def sick_share(day_no):
    """Share of the daily wage deducted for the n-th sick day of the year (Art. 117: 30 full, 60 at 75 %, then unpaid)."""
    if day_no <= 30:
        return 0.0
    return 0.25 if day_no <= 90 else 1.0


def leave_deductions(db, uid, start, end, daily):
    """(unpaid days, unpaid amount, sick amount) for the period start..end."""
    from datetime import timedelta
    unpaid_days = unpaid = sick = 0.0
    year_start = f"{start[:4]}-01-01"
    before_start = (date.fromisoformat(start) - timedelta(days=1)).isoformat()
    sick_used = 0
    rows = db.execute("""SELECT l.*, t.paid_pct FROM hr_leaves l JOIN hr_leave_types t ON t.code = l.type_code
                         WHERE l.user_id = ? AND l.status = 'Approved' AND l.start_date <= ? AND l.end_date >= ?
                         ORDER BY l.start_date""", (uid, end, year_start)).fetchall()
    for l in rows:  # sick days already taken this year before the period
        if l["type_code"] == "SICK" and start > year_start:
            sick_used += _overlap(l["start_date"], l["end_date"], year_start, before_start)
    for l in rows:
        in_period = _overlap(l["start_date"], l["end_date"], start, end)
        if not in_period:
            continue
        if l["type_code"] == "SICK":
            for _ in range(in_period):
                sick_used += 1
                sick += daily * sick_share(sick_used)
        elif l["paid_pct"] < 100:
            share = (100 - l["paid_pct"]) / 100
            unpaid_days += in_period * share
            unpaid += in_period * daily * share
    return round(unpaid_days, 1), round(unpaid, 2), round(sick, 2)


def compute_slip(db, run, uid, keep=None):
    """Figures of an employee's payslip for the run's month (keep = entered overtime / other lines)."""
    y, m = map(int, run["period"].split("-"))
    start, end = f"{run['period']}-01", f"{run['period']}-{monthrange(y, m)[1]:02d}"
    p = db.execute("SELECT * FROM hr_profiles WHERE user_id = ?", (uid,)).fetchone()
    sal = salary_on(db, uid, end)
    if p is None or sal is None or not p["join_date"] or p["join_date"] > end:
        return None
    total = sal["basic"] + sal["housing"] + sal["transport"] + sal["other"]
    daily = total / 30
    # a joiner in the month is paid for the calendar days from the joining date: days worked ÷ days in the month
    month_days = monthrange(y, m)[1]
    days = month_days if p["join_date"] <= start else month_days - int(p["join_date"][8:10]) + 1
    factor = days / month_days
    keep = keep or {}
    from .hr_attendance import month_attendance
    att = month_attendance(db, uid, start, end, max(start, p["join_date"]))
    # HRA: with a roster in the month, overtime comes from approved attendance and missed rostered days are unpaid
    ot_hours = att["ot_hours"] if att["rostered"] else (keep.get("overtime_hours") or 0)
    ot = ot_hours * (total / 240 + 0.5 * sal["basic"] / 240)
    unpaid_days, unpaid, sick = leave_deductions(db, uid, max(start, p["join_date"]), end, daily)
    if att["absent_days"]:
        unpaid_days = round(unpaid_days + att["absent_days"], 1)
        unpaid = round(unpaid + att["absent_days"] * daily, 2)
    loans = 0.0
    leaving = db.execute("SELECT 1 FROM hr_separations WHERE user_id = ? AND status = 'Approved'", (uid,)).fetchone()
    for ln in ([] if leaving else db.execute("""SELECT * FROM hr_loans WHERE user_id = ? AND status = 'Disbursed' AND start_period <= ?
                                                AND balance > 0""", (uid, run["period"])).fetchall()):
        loans += min(ln["instalment"], ln["balance"])  # a leaver's loans are recovered in the final settlement
    ge, gr = gosi(p, sal["basic"], sal["housing"])
    gross = total * factor + ot + (keep.get("other_earnings") or 0)
    deductions = unpaid + sick + loans + ge + (keep.get("other_deductions") or 0)
    return {"basic": round(sal["basic"] * factor, 2), "housing": round(sal["housing"] * factor, 2),
            "transport": round(sal["transport"] * factor, 2), "other": round(sal["other"] * factor, 2), "days": days,
            "unpaid_days": unpaid_days, "unpaid_deduction": unpaid, "sick_deduction": sick, "overtime_hours": ot_hours,
            "overtime_amount": round(ot, 2), "loan_deduction": round(loans, 2), "other_earnings": keep.get("other_earnings") or 0,
            "other_deductions": keep.get("other_deductions") or 0, "gosi_employee": ge, "gosi_employer": gr,
            "gross": round(gross, 2), "deductions": round(deductions, 2), "net": round(gross - deductions, 2),
            "iban": p["iban"], "id_number": p["id_number"], "department_id": p["department_id"]}


SLIP_COLS = ["basic", "housing", "transport", "other", "days", "unpaid_days", "unpaid_deduction", "sick_deduction", "overtime_hours",
             "overtime_amount", "loan_deduction", "other_earnings", "other_deductions", "gosi_employee", "gosi_employer", "gross",
             "deductions", "net", "iban", "id_number", "department_id"]


def build_run(db, run):
    """(Re)calculate every payslip of a Draft run, keeping entered overtime / other lines."""
    kept = {r["user_id"]: dict(r) for r in db.execute("SELECT * FROM hr_payslips WHERE run_id = ?", (run["id"],))}
    db.execute("DELETE FROM hr_payslips WHERE run_id = ?", (run["id"],))
    for p in db.execute("SELECT user_id FROM hr_profiles WHERE status = 'Active'").fetchall():
        s = compute_slip(db, run, p["user_id"], kept.get(p["user_id"]))
        if s is None:
            continue
        db.execute(f"""INSERT INTO hr_payslips (run_id, user_id, note, {", ".join(SLIP_COLS)}) VALUES (?, ?, ?, {", ".join("?" * len(SLIP_COLS))})""",
                   (run["id"], p["user_id"], (kept.get(p["user_id"]) or {}).get("note"), *[s[c] for c in SLIP_COLS]))
    t = db.execute("""SELECT COUNT(*) AS n, COALESCE(SUM(gross), 0) AS gross, COALESCE(SUM(net), 0) AS net,
                             COALESCE(SUM(gosi_employer), 0) AS er FROM hr_payslips WHERE run_id = ?""", (run["id"],)).fetchone()
    db.execute("UPDATE hr_payroll_runs SET employees = ?, gross = ?, net = ?, gosi_employer = ? WHERE id = ?",
               (t["n"], round(t["gross"], 2), round(t["net"], 2), round(t["er"], 2), run["id"]))


@bp.route("/", methods=("GET", "POST"))
@requires("hr_payroll", "view")
def index():
    db = get_db()
    if request.method == "POST":
        if not can("hr_payroll", "create"):
            abort(403)
        period = (request.form.get("period") or "")[:7]
        try:
            date.fromisoformat(period + "-01")
        except ValueError:
            raise RuleError("Choose the month.", back=url_for("hrpay.index"))
        if db.execute("SELECT 1 FROM hr_payroll_runs WHERE period = ?", (period,)).fetchone():
            raise RuleError("A payroll for this month exists.", back=url_for("hrpay.index"))
        rid = db.execute("INSERT INTO hr_payroll_runs (period, created_by) VALUES (?, ?)", (period, g.user["id"])).lastrowid
        build_run(db, db.execute("SELECT * FROM hr_payroll_runs WHERE id = ?", (rid,)).fetchone())
        audit("create", "hr_payroll_run", rid, period)
        db.commit()
        flash(f"Payroll {period} calculated.", "success")
        return redirect(url_for("hrpay.run", rid=rid))
    return render_template("hr/payroll.html", rows=db.execute("SELECT * FROM hr_payroll_runs ORDER BY period DESC LIMIT 36").fetchall(),
                           this_month=date.today().strftime("%Y-%m"),
                           loans=db.execute("""SELECT l.*, u.full_name FROM hr_loans l JOIN users u ON u.id = l.user_id
                                               WHERE l.status IN ('Pending', 'Approved', 'Disbursed') ORDER BY l.id DESC""").fetchall(),
                           staff=db.execute("""SELECT u.id, u.full_name FROM hr_profiles p JOIN users u ON u.id = p.user_id
                                               WHERE p.status = 'Active' ORDER BY u.full_name""").fetchall())


def _run(db, rid):
    r = db.execute("SELECT * FROM hr_payroll_runs WHERE id = ?", (rid,)).fetchone()
    if r is None:
        abort(404)
    return r


@bp.route("/run/<int:rid>", methods=("GET", "POST"))
@requires("hr_payroll", "view")
def run(rid):
    db = get_db()
    r = _run(db, rid)
    back = url_for("hrpay.run", rid=rid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what in ("line", "recalc", "submit"):
            if not can("hr_payroll", "create"):
                abort(403)
            if r["status"] not in ("Draft", "Rejected"):
                raise RuleError("Only a draft payroll can be changed.", back=back)
            if what == "line":
                s = db.execute("SELECT * FROM hr_payslips WHERE id = ? AND run_id = ?", (f.get("id", type=int), rid)).fetchone()
                if s is None:
                    abort(404)
                vals = {k: f.get(k, type=finite_float) or 0 for k in ("overtime_hours", "other_earnings", "other_deductions")}
                if any(v < 0 for v in vals.values()) or vals["overtime_hours"] > 720:
                    raise RuleError("Enter overtime hours and other amounts as positive numbers.", back=back)
                db.execute("UPDATE hr_payslips SET overtime_hours = ?, other_earnings = ?, other_deductions = ?, note = ? WHERE id = ?",
                           (vals["overtime_hours"], vals["other_earnings"], vals["other_deductions"], (f.get("note") or "").strip()[:200] or None, s["id"]))
            build_run(db, r)
            if what == "submit":
                if not db.execute("SELECT 1 FROM hr_payslips WHERE run_id = ?", (rid,)).fetchone():
                    raise RuleError("The payroll has no payslips.", back=back)
                db.execute("UPDATE hr_approvals SET status = 'Cancelled' WHERE kind = 'payroll' AND ref_id = ? AND status IN ('Pending', 'Waiting')", (rid,))
                db.execute("UPDATE hr_payroll_runs SET status = 'Pending' WHERE id = ?", (rid,))
                start_approvals(db, "payroll", rid, g.user["id"])
                flash("Payroll sent for approval (HR, then Finance).", "success")
            else:
                flash("Payroll recalculated.", "success")
            audit(what, "hr_payroll_run", rid)
        elif what in ("approve", "reject"):
            step = current_step(db, "payroll", rid)
            if r["status"] != "Pending" or not may_decide(step, g.user, r["created_by"]):
                raise RuleError("This payroll is waiting for another approver.", back=back)
            note = (f.get("note") or "").strip()[:300]
            if what == "reject" and not note:
                raise RuleError("Enter the reason for rejecting.", back=back)
            result = decide_step(db, step, what == "approve", note)
            if result:
                db.execute("UPDATE hr_payroll_runs SET status = ? WHERE id = ?", (result, rid))
            audit(what, "hr_payroll_run", rid, step["role"])
            flash("Payroll approved: pay it and upload the WPS file." if result == "Approved" else "Payroll rejected." if result == "Rejected"
                  else "Approved at this level: the payroll goes to the next approver.", "success")
        elif what == "paid":
            if not can("hr_payroll", "approve"):
                abort(403)
            if r["status"] != "Approved":
                raise RuleError("Only an approved payroll can be marked paid.", back=back)
            db.execute("""UPDATE hr_payroll_runs SET status = 'Paid', paid_on = ?, pay_reference = ?, paid_by = ? WHERE id = ?""",
                       ((f.get("paid_on") or date.today().isoformat())[:10], (f.get("reference") or "").strip()[:60] or None, g.user["id"], rid))
            for s in db.execute("SELECT * FROM hr_payslips WHERE run_id = ? AND loan_deduction > 0", (rid,)).fetchall():
                left = s["loan_deduction"]
                for ln in db.execute("""SELECT * FROM hr_loans WHERE user_id = ? AND status = 'Disbursed' AND start_period <= ? AND balance > 0
                                        ORDER BY id""", (s["user_id"], r["period"])).fetchall():
                    take = min(left, ln["instalment"], ln["balance"])
                    nb = round(ln["balance"] - take, 2)
                    db.execute("UPDATE hr_loans SET balance = ?, status = CASE WHEN ? <= 0.004 THEN 'Settled' ELSE status END WHERE id = ?",
                               (nb, nb, ln["id"]))
                    left -= take
            audit("paid", "hr_payroll_run", rid)
            flash("Payroll marked paid.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    slips = db.execute("""SELECT s.*, u.full_name, u.employee_no FROM hr_payslips s JOIN users u ON u.id = s.user_id
                          WHERE s.run_id = ? ORDER BY u.full_name""", (rid,)).fetchall()
    step = current_step(db, "payroll", rid)
    return render_template("hr/payroll_run.html", r=r, slips=slips, trail=approvals_trail(db, "payroll", rid),
                           can_decide=r["status"] == "Pending" and may_decide(step, g.user, r["created_by"]),
                           missing_iban=[s for s in slips if not s["iban"]], today_iso=date.today().isoformat())


@bp.route("/run/<int:rid>/wps.csv")
@requires("hr_payroll", "approve")
def wps(rid):
    """WPS / Mudad wage file: ID, name, IBAN, basic, housing, other earnings, deductions, net (net = sum of the parts)."""
    db = get_db()
    r = _run(db, rid)
    if r["status"] not in ("Approved", "Paid"):
        abort(404)
    buf = io.StringIO()
    w = safe_csv_writer(buf)
    w.writerow(["ID number", "Employee name", "IBAN", "Basic salary", "Housing allowance", "Other earnings", "Deductions", "Net salary"])
    for s in db.execute("""SELECT s.*, u.full_name FROM hr_payslips s JOIN users u ON u.id = s.user_id WHERE s.run_id = ? ORDER BY u.full_name""",
                        (rid,)).fetchall():
        other = round(s["gross"] - s["basic"] - s["housing"], 2)
        w.writerow([s["id_number"] or "", s["full_name"], s["iban"] or "", f"{s['basic']:.2f}", f"{s['housing']:.2f}", f"{other:.2f}",
                    f"{s['deductions']:.2f}", f"{s['net']:.2f}"])
    audit("export", "hr_payroll_run", rid, "WPS")
    db.commit()
    return Response(buf.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f"attachment; filename=wps-{r['period']}.csv"})


def _slip_view(db, sid, own=False):
    s = db.execute("""SELECT s.*, u.full_name, u.employee_no, u.designation, r.period, r.status AS run_status FROM hr_payslips s
                      JOIN users u ON u.id = s.user_id JOIN hr_payroll_runs r ON r.id = s.run_id WHERE s.id = ?""", (sid,)).fetchone()
    if s is None or (own and (s["user_id"] != g.user["id"] or s["run_status"] not in ("Approved", "Paid"))):
        abort(404)
    audit("print", "hr_payslip", sid)
    db.commit()
    return render_template("hr/payslip.html", s=s)


@bp.route("/payslip/<int:sid>")
@requires("hr_payroll", "view")
def payslip(sid):
    return _slip_view(get_db(), sid)


@bp.route("/my-payslips")
def my_payslips():
    """Every employee: own payslips of approved / paid payrolls."""
    db = get_db()
    sid = request.args.get("slip", type=int)
    if sid:
        return _slip_view(db, sid, own=True)
    rows = db.execute("""SELECT s.id, s.net, r.period FROM hr_payslips s JOIN hr_payroll_runs r ON r.id = s.run_id
                         WHERE s.user_id = ? AND r.status IN ('Approved', 'Paid') ORDER BY r.period DESC""", (g.user["id"],)).fetchall()
    return render_template("hr/my_payslips.html", rows=rows)


@bp.route("/loans", methods=("POST",))
@requires("hr_payroll", "view")
def loans():
    """Employee loans / salary advances: request (create), approvals HR → Finance, disbursed (approve)."""
    db = get_db()
    back = url_for("hrpay.index")
    f = request.form
    what = f.get("what")
    if what == "new":
        if not can("hr_payroll", "create"):
            abort(403)
        uid = f.get("user_id", type=int)
        amount, inst = f.get("amount", type=finite_float), f.get("instalment", type=finite_float)
        start = (f.get("start_period") or "")[:7]
        if not db.execute("SELECT 1 FROM hr_profiles WHERE user_id = ? AND status = 'Active'", (uid,)).fetchone():
            raise RuleError("Choose an active employee.", back=back)
        if not amount or amount <= 0 or not inst or inst <= 0 or inst > amount or len(start) != 7:
            raise RuleError("Enter the amount, a monthly instalment not above it and the first month.", back=back)
        lid = db.execute("""INSERT INTO hr_loans (user_id, amount, instalment, balance, start_period, reason, created_by)
                            VALUES (?, ?, ?, ?, ?, ?, ?)""", (uid, round(amount, 2), round(inst, 2), round(amount, 2), start,
                                                              (f.get("reason") or "").strip()[:200] or None, g.user["id"])).lastrowid
        start_approvals(db, "loan", lid, uid)
        audit("create", "hr_loan", lid)
        flash("Loan sent for approval.", "success")
    elif what in ("approve", "reject"):
        ln = db.execute("SELECT * FROM hr_loans WHERE id = ? AND status = 'Pending'", (f.get("id", type=int),)).fetchone()
        step = current_step(db, "loan", ln["id"]) if ln else None
        if ln is None or not may_decide(step, g.user, ln["user_id"]) or ln["created_by"] == g.user["id"]:
            raise RuleError("This loan is waiting for another approver.", back=back)
        note = (f.get("note") or "").strip()[:300]
        if what == "reject" and not note:
            raise RuleError("Enter the reason for rejecting.", back=back)
        result = decide_step(db, step, what == "approve", note)
        if result:
            db.execute("UPDATE hr_loans SET status = ? WHERE id = ?", (result, ln["id"]))
        audit(what, "hr_loan", ln["id"], step["role"])
        flash("Loan approved: pay it out." if result == "Approved" else "Loan rejected." if result == "Rejected"
              else "Approved at this level: the loan goes to the next approver.", "success")
    elif what == "disburse":
        if not can("hr_payroll", "approve"):
            abort(403)
        n = db.execute("""UPDATE hr_loans SET status = 'Disbursed', disbursed_on = date('now', 'localtime'), disbursed_by = ?
                          WHERE id = ? AND status = 'Approved'""", (g.user["id"], f.get("id", type=int))).rowcount
        if not n:
            raise RuleError("Only an approved loan can be paid out.", back=back)
        audit("disburse", "hr_loan", f.get("id", type=int))
        flash("Loan paid out: instalments are deducted from the payroll.", "success")
    else:
        abort(400)
    db.commit()
    return redirect(back)
