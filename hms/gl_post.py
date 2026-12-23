"""Automatic ledger postings (GL2) – a sweep, never a hook in billing.

Each source document has a *target* entry (account → net debit) worked out from its current state. The sweep posts
the difference between the target and what is already posted for that document (its earlier automatic journals), so
running it again posts nothing, a changed bill posts only the change and a cancelled bill posts its reversal. Only
documents whose fingerprint changed since the last sweep are looked at (`gl_doc_state`). A document dated in a closed
period posts to the first open period after it (narration names the original date); a document that can't be mapped
(unknown payment mode, missing rule) is left unposted and listed as an exception – billing and cashiers are never
blocked. Runs from Finance → Posting rules (*Post pending documents*) and as the worker job `gl_post`.

Targets (VAT-inclusive prices, VAT from the e-invoice rules when e-invoicing is on):
- bill: Dr receivable by payer (patient share / insurer / company) = net; Cr revenue by line kind (gross, VAT out);
  Dr discounts (contra revenue) for the discount; Cr VAT output.
- payment: Dr cash account of the mode (Advance → patient advances liability); Cr receivable of the payer.
- patient advance: Dr cash account of the mode; Cr patient advances liability.
- bank deposit: Dr bank; Cr cash on hand.  card settlement: Dr bank + Dr card fees; Cr card settlements in transit.
- petty fund set-up: Dr petty cash; Cr bank.  replenishment paid: Dr petty cash expenses + VAT input; Cr cash of mode.
- supplier invoice (approved): Dr inventory (net of tax) + Dr VAT input; Cr supplier payables.
- supplier payment: Dr supplier payables; Cr cash account of the mode.
- stock day (GL3): stock leaving the stores that day at cost excl. purchase VAT (owned batches; GRN / returns /
  transfers left out): Dr cost of goods (used), stock adjustments, opening balance (stock entries); Cr inventory.
  Consignment invoices debit cost of goods (the stock was used); petty cash top-ups come from the bank.
"""
from datetime import date

from .db import audit
from .gl import create_journal, ensure_periods

# rule key → default account code (Finance → Posting rules can change the account)
DEFAULT_RULES = {
    "rev:consultation": "4100", "rev:bed": "4200", "rev:diagnostics": "4300", "rev:procedures": "4400",
    "rev:surgery": "4400", "rev:medicine": "4500", "rev:other": "4600", "discount": "4900", "vat_output": "2200",
    "vat_input": "1400", "ar:Patient": "1210", "ar:Insurer": "1220", "ar:Company": "1230",
    "pay:Cash": "1110", "pay:Card": "1130", "pay:UPI": "1150", "pay:Bank transfer": "1150", "pay:Cheque": "1150",
    "pay:Insurance / corporate credit": "1220", "pay:Advance": "2300", "advances": "2300", "bank": "1150",
    "cash_on_hand": "1110", "card_transit": "1130", "card_fees": "5320", "petty_cash": "1120",
    "petty_expense": "5310", "inventory": "1300", "payables": "2100",
    "cogs": "5100", "stock_adjust": "5110", "stock_opening": "3300", "petty_replenish": "1150",
    "salaries": "5200", "gosi_expense": "5200", "accrued_salaries": "2400", "employee_loans": "1250", "payroll_bank": "1150",
    "end_of_service": "5200", "eos_liability": "2600",
    "depreciation": "5400", "accum_depreciation": "1590", "fixed_assets": "1500", "asset_disposal": "5700",  # BIT-6
}
SOURCES = ["bill", "payment", "advance", "deposit", "card_settlement", "petty_fund", "petty_claim", "supplier_invoice",
           "supplier_payment", "stock_day", "payroll", "payroll_paid", "hr_loan", "settlement",
           "asset_depreciation", "asset_disposal", "eos_provision"]
# stock movements that are not consumption: valued through the supplier invoice (GRN, returns) or moving inside stores
STOCK_SKIP = ("GRN", "Purchase return", "Transfer out", "Transfer in")
# cost of a movement excluding the purchase VAT (input VAT is posted from the supplier invoice); + = stock leaves
STOCK_VALUE = """-m.qty * b.cost_rate / (1 + COALESCE((SELECT g.tax_rate FROM grn_lines g WHERE g.batch_id = b.id LIMIT 1), 0) / 100.0)"""


def seed_rules(db):
    for key, code in DEFAULT_RULES.items():
        db.execute("""INSERT OR IGNORE INTO gl_posting_rules (rule_key, account_id)
                      SELECT ?, id FROM gl_accounts WHERE code = ?""", (key, code))


def _rules(db):
    return {r["rule_key"]: r["account_id"] for r in db.execute("SELECT rule_key, account_id FROM gl_posting_rules")}


class Unmapped(Exception):
    pass


def _acc(rules, key):
    if not rules.get(key):
        raise Unmapped(f"No posting rule for {key}.")
    return rules[key]


def _add(t, acc, amount):
    t[acc] = round(t.get(acc, 0.0) + amount, 2)


def _rev_key(db, it):
    s = it["service"] or ""
    if s in ("consultation", "bed", "surgery"):
        return f"rev:{s}"
    if s == "medicine" or it["medication_id"] or it["item_id"]:
        return "rev:medicine"
    if it["order_id"]:
        cat = db.execute("""SELECT c.name FROM service_orders o JOIN services v ON v.id = o.service_id
                            LEFT JOIN service_categories c ON c.id = v.category_id WHERE o.id = ?""", (it["order_id"],)).fetchone()
        name = (cat["name"] if cat else "") or ""
        if any(k in name for k in ("Lab", "Radiology", "Cardiology", "Imaging")):
            return "rev:diagnostics"
        if any(k in name for k in ("Procedure", "Surgery", "Dental")):
            return "rev:procedures"
    return "rev:other"


def _bill_target(db, rules, b):
    t = {}
    if b["status"] == "Cancelled" or not b["gross"]:
        return t
    from . import einvoice
    st = einvoice.settings(db)
    rate = float(st.get("vat_rate") or 15) if st.get("enabled") else 0.0
    patient = db.execute("SELECT * FROM patients WHERE id = ?", (b["patient_id"],)).fetchone()
    citizen = einvoice.citizen_id(db, patient) if rate else None
    items = db.execute("""SELECT bi.*, d.item_type FROM bill_items bi LEFT JOIN drug_items d ON d.id = bi.item_id
                          WHERE bi.bill_id = ?""", (b["id"],)).fetchall()
    ratio = (b["net"] / b["gross"]) if b["gross"] else 1
    vat_total = 0.0
    for it in items:
        inc = it["amount"] or 0
        pct = einvoice.line_category(dict(it), citizen, rate)[1] if rate else 0.0
        _add(t, _acc(rules, _rev_key(db, it)), -inc / (1 + pct / 100))
        disc = inc * (1 - ratio) / (1 + pct / 100)
        if abs(disc) > 0.0001:
            _add(t, _acc(rules, "discount"), disc)
        vat_total += inc * ratio - inc * ratio / (1 + pct / 100)
    if abs(vat_total) > 0.004:
        _add(t, _acc(rules, "vat_output"), -vat_total)
    net = round(b["net"], 2)
    if b["payer_type"] == "Insurance":
        share = round(min(b["patient_share"] or 0, net), 2)
        _add(t, _acc(rules, "ar:Patient"), share)
        _add(t, _acc(rules, "ar:Insurer"), net - share)
    elif b["payer_type"] == "Corporate":
        _add(t, _acc(rules, "ar:Company"), net)
    else:
        _add(t, _acc(rules, "ar:Patient"), net)
    diff = round(sum(t.values()), 2)  # rounding: onto the largest revenue line
    if abs(diff) > 0.004:
        credits = [a for a, v in t.items() if v < 0]
        _add(t, min(credits, key=lambda a: t[a]) if credits else _acc(rules, "ar:Patient"), -diff)
    return {a: v for a, v in t.items() if abs(v) > 0.004}


def _two(rules, dr_key, cr_key, amount):
    t = {}
    if abs(amount) > 0.004:
        _add(t, _acc(rules, dr_key), amount)
        _add(t, _acc(rules, cr_key), -amount)
    return t


# source → (fingerprint SQL with id, fp, day, label; target function)
def _docs(db):
    return {
        "bill": ("""SELECT id, status || '|' || gross || '|' || discount || '|' || net || '|' || payer_type || '|' || patient_share
                           || '|' || (SELECT COUNT(*) || ':' || COALESCE(SUM(amount), 0) FROM bill_items WHERE bill_id = bills.id) AS fp,
                           date(bill_at) AS day, bill_no AS label FROM bills""",
                 lambda r, rules: _bill_target(db, rules, db.execute("SELECT * FROM bills WHERE id = ?", (r["id"],)).fetchone())),
        "payment": ("""SELECT p.id, p.amount || '|' || p.mode || '|' || p.payer AS fp, date(p.paid_at) AS day,
                              COALESCE(p.receipt_no, b.bill_no) AS label, p.mode, p.payer, p.amount
                       FROM payments p JOIN bills b ON b.id = p.bill_id""",
                    lambda r, rules: _two(rules, f"pay:{r['mode']}", f"ar:{r['payer']}", r["amount"])),
        "advance": ("""SELECT id, status || '|' || amount || '|' || mode AS fp, date(created_at) AS day, adv_no AS label, status, mode, amount
                       FROM patient_advances""",
                    lambda r, rules: _two(rules, f"pay:{r['mode']}", "advances", r["amount"]) if r["status"] == "Done" else {}),
        "deposit": ("SELECT id, amount AS fp, deposited_on AS day, deposit_no AS label, amount FROM bank_deposits",
                    lambda r, rules: _two(rules, "bank", "cash_on_hand", r["amount"])),
        "card_settlement": ("""SELECT id, settled_amount || '|' || fee AS fp, settle_day AS day, terminal AS label, settled_amount, fee
                               FROM card_settlements""",
                            lambda r, rules: _merge(_two(rules, "bank", "card_transit", r["settled_amount"]),
                                                    _two(rules, "card_fees", "card_transit", r["fee"] or 0))),
        "petty_fund": ("SELECT id, imprest AS fp, date(created_at) AS day, name AS label, imprest FROM petty_funds",
                       lambda r, rules: _two(rules, "petty_cash", "bank", r["imprest"])),
        "petty_claim": ("""SELECT c.id, c.status || '|' || c.amount || '|' || COALESCE(c.mode, '') AS fp, date(COALESCE(c.paid_at, c.created_at)) AS day,
                                  c.claim_no AS label, c.status, c.mode,
                                  (SELECT COALESCE(SUM(vat), 0) FROM petty_vouchers v WHERE v.replenishment_id = c.id) AS vat, c.amount
                           FROM petty_replenishments c""",
                        lambda r, rules: _petty_claim(rules, r)),
        "supplier_invoice": ("""SELECT s.id, s.status || '|' || s.payable || '|' || s.consignment AS fp, s.invoice_date AS day, s.doc_no AS label,
                                       s.status, s.payable, s.consignment,
                                       (SELECT COALESCE(SUM(l.tax_amount), 0) FROM grn_lines l JOIN grns g ON g.id = l.grn_id WHERE g.invoice_id = s.id)
                                     - (SELECT COALESCE(SUM(tax), 0) FROM purchase_returns pr WHERE pr.invoice_id = s.id) AS tax
                                FROM supplier_invoices s""",
                             lambda r, rules: _supplier_invoice(rules, r)),
        "supplier_payment": ("""SELECT id, amount || '|' || mode AS fp, paid_on AS day, pay_no AS label, amount, mode FROM supplier_payments""",
                             lambda r, rules: _two(rules, "payables", f"pay:{r['mode']}", r["amount"])),
        "stock_day": (f"""SELECT CAST(replace(date(m.at), '-', '') AS INTEGER) AS id, date(m.at) AS day, date(m.at) AS label,
                                 COUNT(*) || '|' || ROUND(SUM({STOCK_VALUE}), 2) AS fp,
                                 ROUND(SUM(CASE WHEN m.kind = 'Stock entry' THEN {STOCK_VALUE} ELSE 0 END), 2) AS opening,
                                 ROUND(SUM(CASE WHEN m.kind = 'Adjustment' THEN {STOCK_VALUE} ELSE 0 END), 2) AS adjust,
                                 ROUND(SUM(CASE WHEN m.kind NOT IN ('Stock entry', 'Adjustment') THEN {STOCK_VALUE} ELSE 0 END), 2) AS used
                          FROM stock_moves m JOIN stock_batches b ON b.id = m.batch_id
                          WHERE b.consignment = 0 AND m.kind NOT IN ({",".join("'" + k + "'" for k in STOCK_SKIP)})
                          GROUP BY date(m.at)""",
                      lambda r, rules: _stock_day(rules, r)),
        "payroll": ("""SELECT r.id, r.status || '|' || r.gross || '|' || r.net || '|' || r.gosi_employer AS fp, date(r.period || '-01', '+1 month', '-1 day') AS day,
                              r.period AS label, r.status,
                              (SELECT COALESCE(SUM(gross), 0) FROM hr_payslips WHERE run_id = r.id) AS gross,
                              (SELECT COALESCE(SUM(net), 0) FROM hr_payslips WHERE run_id = r.id) AS net,
                              (SELECT COALESCE(SUM(gosi_employee), 0) FROM hr_payslips WHERE run_id = r.id) AS ge,
                              (SELECT COALESCE(SUM(gosi_employer), 0) FROM hr_payslips WHERE run_id = r.id) AS gr,
                              (SELECT COALESCE(SUM(loan_deduction), 0) FROM hr_payslips WHERE run_id = r.id) AS loans,
                              (SELECT COALESCE(SUM(unpaid_deduction + sick_deduction + other_deductions), 0) FROM hr_payslips WHERE run_id = r.id) AS cut
                       FROM hr_payroll_runs r""",
                    lambda r, rules: _payroll(rules, r)),
        "payroll_paid": ("""SELECT id, status || '|' || net AS fp, COALESCE(paid_on, date('now', 'localtime')) AS day, period AS label, status, net
                            FROM hr_payroll_runs""",
                         lambda r, rules: _two(rules, "accrued_salaries", "payroll_bank", r["net"]) if r["status"] == "Paid" else {}),
        "settlement": ("""SELECT s.id, s.status || '|' || s.net AS fp, COALESCE(s.paid_on, date('now', 'localtime')) AS day, 'settlement ' || s.id AS label,
                                 s.status, s.salary + s.leave AS pay, s.award, s.loans, s.other_deductions AS other, s.net,
                                 EXISTS (SELECT 1 FROM hr_eos_provisions v WHERE v.status = 'Approved'
                                         AND v.period < substr(COALESCE(s.paid_on, date('now', 'localtime')), 1, 7)) AS provisioned
                          FROM hr_settlements s""",
                       lambda r, rules: _settlement(rules, r)),
        "hr_loan": ("""SELECT id, status || '|' || amount AS fp, COALESCE(disbursed_on, date(created_at)) AS day, 'loan ' || id AS label, status, amount
                       FROM hr_loans""",
                    lambda r, rules: _two(rules, "employee_loans", "payroll_bank", r["amount"]) if r["status"] in ("Disbursed", "Settled") else {}),
        # BIT-6: a monthly depreciation run; a disposed capitalised asset leaves the books (cost, accumulated
        # depreciation, proceeds, and the gain / loss on the asset_disposal rule)
        "asset_depreciation": ("""SELECT id, total_amount AS fp, date(period || '-01', '+1 month', '-1 day') AS day, 'depreciation ' || period AS label,
                                         total_amount FROM asset_depreciation_runs""",
                               lambda r, rules: _two(rules, "depreciation", "accum_depreciation", r["total_amount"])),
        "eos_provision": ("""SELECT id, status || '|' || expense AS fp, date(period || '-01', '+1 month', '-1 day') AS day,
                                    'end-of-service provision ' || period AS label, status, expense FROM hr_eos_provisions""",
                          lambda r, rules: _two(rules, "end_of_service", "eos_liability", r["expense"]) if r["status"] == "Approved" and r["expense"] else {}),
        "asset_disposal": ("""SELECT d.id, d.status || '|' || COALESCE(d.disposal_value, 0) AS fp, COALESCE(d.disposal_date, date('now', 'localtime')) AS day,
                                     'disposal ' || a.asset_tag AS label, d.status, COALESCE(d.disposal_value, 0) AS value, a.capitalised,
                                     COALESCE(a.cost, 0) AS cost,
                                     (SELECT COALESCE(SUM(amount), 0) FROM asset_depreciation_lines l WHERE l.asset_id = a.id) AS accumulated
                              FROM asset_disposals d JOIN assets a ON a.id = d.asset_id""",
                           lambda r, rules: _asset_disposal(rules, r)),
    }


def _asset_disposal(rules, r):
    if r["status"] != "Disposed" or not r["capitalised"] or r["cost"] <= 0:
        return {}
    t = {}
    _add(t, _acc(rules, "accum_depreciation"), r["accumulated"])
    if r["value"]:
        _add(t, _acc(rules, "bank"), r["value"])
    _add(t, _acc(rules, "fixed_assets"), -r["cost"])
    _add(t, _acc(rules, "asset_disposal"), r["cost"] - r["accumulated"] - r["value"])   # + = loss, − = gain
    return {k: v for k, v in t.items() if abs(v) > 0.004}


def _merge(a, b):
    t = dict(a)
    for k, v in b.items():
        _add(t, k, v)
    return {k: v for k, v in t.items() if abs(v) > 0.004}


def _stock_day(rules, r):
    """A day's stock leaving the stores at cost: used → cost of goods, adjustments → stock adjustments, stock entries
    (opening stock typed in) → opening balance; the inventory account takes the total."""
    t = {}
    for key, v in (("cogs", r["used"]), ("stock_adjust", r["adjust"]), ("stock_opening", r["opening"])):
        if abs(v or 0) > 0.004:
            _add(t, _acc(rules, key), v)
            _add(t, _acc(rules, "inventory"), -v)
    return {a: v for a, v in t.items() if abs(v) > 0.004}


def _payroll(rules, r):
    """An approved payroll: salaries expense (gross less unpaid / sick leave and other deductions) + employer GOSI;
    accrued salaries take net pay and both GOSI shares (left there as GOSI payable once the net is paid); loan
    instalments go back to employee loans."""
    if r["status"] not in ("Approved", "Paid"):
        return {}
    t = {}
    _add(t, _acc(rules, "salaries"), r["gross"] - r["cut"])
    if r["gr"]:
        _add(t, _acc(rules, "gosi_expense"), r["gr"])
    if r["loans"]:
        _add(t, _acc(rules, "employee_loans"), -r["loans"])
    _add(t, _acc(rules, "accrued_salaries"), -(r["net"] + r["ge"] + r["gr"]))
    return {a: v for a, v in t.items() if abs(v) > 0.004}


def _settlement(rules, r):
    """A paid final settlement: salary + leave encashment and the end-of-service award as expense; loans recovered;
    other deductions back to accrued salaries; net from the bank."""
    if r["status"] != "Paid":
        return {}
    t = {}
    if r["pay"]:
        _add(t, _acc(rules, "salaries"), r["pay"])
    if r["award"]:  # from the provision once monthly provisions are booked, else straight to expense
        _add(t, _acc(rules, "eos_liability" if r["provisioned"] else "end_of_service"), r["award"])
    if r["loans"]:
        _add(t, _acc(rules, "employee_loans"), -r["loans"])
    if r["other"]:
        _add(t, _acc(rules, "accrued_salaries"), -r["other"])
    _add(t, _acc(rules, "payroll_bank"), -r["net"])
    return {a: v for a, v in t.items() if abs(v) > 0.004}


def _petty_claim(rules, r):
    if r["status"] != "Paid":
        return {}
    t = {}
    vat = round(r["vat"] or 0, 2)
    _add(t, _acc(rules, "petty_expense"), r["amount"] - vat)
    if vat:
        _add(t, _acc(rules, "vat_input"), vat)
    _add(t, _acc(rules, "petty_replenish"), -r["amount"])  # the top-up comes from the bank
    return t


def _supplier_invoice(rules, r):
    if r["status"] not in ("Approved", "Partly paid", "Paid") or not r["payable"]:
        return {}
    tax = round(max(min(r["tax"] or 0, r["payable"]), 0), 2)
    t = {}
    _add(t, _acc(rules, "cogs" if r["consignment"] else "inventory"), r["payable"] - tax)  # consignment stock is already used
    if tax:
        _add(t, _acc(rules, "vat_input"), tax)
    _add(t, _acc(rules, "payables"), -r["payable"])
    return t


def _posted(db, source, sid):
    return {r["account_id"]: round(r["bal"], 2) for r in db.execute(
        """SELECT l.account_id, SUM(l.debit - l.credit) AS bal FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id
           WHERE j.source = ? AND j.source_id = ? AND j.status IN ('Posted', 'Reversed') GROUP BY l.account_id""", (source, sid))}


def _posting_day(db, day):
    """The document's day if its period is open, else the first open period after it (None if there is none)."""
    d = (day or date.today().isoformat())[:10]
    for y in {int(d[:4]), int(d[:4]) + 1, date.today().year, date.today().year + 1}:
        ensure_periods(db, y)
    st = db.execute("SELECT status FROM gl_periods WHERE period = ?", (d[:7],)).fetchone()
    if st and st["status"] == "Open":
        return d, False
    p = db.execute("SELECT period FROM gl_periods WHERE status = 'Open' AND period > ? ORDER BY period LIMIT 1", (d[:7],)).fetchone()
    return (f"{p['period']}-01", True) if p else (None, True)


def sweep(db, user_id=None, sources=None):
    """Post what changed. Returns {"posted": n, "exceptions": n}."""
    rules = _rules(db)
    posted = exceptions = 0
    for source, (sql, target_of) in _docs(db).items():
        if sources and source not in sources:
            continue
        state = {r["source_id"]: r["fingerprint"] for r in db.execute("SELECT source_id, fingerprint FROM gl_doc_state WHERE source = ?", (source,))}
        for r in db.execute(sql).fetchall():
            fp = str(r["fp"])
            if state.get(r["id"]) == fp:
                continue
            db.execute("DELETE FROM gl_exceptions WHERE source = ? AND source_id = ?", (source, r["id"]))
            db.execute("SAVEPOINT gl_doc")
            try:
                n = _post_one(db, rules, source, r, fp, target_of, user_id)
                db.execute("RELEASE gl_doc")
                posted += n
            except Exception as e:  # never stop the sweep: the document waits on the exceptions list
                db.execute("ROLLBACK TO gl_doc")
                db.execute("RELEASE gl_doc")
                db.execute("INSERT INTO gl_exceptions (source, source_id, label, problem) VALUES (?, ?, ?, ?)",
                           (source, r["id"], str(r["label"] or ""), str(e) or type(e).__name__))
                db.execute("DELETE FROM gl_doc_state WHERE source = ? AND source_id = ?", (source, r["id"]))  # look again next time
                exceptions += 1
    if posted or exceptions:
        audit("gl_sweep", "gl_journals", None, f"{posted} posted, {exceptions} exceptions")
    return {"posted": posted, "exceptions": exceptions}


def _post_one(db, rules, source, r, fp, target_of, user_id):
    """Post the document's difference (0 or 1 journal) and remember its fingerprint; raises to the sweep."""
    posted = 0
    target = target_of(r, rules)
    done = _posted(db, source, r["id"])
    delta = {a: round(target.get(a, 0) - done.get(a, 0), 2) for a in set(target) | set(done)}
    lines = [{"account_id": a, "debit": v if v > 0 else 0, "credit": -v if v < 0 else 0} for a, v in delta.items() if abs(v) > 0.004]
    if lines:
        first = not done
        day, moved = _posting_day(db, r["day"] if first else date.today().isoformat())
        if day is None:
            raise Unmapped("No open period to post into.")
        what = source.replace("_", " ")
        narration = f"{what} {r['label']}" + ("" if first else " – change") + (f" (dated {r['day']})" if moved else "")
        create_journal(db, day, narration, lines, source=source, source_id=r["id"], post=True, user_id=user_id)
        posted += 1
    db.execute("""INSERT INTO gl_doc_state (source, source_id, fingerprint) VALUES (?, ?, ?)
                  ON CONFLICT (source, source_id) DO UPDATE SET fingerprint = excluded.fingerprint""", (source, r["id"], fp))
    return posted


def job(db):
    """Worker job `gl_post`."""
    r = sweep(db)
    db.commit()
    return f"{r['posted']} posted, {r['exceptions']} exceptions"
