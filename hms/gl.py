"""Finance & General Ledger – core (GL1).

Chart of accounts (hospital starter chart with Arabic names; type Asset / Liability / Equity / Revenue / Expense;
parent; postable leaf accounts), cost centres (seeded from departments), fiscal periods (monthly; posting into a Closed
period is refused), journal vouchers (JV…, balanced debit / credit lines with account, cost centre and narration;
Draft → Posted by another user with `gl_journals:approve`; a posted voucher is never changed – it is reversed by a new
voucher), account ledger with running balance and the trial balance for a period. SOCPA-endorsed IFRS (IFRS for SMEs
for private entities); the chart keeps VAT output, input and settlement apart.
"""
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .db import audit, finite_float, get_db
from .errors import RuleError
from .modules import can, requires

bp = Blueprint("gl", __name__, url_prefix="/finance/ledger")

TYPES = ["Asset", "Liability", "Equity", "Revenue", "Expense"]
DEBIT_NORMAL = ("Asset", "Expense")
JOURNAL_STATUSES = ["Draft", "Posted", "Reversed", "Cancelled"]
CLOSE_CHECKS = ("Draft journals in the period", "Documents needing attention (ledger postings)",
                "Posting run after the end of the period", "Bank reconciled to a statement dated in or after the period")
# (code, English, Arabic, type, parent code, postable)
SEED_ACCOUNTS = [
    ("1000", "Assets", "الأصول", "Asset", None, 0),
    ("1100", "Cash and cash equivalents", "النقد وما في حكمه", "Asset", "1000", 0),
    ("1110", "Cash on hand – cashiers", "النقدية بالصندوق", "Asset", "1100", 1),
    ("1120", "Petty cash", "العهد النقدية", "Asset", "1100", 1),
    ("1130", "Card settlements in transit", "تسويات البطاقات تحت التحصيل", "Asset", "1100", 1),
    ("1150", "Bank – current account", "البنك – الحساب الجاري", "Asset", "1100", 1),
    ("1200", "Receivables", "الذمم المدينة", "Asset", "1000", 0),
    ("1210", "Patient receivables", "ذمم المرضى", "Asset", "1200", 1),
    ("1220", "Insurance receivables", "ذمم شركات التأمين", "Asset", "1200", 1),
    ("1230", "Corporate receivables", "ذمم الشركات", "Asset", "1200", 1),
    ("1250", "Employee loans and advances", "سلف وقروض الموظفين", "Asset", "1200", 1),
    ("1290", "Allowance for expected credit losses", "مخصص الخسائر الائتمانية المتوقعة", "Asset", "1200", 1),
    ("1300", "Inventory – medicines and supplies", "المخزون – الأدوية والمستلزمات", "Asset", "1000", 1),
    ("1400", "VAT input recoverable", "ضريبة القيمة المضافة – المدخلات", "Asset", "1000", 1),
    ("1500", "Property, plant and equipment", "الممتلكات والمعدات", "Asset", "1000", 1),
    ("1590", "Accumulated depreciation", "مجمع الإهلاك", "Asset", "1000", 1),
    ("2000", "Liabilities", "الخصوم", "Liability", None, 0),
    ("2100", "Supplier payables", "ذمم الموردين", "Liability", "2000", 1),
    ("2200", "VAT output payable", "ضريبة القيمة المضافة – المخرجات", "Liability", "2000", 1),
    ("2210", "VAT settlement with ZATCA", "تسوية ضريبة القيمة المضافة مع الهيئة", "Liability", "2000", 1),
    ("2300", "Patient advances and deposits", "دفعات المرضى المقدمة والودائع", "Liability", "2000", 1),
    ("2400", "Accrued salaries and GOSI", "الرواتب والتأمينات المستحقة", "Liability", "2000", 1),
    ("2500", "Zakat payable", "الزكاة المستحقة", "Liability", "2000", 1),
    ("2600", "End-of-service benefits", "مكافأة نهاية الخدمة", "Liability", "2000", 1),
    ("3000", "Equity", "حقوق الملكية", "Equity", None, 0),
    ("3100", "Share capital", "رأس المال", "Equity", "3000", 1),
    ("3200", "Statutory reserve", "الاحتياطي النظامي", "Equity", "3000", 1),
    ("3300", "Retained earnings", "الأرباح المبقاة", "Equity", "3000", 1),
    ("4000", "Revenue", "الإيرادات", "Revenue", None, 0),
    ("4100", "Outpatient consultation revenue", "إيرادات الكشف بالعيادات", "Revenue", "4000", 1),
    ("4200", "Inpatient revenue (rooms and nursing)", "إيرادات التنويم", "Revenue", "4000", 1),
    ("4300", "Laboratory and radiology revenue", "إيرادات المختبر والأشعة", "Revenue", "4000", 1),
    ("4400", "Procedures and surgery revenue", "إيرادات الإجراءات والعمليات", "Revenue", "4000", 1),
    ("4500", "Pharmacy revenue", "إيرادات الصيدلية", "Revenue", "4000", 1),
    ("4600", "Other medical services revenue", "إيرادات خدمات طبية أخرى", "Revenue", "4000", 1),
    ("4900", "Discounts allowed and write-offs", "الخصومات المسموح بها والشطب", "Revenue", "4000", 1),
    ("5000", "Expenses", "المصروفات", "Expense", None, 0),
    ("5100", "Cost of medicines and supplies", "تكلفة الأدوية والمستلزمات", "Expense", "5000", 1),
    ("5200", "Salaries and benefits", "الرواتب والمزايا", "Expense", "5000", 1),
    ("5300", "General and administrative expenses", "المصروفات العمومية والإدارية", "Expense", "5000", 1),
    ("5310", "Petty cash expenses", "مصروفات العهد النقدية", "Expense", "5000", 1),
    ("5320", "Bank charges and card fees", "رسوم بنكية ورسوم البطاقات", "Expense", "5000", 1),
    ("5110", "Stock adjustments and expiry", "تسويات المخزون والمنتهي", "Expense", "5000", 1),
    ("5400", "Depreciation", "الإهلاك", "Expense", "5000", 1),
    ("5500", "Expected credit losses", "الخسائر الائتمانية المتوقعة", "Expense", "5000", 1),
    ("5600", "Zakat", "الزكاة", "Expense", "5000", 1),
    ("5700", "Loss / (gain) on disposal of assets", "خسائر / (أرباح) استبعاد الأصول", "Expense", "5000", 1),
]


def seed_gl(db):
    """The starter chart (while empty), cost centres from departments (new ones each start), this year's periods."""
    if not db.execute("SELECT 1 FROM gl_accounts LIMIT 1").fetchone():
        ids = {}
        for code, en, ar, typ, parent, postable in SEED_ACCOUNTS:
            ids[code] = db.execute("""INSERT INTO gl_accounts (code, name, name_ar, type, parent_id, postable) VALUES (?, ?, ?, ?, ?, ?)""",
                                   (code, en, ar, typ, ids.get(parent), postable)).lastrowid
    else:  # accounts added to the starter chart later (GL3: 5110) when the code is still free
        for code, en, ar, typ, parent, postable in SEED_ACCOUNTS:
            db.execute("""INSERT OR IGNORE INTO gl_accounts (code, name, name_ar, type, parent_id, postable)
                          SELECT ?, ?, ?, ?, (SELECT id FROM gl_accounts WHERE code = ?), ?""", (code, en, ar, typ, parent, postable))
    for d in db.execute("SELECT id, name FROM departments WHERE id NOT IN (SELECT department_id FROM gl_cost_centres WHERE department_id IS NOT NULL)").fetchall():
        db.execute("INSERT OR IGNORE INTO gl_cost_centres (code, name, department_id) VALUES (?, ?, ?)", (f"CC{d['id']:03d}", d["name"], d["id"]))
    ensure_periods(db, date.today().year)
    ensure_periods(db, date.today().year + 1)  # December: an open period after a year-end close
    from .gl_post import seed_rules
    seed_rules(db)


def ensure_periods(db, year):
    for m in range(1, 13):
        db.execute("INSERT OR IGNORE INTO gl_periods (period, status) VALUES (?, 'Open')", (f"{year}-{m:02d}",))


def period_problem(db, day):
    """Why an entry can't be dated `day` (None when it can): its month must exist and be Open."""
    try:
        d = date.fromisoformat(day[:10])
    except (TypeError, ValueError):
        return "Enter the voucher date."
    ensure_periods(db, d.year)
    p = db.execute("SELECT status FROM gl_periods WHERE period = ?", (d.strftime("%Y-%m"),)).fetchone()
    if p["status"] != "Open":
        return f"The period {d.strftime('%Y-%m')} is closed: choose a date in an open period."
    return None


def _next(db):
    year = date.today().year
    last = db.execute("SELECT voucher_no FROM gl_journals WHERE voucher_no LIKE ? ORDER BY id DESC LIMIT 1", (f"JV{year}-%",)).fetchone()
    n = int(last["voucher_no"].rsplit("-", 1)[1]) + 1 if last else 1
    return f"JV{year}-{n:06d}"


def create_journal(db, day, narration, lines, source=None, source_id=None, post=False, user_id=None):
    """A balanced journal (lines: account_id, debit, credit, cost_centre_id, memo). Returns its id. Used by the screen and
    (GL2) the automatic postings – `post=True` posts it at once (system entries)."""
    prob = period_problem(db, day)
    if prob:
        raise RuleError(prob)
    clean = []
    for ln in lines:
        dr, cr = round(ln.get("debit") or 0, 2), round(ln.get("credit") or 0, 2)
        if dr < 0 or cr < 0 or (dr and cr):
            raise RuleError("Each line has either a debit or a credit, not both and not negative.")
        if not dr and not cr:
            continue
        acc = db.execute("SELECT * FROM gl_accounts WHERE id = ?", (ln.get("account_id"),)).fetchone()
        if acc is None or not acc["postable"] or not acc["active"]:
            raise RuleError("Choose an active posting account on every line (not a heading).")
        clean.append((acc["id"], dr, cr, ln.get("cost_centre_id"), (ln.get("memo") or "")[:200] or None))
    if len(clean) < 2:
        raise RuleError("A journal needs at least two lines.")
    tdr, tcr = round(sum(x[1] for x in clean), 2), round(sum(x[2] for x in clean), 2)
    if abs(tdr - tcr) > 0.004:
        raise RuleError(f"The journal doesn't balance: debits {tdr:.2f}, credits {tcr:.2f}.")
    uid = user_id or (g.user["id"] if g.get("user") else None)
    jid = db.execute("""INSERT INTO gl_journals (voucher_no, entry_date, narration, total, source, source_id, status, created_by,
                            posted_by, posted_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CASE WHEN ? THEN datetime('now', 'localtime') END)""",
                     (_next(db), day[:10], narration[:300], tdr, source, source_id, "Posted" if post else "Draft", uid,
                      uid if post else None, 1 if post else 0)).lastrowid
    db.executemany("""INSERT INTO gl_lines (journal_id, account_id, debit, credit, cost_centre_id, memo) VALUES (?, ?, ?, ?, ?, ?)""",
                   [(jid, *x) for x in clean])
    return jid


def balances(db, frm, to):
    """Per postable account: opening (before frm), period debits / credits, closing – posted entries only."""
    rows = db.execute("""SELECT a.id, a.code, a.name, a.name_ar, a.type,
                                COALESCE(SUM(CASE WHEN j.entry_date < ? THEN l.debit - l.credit END), 0) AS opening,
                                COALESCE(SUM(CASE WHEN j.entry_date BETWEEN ? AND ? THEN l.debit END), 0) AS dr,
                                COALESCE(SUM(CASE WHEN j.entry_date BETWEEN ? AND ? THEN l.credit END), 0) AS cr
                         FROM gl_accounts a LEFT JOIN gl_lines l ON l.account_id = a.id
                         LEFT JOIN gl_journals j ON j.id = l.journal_id AND j.status IN ('Posted', 'Reversed')
                         WHERE a.postable = 1 GROUP BY a.id ORDER BY a.code""", (frm, frm, to, frm, to)).fetchall()
    out_ = []
    for r in rows:
        closing = round(r["opening"] + r["dr"] - r["cr"], 2)
        out_.append({"a": r, "opening": round(r["opening"], 2), "dr": round(r["dr"], 2), "cr": round(r["cr"], 2), "closing": closing})
    return out_


@bp.route("/accounts", methods=("GET", "POST"))
@requires("gl_accounts", "view")
def accounts():
    db = get_db()
    if request.method == "POST":
        if not can("gl_accounts", "edit"):
            abort(403)
        f = request.form
        back = url_for("gl.accounts")
        if f.get("what") == "account":
            code, name = (f.get("code") or "").strip()[:20], (f.get("name") or "").strip()[:150]
            typ = f.get("type")
            parent = db.execute("SELECT * FROM gl_accounts WHERE id = ?", (f.get("parent_id", type=int),)).fetchone()
            if not code or not name or typ not in TYPES:
                raise RuleError("Enter the code, the name and the type.", back=back)
            if db.execute("SELECT 1 FROM gl_accounts WHERE code = ?", (code,)).fetchone():
                raise RuleError("An account with this code exists.", back=back)
            if parent is not None and parent["type"] != typ:
                raise RuleError("A sub-account has the same type as its parent.", back=back)
            db.execute("INSERT INTO gl_accounts (code, name, name_ar, type, parent_id, postable) VALUES (?, ?, ?, ?, ?, ?)",
                       (code, name, (f.get("name_ar") or "").strip()[:150] or None, typ, parent["id"] if parent else None,
                        0 if f.get("heading") else 1))
        elif f.get("what") == "toggle":
            a = db.execute("SELECT * FROM gl_accounts WHERE id = ?", (f.get("id", type=int),)).fetchone()
            if a is None:
                abort(404)
            if a["active"] and abs(db.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM gl_lines WHERE account_id = ?", (a["id"],)).fetchone()[0]) > 0.004:
                raise RuleError("An account with a balance can't be deactivated.", back=back)
            if a["active"] and db.execute("SELECT 1 FROM gl_posting_rules WHERE account_id = ?", (a["id"],)).fetchone():
                raise RuleError("A posting rule uses this account: point the rule to another account first.", back=back)
            db.execute("UPDATE gl_accounts SET active = 1 - active WHERE id = ?", (a["id"],))
        elif f.get("what") == "cost_centre":
            code, name = (f.get("code") or "").strip()[:20], (f.get("name") or "").strip()[:100]
            if not code or not name:
                raise RuleError("Enter the cost centre code and name.", back=back)
            db.execute("INSERT OR IGNORE INTO gl_cost_centres (code, name) VALUES (?, ?)", (code, name))
        else:
            abort(400)
        audit("update", "gl_accounts", None, f.get("what"))
        db.commit()
        flash("Saved.", "success")
        return redirect(back)
    return render_template("finance/gl_accounts.html", rows=db.execute("SELECT * FROM gl_accounts ORDER BY code").fetchall(),
                           centres=db.execute("SELECT * FROM gl_cost_centres ORDER BY code").fetchall(), types=TYPES)


@bp.route("/journals", methods=("GET", "POST"))
@requires("gl_journals", "view")
def journals():
    db = get_db()
    if request.method == "POST":
        if not can("gl_journals", "create"):
            abort(403)
        f = request.form
        back = url_for("gl.journals")
        narration = (f.get("narration") or "").strip()
        if not narration:
            raise RuleError("Enter the narration.", back=back)
        lines = []
        for i in range(1, 11):
            acc = f.get(f"account_{i}", type=int)
            if not acc:
                continue
            lines.append({"account_id": acc, "debit": f.get(f"debit_{i}", type=finite_float) or 0,
                          "credit": f.get(f"credit_{i}", type=finite_float) or 0, "cost_centre_id": f.get(f"cc_{i}", type=int) or None,
                          "memo": f.get(f"memo_{i}")})
        try:
            jid = create_journal(db, f.get("entry_date") or date.today().isoformat(), narration, lines)
        except RuleError as e:
            raise RuleError(str(e), back=back)
        audit("create", "gl_journal", jid)
        db.commit()
        flash("Journal saved as a draft: another user posts it.", "success")
        return redirect(url_for("gl.journal", jid=jid))
    status = request.args.get("status") or ""
    where, params = ("WHERE j.status = ?", [status]) if status in JOURNAL_STATUSES else ("", [])
    rows = db.execute(f"""SELECT j.*, u.full_name AS by_name FROM gl_journals j LEFT JOIN users u ON u.id = j.created_by {where}
                          ORDER BY j.id DESC LIMIT 300""", params).fetchall()
    return render_template("finance/gl_journals.html", rows=rows, status=status, statuses=JOURNAL_STATUSES,
                           accounts=db.execute("SELECT * FROM gl_accounts WHERE postable = 1 AND active = 1 ORDER BY code").fetchall(),
                           centres=db.execute("SELECT * FROM gl_cost_centres WHERE active = 1 ORDER BY code").fetchall(),
                           today_iso=date.today().isoformat())


def _journal(db, jid):
    j = db.execute("""SELECT j.*, u.full_name AS by_name, p.full_name AS posted_by_name FROM gl_journals j
                      LEFT JOIN users u ON u.id = j.created_by LEFT JOIN users p ON p.id = j.posted_by WHERE j.id = ?""", (jid,)).fetchone()
    if j is None:
        abort(404)
    return j


@bp.route("/journal/<int:jid>", methods=("GET", "POST"))
@requires("gl_journals", "view")
def journal(jid):
    db = get_db()
    j = _journal(db, jid)
    back = url_for("gl.journal", jid=jid)
    if request.method == "POST":
        what = request.form.get("what")
        if what == "post":
            if not can("gl_journals", "approve"):
                abort(403)
            if j["status"] != "Draft":
                raise RuleError("Only a draft journal can be posted.", back=back)
            if j["created_by"] == g.user["id"]:
                raise RuleError("Another user must post the journal you prepared.", back=back)
            prob = period_problem(db, j["entry_date"])
            if prob:
                raise RuleError(prob, back=back)
            db.execute("UPDATE gl_journals SET status = 'Posted', posted_by = ?, posted_at = datetime('now', 'localtime') WHERE id = ?",
                       (g.user["id"], jid))
            audit("post", "gl_journal", jid)
            flash("Journal posted.", "success")
        elif what == "cancel":
            if j["status"] != "Draft" or (j["created_by"] != g.user["id"] and not can("gl_journals", "approve")):
                raise RuleError("Only a draft journal can be cancelled, by its author or an approver.", back=back)
            db.execute("UPDATE gl_journals SET status = 'Cancelled' WHERE id = ?", (jid,))
            audit("cancel", "gl_journal", jid)
            flash("Draft journal cancelled.", "success")
        elif what == "reverse":
            if not can("gl_journals", "approve"):
                abort(403)
            if j["status"] != "Posted":
                raise RuleError("Only a posted journal can be reversed.", back=back)
            from .gl_post import SOURCES
            if j["source"] in SOURCES:
                raise RuleError("An automatic journal follows its document: correct the document and the next posting run posts the difference.", back=back)
            reason = (request.form.get("reason") or "").strip()[:200]
            if not reason:
                raise RuleError("Enter the reason for the reversal.", back=back)
            lines = [{"account_id": l["account_id"], "debit": l["credit"], "credit": l["debit"], "cost_centre_id": l["cost_centre_id"],
                      "memo": l["memo"]} for l in db.execute("SELECT * FROM gl_lines WHERE journal_id = ?", (jid,)).fetchall()]
            day = request.form.get("entry_date") or date.today().isoformat()
            try:
                rid = create_journal(db, day, f"Reversal of {j['voucher_no']}: {reason}", lines, source="reversal", source_id=jid, post=True)
            except RuleError as e:
                raise RuleError(str(e), back=back)
            db.execute("UPDATE gl_journals SET status = 'Reversed', reversed_by_id = ? WHERE id = ?", (rid, jid))
            audit("reverse", "gl_journal", jid, reason)
            flash("Journal reversed by a new posted voucher.", "success")
        else:
            abort(400)
        db.commit()
        return redirect(back)
    lines = db.execute("""SELECT l.*, a.code, a.name, c.code AS cc FROM gl_lines l JOIN gl_accounts a ON a.id = l.account_id
                          LEFT JOIN gl_cost_centres c ON c.id = l.cost_centre_id WHERE l.journal_id = ? ORDER BY l.id""", (jid,)).fetchall()
    from .gl_post import SOURCES
    return render_template("finance/gl_journal.html", j=j, lines=lines, today_iso=date.today().isoformat(), automatic=j["source"] in SOURCES)


@bp.route("/ledger/<int:aid>")
@requires("gl_reports", "view")
def ledger(aid):
    db = get_db()
    a = db.execute("SELECT * FROM gl_accounts WHERE id = ?", (aid,)).fetchone()
    if a is None:
        abort(404)
    frm = request.args.get("from") or date.today().replace(month=1, day=1).isoformat()
    to = request.args.get("to") or date.today().isoformat()
    opening = db.execute("""SELECT COALESCE(SUM(l.debit - l.credit), 0) FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id
                            WHERE l.account_id = ? AND j.status IN ('Posted', 'Reversed') AND j.entry_date < ?""", (aid, frm)).fetchone()[0]
    rows, run = [], round(opening, 2)
    for r in db.execute("""SELECT l.*, j.voucher_no, j.entry_date, j.narration, j.id AS jid FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id
                           WHERE l.account_id = ? AND j.status IN ('Posted', 'Reversed') AND j.entry_date BETWEEN ? AND ?
                           ORDER BY j.entry_date, j.id, l.id""", (aid, frm, to)).fetchall():
        run = round(run + r["debit"] - r["credit"], 2)
        rows.append({"r": r, "bal": run})
    return render_template("finance/gl_ledger.html", a=a, rows=rows, opening=round(opening, 2), frm=frm, to=to)


@bp.route("/trial-balance")
@requires("gl_reports", "view")
def trial_balance():
    db = get_db()
    frm = request.args.get("from") or date.today().replace(month=1, day=1).isoformat()
    to = request.args.get("to") or date.today().isoformat()
    rows = [x for x in balances(db, frm, to) if x["opening"] or x["dr"] or x["cr"]]
    tot = {k: round(sum(x[k] for x in rows), 2) for k in ("dr", "cr")}
    tot["debit_bal"] = round(sum(x["closing"] for x in rows if x["closing"] > 0), 2)
    tot["credit_bal"] = round(-sum(x["closing"] for x in rows if x["closing"] < 0), 2)
    return render_template("finance/gl_trial_balance.html", rows=rows, tot=tot, frm=frm, to=to)


@bp.route("/periods", methods=("GET", "POST"))
@requires("gl_journals", "view")
def periods():
    db = get_db()
    ensure_periods(db, date.today().year)
    if request.method == "POST":
        if not can("gl_journals", "approve"):
            abort(403)
        p = db.execute("SELECT * FROM gl_periods WHERE period = ?", (request.form.get("period") or "",)).fetchone()
        if p is None:
            abort(404)
        new = "Closed" if p["status"] == "Open" else "Open"
        if new == "Closed" and db.execute("SELECT 1 FROM gl_journals WHERE status = 'Draft' AND substr(entry_date, 1, 7) = ?", (p["period"],)).fetchone():
            raise RuleError("Post or cancel the period's draft journals before closing it.", back=url_for("gl.periods"))
        db.execute("UPDATE gl_periods SET status = ?, changed_by = ?, changed_at = datetime('now', 'localtime') WHERE period = ?",
                   (new, g.user["id"], p["period"]))
        audit("close" if new == "Closed" else "reopen", "gl_period", None, p["period"])
        db.commit()
        if new == "Closed":
            flash(f"Period {p['period']} closed.", "success")
        else:
            flash(f"Period {p['period']} reopened.", "success")
        return redirect(url_for("gl.periods"))
    db.commit()
    first_open = db.execute("SELECT period FROM gl_periods WHERE status = 'Open' AND period <= ? ORDER BY period LIMIT 1",
                            (date.today().strftime("%Y-%m"),)).fetchone()
    return render_template("finance/gl_periods.html", rows=db.execute("SELECT * FROM gl_periods ORDER BY period DESC LIMIT 36").fetchall(),
                           check_period=first_open["period"] if first_open else None,
                           checklist=close_checklist(db, first_open["period"]) if first_open else [])


@bp.route("/postings", methods=("GET", "POST"))
@requires("gl_journals", "view")
def postings():
    """GL2: posting rules (rule → account), Post pending documents, exceptions."""
    from .gl_post import SOURCES, sweep
    db = get_db()
    if request.method == "POST":
        if not can("gl_journals", "approve"):
            abort(403)
        f = request.form
        if f.get("what") == "rule":
            acc = db.execute("SELECT id FROM gl_accounts WHERE id = ? AND postable = 1 AND active = 1", (f.get("account_id", type=int),)).fetchone()
            key = f.get("rule_key") or ""
            if acc is None or not db.execute("SELECT 1 FROM gl_posting_rules WHERE rule_key = ?", (key,)).fetchone():
                raise RuleError("Choose an active posting account.", back=url_for("gl.postings"))
            db.execute("UPDATE gl_posting_rules SET account_id = ? WHERE rule_key = ?", (acc["id"], key))
            audit("update", "gl_posting_rule", None, key)
            flash("Posting rule saved: documents posted from now on use it.", "success")
        else:
            r = sweep(db, g.user["id"])
            flash(f"Posted {r['posted']} journals; {r['exceptions']} documents need attention.", "success")
        db.commit()
        return redirect(url_for("gl.postings"))
    rules = db.execute("""SELECT r.rule_key, r.account_id, a.code, a.name FROM gl_posting_rules r JOIN gl_accounts a ON a.id = r.account_id
                          ORDER BY r.rule_key""").fetchall()
    pending = {s: db.execute("SELECT COUNT(*) FROM gl_journals WHERE source = ?", (s,)).fetchone()[0] for s in SOURCES}
    return render_template("finance/gl_postings.html", rules=rules, counts=pending,
                           exceptions=db.execute("SELECT * FROM gl_exceptions ORDER BY id DESC LIMIT 200").fetchall(),
                           accounts=db.execute("SELECT * FROM gl_accounts WHERE postable = 1 AND active = 1 ORDER BY code").fetchall())


@bp.route("/bank-reconciliation", methods=("GET", "POST"))
@requires("gl_journals", "view")
def bank_rec():
    """GL3: tick the ledger lines of a bank account that appear on the statement; cleared balance vs statement balance."""
    db = get_db()
    banks = db.execute("""SELECT a.* FROM gl_accounts a JOIN gl_accounts p ON p.id = a.parent_id
                          WHERE a.postable = 1 AND a.active = 1 AND p.code = '1100' ORDER BY a.code""").fetchall()
    aid = request.values.get("account_id", type=int) or (next((b["id"] for b in banks if b["code"] == "1150"), None)
                                                          or (banks[0]["id"] if banks else None))
    acc = db.execute("SELECT * FROM gl_accounts WHERE id = ?", (aid,)).fetchone() if aid else None
    back = url_for("gl.bank_rec", account_id=aid)
    if request.method == "POST":
        if not can("gl_journals", "approve"):
            abort(403)
        if acc is None:
            abort(404)
        f = request.form
        day = (f.get("statement_date") or "")[:10]
        bal = f.get("statement_balance", type=finite_float)
        try:
            date.fromisoformat(day)
        except ValueError:
            raise RuleError("Enter the statement date and closing balance.", back=back)
        if bal is None:
            raise RuleError("Enter the statement date and closing balance.", back=back)
        ids = [int(x) for x in f.getlist("line_id") if x.isdigit()]
        if ids:
            marks = ",".join("?" * len(ids))
            db.execute(f"""UPDATE gl_lines SET reconciled_on = ? WHERE id IN ({marks}) AND account_id = ? AND reconciled_on IS NULL
                           AND journal_id IN (SELECT id FROM gl_journals WHERE status IN ('Posted', 'Reversed') AND entry_date <= ?)""",
                       (day, *ids, acc["id"], day))
        cleared = round(db.execute("SELECT COALESCE(SUM(debit - credit), 0) FROM gl_lines WHERE account_id = ? AND reconciled_on IS NOT NULL",
                                   (acc["id"],)).fetchone()[0], 2)
        diff = round(bal - cleared, 2)
        note = (f.get("note") or "").strip()[:300]
        if abs(diff) > 0.004 and not note:
            db.rollback()
            raise RuleError(f"The statement shows {bal:.2f} but the ticked lines come to {cleared:.2f}: tick the missing lines or explain the difference.", back=back)
        db.execute("""INSERT INTO gl_bank_recs (account_id, statement_date, statement_balance, cleared_balance, difference, note, created_by)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""", (acc["id"], day, round(bal, 2), cleared, diff, note or None, g.user["id"]))
        audit("bank_reconciliation", "gl_account", acc["id"], f"{day} {diff:.2f}")
        db.commit()
        flash("Bank reconciliation saved.", "success")
        return redirect(back)
    open_lines, book = [], 0.0
    if acc:
        open_lines = db.execute("""SELECT l.*, j.voucher_no, j.entry_date, j.narration FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id
                                   WHERE l.account_id = ? AND j.status IN ('Posted', 'Reversed') AND l.reconciled_on IS NULL
                                   ORDER BY j.entry_date, l.id LIMIT 500""", (acc["id"],)).fetchall()
        book = round(db.execute("""SELECT COALESCE(SUM(l.debit - l.credit), 0) FROM gl_lines l JOIN gl_journals j ON j.id = l.journal_id
                                   WHERE l.account_id = ? AND j.status IN ('Posted', 'Reversed')""", (acc["id"],)).fetchone()[0], 2)
    recs = db.execute("""SELECT r.*, u.full_name AS by_name FROM gl_bank_recs r LEFT JOIN users u ON u.id = r.created_by
                         WHERE r.account_id = ? ORDER BY r.id DESC LIMIT 24""", (aid or 0,)).fetchall()
    return render_template("finance/gl_bank_rec.html", banks=banks, acc=acc, lines=open_lines, book=book, recs=recs,
                           today_iso=date.today().isoformat())


def close_checklist(db, period):
    """What to look at before closing a month (information; only draft journals block the close)."""
    from .gl_post import SOURCES
    last_sweep = db.execute(f"""SELECT MAX(posted_at) FROM gl_journals WHERE source IN ({",".join("?" * len(SOURCES))})""",
                            SOURCES).fetchone()[0]
    return [
        (CLOSE_CHECKS[0], db.execute("SELECT COUNT(*) FROM gl_journals WHERE status = 'Draft' AND substr(entry_date, 1, 7) = ?",
                                                    (period,)).fetchone()[0] == 0),
        (CLOSE_CHECKS[1], db.execute("SELECT COUNT(*) FROM gl_exceptions").fetchone()[0] == 0),
        (CLOSE_CHECKS[2], bool(last_sweep) and last_sweep[:7] > period),
        (CLOSE_CHECKS[3],
         db.execute("SELECT 1 FROM gl_bank_recs WHERE substr(statement_date, 1, 7) >= ?", (period,)).fetchone() is not None),
    ]
