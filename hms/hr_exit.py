"""Separation (HR6): resignation / termination → approvals → clearance → exit interview → end of service and final
settlement → employee deactivated.

Notice (Labour Law Art. 75, indefinite monthly contracts): at least 30 days from the employee, 60 days from the
employer; a shorter notice needs a reason (waived / paid in lieu). Approval (kind `separation`): HR, never the leaver;
the line manager sees the team's resignations on *My team*.
Clearance by department (handover, IT access, assets / badge, stores and pharmacy items, finance, medical records,
housing). End-of-service award (Art. 84): half a month's wage for each of the first five years and a month for each
year after, fractions pro rata, on the last wage (basic + housing + transport + other); on resignation (Art. 85) none
under 2 years, one third for 2–5 years, two thirds for 5–10, full from 10; none when employment ends in probation
(Art. 53 / 80); full for employer termination, end of a fixed contract, retirement, death and the Art. 87 cases (a
woman resigning within 6 months of marriage or 3 months of childbirth, force majeure) – ticked with the reason. Final
settlement: unpaid salary days, annual leave balance encashed at the daily wage (monthly ÷ 30), the award, less the
loan balance and other deductions; approved by another user (`hr_payroll` approve), paid → the HR file is Terminated
and the Personnel record and login are deactivated; ledger source `settlement`.
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .hr import annual_balance, approvals_trail, current_step, decide_step, may_decide, salary_on, start_approvals
from .modules import can, requires

bp = Blueprint("hrexit", __name__, url_prefix="/hr/separation")

KINDS = ["Resignation", "Termination by the employer", "End of fixed-term contract", "End of probation", "Retirement", "Death"]
STATUSES = ["Pending", "Approved", "Rejected", "Settled", "Withdrawn"]
CLEARANCE = ["Work handed over (line manager)", "IT and system access removed", "Assets, keys and badge returned",
             "Stores / pharmacy items returned", "Finance (loans and advances)", "Medical records complete", "Housing / accommodation"]
SETTLEMENT_STATUSES = ["Draft", "Approved", "Paid"]
EOS_RULES = ("No award when employment ends during probation (Art. 53 / 80).", "Resignation under 2 years: no award (Art. 85).",
             "Resignation after 2–5 years: one third (Art. 85).", "Resignation after 5–10 years: two thirds (Art. 85).", "Full award (Art. 84).")


def eos_award(kind, years, wage, full_reason=None):
    """(award, factor, rule) of the end-of-service award."""
    if kind == "End of probation":
        return 0.0, 0.0, EOS_RULES[0]
    base = wage * (0.5 * min(years, 5) + max(years - 5, 0))
    factor = 1.0
    if kind == "Resignation" and not full_reason:
        factor = 0.0 if years < 2 else 1 / 3 if years < 5 else 2 / 3 if years < 10 else 1.0
    rule = {0.0: EOS_RULES[1], 1 / 3: EOS_RULES[2], 2 / 3: EOS_RULES[3]}.get(factor, EOS_RULES[4])
    return round(base * factor, 2), factor, rule


def settlement_figures(db, sep, extra=None):
    extra = extra or {}
    p = db.execute("SELECT * FROM hr_profiles WHERE user_id = ?", (sep["user_id"],)).fetchone()
    sal = salary_on(db, sep["user_id"], sep["last_day"])
    wage = (sal["basic"] + sal["housing"] + sal["transport"] + sal["other"]) if sal else 0.0
    years = max((date.fromisoformat(sep["last_day"]) - date.fromisoformat(p["join_date"])).days + 1, 0) / 365.25 if p and p["join_date"] else 0.0
    award, factor, rule = eos_award(sep["kind"], years, wage, sep["full_award_reason"])
    daily = wage / 30
    leave_days = max(annual_balance(db, sep["user_id"], int(sep["last_day"][:4]))["balance"], 0)
    unpaid_days = extra.get("salary_days") or 0
    outstanding = loan_outstanding(db, sep["user_id"])
    other = extra.get("other_deductions") or 0
    salary = round(daily * unpaid_days, 2)
    leave = round(daily * leave_days, 2)
    gross = round(salary + leave + award, 2)
    # loans are recovered from the final dues up to what is due; a balance left over stays owed (not written off)
    loans = round(min(outstanding, max(gross - other, 0)), 2)
    return {"wage": round(wage, 2), "years": round(years, 2), "award": award, "factor": round(factor, 3), "rule": rule,
            "salary_days": unpaid_days, "salary": salary, "leave_days": leave_days, "leave": leave, "loans": loans,
            "loan_outstanding": round(outstanding, 2), "loan_left": round(outstanding - loans, 2),
            "other_deductions": other, "gross": gross, "net": round(gross - loans - other, 2)}


def loan_outstanding(db, user_id):
    return round(db.execute("SELECT COALESCE(SUM(balance), 0) FROM hr_loans WHERE user_id = ? AND status = 'Disbursed'",
                            (user_id,)).fetchone()[0], 2)


def recover_loans(db, user_id, amount):
    """Apply the amount recovered in the final settlement to the employee's loans, oldest first; a loan fully repaid is
    Settled, one with a balance left stays Disbursed (still owed)."""
    left = round(amount, 2)
    for ln in db.execute("SELECT * FROM hr_loans WHERE user_id = ? AND status = 'Disbursed' AND balance > 0 ORDER BY id",
                         (user_id,)).fetchall():
        if left <= 0.004:
            break
        part = min(left, ln["balance"])
        bal = round(ln["balance"] - part, 2)
        db.execute("UPDATE hr_loans SET balance = ?, status = CASE WHEN ? <= 0.004 THEN 'Settled' ELSE status END WHERE id = ?",
                   (bal, bal, ln["id"]))
        left = round(left - part, 2)


@bp.route("/", methods=("GET", "POST"))
@requires("hr_exit", "view")
def index():
    db = get_db()
    back = url_for("hrexit.index")
    if request.method == "POST":
        if not can("hr_exit", "create"):
            abort(403)
        sid = _new(db, request.form.get("user_id", type=int), back)
        return redirect(url_for("hrexit.view", sid=sid))
    rows = db.execute("""SELECT s.*, u.full_name FROM hr_separations s JOIN users u ON u.id = s.user_id ORDER BY s.id DESC LIMIT 200""").fetchall()
    return render_template("hr/separations.html", rows=rows, kinds=KINDS, today_iso=date.today().isoformat(),
                           staff=db.execute("""SELECT u.id, u.full_name FROM hr_profiles p JOIN users u ON u.id = p.user_id
                                               WHERE p.status != 'Terminated' ORDER BY u.full_name""").fetchall())


def _new(db, uid, back):
    f = request.form
    kind = f.get("kind")
    notice, last = (f.get("notice_date") or "")[:10], (f.get("last_day") or "")[:10]
    p = db.execute("SELECT * FROM hr_profiles WHERE user_id = ? AND status != 'Terminated'", (uid,)).fetchone()
    if p is None or kind not in KINDS:
        raise RuleError("Choose the employee and the kind of separation.", back=back)
    try:
        nd, ld = date.fromisoformat(notice), date.fromisoformat(last)
    except ValueError:
        raise RuleError("Enter the notice date and the last working day.", back=back)
    if ld < nd:
        raise RuleError("The last working day is before the notice.", back=back)
    if db.execute("SELECT 1 FROM hr_separations WHERE user_id = ? AND status IN ('Pending', 'Approved')", (uid,)).fetchone():
        raise RuleError("A separation of this employee is already open.", back=back)
    reason = (f.get("reason") or "").strip()[:500]
    if not reason:
        raise RuleError("Enter the reason.", back=back)
    need = {"Resignation": 30, "Termination by the employer": 60}.get(kind, 0)
    if p["contract_type"] in (None, "Indefinite") and need and (ld - nd).days < need and not (f.get("notice_note") or "").strip():
        raise RuleError(f"The notice is shorter than {need} days (Art. 75): enter why (waived / paid in lieu).", back=back)
    if kind == "End of probation" and (not p["probation_end"] or last > p["probation_end"]):
        raise RuleError("The last day is after the probation period: choose another kind of separation.", back=back)
    sid = db.execute("""INSERT INTO hr_separations (user_id, kind, notice_date, last_day, reason, notice_note, full_award_reason, created_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                     (uid, kind, notice, last, reason, (f.get("notice_note") or "").strip()[:300] or None,
                      (f.get("full_award_reason") or "").strip()[:300] or None, g.user["id"])).lastrowid
    start_approvals(db, "separation", sid, uid)
    audit("create", "hr_separation", sid, kind)
    db.commit()
    flash("Separation sent for approval.", "success")
    return sid


@bp.route("/resign", methods=("POST",))
def resign():
    """Any employee hands in their own resignation (from My HR)."""
    db = get_db()
    form = dict(request.form)
    if form.get("kind") != "Resignation":
        abort(400)
    sid = _new(db, g.user["id"], url_for("hrperf.my_hr"))
    return redirect(url_for("hrperf.my_hr", resigned=sid))


@bp.route("/<int:sid>", methods=("GET", "POST"))
@requires("hr_exit", "view")
def view(sid):
    db = get_db()
    s = db.execute("""SELECT s.*, u.full_name, u.employee_no, p.join_date, p.contract_type FROM hr_separations s JOIN users u ON u.id = s.user_id
                      LEFT JOIN hr_profiles p ON p.user_id = s.user_id WHERE s.id = ?""", (sid,)).fetchone()
    if s is None:
        abort(404)
    back = url_for("hrexit.view", sid=sid)
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what in ("approve", "reject"):
            step = current_step(db, "separation", sid)
            if s["status"] != "Pending" or not may_decide(step, g.user, s["user_id"]):
                raise RuleError("This separation is waiting for another approver.", back=back)
            note = (f.get("note") or "").strip()[:300]
            if what == "reject" and not note:
                raise RuleError("Enter the reason for rejecting.", back=back)
            result = decide_step(db, step, what == "approve", note)
            if result:
                db.execute("UPDATE hr_separations SET status = ? WHERE id = ?", (result, sid))
            audit(what, "hr_separation", sid, step["role"])
            flash("Separation approved: start the clearance." if result == "Approved" else "Separation rejected." if result == "Rejected"
                  else "Approved at this level: the separation goes to the next approver.", "success")
        elif what == "clear":
            if not can("hr_exit", "create") or s["status"] != "Approved":
                raise RuleError("Clearance starts once the separation is approved.", back=back)
            item = f.get("item")
            if item not in CLEARANCE:
                abort(400)
            db.execute("INSERT OR IGNORE INTO hr_clearance (separation_id, item, note, cleared_by) VALUES (?, ?, ?, ?)",
                       (sid, item, (f.get("note") or "").strip()[:200] or None, g.user["id"]))
            flash("Cleared.", "success")
        elif what == "exit_interview":
            if not can("hr_exit", "create"):
                abort(403)
            db.execute("UPDATE hr_separations SET exit_reasons = ?, exit_feedback = ?, would_return = ? WHERE id = ?",
                       ((f.get("exit_reasons") or "").strip()[:500] or None, (f.get("exit_feedback") or "").strip()[:1000] or None,
                        1 if f.get("would_return") else 0, sid))
            flash("Exit interview saved.", "success")
        elif what == "settle":
            if not can("hr_exit", "create") or s["status"] != "Approved":
                raise RuleError("Settle an approved separation.", back=back)
            done = {r["item"] for r in db.execute("SELECT item FROM hr_clearance WHERE separation_id = ?", (sid,))}
            missing = [c for c in CLEARANCE if c not in done]
            if missing:
                raise RuleError(f"Clearance is not complete: {', '.join(missing)}.", back=back)
            fig = settlement_figures(db, s, {"salary_days": f.get("salary_days", type=finite_float) or 0,
                                             "other_deductions": f.get("other_deductions", type=finite_float) or 0})
            db.execute("DELETE FROM hr_settlements WHERE separation_id = ? AND status = 'Draft'", (sid,))
            db.execute("""INSERT INTO hr_settlements (separation_id, wage, years, award, factor, salary_days, salary, leave_days, leave, loans,
                              other_deductions, gross, net, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                       (sid, fig["wage"], fig["years"], fig["award"], fig["factor"], fig["salary_days"], fig["salary"], fig["leave_days"],
                        fig["leave"], fig["loans"], fig["other_deductions"], fig["gross"], fig["net"], g.user["id"]))
            flash("Final settlement calculated: another user approves it.", "success")
            if fig["loan_left"] > 0.004:
                flash(f"The final dues don't cover the loans: {fig['loan_left']:.2f} stays owed by the employee.", "warning")
        elif what in ("approve_settlement", "pay_settlement"):
            if not can("hr_payroll", "approve"):
                abort(403)
            st = db.execute("SELECT * FROM hr_settlements WHERE separation_id = ? ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
            if what == "approve_settlement":
                if st is None or st["status"] != "Draft":
                    raise RuleError("No draft settlement to approve.", back=back)
                if st["created_by"] == g.user["id"]:
                    raise RuleError("Another user must approve the settlement you calculated.", back=back)
                db.execute("UPDATE hr_settlements SET status = 'Approved', approved_by = ? WHERE id = ?", (g.user["id"], st["id"]))
                flash("Settlement approved: pay it.", "success")
            else:
                if st is None or st["status"] != "Approved":
                    raise RuleError("Only an approved settlement can be paid.", back=back)
                now_owed = loan_outstanding(db, s["user_id"])
                again = settlement_figures(db, s, {"salary_days": st["salary_days"], "other_deductions": st["other_deductions"]})
                if abs(again["loans"] - st["loans"]) > 0.004:  # a payroll instalment or a new loan since it was calculated
                    raise RuleError(f"The loan balance changed since the settlement was calculated ({st['loans']:.2f} deducted, "
                                    f"{now_owed:.2f} owed now): calculate the settlement again.", back=back)
                db.execute("UPDATE hr_settlements SET status = 'Paid', paid_on = ?, pay_reference = ? WHERE id = ?",
                           ((f.get("paid_on") or date.today().isoformat())[:10], (f.get("reference") or "").strip()[:60] or None, st["id"]))
                recover_loans(db, s["user_id"], st["loans"])
                db.execute("UPDATE hr_separations SET status = 'Settled' WHERE id = ?", (sid,))
                db.execute("UPDATE hr_profiles SET status = 'Terminated', updated_at = datetime('now', 'localtime') WHERE user_id = ?", (s["user_id"],))
                db.execute("UPDATE users SET active = 0, can_login = 0 WHERE id = ?", (s["user_id"],))
                flash("Settlement paid: the employee is marked as left and the login is closed.", "success")
            audit(what, "hr_separation", sid)
        else:
            abort(400)
        db.commit()
        return redirect(back)
    step = current_step(db, "separation", sid)
    st = db.execute("SELECT * FROM hr_settlements WHERE separation_id = ? ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
    return render_template("hr/separation.html", s=s, trail=approvals_trail(db, "separation", sid),
                           can_decide=s["status"] == "Pending" and may_decide(step, g.user, s["user_id"]),
                           cleared={r["item"]: r for r in db.execute("""SELECT c.*, u.full_name FROM hr_clearance c LEFT JOIN users u ON u.id = c.cleared_by
                                                                        WHERE c.separation_id = ?""", (sid,))},
                           items=CLEARANCE, st=st, preview=settlement_figures(db, s) if s["status"] == "Approved" else None,
                           today_iso=date.today().isoformat())
