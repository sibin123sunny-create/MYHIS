"""ZATCA (Fatoora) Phase 2 e-invoices – generation side: UBL 2.1 XML, invoice counter and hash chain, QR payload.

Off until Master → *E-invoicing* (blueprint `einvoice` /master/e-invoicing, menu `einvoicing` view / edit, granted by
hand) is switched on with the seller details (legal name EN / AR, VAT number – 15 digits starting and ending with 3 –
CR number, national address). Bill amounts are **VAT-inclusive**: an invoice splits the VAT out of the bill's net;
no bill total changes.

Issuing (`issue`): *Issue tax invoice* on a bill (billing `edit`), and automatically at IP billing clearance (after the
final bill and any discount) for a self-pay patient. A running bill can't be issued: the IP account before clearance, an IVF bill while the cycle
is open. Kinds: *Simplified* (B2C, to the patient; InvoiceTypeCode name 0200000) or *Standard* (B2B, to an
insurer / company with its VAT number; 0100000). Each invoice gets the next counter value (ICV, no gaps), a UUID, the
previous invoice's hash (PIH; the first uses ZATCA's published starting value) and its own hash (SHA-256, base64,
over the XML canonicalised without the QR reference), then the QR reference (TLV, base64: seller, VAT number, time,
total, VAT, hash). `einvoices` rows can't be changed or deleted (triggers).

VAT per line (`line_category`): healthcare lines are standard-rated (S, 15 %) except for a Saudi citizen – nationality
Saudi with a Saudi National ID on file, which also identifies the buyer – who is zero-rated `VATEX-SA-HEA`; medicines
(items of type Medicine) are zero-rated `VATEX-SA-35`. The hospital's tax adviser must confirm these rules. The bill
discount is split over the categories pro rata. Per category: taxable = inclusive / (1 + rate), VAT = taxable × rate;
the cent left over goes to PayableRoundingAmount, so the payable amount equals the bill's net exactly.

Locking: once invoiced, `billing.recalc` refuses any change to the bill's gross, discount or net (payments still
post); cancelling the bill issues a full credit note (InvoiceTypeCode 381, its own CRN… number) referencing the
invoice. Split invoicing issues the patient share as a Simplified invoice and the insurer share as a Standard one
(`portion`), and a partial credit note can be issued from the bill page. Debit notes and invoices for deposits are
not built.

Not done here (needs ZATCA onboarding): the cryptographic stamp (ECDSA with the CSID certificate, which also adds QR
tags 7–9), clearance / reporting calls to Fatoora, and validation of the hash with ZATCA's SDK (Python canonicalises
with C14N 2.0; ZATCA specifies C14N 1.1 – check sample invoices with the SDK before going live).
"""
import base64
import hashlib
import http.client
import json
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from . import dbapi
from .db import audit, get_db
from .errors import RuleError
from .modules import requires

FIRST_PIH = "NWZlY2ViNjZmZmM4NmYzOGQ5NTI3ODZjNmQ2OTZjNzljMmRiYzIzOWRkNGU5MWI0NjcyOWQ3M2EyN2ZiNTdlOQ=="  # ZATCA
NS = {"": "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2",
      "cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
      "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"}
for _p, _u in NS.items():
    ET.register_namespace(_p, _u)
EXEMPT = {"VATEX-SA-HEA": "Private healthcare to citizen", "VATEX-SA-35": "Medicines and medical equipment"}
KINDS = {"Simplified": "0200000", "Standard": "0100000"}
PAY_CODES = {"Cash": "10", "Card": "48", "Credit card": "48", "Debit card": "48", "Bank transfer": "42", "Cheque": "20"}
SELLER_FIELDS = ["seller_name", "seller_name_ar", "vat_number", "cr_number", "building_no", "street", "district", "city",
                 "postal_code", "additional_no"]


def money(x):
    return round(x + 1e-9, 2)


def settings(db):
    r = db.execute("SELECT * FROM einvoice_settings WHERE id = 1").fetchone()
    return dict(r) if r else {"enabled": 0, "vat_rate": 15}


def enabled(db):
    return bool(settings(db).get("enabled"))


def vat_number_problem(v):
    if not (v and len(v) == 15 and v.isdigit() and v[0] == "3" and v[-1] == "3"):
        return "The VAT registration number has 15 digits and starts and ends with 3."
    return None


def live_invoices(db, bid, portion="any"):
    """The bill's invoices (388) not cancelled by a credit note. `portion`: 'any' (all), None (the whole bill),
    'Patient' or 'Insurer' (a split invoice)."""
    where, params = "", [bid]
    if portion != "any":
        where, params = ("AND i.portion IS NULL" if portion is None else "AND i.portion = ?"), \
            [bid] + ([] if portion is None else [portion])
    return db.execute(f"""SELECT * FROM einvoices i WHERE i.bill_id = ? AND i.doc_type = '388' {where}
                          AND NOT EXISTS (SELECT 1 FROM einvoices c WHERE c.ref_einvoice_id = i.id AND c.doc_type = '381')
                          ORDER BY i.id""", params).fetchall()


def live_invoice(db, bid, portion=None):
    """One live invoice of the bill: the whole-bill one by default, else a split portion."""
    rows = live_invoices(db, bid, portion if portion is not None else "any")
    return rows[0] if rows else None


def check_locked(db, b, gross, net):
    """billing.recalc: an invoiced bill's amounts can't change (cancel it: credit note, and bill again)."""
    inv = live_invoice(db, b["id"])
    if inv is None:
        return
    t = json.loads(inv["totals"])
    if abs(t["bill_gross"] - gross) > 0.004 or abs(t["bill_discount"] - b["discount"]) > 0.004 or abs(t["bill_net"] - net) > 0.004:
        raise RuleError(f"Bill {b['bill_no']} has a tax invoice ({inv['number']}): its amounts can't change. Cancel the bill "
                        "(a credit note is issued) and bill again.")


# ---------------------------------------------------------------- VAT

def citizen_id(db, patient):
    """The patient's Saudi National ID when the patient is a Saudi citizen, else None."""
    if (patient["nationality"] or "") != "Saudi":
        return None
    r = db.execute("""SELECT doc_value FROM patient_documents WHERE patient_id = ? AND deleted = 0
                      AND doc_type = 'Saudi National ID' ORDER BY id DESC LIMIT 1""", (patient["id"],)).fetchone()
    return r["doc_value"] if r else None


def line_category(item, citizen, rate):
    """(category, percent, exemption code) of a bill line."""
    if item.get("item_type") == "Medicine":
        return "Z", 0.0, "VATEX-SA-35"
    if citizen:
        return "Z", 0.0, "VATEX-SA-HEA"
    return "S", float(rate), None


def compute(db, b, patient, rate, amount=None):
    """Lines and totals of the bill split into VAT categories (prices VAT-inclusive). `amount` limits the payable
    total (a patient-share or insurer-share invoice or a partial credit): the categories are scaled pro rata."""
    citizen = citizen_id(db, patient)
    items = [dict(r) for r in db.execute("""SELECT bi.*, d.item_type FROM bill_items bi
                                            LEFT JOIN drug_items d ON d.id = bi.item_id WHERE bi.bill_id = ? ORDER BY bi.id""",
                                         (b["id"],))]
    lines, cats = [], {}
    for n, it in enumerate(items, 1):
        cat, pct, code = line_category(it, citizen, rate)
        inc = money(it["amount"])
        excl = money(inc / (1 + pct / 100))
        vat = money(excl * pct / 100)
        lines.append({"n": n, "name": it["description"][:250], "qty": it["qty"] or 1, "inclusive": inc, "excl": excl,
                      "vat": vat, "cat": cat, "pct": pct, "code": code})
        c = cats.setdefault((cat, pct, code), {"cat": cat, "pct": pct, "code": code, "inc": 0.0, "excl": 0.0})
        c["inc"] = money(c["inc"] + inc)
        c["excl"] = money(c["excl"] + excl)
    gross = money(sum(x["inclusive"] for x in lines))
    discount = money(min(b["discount"] or 0, gross))
    remaining, keys = discount, list(cats)
    for i, k in enumerate(keys):
        c = cats[k]
        share = remaining if i == len(keys) - 1 else money(discount * c["inc"] / gross) if gross else 0
        remaining = money(remaining - share)
        c["discount_inc"] = share
        c["allowance"] = money(share / (1 + c["pct"] / 100)) if share else 0.0
        c["taxable"] = money(c["excl"] - c["allowance"])
        c["vat"] = money(c["taxable"] * c["pct"] / 100)
    subtotals = list(cats.values())
    line_ext = money(sum(c["excl"] for c in subtotals))
    allowance = money(sum(c["allowance"] for c in subtotals))
    tax_excl = money(line_ext - allowance)
    vat = money(sum(c["vat"] for c in subtotals))
    tax_incl = money(tax_excl + vat)
    net = money(b["net"])
    payable, rounding = net, money(net - tax_incl)
    if amount is not None and abs(money(amount) - net) > 0.004 and net:
        factor = amount / net
        for c in subtotals:
            for k in ("inc", "discount_inc", "allowance", "taxable"):
                c[k] = money((c.get(k) or 0) * factor)
            c["vat"] = money(c["taxable"] * c["pct"] / 100)
        for ln in lines:
            for k in ("inclusive", "excl", "vat"):
                ln[k] = money(ln[k] * factor)
        line_ext = money(sum(c["excl"] for c in subtotals))
        allowance = money(sum(c["allowance"] for c in subtotals))
        tax_excl = money(line_ext - allowance)
        vat = money(sum(c["vat"] for c in subtotals))
        tax_incl = money(tax_excl + vat)
        payable = money(amount)
        rounding = money(payable - tax_incl)
    return {"lines": lines, "subtotals": subtotals, "line_ext": line_ext, "allowance": allowance, "tax_excl": tax_excl,
            "vat": vat, "tax_incl": tax_incl, "rounding": rounding, "payable": payable,
            "bill_gross": money(b["gross"]), "bill_discount": money(b["discount"] or 0), "bill_net": net,
            "portion": money(amount) if amount is not None else None, "citizen_id": citizen}


# ---------------------------------------------------------------- XML

def _el(parent, tag, text=None, **attrs):
    p, _, local = tag.partition(":") if ":" in tag else ("", None, tag)
    e = ET.SubElement(parent, f"{{{NS[p]}}}{local}", {k.replace("_", ""): str(v) for k, v in attrs.items()})
    if text is not None:
        e.text = str(text)
    return e


def _amt(parent, tag, value):
    return _el(parent, tag, f"{value:.2f}", currencyID="SAR")


def _tax_category(parent, tag, cat, pct, code):
    tc = _el(parent, tag)
    _el(tc, "cbc:ID", cat)
    _el(tc, "cbc:Percent", f"{pct:.2f}")
    if code:
        _el(tc, "cbc:TaxExemptionReasonCode", code)
        _el(tc, "cbc:TaxExemptionReason", EXEMPT[code])
    _el(_el(tc, "cac:TaxScheme"), "cbc:ID", "VAT")


def build_xml(doc, seller, buyer, t):
    """The invoice XML (without the QR reference) as a string."""
    root = ET.Element(f"{{{NS['']}}}Invoice")
    _el(root, "cbc:ProfileID", "reporting:1.0")
    _el(root, "cbc:ID", doc["number"])
    _el(root, "cbc:UUID", doc["uuid"])
    _el(root, "cbc:IssueDate", doc["issued_at"][:10])
    _el(root, "cbc:IssueTime", doc["issued_at"][11:19])
    _el(root, "cbc:InvoiceTypeCode", doc["doc_type"], name=KINDS[doc["kind"]])
    _el(root, "cbc:DocumentCurrencyCode", "SAR")
    _el(root, "cbc:TaxCurrencyCode", "SAR")
    if doc.get("ref_number"):
        _el(_el(_el(root, "cac:BillingReference"), "cac:InvoiceDocumentReference"), "cbc:ID", doc["ref_number"])
    icv = _el(root, "cac:AdditionalDocumentReference")
    _el(icv, "cbc:ID", "ICV")
    _el(icv, "cbc:UUID", doc["icv"])
    pih = _el(root, "cac:AdditionalDocumentReference")
    _el(pih, "cbc:ID", "PIH")
    _el(_el(pih, "cac:Attachment"), "cbc:EmbeddedDocumentBinaryObject", doc["pih"], mimeCode="text/plain")
    sp = _el(_el(root, "cac:AccountingSupplierParty"), "cac:Party")
    if seller.get("cr_number"):
        _el(_el(sp, "cac:PartyIdentification"), "cbc:ID", seller["cr_number"], schemeID="CRN")
    addr = _el(sp, "cac:PostalAddress")
    for tag, key in (("cbc:StreetName", "street"), ("cbc:BuildingNumber", "building_no"),
                     ("cbc:PlotIdentification", "additional_no"), ("cbc:CitySubdivisionName", "district"),
                     ("cbc:CityName", "city"), ("cbc:PostalZone", "postal_code")):
        if seller.get(key):
            _el(addr, tag, seller[key])
    _el(_el(addr, "cac:Country"), "cbc:IdentificationCode", "SA")
    pts = _el(sp, "cac:PartyTaxScheme")
    _el(pts, "cbc:CompanyID", seller["vat_number"])
    _el(_el(pts, "cac:TaxScheme"), "cbc:ID", "VAT")
    _el(_el(sp, "cac:PartyLegalEntity"), "cbc:RegistrationName", seller["seller_name"])
    cp = _el(_el(root, "cac:AccountingCustomerParty"), "cac:Party")
    if buyer.get("id_value"):
        _el(_el(cp, "cac:PartyIdentification"), "cbc:ID", buyer["id_value"], schemeID=buyer["id_scheme"])
    if buyer.get("address"):
        ca = _el(cp, "cac:PostalAddress")
        _el(ca, "cbc:StreetName", buyer["address"])
        _el(_el(ca, "cac:Country"), "cbc:IdentificationCode", "SA")
    if buyer.get("vat_number"):
        bts = _el(cp, "cac:PartyTaxScheme")
        _el(bts, "cbc:CompanyID", buyer["vat_number"])
        _el(_el(bts, "cac:TaxScheme"), "cbc:ID", "VAT")
    _el(_el(cp, "cac:PartyLegalEntity"), "cbc:RegistrationName", buyer["name"])
    _el(_el(root, "cac:Delivery"), "cbc:ActualDeliveryDate", doc["supply_date"])
    pm = _el(root, "cac:PaymentMeans")
    _el(pm, "cbc:PaymentMeansCode", doc["pay_code"])
    if doc.get("reason"):
        _el(pm, "cbc:InstructionNote", doc["reason"])
    for c in t["subtotals"]:
        if c["allowance"]:
            ac = _el(root, "cac:AllowanceCharge")
            _el(ac, "cbc:ChargeIndicator", "false")
            _el(ac, "cbc:AllowanceChargeReason", "discount")
            _amt(ac, "cbc:Amount", c["allowance"])
            _tax_category(ac, "cac:TaxCategory", c["cat"], c["pct"], c["code"])
    _amt(_el(root, "cac:TaxTotal"), "cbc:TaxAmount", t["vat"])
    tt = _el(root, "cac:TaxTotal")
    _amt(tt, "cbc:TaxAmount", t["vat"])
    for c in t["subtotals"]:
        st = _el(tt, "cac:TaxSubtotal")
        _amt(st, "cbc:TaxableAmount", c["taxable"])
        _amt(st, "cbc:TaxAmount", c["vat"])
        _tax_category(st, "cac:TaxCategory", c["cat"], c["pct"], c["code"])
    lm = _el(root, "cac:LegalMonetaryTotal")
    _amt(lm, "cbc:LineExtensionAmount", t["line_ext"])
    _amt(lm, "cbc:TaxExclusiveAmount", t["tax_excl"])
    _amt(lm, "cbc:TaxInclusiveAmount", t["tax_incl"])
    _amt(lm, "cbc:AllowanceTotalAmount", t["allowance"])
    _amt(lm, "cbc:PayableRoundingAmount", t["rounding"])
    _amt(lm, "cbc:PayableAmount", t["payable"])
    for ln in t["lines"]:
        il = _el(root, "cac:InvoiceLine")
        _el(il, "cbc:ID", ln["n"])
        _el(il, "cbc:InvoicedQuantity", f"{ln['qty']:g}", unitCode="PCE")
        _amt(il, "cbc:LineExtensionAmount", ln["excl"])
        ltt = _el(il, "cac:TaxTotal")
        _amt(ltt, "cbc:TaxAmount", ln["vat"])
        _amt(ltt, "cbc:RoundingAmount", money(ln["excl"] + ln["vat"]))
        it = _el(il, "cac:Item")
        _el(it, "cbc:Name", ln["name"])
        _tax_category(it, "cac:ClassifiedTaxCategory", ln["cat"], ln["pct"], ln["code"])
        _amt(_el(il, "cac:Price"), "cbc:PriceAmount", money(ln["excl"] / (ln["qty"] or 1)))
    return ET.tostring(root, encoding="unicode")


def invoice_hash(xml_text):
    """SHA-256 (base64) of the canonical XML without the QR reference (none is present yet when hashed)."""
    canon = ET.canonicalize(xml_data=xml_text, strip_text=False)
    return base64.b64encode(hashlib.sha256(canon.encode("utf-8")).digest()).decode()


def tlv(tags):
    out = b""
    for tag, value in tags:
        v = str(value).encode("utf-8")
        out += bytes([tag, len(v)]) + v
    return base64.b64encode(out).decode()


def read_tlv(b64):
    raw, out, i = base64.b64decode(b64), {}, 0
    while i < len(raw):
        tag, n = raw[i], raw[i + 1]
        out[tag] = raw[i + 2:i + 2 + n].decode("utf-8")
        i += 2 + n
    return out


def with_qr(xml_text, qr):
    """The invoice XML with the QR AdditionalDocumentReference placed after the PIH reference."""
    root = ET.fromstring(xml_text)
    refs = root.findall(f"{{{NS['cac']}}}AdditionalDocumentReference")
    idx = list(root).index(refs[-1]) + 1
    q = ET.Element(f"{{{NS['cac']}}}AdditionalDocumentReference")
    _el(q, "cbc:ID", "QR")
    _el(_el(q, "cac:Attachment"), "cbc:EmbeddedDocumentBinaryObject", qr, mimeCode="text/plain")
    root.insert(idx, q)
    return ET.tostring(root, encoding="unicode")


# ---------------------------------------------------------------- issuing

def issuable_problem(db, b):
    if b["status"] == "Cancelled":
        return "A cancelled bill can't be invoiced."
    if b["bill_type"] == "IP":
        a = db.execute("SELECT cleared_at FROM admissions WHERE bill_id = ?", (b["id"],)).fetchone()
        if a is None or not a["cleared_at"]:
            return "The IP account is invoiced at billing clearance, after the final bill and any discount (IP Billing)."
    if b["bill_type"] == "IVF":
        if db.execute("""SELECT 1 FROM ivf_charges ch JOIN ivf_cycles c ON c.id = ch.cycle_id WHERE ch.bill_id = ?
                         AND c.status NOT IN ('Completed', 'Cancelled')""", (b["id"],)).fetchone():
            return "The IVF bill is invoiced once the cycle is completed or cancelled."
    if not db.execute("SELECT 1 FROM bill_items WHERE bill_id = ?", (b["id"],)).fetchone():
        return "The bill has no lines."
    return None


def _next(db, doc_type):
    from .numbering import take
    return take(db, "credit_note" if doc_type == "381" else "tax_invoice")


def issue(db, bid, kind="Simplified", buyer_in=None, doc_type="388", reason=None, ref=None, portion=None, amount=None):
    """Create the e-invoice (or the credit note for `ref`) of the bill; returns its row id. The caller commits.
    `portion`: None for the whole bill, 'Patient' (share, Simplified) or 'Insurer' (share, Standard).
    `amount`: a partial credit note amount (defaults to the whole invoice)."""
    st = settings(db)
    if not st.get("enabled"):
        raise RuleError("E-invoicing is off (Master → E-invoicing).")
    b = db.execute("SELECT * FROM bills WHERE id = ?", (bid,)).fetchone()
    p = db.execute("SELECT * FROM patients WHERE id = ?", (b["patient_id"],)).fetchone()
    if doc_type == "388":
        clash = (live_invoices(db, bid, "any") if portion is None
                 else ([x for x in live_invoices(db, bid, "any") if x["portion"] in (None, portion)]))
        if clash:
            raise RuleError(f"Bill {b['bill_no']} already has a tax invoice ({clash[0]['number']}).")
        problem = issuable_problem(db, b)
        if problem:
            raise RuleError(problem)
        if portion == "Patient":
            amount, kind = money(b["patient_share"] or 0), "Simplified"
            if amount <= 0:
                raise RuleError("The bill has no patient share to invoice.")
        elif portion == "Insurer":
            amount, kind = money((b["net"] or 0) - (b["patient_share"] or 0)), "Standard"
            if amount <= 0:
                raise RuleError("The bill has no insurer share to invoice.")
    t = compute(db, b, p, st["vat_rate"], amount=amount)
    if p["nationality"] == "Saudi" and not t["citizen_id"]:
        raise RuleError(f"{p['full_name']} is a Saudi citizen: record the Saudi National ID on the patient record "
                        "(the zero-rated invoice names it), then issue the invoice.")
    if kind == "Standard":
        bi = buyer_in or {}
        if not bi.get("name") or vat_number_problem(bi.get("vat_number")):
            raise RuleError("A standard tax invoice needs the buyer's name and VAT number (15 digits, starting and "
                            "ending with 3).")
        buyer = {"name": bi["name"][:120], "vat_number": bi["vat_number"], "address": (bi.get("address") or "")[:200] or None,
                 "id_value": None, "id_scheme": None}
    else:
        scheme, value = ("NAT", t["citizen_id"]) if t["citizen_id"] else (None, None)
        if not value:
            d = db.execute("""SELECT doc_type, doc_value FROM patient_documents WHERE patient_id = ? AND deleted = 0
                              AND doc_type IN ('Iqama', 'Passport', 'Border Number', 'GCC ID') ORDER BY id DESC LIMIT 1""",
                           (p["id"],)).fetchone()
            if d:
                scheme = {"Iqama": "IQA", "Passport": "PAS", "Border Number": "OTH", "GCC ID": "GCC"}[d["doc_type"]]
                value = d["doc_value"]
        buyer = {"name": p["full_name"], "mrn": p["mrn"], "id_value": value, "id_scheme": scheme, "vat_number": None,
                 "address": None}
    last = db.execute("SELECT icv, hash FROM einvoices ORDER BY icv DESC LIMIT 1").fetchone()
    pay = db.execute("SELECT mode FROM payments WHERE bill_id = ? AND amount > 0 ORDER BY id LIMIT 1", (bid,)).fetchone()
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    doc = {"doc_type": doc_type, "kind": kind, "number": _next(db, doc_type), "uuid": str(uuid.uuid4()),
           "icv": (last["icv"] + 1) if last else 1, "pih": last["hash"] if last else FIRST_PIH, "issued_at": now,
           "supply_date": (b["bill_at"] or now)[:10], "pay_code": PAY_CODES.get(pay["mode"], "30") if pay else "30",
           "reason": reason, "ref_number": ref["number"] if ref else None}
    seller = {k: st.get(k) for k in SELLER_FIELDS}
    xml = build_xml(doc, seller, buyer, t)
    h = invoice_hash(xml)
    qr = tlv([(1, seller["seller_name"]), (2, seller["vat_number"]), (3, now.replace(" ", "T")),
              (4, f"{t['payable']:.2f}"), (5, f"{t['vat']:.2f}"), (6, h)])
    eid = db.execute("""INSERT INTO einvoices (bill_id, doc_type, kind, number, uuid, icv, pih, hash, xml, qr, totals, buyer,
                        reason, ref_einvoice_id, issued_at, issued_by, portion)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (bid, doc_type, kind, doc["number"], doc["uuid"], doc["icv"], doc["pih"], h, with_qr(xml, qr), qr,
                      json.dumps(t), json.dumps(buyer), reason, ref["id"] if ref else None, now,
                      g.user["id"] if g.get("user") else None, portion)).lastrowid
    audit("einvoice" if doc_type == "388" else "credit_note", "bill", bid, doc["number"])
    return eid


def credit_on_cancel(db, b, reason):
    """billing.cancel: a full credit note for every live invoice of the bill (before the status changes)."""
    for inv in live_invoices(db, b["id"], "any"):
        issue(db, b["id"], inv["kind"], json.loads(inv["buyer"]), doc_type="381",
              reason=reason or "Bill cancelled", ref=inv)


def for_bill(db, bid):
    return db.execute("SELECT * FROM einvoices WHERE bill_id = ? ORDER BY id", (bid,)).fetchall()


# ---------------------------------------------------------------- Fatoora clearance / reporting (P2)

def fatoora_payload(inv):
    """The body ZATCA's clearance / reporting API takes for an issued invoice."""
    return {"invoiceHash": inv["hash"], "uuid": inv["uuid"],
            "invoice": base64.b64encode(inv["xml"].encode()).decode()}


def fatoora_mode(inv):
    """Standard invoices are cleared before sharing, Simplified ones reported within 24 hours."""
    return "clearance" if inv["kind"] == "Standard" else "reporting"


def fatoora_submit(db, eid):
    """Send the invoice to ZATCA when onboarding is done (ZATCA_API_URL and ZATCA_CSID in the environment).
    Records the attempt in `einvoice_submissions` (issued invoices are immutable) and returns a note (None when
    submitted). **Commits** before the call, so nobody waits for ZATCA (57d-4 rule 7); an attempt that stays "Sending" has no
    answer and can be submitted again (the same invoice with the same UUID)."""
    import os
    inv = db.execute("SELECT * FROM einvoices WHERE id = ?", (eid,)).fetchone()
    if inv is None:
        abort(404)
    if inv["doc_type"] not in ("388", "381", "383"):
        return "Only tax invoices and their credit / debit notes are submitted."
    url, csid = os.environ.get("ZATCA_API_URL"), os.environ.get("ZATCA_CSID")
    if url:
        from .nphies import endpoint_problem
        bad = endpoint_problem(url)
        if bad:  # HTTPS only, never a local / private host (SSRF)
            return f"The ZATCA address is refused: {bad}"
    mode = fatoora_mode(inv)
    last = db.execute("SELECT status, submitted_at FROM einvoice_submissions WHERE einvoice_id = ? ORDER BY id DESC LIMIT 1", (eid,)).fetchone()
    if last and last["status"] in ("Reported", "Cleared"):
        return "ZATCA has already accepted this invoice."
    if last and last["status"] == "Sending" and (datetime.now() - datetime.fromisoformat(last["submitted_at"])).total_seconds() < 80:
        return "This invoice is being sent to ZATCA right now. Wait for the answer, then reload the page."

    def start(status, note=None):
        return db.execute("""INSERT INTO einvoice_submissions (einvoice_id, mode, status, note, submitted_by)
                             VALUES (?, ?, ?, ?, ?)""", (eid, mode, status, note, g.user["id"] if g.get("user") else None)).lastrowid

    if not url or not csid:
        start("Not configured", "ZATCA onboarding (CSID) is not complete")
        return ("ZATCA clearance is not configured yet: after onboarding set ZATCA_API_URL and ZATCA_CSID. "
                "The invoice stays Not sent.")
    sid = start("Sending")
    db.commit()

    def log(status, ref=None, note=None):
        for attempt in (1, 2, 3):  # only storing the answer is repeated, never the call
            try:
                db.execute("UPDATE einvoice_submissions SET status = ?, ref = ?, note = ? WHERE id = ?", (status, ref, note, sid))
                return db.commit()
            except dbapi.OperationalError as busy:
                db.rollback()
                if attempt == 3 or not dbapi.is_busy(busy):
                    raise
    dbapi.outside_call(db)
    try:
        req = urllib.request.Request(
            f"{url.rstrip('/')}/invoices/{mode}/single", data=json.dumps(fatoora_payload(inv)).encode(),
            headers={"Content-Type": "application/json", "Accept-Version": "V2", "Authorization": f"Basic {csid}"},
            method="POST")
        with urllib.request.urlopen(req, timeout=20) as res:
            body = json.loads(res.read() or b"{}")
        answer = str(body.get("clearanceStatus") or body.get("reportingStatus") or "").upper()
        if answer not in ("CLEARED", "REPORTED"):  # a 200 / 202 can still say NOT_CLEARED / NOT_REPORTED
            log("Rejected", ref=answer or None, note=json.dumps(body.get("validationResults") or {})[:300])
            return f"ZATCA did not accept the invoice ({answer or 'no status'}): see the validation messages."
        status = "Cleared" if mode == "clearance" else "Reported"
        log(status, ref=answer)
        return None
    except (OSError, http.client.HTTPException, ValueError) as exc:  # network / response error: recorded and shown to the user
        log("Error", note=str(exc)[:300])
        return f"ZATCA submission failed: {str(exc)[:200]}"


def latest_submissions(db, bill_id):
    """{einvoice id: latest submission row} of a bill."""
    return {r["einvoice_id"]: r for r in db.execute(
        """SELECT s.* FROM einvoice_submissions s WHERE s.id = (SELECT MAX(x.id) FROM einvoice_submissions x
             WHERE x.einvoice_id = s.einvoice_id) AND s.einvoice_id IN (SELECT id FROM einvoices WHERE bill_id = ?)""",
        (bill_id,)).fetchall()}


def chain_ok(db):
    """(ok, rows, first broken number): every invoice's PIH is the previous hash and its hash matches its XML."""
    prev, n = FIRST_PIH, 0
    for r in db.execute("SELECT * FROM einvoices ORDER BY icv"):
        n += 1
        if r["icv"] != n or r["pih"] != prev:
            return False, n, r["number"]
        root = ET.fromstring(r["xml"])
        for ref in root.findall(f"{{{NS['cac']}}}AdditionalDocumentReference"):
            if ref.find(f"{{{NS['cbc']}}}ID").text == "QR":
                root.remove(ref)
        if invoice_hash(ET.tostring(root, encoding="unicode")) != r["hash"]:
            return False, n, r["number"]
        prev = r["hash"]
    return True, n, None


TRIGGERS = ("""CREATE TRIGGER IF NOT EXISTS einvoices_no_update BEFORE UPDATE ON einvoices
               BEGIN SELECT RAISE(ABORT, 'issued e-invoices cannot be changed'); END""",
            """CREATE TRIGGER IF NOT EXISTS einvoices_no_delete BEFORE DELETE ON einvoices
               BEGIN SELECT RAISE(ABORT, 'issued e-invoices cannot be deleted'); END""")


# ---------------------------------------------------------------- settings page

bp = Blueprint("einvoice", __name__, url_prefix="/master/e-invoicing")


@bp.route("/", methods=("GET", "POST"))
@requires("einvoicing", "view")
def index():
    from .modules import require
    db = get_db()
    st = settings(db)
    if request.method == "POST":
        require("einvoicing", "edit")
        f = request.form
        d = {k: " ".join(f.get(k, "").split())[:150] or None for k in SELLER_FIELDS}
        d["enabled"] = 1 if f.get("enabled") else 0
        rate = f.get("vat_rate", type=float)
        if rate is None or not 0 <= rate <= 100:
            raise RuleError("VAT rate: 0 to 100 %.", back=url_for("einvoice.index"))
        d["vat_rate"] = rate
        if d["vat_number"] and vat_number_problem(d["vat_number"]):
            raise RuleError(vat_number_problem(d["vat_number"]), back=url_for("einvoice.index"))
        if g.get("several_facilities") and d["vat_number"]:
            own = db.execute("SELECT e.name, e.vat_number FROM facilities f JOIN legal_entities e ON e.id = f.legal_entity_id WHERE f.id = ?",
                             (g.facility["id"],)).fetchone()
            if own["vat_number"] != d["vat_number"]:
                raise RuleError(f"The VAT number must be that of the facility's legal entity ({own['name']}: {own['vat_number'] or 'none entered'}). "
                                "Change it under Facilities first.", back=url_for("einvoice.index"))
        if d["postal_code"] and not (len(d["postal_code"]) == 5 and d["postal_code"].isdigit()):
            raise RuleError("The postal code has 5 digits.", back=url_for("einvoice.index"))
        if d["enabled"]:
            missing = [k.replace("_", " ") for k in ("seller_name", "seller_name_ar", "vat_number", "cr_number",
                                                    "building_no", "street", "district", "city", "postal_code") if not d[k]]
            if missing:
                raise RuleError("To switch e-invoicing on, fill in: " + ", ".join(missing) + ".", back=url_for("einvoice.index"))
        cols = list(d)
        db.execute(f"""INSERT INTO einvoice_settings (id, {', '.join(cols)}) VALUES (1, {', '.join('?' * len(cols))})
                       ON CONFLICT(id) DO UPDATE SET {', '.join(c + ' = excluded.' + c for c in cols)}""", list(d.values()))
        audit("einvoice_settings", "einvoice_settings", 1, "on" if d["enabled"] else "off")
        db.commit()
        flash("E-invoicing settings saved." + (" Bills can now be issued as tax invoices." if d["enabled"] else ""), "success")
        return redirect(url_for("einvoice.index"))
    ok, n, broken = chain_ok(db) if request.args.get("verify") else (None, None, None)
    rows = db.execute("""SELECT i.*, b.bill_no FROM einvoices i JOIN bills b ON b.id = i.bill_id
                         ORDER BY i.icv DESC LIMIT 100""").fetchall()
    return render_template("master/einvoicing.html", st=st, rows=rows, verify=(ok, n, broken), fields=SELLER_FIELDS)
