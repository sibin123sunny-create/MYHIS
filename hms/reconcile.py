"""Card terminal (mada) settlement and bank deposits of the cashier hand-over (FA4) – Finance module.

Card settlement: for a terminal and a day, the bank's settlement amount (and fee) is matched with the card payments the
system recorded that day (bill payments and patient advances, refunds deducted); a difference needs a note (Variance)
otherwise it is Matched. Bank deposit: finance groups received cashier shifts into a deposit slip (DEP…) for a bank
account – the cash counted of each shift (a shift goes on one deposit) – and confirms it *Credited* with the bank's
date and reference once it shows on the statement.
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("recon", __name__, url_prefix="/finance/reconciliation")

CARD_MODES = ("Card",)
DEPOSIT_STATUSES = ["Deposited", "Credited"]
SETTLEMENT_STATUSES = ["Matched", "Variance"]


def card_total(db, day):
    """Net card takings of a day: bill payments + patient advances (refunds are negative rows)."""
    marks = ",".join("?" * len(CARD_MODES))
    a = db.execute(f"""SELECT COALESCE(SUM(amount), 0) FROM payments WHERE mode IN ({marks}) AND payer = 'Patient'
                       AND date(paid_at) = ?""", (*CARD_MODES, day)).fetchone()[0]
    b = db.execute(f"""SELECT COALESCE(SUM(amount), 0) FROM patient_advances WHERE mode IN ({marks}) AND status = 'Done'
                       AND date(created_at) = ?""", (*CARD_MODES, day)).fetchone()[0]
    return round(a + b, 2)


def match_day(db, day):
    """Card payments don't record the terminal, so a day is matched as a whole: every terminal's settlement plus fee of
    the day against the day's card takings; each settlement row of the day carries the day's figures."""
    system = card_total(db, day)
    settled = db.execute("SELECT COALESCE(SUM(settled_amount + fee), 0) FROM card_settlements WHERE settle_day = ?", (day,)).fetchone()[0]
    variance = round(settled - system, 2)
    db.execute("UPDATE card_settlements SET system_amount = ?, variance = ?, status = ? WHERE settle_day = ?",
               (system, variance, "Matched" if abs(variance) <= 0.004 else "Variance", day))
    return system, round(settled, 2), variance


def _next(db):
    year = date.today().year
    last = db.execute("SELECT deposit_no FROM bank_deposits WHERE deposit_no LIKE ? ORDER BY id DESC LIMIT 1", (f"DEP{year}-%",)).fetchone()
    n = int(last["deposit_no"].rsplit("-", 1)[1]) + 1 if last else 1
    return f"DEP{year}-{n:05d}"


@bp.route("/", methods=("GET", "POST"))
@requires("finance_recon", "view")
def index():
    db = get_db()
    back = url_for("recon.index")
    if request.method == "POST":
        f = request.form
        what = f.get("what")
        if what == "bank":
            if not can("finance_recon", "approve"):
                abort(403)
            name = (f.get("name") or "").strip()[:100]
            iban = (f.get("iban") or "").replace(" ", "").upper()[:34]
            if not name:
                raise RuleError("Enter the bank account name.", back=back)
            if iban and not (iban.startswith("SA") and len(iban) == 24 and iban[2:].isalnum()):
                raise RuleError("A Saudi IBAN has 24 characters and starts with SA.", back=back)
            db.execute("INSERT INTO bank_accounts (name, iban) VALUES (?, ?)", (name, iban or None))
            flash("Bank account added.", "success")
        elif what == "settlement":
            if not can("finance_recon", "create"):
                abort(403)
            day = (f.get("day") or "")[:10]
            terminal = (f.get("terminal") or "").strip()[:40]
            amount, fee = f.get("amount", type=finite_float), f.get("fee", type=finite_float) or 0
            try:
                date.fromisoformat(day)
            except ValueError:
                raise RuleError("Choose the settlement day.", back=back)
            if not terminal or amount is None or amount < 0 or fee < 0:
                raise RuleError("Enter the terminal, the settled amount and the fee.", back=back)
            if db.execute("SELECT 1 FROM card_settlements WHERE settle_day = ? AND lower(terminal) = lower(?)", (day, terminal)).fetchone():
                raise RuleError("This terminal's settlement for that day is already recorded.", back=back)
            system = card_total(db, day)
            others = db.execute("SELECT COALESCE(SUM(settled_amount + fee), 0) FROM card_settlements WHERE settle_day = ?",
                                (day,)).fetchone()[0]
            variance = round(others + amount + fee - system, 2)
            more = bool(f.get("more_terminals"))  # other terminals of the day still to settle: a shortfall can wait for them
            note = (f.get("note") or "").strip()[:300]
            if (variance > 0.004 or (variance < -0.004 and not more)) and not note:
                raise RuleError(f"The bank settled {others + amount + fee:.2f} for the day (all terminals, with fees) but the system "
                                f"recorded {system:.2f}: explain the difference.", back=back)
            sid = db.execute("""INSERT INTO card_settlements (settle_day, terminal, batch_ref, settled_amount, fee, system_amount, variance,
                                    status, note, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                             (day, terminal, (f.get("batch_ref") or "").strip()[:60] or None, round(amount, 2), round(fee, 2), system,
                              variance, "Matched" if abs(variance) <= 0.004 else "Variance", note or None, g.user["id"])).lastrowid
            match_day(db, day)
            audit("create", "card_settlement", sid, f"{day} {terminal}")
            flash("Card settlement recorded.", "success")
        elif what == "deposit":
            if not can("finance_recon", "create"):
                abort(403)
            acc = db.execute("SELECT * FROM bank_accounts WHERE id = ? AND active = 1", (f.get("bank_account_id", type=int),)).fetchone()
            ids = [int(x) for x in f.getlist("shift_id") if x.isdigit()]
            if acc is None:
                raise RuleError("Choose the bank account.", back=back)
            if not ids:
                raise RuleError("Tick the cashier shifts whose cash is deposited.", back=back)
            marks = ",".join("?" * len(ids))
            shifts = db.execute(f"""SELECT * FROM cashier_shifts WHERE id IN ({marks}) AND status = 'Received' AND deposit_id IS NULL""",
                                ids).fetchall()
            if len(shifts) != len(ids):
                raise RuleError("Only received shifts not yet deposited can go on a deposit.", back=back)
            total = round(sum((s["cash_counted"] or 0) - (s["opening_float"] or 0) for s in shifts), 2)
            no = _next(db)
            did = db.execute("""INSERT INTO bank_deposits (deposit_no, bank_account_id, amount, deposited_on, slip_ref, created_by)
                                VALUES (?, ?, ?, ?, ?, ?)""",
                             (no, acc["id"], total, (f.get("deposited_on") or date.today().isoformat())[:10],
                              (f.get("slip_ref") or "").strip()[:60] or None, g.user["id"])).lastrowid
            db.execute(f"UPDATE cashier_shifts SET deposit_id = ? WHERE id IN ({marks})", (did, *ids))
            audit("create", "bank_deposit", did, f"{no} {total:.2f}")
            flash(f"Deposit {no} of {total:.2f} recorded.", "success")
        elif what == "credit":
            if not can("finance_recon", "approve"):
                abort(403)
            dep = db.execute("SELECT * FROM bank_deposits WHERE id = ? AND status = 'Deposited'", (f.get("id", type=int),)).fetchone()
            bank_ref = (f.get("bank_ref") or "").strip()[:60]
            if dep is None:
                raise RuleError("This deposit is not waiting to be credited.", back=back)
            if not bank_ref:
                raise RuleError("Enter the bank statement reference.", back=back)
            db.execute("""UPDATE bank_deposits SET status = 'Credited', credited_on = ?, bank_ref = ?, credited_by = ? WHERE id = ?""",
                       ((f.get("credited_on") or date.today().isoformat())[:10], bank_ref, g.user["id"], dep["id"]))
            audit("credit", "bank_deposit", dep["id"], bank_ref)
            flash("Deposit confirmed as credited by the bank.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    settlements = db.execute("""SELECT c.*, u.full_name AS by_name FROM card_settlements c LEFT JOIN users u ON u.id = c.created_by
                                ORDER BY c.settle_day DESC, c.id DESC LIMIT 60""").fetchall()
    deposits = db.execute("""SELECT d.*, a.name AS bank, (SELECT COUNT(*) FROM cashier_shifts s WHERE s.deposit_id = d.id) AS shifts
                             FROM bank_deposits d JOIN bank_accounts a ON a.id = d.bank_account_id ORDER BY d.id DESC LIMIT 60""").fetchall()
    to_deposit = db.execute("""SELECT s.*, u.full_name AS cashier_name FROM cashier_shifts s JOIN users u ON u.id = s.user_id
                               WHERE s.status = 'Received' AND s.deposit_id IS NULL ORDER BY s.closed_at""").fetchall()
    return render_template("finance/reconciliation.html", settlements=settlements, deposits=deposits, to_deposit=to_deposit,
                           banks=db.execute("SELECT * FROM bank_accounts WHERE active = 1 ORDER BY name").fetchall(),
                           today_iso=date.today().isoformat(), today_card=card_total(db, date.today().isoformat()))
