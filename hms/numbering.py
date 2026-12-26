"""Master → Number Series: how every document number looks (prefix, date, digits, restart) and which comes next.

One engine makes all numbers. Each series has one row in `number_series`; taking a number updates that row inside the caller's
transaction, so a save that fails uses up no number, and on PostgreSQL two saves wait for each other only within one series.
A change applies to new numbers only: numbers already given never change. Not here, because a standard fixes them: the blood
donation number (ISBT 128, `blood_bank.next_din`) and the invoice counter / hash of ZATCA (`einvoices.icv`)."""
import re
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for

from .db import audit, get_db
from .facility_map import owned
from .modules import group_editor, require, requires
from .sites import everywhere

bp = Blueprint("numbering", __name__, url_prefix="/master/number-series")

DATE_PARTS = {"": "No date", "YY": "Year, 2 digits", "YYYY": "Year, 4 digits", "YYMM": "Year and month, 4 digits",
              "YYYYMM": "Year and month, 6 digits"}
RESETS = {"Never": "Never (keeps counting)", "Yearly": "Every year", "Monthly": "Every month"}
OVERFLOW = {"Longer": "A longer number (100000)", "Letter": "A letter in front (A00001, then B00001)"}
SEPARATORS = {"": "None", "-": "-", "/": "/"}
STRFTIME = {"": "", "YY": "%y", "YYYY": "%Y", "YYMM": "%y%m", "YYYYMM": "%Y%m"}
MAX_LENGTH = 20          # fits the bar codes on wristbands and labels
NEW_MRN = ("", "", "", 8, "Never", 10000001)  # a new hospital: digits only, one number for life, no leading zeros
TAX = ("tax_invoice", "credit_note")

# key, name, table, column, prefix[, separator, digits] – by area
AREAS = {
    "Patients and visits": [
        ("mrn", "Medical record number (MRN)", "patients", "mrn", "MRN", "", 5),
        ("visit_op", "Outpatient visit", "encounters", "encounter_no", "OP"),
        ("visit_er", "Emergency visit", "encounters", "encounter_no", "ER"),
        ("visit_ip", "Inpatient admission (IP number)", "encounters", "encounter_no", "IP"),
        ("referral", "Appointment referral", "appointment_referrals", "referral_no", "REF"),
        ("order", "Service order", "service_orders", "order_no", "ORD"),
        ("telemedicine", "Telemedicine session", "tm_sessions", "session_no", "TM"),
        ("rpm", "Remote monitoring enrolment", "tm_rpm_enrolments", "enrol_no", "RPM"),
        ("home_episode", "Home healthcare episode", "hc_enrolments", "episode_no", "HHC"),
        ("home_visit", "Home visit", "hc_visits", "visit_no", "HCV"),
        ("home_delivery", "Home delivery", "hc_deliveries", "delivery_no", "HCD"),
        ("rehab", "Rehabilitation referral", "rehab_referrals", "referral_no", "RH"),
        ("nafath", "Nafath request", "nafath_requests", "request_no", "NAF"),
    ],
    "Billing and insurance": [
        ("bill", "Invoice (consultation and services)", "bills", "bill_no", "INV"),
        ("bill_pharmacy", "Pharmacy invoice", "bills", "bill_no", "PHM"),
        ("bill_ip", "Inpatient bill", "bills", "bill_no", "IPB"),
        ("bill_ivf", "IVF invoice", "bills", "bill_no", "IVB"),
        ("bill_dialysis", "Dialysis invoice", "bills", "bill_no", "DLB"),
        ("bill_ambulance", "Ambulance invoice", "bills", "bill_no", "AMB"),
        ("tax_invoice", "Tax invoice (ZATCA)", "einvoices", "number", "TIN"),
        ("credit_note", "Tax credit note (ZATCA)", "einvoices", "number", "CRN"),
        ("receipt", "Receipt", "payments", "receipt_no", "RCT", "-", 6),
        ("refund", "Refund voucher", "payments", "receipt_no", "RFV", "-", 6),
        ("advance", "Patient advance", "patient_advances", "adv_no", "ADV", "-", 6),
        ("payment_link", "Payment link", "payment_links", "link_no", "PL"),
        ("statement", "Corporate statement", "corporate_statements", "statement_no", "CST", "-", 5),
        ("eligibility", "Eligibility check", "insurance_eligibilities", "eligibility_no", "ELG"),
        ("preauth", "Pre-authorisation", "insurance_preauths", "preauth_no", "PA"),
        ("claim", "Insurance claim", "insurance_claims", "claim_no", "CLM"),
        ("nphies", "NPHIES message", "nphies_messages", "message_no", "NPH"),
    ],
    "Finance and human resources": [
        ("journal", "Journal voucher", "gl_journals", "voucher_no", "JV", "-", 6),
        ("deposit", "Bank deposit", "bank_deposits", "deposit_no", "DEP", "-", 5),
        ("petty_voucher", "Petty cash voucher", "petty_vouchers", "voucher_no", "PCV", "-", 5),
        ("petty_claim", "Petty cash replenishment", "petty_replenishments", "claim_no", "PCR", "-", 5),
        ("requisition", "Staff requisition", "hr_requisitions", "req_no", "REQ", "-", 4),
    ],
    "Laboratory, imaging and blood bank": [
        ("sample", "Laboratory sample", "lab_samples", "sample_no", "SMP"),
        ("accession", "Imaging accession", "service_orders", "accession_no", "ACC"),
        ("micro", "Microbiology case", "micro_cases", "case_no", "MB"),
        ("histology", "Histopathology case", "path_cases", "case_no", "S"),
        ("cytology", "Cytology case", "path_cases", "case_no", "C"),
        ("bb_donor", "Blood donor", "bb_donors", "donor_no", "BBD"),
        ("bb_donation", "Donation visit", "bb_donations", "donation_no", "DON"),
        ("bb_request", "Blood request", "bb_requests", "request_no", "BRQ"),
        ("bb_sample", "Patient blood sample", "bb_patient_samples", "sample_no", "BBS"),
        ("bb_issue", "Blood issue", "bb_issues", "issue_no", "BIS"),
    ],
    "Clinical departments": [
        ("ot_request", "Surgery request", "ot_requests", "request_no", "SRQ"),
        ("dialysis_order", "Dialysis order", "dialysis_orders", "order_no", "DO"),
        ("dialysis_session", "Dialysis session", "dialysis_sessions", "session_no", "HD"),
        ("diet_tray", "Meal tray", "diet_trays", "tray_no", "DTY"),
        ("dental_lab", "Dental lab order", "dental_lab_orders", "order_no", "DLO"),
        ("ivf_couple", "IVF couple", "ivf_couples", "couple_no", "CPL"),
        ("ivf_cycle", "IVF cycle", "ivf_cycles", "cycle_no", "IVF"),
        ("ivf_donor", "IVF donor code", "ivf_donors", "donor_code", "DNR"),
        ("ivf_sperm", "Sperm sample", "ivf_sperm_samples", "sample_no", "SPM"),
        ("radiotherapy", "Radiotherapy course", "onc_rt_courses", "course_no", "RT"),
        ("tumour_board", "Tumour board", "onc_boards", "board_no", "TB"),
        ("death", "Death registration", "mort_deaths", "death_no", "DTH"),
        ("body_tag", "Body tag", "mort_bodies", "tag_no", "MT"),
        ("roi", "Release of information", "mr_roi_requests", "request_no", "ROI"),
        ("incident", "Incident report", "incidents", "incident_no", "INC"),
        ("breach", "Data breach", "privacy_breaches", "breach_no", "PB"),
    ],
    "Purchase and inventory": [
        ("vendor", "Vendor code", "vendors", "code", "V", "", 4, "", "Never"),
        ("purchase_request", "Purchase request", "purchase_requests", "pr_no", "PR"),
        ("rfq", "Request for quotation", "rfqs", "rfq_no", "RFQ"),
        ("purchase_order", "Purchase order", "purchase_orders", "po_no", "PO"),
        ("grn", "Goods receipt (GRN)", "grns", "grn_no", "GRN"),
        ("purchase_return", "Purchase return", "purchase_returns", "return_no", "PRN"),
        ("supplier_invoice", "Supplier invoice", "supplier_invoices", "doc_no", "SIN"),
        ("supplier_payment", "Supplier payment", "supplier_payments", "pay_no", "PAY"),
        ("stock_entry", "Stock entry", "stock_entries", "entry_no", "SE"),
        ("stock_transfer", "Stock transfer", "stock_transfers", "transfer_no", "TRF"),
        ("stock_adjustment", "Stock adjustment", "stock_adjustments", "adj_no", "ADJ"),
        ("store_request", "Store request", "store_requests", "req_no", "SR"),
        ("patient_indent", "Patient indent", "patient_indents", "indent_no", "IND"),
    ],
    "Sterile supply (CSSD)": [
        ("cssd_pack", "Sterile pack", "cssd_packs", "pack_no", "PK"),
        ("cssd_load", "Sterilizer load", "cssd_loads", "load_no", "LD"),
        ("cssd_receipt", "CSSD receipt", "cssd_receipts", "receipt_no", "CSR"),
        ("cssd_request", "CSSD request", "cssd_requests", "request_no", "CRQ"),
        ("cssd_loaner", "Loaner set", "cssd_loaners", "loaner_no", "LN"),
        ("cssd_nc", "CSSD non-conformance", "cssd_nonconformances", "nc_no", "NC"),
        ("cssd_recall", "CSSD recall", "cssd_recalls", "recall_no", "RC"),
    ],
    "Ambulance, assets and facilities": [
        ("amb_check", "Ambulance readiness check", "amb_checks", "check_no", "AMBC"),
        ("amb_request", "Ambulance request", "amb_requests", "request_no", "AMR"),
        ("amb_trip", "Ambulance trip", "amb_trips", "trip_no", "AMT"),
        ("amb_record", "Ambulance care record", "amb_transfer_records", "record_no", "AECR"),
        ("amb_roster", "Ambulance crew roster", "amb_crew_shifts", "roster_no", "AMCR"),
        ("amb_work_order", "Vehicle work order", "amb_work_orders", "wo_no", "AMWO"),
        ("amb_accident", "Vehicle accident", "amb_accidents", "accident_no", "AMAC"),
        ("asset", "Asset", "assets", "asset_no", "AST"),
        ("asset_contract", "Asset contract", "asset_contracts", "contract_no", "CTR"),
        ("work_order", "Asset work order", "asset_work_orders", "wo_no", "WO"),
        ("asset_recall", "Asset recall", "asset_recalls", "recall_no", "RCL"),
        ("sw_licence", "Software licence", "sw_licences", "licence_no", "LIC"),
        ("ticket", "Service desk ticket", "helpdesk_tickets", "ticket_no", "HD"),
        ("linen_batch", "Linen batch", "linen_batches", "batch_no", "LB"),
        ("waste_bag", "Waste bag", "waste_bags", "bag_no", "WB"),
        ("waste_manifest", "Waste manifest", "waste_manifests", "manifest_no", "WM"),
    ],
}


def _series(area, key, name, table, col, prefix, sep="", digits=6, date_part="YYYY", reset="Yearly"):
    return {"key": key, "name": name, "area": area, "table": table, "col": col, "prefix": prefix, "date_part": date_part,
            "separator": sep, "digits": digits, "reset_every": reset}


SERIES = {s[0]: _series(area, *s) for area, rows in AREAS.items() for s in rows}
BY_PLACE = {(s["table"], s["col"], s["prefix"]): key for key, s in SERIES.items()}
NOTES = {
    "mrn": "One number per patient for life, in every facility of the group. Digits only, without a year and never restarted, is the "
           "usual choice: the number then says nothing about the patient and fits every scanner.",
    "visit_ip": "One number per admission. It is printed on the admission slip and links the inpatient bill.",
    "bill": "The hospital's own invoice number. With e-invoicing on, the tax invoice has its own number (see Tax invoice).",
    "tax_invoice": "ZATCA: every tax invoice needs a unique number in sequence; the format is free. The next number can't be set by "
                   "hand after the first tax invoice, so that the sequence has no gap.",
    "credit_note": "ZATCA: a credit note has its own number in sequence and names the invoice it corrects.",
}


def group_wide(key):
    """Numbers of shared records (MRN, employees, ledger …): one series for the whole group."""
    return not owned(SERIES[key]["table"])


def row_key(db, key):
    """The series' row for the facility of this connection (E2-4): `visit_ip` at the first facility, `visit_ip@2` at another."""
    return key if group_wide(key) or db.facility in (None, 1) else f"{key}@{db.facility}"


def seed(db):
    """At every start: a row for each series that has none. Existing hospitals keep today's format; a database without
    patients starts with the recommended MRN. A further facility starts with its code before every prefix (rule 16)."""
    have = {r["key"] for r in db.execute("SELECT key FROM number_series")}
    code = db.execute("SELECT code FROM facilities WHERE id = ?", (db.facility,)).fetchone() if db.facility not in (None, 1) else None
    for name, s in SERIES.items():
        key = row_key(db, name)
        if key in have:
            continue
        if key != name:
            s = {**s, "prefix": code["code"] + s["prefix"]}
        v = (s["prefix"], s["date_part"], s["separator"], s["digits"], s["reset_every"], None)
        if key == "mrn" and not db.execute("SELECT 1 FROM patients LIMIT 1").fetchone():
            v = NEW_MRN
        db.execute("""INSERT INTO number_series (key, prefix, date_part, separator, digits, reset_every, next_value)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""", (key, *v))


# ---------------------------------------------------------------- making numbers

def head(r, day):
    return f"{r['prefix']}{day.strftime(STRFTIME[r['date_part']])}{r['separator']}"


def parts(r, value, day):
    """What stands before the digits, and the count in them. With `overflow` Letter the count starts again behind a letter:
    8 digits give 00000001 … 99999999, A00000001 … Z99999999, AA00000001 …; `value` itself just goes on counting."""
    start, top, letters = head(r, day), 10 ** r["digits"] - 1, ""
    if r["overflow"] != "Letter" or value <= top:
        return start, value
    block, count = divmod(value - 1, top)
    while block:
        block, letter = divmod(block - 1, 26)
        letters = chr(65 + letter) + letters
    return start + letters, count + 1


def text(r, value, day):
    """The number as written. A series that outgrows its digits gets longer or gets a letter: it never stops or repeats."""
    start, count = parts(r, value, day)
    return f"{start}{count:0{r['digits']}d}"


def _period(r, day):
    return {"Yearly": day.strftime("%Y"), "Monthly": day.strftime("%Y-%m")}.get(r["reset_every"], "")


def _used(db, s, number):
    with everywhere(db):  # a number is unique in the whole group
        return db.execute(f"SELECT 1 FROM {s['table']} WHERE {s['col']} = ? LIMIT 1", (number,)).fetchone() is not None


def _free(db, s, r, value, day):
    """The first value from `value` on that is above every number of the same look (rows copied in or typed by hand)."""
    while True:
        number, (start, count) = text(r, value, day), parts(r, value, day)
        with everywhere(db):
            rows = db.execute(f"SELECT {s['col']} FROM {s['table']} WHERE {s['col']} LIKE ? AND length({s['col']}) = ? "
                              f"ORDER BY {s['col']} DESC LIMIT 500", (start + "%", len(number))).fetchall()
        for row in rows:
            tail = row[0][len(start):]
            if tail.isascii() and tail.isdigit():
                value = max(value, value - count + int(tail) + 1)
                break
        if parts(r, value, day)[0] == start and len(text(r, value, day)) == len(number):
            return value


def _next_value(db, s, r, day):
    if r["next_value"] is None or r["period"] not in (None, _period(r, day)):
        return _free(db, s, r, 1, day)  # first use, or a new year / month
    if _used(db, s, text(r, r["next_value"], day)):
        return _free(db, s, r, r["next_value"], day)
    return r["next_value"]


def take(db, key):
    """The next number of a series; part of the caller's transaction."""
    s, day = SERIES[key], date.today()
    key = row_key(db, key)
    db.series_taken(key)
    # The update comes first: on PostgreSQL it holds the row, so the value read next can't be given twice.
    if not db.execute("UPDATE number_series SET next_value = next_value WHERE key = ?", (key,)).rowcount:
        seed(db)
    r = db.execute("SELECT * FROM number_series WHERE key = ?", (key,)).fetchone()
    value = _next_value(db, s, r, day)
    db.execute("UPDATE number_series SET next_value = ?, period = ? WHERE key = ?", (value + 1, _period(r, day), key))
    return text(r, value, day)


def peek(db, key, r=None):
    """What the next number would be; takes nothing."""
    r, day = r or db.execute("SELECT * FROM number_series WHERE key = ?", (row_key(db, key),)).fetchone(), date.today()
    return text(r, _next_value(db, SERIES[key], r, day), day)


def next_no(db, table, col, prefix):
    """The next number for a column; `prefix` is the series' original prefix and only names the series."""
    return take(db, BY_PLACE[(table, col, prefix)])


# ---------------------------------------------------------------- setup

def problems_of(db, key, d, current):
    s, errors = SERIES[key], []
    if not re.fullmatch(r"[A-Z0-9]{0,10}", d["prefix"]):
        errors.append("Prefix: up to 10 capital letters or digits, no spaces.")
    if d["date_part"] not in DATE_PARTS or d["reset_every"] not in RESETS or d["separator"] not in SEPARATORS or d["overflow"] not in OVERFLOW:
        errors.append("Choose the date, the separator, the restart and what follows the last number from the lists.")
        return errors
    if d["digits"] is None or not 3 <= d["digits"] <= 10:
        errors.append("Digits: 3 to 10.")
        return errors
    if d["reset_every"] == "Yearly" and not d["date_part"]:
        errors.append("A number that restarts every year must contain the year, or numbers would repeat.")
    if d["reset_every"] == "Monthly" and d["date_part"] not in ("YYMM", "YYYYMM"):
        errors.append("A number that restarts every month must contain the year and month, or numbers would repeat.")
    if d["separator"] and not (d["prefix"] or d["date_part"]):
        errors.append("A separator needs a prefix or a date before it.")
    if len(text(d, 1, date.today())) > MAX_LENGTH:
        errors.append(f"The number is longer than {MAX_LENGTH} characters: it would not fit on bar-code labels.")
    for row in db.execute("SELECT key, prefix FROM number_series WHERE key != ?", (row_key(db, key),)).fetchall():  # also of other facilities
        o = SERIES.get(row["key"].split("@")[0])
        if o and (o["table"], o["col"]) == (s["table"], s["col"]) and row["prefix"] == d["prefix"]:
            errors.append(f"This prefix is already used by: {o['name']}.")
    if errors or d["next_value"] is None:
        return errors
    if key in TAX and db.execute(
            f"SELECT 1 FROM einvoices WHERE doc_type {'=' if key == 'credit_note' else '!='} '381' LIMIT 1").fetchone():
        errors.append("Tax invoices have been issued: the next number can't be set by hand (ZATCA needs an unbroken sequence).")
    elif d["next_value"] < 1 or len(str(d["next_value"])) > 12:
        errors.append("Next number: a whole number from 1.")
    elif _used(db, s, text(d, d["next_value"], date.today())):
        errors.append(f"{text(d, d['next_value'], date.today())} is already used. Enter a higher number.")
    elif not _changed(d, current) and current["next_value"] and d["next_value"] < current["next_value"]:
        errors.append("The next number can only be raised, or numbers would be given out of order.")
    return errors


def _changed(d, current):
    return any(d[k] != current[k] for k in ("prefix", "date_part", "separator", "digits", "reset_every", "overflow"))


@bp.route("/")
@requires("number_series", "view")
def index():
    db = get_db()
    rows = {r["key"]: r for r in db.execute("SELECT * FROM number_series")}
    mine = {key: rows[row_key(db, key)] for key in SERIES}
    areas = [(area, [{**s, **dict(mine[s["key"]]), "key": s["key"], "example": peek(db, s["key"], mine[s["key"]])}
                     for s in SERIES.values() if s["area"] == area]) for area in AREAS]
    return render_template("master/number_series.html", areas=areas, resets=RESETS)


@bp.route("/<key>", methods=("GET", "POST"))
@requires("number_series", "view")
def edit(key):
    if key not in SERIES:
        abort(404)
    db, s = get_db(), SERIES[key]
    row = row_key(db, key)
    current = db.execute("SELECT * FROM number_series WHERE key = ?", (row,)).fetchone()
    form, preview = {**dict(current), "next_value": None}, None
    if request.method == "POST":
        require("number_series", "edit")
        if group_wide(key) and not group_editor():
            abort(403, "This number belongs to the whole group. Only who may change what all facilities share can change it.")
        f = request.form
        typed = f.get("next_value", "").strip()
        form = {"prefix": f.get("prefix", "").strip().upper(), "date_part": f.get("date_part", ""), "separator": f.get("separator", ""),
                "digits": f.get("digits", type=int), "reset_every": f.get("reset_every", ""),
                "overflow": f.get("overflow", current["overflow"]),
                "next_value": f.get("next_value", type=int) if typed else None}
        errors = problems_of(db, key, form, current)
        if typed and form["next_value"] is None:
            errors.append("Next number: a whole number from 1.")
        if errors:
            for e in errors:
                flash(e, "error")
        else:
            day = date.today()
            # Without a new next number the count goes on, also in a new format.
            value = form["next_value"] or _next_value(db, s, current, day)
            new = {**form, "next_value": value, "period": _period(form, day)}
            new["next_value"] = _next_value(db, s, new, day)
            if f.get("action") == "preview":
                preview = [text(new, new["next_value"] + i, day) for i in range(3)]
            else:
                old, now = peek(db, key, current), text(new, new["next_value"], day)
                db.execute(f"""UPDATE number_series SET {', '.join(k + ' = ?' for k in new)}, updated_at = datetime('now', 'localtime')
                               WHERE key = ?""", [*new.values(), row])
                audit("update", "number_series", None, f"{row}: {old} → {now}, {current['reset_every']} → {new['reset_every']}")
                db.commit()
                flash(f"Saved. The next number is {now}.", "success")
                return redirect(url_for("numbering.index"))
    return render_template("master/number_series_form.html", s=s, form=form, note=NOTES.get(key), preview=preview,
                           now=peek(db, key, current), date_parts=DATE_PARTS, resets=RESETS, separators=SEPARATORS, overflows=OVERFLOW)


def screen_texts():
    return (set(DATE_PARTS.values()) | set(RESETS.values()) | set(OVERFLOW.values()) | {"None"} | set(NOTES.values()) | set(AREAS)
            | {s["name"] for s in SERIES.values()})
