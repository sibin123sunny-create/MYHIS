"""Interface language (phase 55): a small translation layer, no extra library.

Texts are written in English in the templates and looked up in a catalogue keyed by that English text
(`hms/translations/ar.json`). A text missing from the catalogue shows in English, so a page is never blank.

Jinja globals:
- `tr("Home")` – the text in the user's language; `tr("Hello %(name)s", name=n)` fills in values;
- `ar("Bill no.")` – always the Arabic text (English if not translated);
- `bi("Bill no.")` – both, Arabic first ("رقم الفاتورة · Bill no."), for patient-facing prints, which don't change
  with the language of whoever prints them;
- `lang()`, `text_dir()` – "en" / "ar" and "ltr" / "rtl" for `<html lang dir>`.

The language is the user's (`users.language`, set on My account); before sign-in it is the one chosen on the
sign-in page (`session["lang"]`), and that choice is kept as the user's language when they sign in.
The Arabic catalogue is a draft: the hospital reviews it (`flask --app hms i18n-missing` lists English texts used
in templates that still have no Arabic).

Messages (phase 55b): flash messages, RuleError texts and JSON errors stay English in the code and are translated
when shown (`message()`, Jinja `msg()`): an exact catalogue entry, else a *pattern* entry whose `{0}`, `{1}` … stand
for the values of an f-string (`f"Bill {no} cancelled."` → key "Bill {0} cancelled."); the Arabic puts them where
Arabic needs them. `python_messages()` reads those keys from the code (ast), and the coverage test requires Arabic
for the modules in `MESSAGE_MODULES`. Script texts: `hmsT('…')` in static/*.js reads the dictionary base.html embeds
(`js_catalogue()`, only the texts the scripts use).
"""
import ast
import json
import os
import re
from datetime import date

import click
from flask import Blueprint, flash, g, has_request_context, redirect, request, session, url_for

LANGUAGES = {"en": "English", "ar": "العربية"}
RTL = {"ar"}
DEFAULT = "en"

_HERE = os.path.dirname(__file__)
CATALOGUE_DIR = os.path.join(_HERE, "translations")

AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر",
             "نوفمبر", "ديسمبر"]

_catalogues = {}


def catalogue(code):
    """{English: translation} for a language (loaded once)."""
    if code not in _catalogues:
        path = os.path.join(CATALOGUE_DIR, f"{code}.json")
        data = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = {k: v for k, v in json.load(f).items() if not k.startswith("_") and v}
        _catalogues[code] = data
    return _catalogues[code]


def lang():
    """The current request's language code (English outside a request: CLI, worker)."""
    if not has_request_context():
        return DEFAULT
    if "lang" not in g:
        code = None
        user = g.get("user")
        if user is not None and "language" in user.keys():
            code = user["language"]
        if not code:
            code = session.get("lang")
        g.lang = code if code in LANGUAGES else DEFAULT
    return g.lang


def text_dir(code=None):
    return "rtl" if (code or lang()) in RTL else "ltr"


def _fill(text, kw):
    if not kw:
        return text
    try:
        return text % kw
    except (KeyError, ValueError, TypeError):
        return text


def translate(text, code, **kw):
    if code != "en":
        # without values: an exact entry, else a pattern entry (texts built in the code, e.g. f"Edit {pr_no}")
        text = catalogue(code).get(text, text) if kw else message(text, code)
    return _fill(text, kw)


def tr(text, **kw):
    """text in the current user's language."""
    return translate(text, lang(), **kw)


def ar(text, **kw):
    return translate(text, "ar", **kw)


_patterns = {}


def _pattern_list(code):
    """[(compiled regex, translation)] for the catalogue's pattern keys ({0}, {1} … placeholders)."""
    if code not in _patterns:
        out = []
        for key, value in catalogue(code).items():
            if not PLACEHOLDER.search(key):
                continue
            parts = PLACEHOLDER.split(key)
            rx = "".join(re.escape(p) if i % 2 == 0 else f"(?P<v{p}>.*?)" for i, p in enumerate(parts))
            try:
                fixed = len("".join(parts[0::2]).strip())
                out.append((re.compile("^" + rx + "$", re.S), value, fixed, len(parts) // 2))
            except re.error:  # the same placeholder twice: not a usable pattern
                continue
        # the most specific first: the most fixed text, then the fewest placeholders (a message can hold another one,
        # e.g. "Identification row {0}: {1}." around "{0} {1} number has {2}")
        out.sort(key=lambda x: (-x[2], x[3]))
        out = [(rx, value) for rx, value, _f, _n in out]
        _patterns[code] = out
    return _patterns[code]


PLACEHOLDER = re.compile(r"\{(\d+)\}")


def message(text, code=None, depth=0):
    """A message from the code (flash, RuleError, JSON error) in the user's language: exact entry, else the first
    pattern entry that matches, its values put back (a value that is itself a catalogue text is translated too)."""
    code = code or lang()
    if code == "en" or not isinstance(text, str) or not text:
        return text
    cat = catalogue(code)
    if text in cat:
        return cat[text]
    for rx, value in _pattern_list(code):
        m = rx.match(text)
        if m:
            # a value that is itself a message (exact or a pattern, e.g. a reason inside "Row 2: …") is translated too
            vals = {k[1:]: cat.get(v, v) if v in cat else (_message_in(v, code, depth) if depth < 2 else v)
                    for k, v in m.groupdict().items()}
            return PLACEHOLDER.sub(lambda p: vals.get(p.group(1), p.group(0)), value)
    return text


def _message_in(v, code, depth):
    """A value inside a message: a lower-cased label ("quantity") takes its catalogue entry ("Quantity"); a value that
    is itself a message is translated (one more level)."""
    if not isinstance(v, str) or len(v) < 2:
        return v
    cat = catalogue(code)
    cap = v[:1].upper() + v[1:]
    if cap != v and cap in cat:
        return cat[cap]
    return message(v, code, depth + 1) if len(v) > 3 else v


def bi(text, **kw):
    """Arabic · English (English alone when there is no Arabic yet)."""
    a, e = ar(text, **kw), _fill(text, kw)
    return e if a == e else f"{a} · {e}"


def nice_date(value, code=None):
    """'14 Dec 2026', or '14 ديسمبر 2026' in Arabic (Western digits, Gregorian calendar)."""
    if not value:
        return ""
    try:
        d = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    except ValueError:
        return value
    if (code or lang()) == "ar":
        return f"{d.day:02d} {AR_MONTHS[d.month - 1]} {d.year}"
    return d.strftime("%d %b %Y")


def time12(value, code=None):
    """'02:30 PM', or '02:30 م' in Arabic."""
    if not value:
        return ""
    try:
        h, m = int(value[:2]), int(value[3:5])
    except (ValueError, TypeError):
        return value
    hh = h % 12 or 12
    if (code or lang()) == "ar":
        return f"{hh:02d}:{m:02d} {'م' if h >= 12 else 'ص'}"
    return f"{hh:02d}:{m:02d} {'PM' if h >= 12 else 'AM'}"


# --- choosing the language ---------------------------------------------------------------
bp = Blueprint("i18n", __name__)


@bp.route("/language", methods=("POST",))
def set_language():
    """Public (also on the sign-in page): signed in → the user's language (audited); else this browser's session."""
    code = request.form.get("language", "")
    back = request.form.get("next", "")
    from .auth import safe_path
    back = safe_path(back, url_for("dashboard.index") if g.get("user") else url_for("auth.login"))
    if code not in LANGUAGES:
        flash("Unknown language.", "error")
        return redirect(back)
    session["lang"] = code
    if g.get("user") is None:
        session["lang_chosen"] = True  # picked on the sign-in page: becomes the user's language at sign-in
    else:
        from .db import audit, get_db
        db = get_db()
        if g.user["language"] != code:
            db.execute("UPDATE users SET language = ? WHERE id = ?", (code, g.user["id"]))
            audit("set_language", "user", g.user["id"], code)
            db.commit()
    g.pop("lang", None)
    return redirect(back)


def adopt_session_language(db, user):
    """At sign-in: the language picked on the sign-in page becomes the user's language. Returns the user's code."""
    code = session.get("lang") if session.get("lang_chosen") else None
    if code in LANGUAGES and user["language"] != code:
        db.execute("UPDATE users SET language = ? WHERE id = ?", (code, user["id"]))
        from .db import audit
        audit("set_language", "user", user["id"], code)
        return code
    return user["language"] or DEFAULT


# --- the catalogue's coverage ------------------------------------------------------------
LITERAL = re.compile(r"""\b(?:tr|bi|ar|L)\(\s*(?P<q>["'])(?P<text>.+?)(?P=q)\s*[,)]""")


def template_texts(root=None):
    """{English text: [template files]} of every tr("…") / bi("…") / ar("…") / L("…") literal in the templates."""
    root = root or os.path.join(_HERE, "templates")
    found = {}
    for folder, _dirs, files in os.walk(root):
        for name in files:
            if not name.endswith(".html"):
                continue
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as f:
                for m in LITERAL.finditer(f.read()):
                    found.setdefault(m.group("text"), []).append(os.path.relpath(path, root).replace("\\", "/"))
    return found


def module_texts():
    """Menu titles, descriptions, groups and labels from modules.MODULES (translated where they are shown)."""
    from .modules import MODULES
    out = set()
    for mod in MODULES.values():
        out.update(x for x in (mod.get("title"), mod.get("desc")) if x)
        for item in mod.get("menu", []):
            out.update(x for x in (item.get("label"), item.get("group")) if x)
            out.update(ch["label"] for ch in item.get("children", []) if ch.get("label"))
    return out


def dict_texts(module, keys):
    """Message keys of the string values under `keys` in a module's dict literals (e.g. KPI names and formulas),
    f-strings as patterns ({0} …)."""
    path = os.path.join(_HERE, *module.split(".")) + ".py"
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value in keys and v is not None:
                    out.update(x for x in _message_keys(v) if re.search("[A-Za-z]{2}", x))
    return out


def screen_value_texts():
    """Screen texts held in constants and shown through tr() / msg() (found by the 16 Dec Arabic sweep)."""
    from . import codesets, diagnostics, emr, fields, ivf_billing, ivf_cycles, kpis, lab_rejections, recycle
    out = (set(emr.TABS.values()) | set(ivf_cycles.STATUS_LABEL.values()) | set(ivf_billing.STAGES.values())
           | {k["label"] for k in recycle.DELETABLE.values()} | set(fields.SECTIONS.values())
           | {v[0] for v in fields.LOOKUP_CATEGORIES.values()} | set(lab_rejections.STAGES)
           | {c["label"] for c in codesets.SYSTEMS.values()} | {c["on"] for c in codesets.SYSTEMS.values()}
           | {"Encounter types", "Bed categories", "Not triaged", "per hour", "per day", "Level %(n)s",
              "Collected by", "Month", "Reason", "Rejected at", "Sample type", "Visit", "Outpatient", "Inpatient",
              "Emergency", "Critical", "Abnormal", "Normal", "Stat", "Current", "Past", "Clinical reports",
              "Vital signs", "Medication", "All prescriptions", "Check in", "Register & check in", "Mark completed",
              "Cancel", "No-show", "Restore", "Restore this record?", "Avg oocytes"}
           | {x for row in diagnostics.DEFAULT_SETTINGS for x in row[2:] if x}
           | dict_texts("kpis", {"name", "formula"}) | {"Patient safety", "Infection control", "Timely response",
                                                        "Outcomes and flow"})
    return out


def variable_texts():
    """Texts passed to tr() / bi() through a variable (not seen by template_texts)."""
    from .ipd.summary import SECTIONS
    from .privacy import LEGAL_BASES
    from . import appointments, billing, encounters, insurance
    from .fields import FIELDS
    from .einvoice import KINDS
    statuses = (set(appointments.STATUSES) | set(encounters.STATUSES) | set(billing.STATUSES)
                | set(insurance.CLAIM_STATUSES) | {"Eligible", "Ineligible", "Error", "Pending"}
                | set(billing.BILL_TYPES) | {"Self pay", "Insurance", "Corporate"} | set(encounters.TYPES.values())
                | {"Male", "Female", "Other", "Inactive", "Deceased"} | {f.label for f in FIELDS})
    from . import er, ews, mar, nursing
    from .inventory import PANELS
    from .ipd import PRIORITIES as ADMISSION_PRIORITIES
    from .orders import PRIORITIES as ORDER_PRIORITIES
    ward = (set(nursing.TRIAGE_LEVELS.values()) | set(nursing.TABS.values()) | set(mar.STATUSES) | set(mar.KINDS) | set(er.ARRIVAL_MODES)
            | set(er.DISPOSITIONS) | set(er.DISPOSITIONS.values()) | {"Admitted"} | set(er.CODE_OUTCOMES)
            | set(ews.RISKS) | set(ews.RESPONSE.values()) | {"Incomplete", "Not scored"} | set(PANELS.values())
            | set(ADMISSION_PRIORITIES) | set(ORDER_PRIORITIES) | {"Stopped", "Active", "Verified", "Cancelled",
                                                                   "Discharge advised", "Discharged"})
    from . import blood_bank
    from .blood_bank.donors import DONOR_ID_TYPES
    from .blood_bank import lab_tests as _bb_lab, processing as _bb_processing, units as _bb_units
    from .blood_bank import patient_lab as _bb_xlab, requests as _bb_req
    from . import cssd as _cssd
    from .cssd import process as _cssd_process, qc as _cssd_qc
    from .cssd import loaners as _cssd_loan, quality as _cssd_nc, requests as _cssd_req
    from .emr import FOLLOW_UP as _fu, FOLLOW_UP_INTERVALS as _fu_int
    from .nursing import INTAKE_ACTIVITY as _act, INTAKE_USE as _use
    from . import obstetrics as _ob, labour as _lab, postnatal as _pn, nicu as _nicu, icu as _icu, clinpharm as _cp, pom as _pom, controlled as _cd, compounding as _cmp, protocols as _prot, pathology as _path, microbiology as _mb, mortuary as _mo, medrecords as _mr, rehab as _rh, contracts as _pc, oncology as _onc, bill_cancel as _bc, cashier as _cs, corporate as _corp, reconcile as _rec, pettycash as _pcash, gl as _gl, gl_post as _glp, gl_reports as _glr, hr as _hr, hr_plan as _hrp, hr_recruit as _hrr, hr_payroll as _hpay, hr_perf as _hperf, hr_exit as _hexit, lab_qc as _lqc, dietary as _diet, dialysis as _hd, dialysis_orders as _hdo, dialysis_billing as _hdb, ambulance as _amb, homecare as _hc, telemedicine as _tm, rpm as _rpm, assets as _ast, assets_pm as _apm, helpdesk as _hdk, sw_licences as _swl, frontdesk as _fd, facilities as _fac, bi_builder as _bi, icu_bundles as _icub, rad_safety as _rads, onc_ext as _oncx, governance as _gov, portal_extras as _px, hr_attendance as _hra, icu_infusions as _inf, icu as _icu2, dialysis_ext as _dx, fields as _flds
    bb_texts = (set(blood_bank.PRODUCT_CATEGORIES) | set(blood_bank.BAG_SYSTEMS) | set(blood_bank.ANSWER_TYPES)
                | set(blood_bank.DEFERRAL_TYPES) | set(blood_bank.DONOR_TYPES) | set(blood_bank.DONOR_STATUSES)
                | set(blood_bank.DONATION_STATUSES) | set(blood_bank.ARM_INSPECTIONS) | set(DONOR_ID_TYPES)
                | set(blood_bank.COLLECTION_OUTCOMES) | set(blood_bank.DONOR_REACTIONS) | set(blood_bank.UNIT_STATUSES)
                | set(blood_bank.RH_TYPES) | set(blood_bank.TTI_RESULTS) | set(blood_bank.DISCARD_REASONS)
                | set(blood_bank.MANUAL_STATUSES) | set(_bb_processing.TABS.values()) | set(_bb_units.TABS.values())
                | set(blood_bank.RESULT_SOURCES) | set(blood_bank.RESULT_STATUSES) | set(_bb_lab.TABS.values())
                | set(blood_bank.REQUEST_PRIORITIES) | set(blood_bank.REQUEST_CATEGORIES) | set(blood_bank.ANTIBODY_SCREENS)
                | set(blood_bank.XM_METHODS) | set(blood_bank.XM_RESULTS) | set(blood_bank.SAMPLE_STATUSES)
                | set(blood_bank.XM_STATUSES) | set(_bb_req.TABS.values()) | set(_bb_xlab.TABS.values())
                | set(blood_bank.ISSUE_STATUSES) | set(blood_bank.VITAL_STAGES) | set(blood_bank.REACTION_TYPES)
                | set(blood_bank.REACTION_SEVERITIES)
                | set(_cssd.MACHINE_KINDS) | set(_cssd.COPY_STATUSES) | set(_cssd.PACK_STATUSES) | set(_cssd.LOAD_STATUSES)
                | set(_cssd.BI_RESULTS) | set(_cssd.PASS_FAIL) | set(_cssd_process.TABS.values())
                | set(_cssd.EVENTS) | set(_cssd.LOCATION_KINDS) | set(_cssd.CHECK_STAGES) | set(_cssd.INSPECTION_RESULTS)
                | {t for _s, t in _cssd.SEED_CHECKLIST} | set(_cssd_qc.QC_TESTS) | set(_cssd_qc.REPAIR_STATUSES)
                | set(_cssd_req.REQUEST_STATUSES) | set(_cssd_req.PRIORITIES) | set(_cssd_loan.LOANER_STATUSES)
                | set(_cssd_nc.NC_KINDS) | set(_cssd_nc.NOTICE_KINDS) | {"Open", "Closed"}
                | set(_fu) | set(_fu_int) | set(_use) | set(_act)
                | set(_ob.RISK_LEVEL) | set(_ob.RISK_LEVELS) | {x + ' risk' for x in _ob.RISK_LEVELS}
                | set(_ob.DERIVED_FLAGS) | set(_ob.TEST_STATUSES) | set(_ob.OUTCOMES) | set(_ob.MANAGEMENT)
                | set(_ob.MTP_STATUSES) | set(_ob.MTP_METHODS) | set(_ob.MTP_LIMIT)
                | set(_lab.STATUSES) | set(_lab.MEMBRANES) | set(_lab.LIQUOR) | set(_lab.URINE) | set(_lab.ALERTS)
                | set(_lab.MODES) | set(_lab.PRESENTATIONS) | set(_lab.PLACENTA) | set(_lab.THIRD_STAGE)
                | set(_lab.PERINEUM) | set(_lab.OUTCOMES) | set(_lab.RESUSCITATION) | set(_lab.APGAR_PARTS)
                | set(_lab.FLAGS) | set(_lab.STILLBIRTH_TYPES) | set(_lab.DEATH_KINDS)
                | {c[0] for c in _pn.CONTACTS} | set(_pn.CONTACT_STATUSES) | set(_pn.UTERUS) | set(_pn.LOCHIA)
                | set(_pn.WOUND) | set(_pn.BREASTFEEDING) | set(_pn.FEEDING) | set(_pn.JAUNDICE) | set(_pn.CORD)
                | set(_pn.METABOLIC) | set(_pn.HEARING) | set(_pn.CCHD) | set(_pn.MOTHER_FLAGS) | set(_pn.BABY_FLAGS)
                | set(_nicu.STATUSES) | set(_nicu.SUPPORT) | set(_nicu.FEEDS) | set(_nicu.ALERTS)
                | set(_nicu.SCREEN_KINDS) | set(_nicu.SCREEN_RESULTS) | set(_nicu.DUE_STATUSES)
                | set(_icu.STATUSES) | set(_icu.SOURCES) | set(_icu.SUPPORT) | set(_icu.VENT_MODES)
                | set(_icu.VASOPRESSORS) | set(_icu.DEVICES) | set(_icu.ALERTS)
                | set(_cp.DECISIONS) | set(_cp.INTERVENTIONS) | set(_cp.RESPONSES) | set(_cp.QUEUE_TABS) | set(_cp.POM_TABS)
                | set(_pom.DECISIONS) | set(_pom.CONDITIONS) | set(_pom.PHARM_STATUSES) | set(_pom.DISPOSITIONS) | {_pom.SUPPLY}
                | set(_cd.CLASSES) | set(_cd.WASTE_REASONS) | set(_cd.SHIFTS)
                | set(_cmp.KINDS) | set(_cmp.STATUSES) | set(_cmp.DILUENTS) | set(_cmp.ROUTES) | {x[3] for x in _cmp.TPN_FIELDS}
                | set(_prot.PCA_DRUGS) | set(_prot.PCA_UNITS) | set(_prot.LIMIT_KINDS) | set(_prot.POSS.values()) | set(_prot.PCA_ALERTS)
                | set(_prot.AMR_DECISIONS) | set(_prot.REVIEW_DECISIONS) | set(_prot.SERIOUSNESS) | set(_prot.OUTCOMES) | set(_prot.ACTIONS_TAKEN) | set(_prot.CAUSALITY)
                | set(_path.SUBCATEGORIES) | set(_path.KINDS) | set(_path.STATUSES) | set(_path.FIXATIVES) | set(_path.SLIDE_KINDS) | set(_path.STAINS)
                | set(_path.SYNOPTIC_FIELDS) | set(_path.ADEQUACY) | set(_path.CATEGORIES) | set(_path.ADDENDUM_KINDS) | {'To accession', 'Open', 'Requested', 'Ready'}
                | set(_pc.SHARE_TYPES) | set(_bc.STATUSES) | set(_corp.STATEMENT_STATUSES) | set(_rec.DEPOSIT_STATUSES) | set(_pcash.CATEGORIES) | set(_gl.TYPES) | set(_glp.SOURCES) | set(_glr.VAT_BOXES) | set(_hr.ID_TYPES) | set(_hr.CONTRACT_TYPES) | set(_hr.STATUSES) | set(_hr.LEAVE_STATUSES) | set(_hr.GENDERS) | {x[1] for x in _hr.SEED_LEAVE_TYPES} | {'ID / Iqama', 'Passport', 'Contract', 'Probation', 'Waiting'} | set(_hr.APPROVAL_ROLES) | set(_hrp.BUDGET_STATUSES) | set(_hrr.REQ_STATUSES) | set(_hpay.RUN_STATUSES) | set(_hperf.COMPETENCIES) | set(_hexit.KINDS) | set(_lqc.LEVELS) | set(_lqc.RUN_STATUSES) | set(_lqc.EQA_OUTCOMES) | set(_lqc.RULE_TEXT.values())
                | set(_diet.CATEGORIES) | set(_diet.CONSISTENCIES) | set(_diet.MEAL_SLOTS) | set(_diet.TRAY_STATUSES)
                | set(_diet.ORDER_STATUSES) | set(_diet.WEIGHT_LOSS) | set(_diet.RISK_LEVELS) | set(_diet.SCREEN_STATES)
                | set(_diet.ORDER_SOURCES) | set(_diet.CONSULT_STATUSES) | set(_diet.ALLERGEN_GROUPS) | set(_diet.MEAL_KINDS)
                | set(_diet.MEAL_REQUEST_STATUSES) | set(_diet.REQUEST_KINDS) | set(_diet.REQUEST_STATUSES) | {'Diet requests'} | {t for _v, t in _diet.NRS_STATUS} | {t for _v, t in _diet.NRS_SEVERITY}
                | {'At nutritional risk (NRS-2002 ≥ 3)', 'Not at risk', 'Doctor', 'Nurse'}
                | {"All", "Screening due", "No diet order", "High risk", "NPO", "Food allergy"}
                | set(_hd.ZONES) | set(_hd.SEROLOGY) | set(_hd.PATIENT_STATUSES) | set(_hd.ACCESS_KINDS)
                | set(_hd.ACCESS_STATUSES) | set(_hd.ACCESS_CHECKS) | set(_hd.SHIFTS) | set(_hd.SESSION_STATUSES)
                | set(_hd.SAMPLE_POINTS) | set(_hd.QC_STATUSES) | set(_hd.HBV_STATUSES) | set(_hdo.MODALITIES) | set(_hdo.WEEKDAYS) | set(_hdo.ORDER_STATUSES) | set(_hdo.MED_SCHEDULES) | set(_hdb.SECTIONS) | {'Consumable', 'Medicine', 'Active', 'Expired', 'Used up', 'Running out', 'Cancelled', 'Insurance', 'Self pay', 'Corporate', 'Dialysis'} | {'Admission serology: HBsAg, anti-HBc, anti-HBs, anti-HCV, ALT', 'HBsAg (monthly – HBV susceptible)', 'Anti-HBs (yearly)', 'ALT (monthly – anti-HCV negative)', 'Anti-HCV (every 6 months)', 'Total chlorine (daily)', 'Bacterial culture (monthly)', 'Endotoxin (monthly)', 'Endotoxin at the action level (0.125 EU/mL)', 'Bacteria at the action level (50 CFU/mL)'} | set(_hexit.EOS_RULES) | set(_hexit.STATUSES) | set(_hexit.CLEARANCE) | set(_hexit.SETTLEMENT_STATUSES) | {'settlement'} | set(_hperf.APPRAISAL_STATUSES) | set(_hperf.PROBATION_RECS) | set(_hperf.DISCIPLINE_LEVELS) | set(_hperf.LETTER_KINDS) | set(_hperf.LETTER_STATUSES) | {x[1] for x in _hperf.OVERALL} | set(_hpay.LOAN_STATUSES) | set(_hrr.REASONS) | set(_hrr.STAGES) | set(_hrr.SOURCES) | set(_hrr.CRITERIA) | set(_hrr.RECOMMENDATIONS) | set(_hrr.OFFER_STATUSES) | set(_hrr.ONBOARDING) | {'In person', 'Video call', 'Phone', 'Scheduled', 'Done'} | {'No open period to post into.'} | set(_gl.CLOSE_CHECKS) | set(_gl.JOURNAL_STATUSES) | {'Open', 'Closed'} | set(_pcash.VOUCHER_STATUSES) | {'Submitted', 'Paid', 'Returned'} | set(_rec.SETTLEMENT_STATUSES) | set(_corp.AGE_BANDS) | set(_cs.SHIFT_STATUSES) | set(_flds.LOOKUP_CATEGORIES['bill_cancel_reason'][1]) | set(_onc.INTENTS) | set(_onc.EPISODE_STATUSES) | set(_onc.STAGE_BASIS) | set(_onc.ROLES) | set(_onc.CYCLE_STATUSES)
                | set(_onc.CTCAE_TERMS) | set(_onc.RESPONSES) | set(_onc.EDUCATION) | set(_onc.EMETO) | {r[1] for r in _onc.SEED_REGIMENS}
                | set(_path.CASE_TYPES) | set(_path.CONCORDANCE) | set(_path.REVIEW_DECISIONS) | set(_path.IMAGE_KINDS) | set(_path.BOARD_STATUSES)
                | {t[1] for t in _path.TEMPLATES} | {f[0] for t in _path.TEMPLATES for f in t[2]}
                | {a for t in _path.TEMPLATES for f in t[2] for a in (f[2] or '').split('|') if a}
                | set(_mb.SPECIMENS) | set(_mb.STATUSES) | set(_mb.SIGNIFICANCE) | set(_mb.MARKERS) | set(_mb.METHODS) | set(_mb.GRAMS) | {'To receive', 'Incubation due'} | set(_mb.REPORT_KINDS) | set(_mb.BOTTLE_TYPES) | set(_mb.BOTTLE_STATUSES) | set(_mb.READINGS) | set(_mb.GROUPS)
                | set(_mo.PLACES) | set(_mo.MANNERS) | set(_mo.PREGNANCY) | set(_mo.AUTOPSY) | set(_mo.RELEASE_TO) | set(_mo.STATUSES) | set(_mo.BODY_STATUSES) | set(_mo.SOURCES.values()) | {'To register', 'Certificate due', 'In mortuary', 'Released', 'All', 'Not certified'}
                | set(_mr.KINDS.values()) | set(_mr.REQUESTERS) | set(_mr.ITEMS) | set(_mr.DELIVERY) | set(_mr.ROI_STATUSES) | set(_mr.QUERY_STATUSES) | {'To code', 'Coded', 'Open', 'Closed'}
                | set(_rh.DISCIPLINES) | set(_rh.DISCIPLINES.values()) | set(_rh.URGENCY) | set(_rh.STATUSES) | set(_rh.GOAL_STATUSES) | set(_rh.APPT_STATUSES) | set(_rh.ATTENDANCE) | set(_rh.ASSESSMENT_KINDS) | {b[0] for b in _rh.BARTHEL} | set(_rh.FOIS) | set(_rh.APPROVAL_STATUSES)
                | set(_pc.SCOPES) | set(_pc.ACTIONS) | set(_pc.ELIGIBILITY) | set(_pc.ORDER_STATUSES)
                | set(_icu.CHRONIC) | {x[3] for x in _icu.APACHE_FIELDS} | {x[3] for x in _icu.SOFA_FIELDS}
                | {'Respiration', 'Coagulation', 'Liver', 'Cardiovascular', 'Central nervous system', 'Renal'}
                | {'First ROP eye exam', 'Cranial ultrasound (days 3–7)', 'Cranial ultrasound (36 weeks corrected)', 'Hearing screen before discharge'}
                | {"OK", "Due", "Failed", "Damaged", "Missing"}
                | set(_amb.VEHICLE_TYPES) | set(_amb.VEHICLE_STATUSES) | set(_amb.SECTIONS)
                | set(_amb.SHIFTS) | set(_amb.LINE_RESULTS) | set(_amb.CHECK_RESULTS) | set(_amb.EMS_SERVICES)
                | set(_amb.SERVICE_LEVELS) | set(_amb.URGENCIES) | set(_amb.REQUEST_SOURCES)
                | set(_amb.REQUEST_STATUSES) | set(_amb.TRIP_STATUSES) | set(_amb.EMS_ROLES)
                | set(_amb.CREW_ROLES) | set(_amb.CERT_CODES) | set(_amb.ROSTER_STATUSES)
                | set(_amb.TRANSFER_STATUSES) | set(_amb.RSTP_LEVELS) | set(_amb.TRANSFER_KINDS)
                | set(_amb.CONSCIOUSNESS) | set(_amb.OXYGEN_SOURCE) | set(_amb.TRANSFER_CHECKLIST)
                | set(_amb.MAINT_KINDS) | set(_amb.WO_STATUSES) | set(_amb.DISINFECTION_METHODS)
                | set(_hc.CARE_LEVELS) | set(_hc.ENROLMENT_STATUSES) | set(_hc.VISIT_KINDS) | set(_hc.VISIT_STATUSES)
                | set(_hc.MISSED_REASONS) | set(_hc.BAG_STATES) | set(_hc.MED_SOURCES) | set(_hc.MED_ACTIONS)
                | {item for item, _kind in _hc.BAG_SEED}
                | set(_tm.TM_MODES) | set(_tm.TM_STATUSES)
                | set(_rpm.RPM_STATUSES) | set(_rpm.CONSENT_METHODS) | set(_rpm.END_REASONS)
                | set(_rpm.ALERT_LEVELS) | set(_rpm.ALERT_STATUSES) | set(_rpm.ALERT_ACTIONS)
                | set(_ast.ASSET_CLASSES) | set(_ast.STATUSES) | set(_ast.OWNERSHIPS) | set(_ast.IT_KINDS) | set(_ast.DATA_CLASSES)
                | set(_ast.RISK_LEVELS) | set(_ast.ELECTRICAL) | set(_ast.CONTRACT_KINDS) | set(_ast.CONTRACT_STATUSES) | set(_ast.DISPOSAL_REASONS)
                | set(_apm.PM_KINDS) | set(_apm.WO_KINDS) | set(_apm.WO_STATUSES) | set(_apm.RECALL_ACTIONS) | set(_apm.DISPOSAL_METHODS)
                | set(_apm.WIPE_METHODS) | {"Due", "Overdue", "OK", "Inactive", "Affected", "Not affected", "Requested", "Approved",
                   "Rejected", "Disposed", "Past its useful life", "Repairs above half its cost", "3 or more failures in 12 months",
                   "My tickets", "Biomedical tickets", "IT tickets"}
                | set(_hdk.TEAMS) | set(_hdk.PRIORITIES) | set(_hdk.STATUSES) | set(_hdk.HOLD_REASONS) | set(_hdk.ROOT_CAUSES)
                | set(_swl.TYPES)
                | set(_fd.WEEKDAYS) | set(_fd.SESSION_KINDS) | set(_fd.BLOCK_REASONS) | set(_fd.TIME_PREFS) | set(_fd.WAIT_PRIORITIES)
                | set(_fd.WAIT_STATUSES) | set(_fd.RESTRICT_LEVELS) | set(_fd.BREAK_REASONS) | set(_fd.REFERRAL_SOURCES)
                | {x for pair in _fd.REVERSE.values() for x in pair} | set(_fd.REVERSE) | {"Relative", "Ward"}
                | set(_fac.RISKS) | set(_fac.CLEAN_CHECKLIST) | set(_fac.INSPECT_ITEMS) | set(_fac.LINEN_CATEGORIES)
                | set(_fac.WASTE_CATEGORIES) | set(_fac.WASTE_CATEGORIES.values()) | set(_fac.FAC_SYSTEMS) | set(_fac.FREQUENCIES)
                | {"Routine", "Re-clean", "Pending", "Done", "Missed", "Received", "Clean", "Handed over", "Closed", "Pass", "Fail",
                   "Purchase", "Issue", "Condemn", "Facilities"}
                | {d["label"] for d in _bi.DATASETS.values()} | {c["label"] for d in _bi.DATASETS.values() for c in d["columns"].values()}
                | {m[0] for d in _bi.DATASETS.values() for m in d["measures"].values()} | _bi.moh_texts()
                | {"Draft", "Approved", "Submitted", "Report"}
                | {i for b in _icub.BUNDLES.values() for i in b["items"]} | set(_icub.ANSWERS) | set(_icub.SAT_EXCLUSIONS)
                | set(_icub.SAT_FAILURES) | set(_icub.SAT_OUTCOMES) | set(_icub.SBT_OUTCOMES)
                | set(_rads.PREGNANCY) | set(_rads.FINDING_LEVELS) | set(_rads.CALL_METHODS) | set(_rads.DOWN_REASONS)
                | set(_rads.DEFAULT_MINUTES) | {m for m, _u in _rads.DOSE_MEASURES.values()}
                | set(_oncx.RT_INTENTS) | set(_oncx.RT_TECHNIQUES) | set(_oncx.RT_IMAGING) | set(_oncx.RT_STATUSES)
                | set(_oncx.BOARD_DECISIONS) | set(_oncx.DISCIPLINES) | set(_oncx.FU_STATUSES) | set(_oncx.RECURRENCE)
                | {"Scheduled", "Held", "Cancelled", "Pending", "Accepted", "Rejected", "Booked", "VAP", "CLABSI", "CAUTI"}
                | set(_gov.DATA_CATEGORIES) | set(_gov.LEVELS) | set(_gov.SDAIA_CONTENTS) | set(_gov.NOTIFY_METHODS)
                | set(_gov.BREACH_STATUSES) | set(_gov.PROFESSIONS) | set(_gov.MOMENTS) | set(_gov.HH_ACTIONS) | set(_gov.ACC_RESULTS)
                | {"SDAIA due", "SDAIA overdue", "Patients to notify"}
                | set(_px.SURVEY_QUESTIONS) | set(_px.CHOICES_0_3) | {i["label"] for i in _px.INSTRUMENTS.values()}
                | {x for i in _px.INSTRUMENTS.values() for x in i["items"]} | {b for i in _px.INSTRUMENTS.values() for _c, b in i["bands"]}
                | {"Completed", "Expired"}
                | set(_hra.RELIGIONS) | set(_hra.OT_STATUSES) | {"Self", "Manual", "Day above 8 hours", "Week above 48 hours",
                   "Ramadan day above 6 hours", "Ramadan week above 36 hours", "Founding Day", "National Day", "Morning", "Evening",
                   "Night", "Day (office)", "Long day"}
                | set(_inf.STANDARD) | set(_icu2.UNITS) | set(_icu2.RHYTHMS) | set(_icu2.UNIT_ALERTS) | {"Dose changed", "Stopped"}
                | {m[0] for m in _dx.MARKERS.values()} | set(_dx.PD_KINDS) | set(_dx.EFFLUENT) | set(_dx.EXIT_SITE) | set(_dx.MODALITIES)
                | {"Low", "High", "In target", "Kt/V", "URR %", "Unit", "Patient"}
                | {"Temporary", "Permanent", "None", "e-Questionnaire", "Manual", "Pending verification", "Verified",
                   "Deferred", "Fit", "Questionnaire", "Physical exam", "TTI reactive", "Yes", "No"})
    return (screen_value_texts() | {label for _k, label, *_ in SECTIONS} | set(LEGAL_BASES) | {"New visit", "Follow-up visit"}
            | {f"{k} tax invoice" for k in KINDS} | statuses | ward | bb_texts | clinical_texts() | surgical_texts() | ivf_texts() | inpatient_texts() | management_texts() | setup_texts())


# Modules whose messages (flash / RuleError / abort texts) must have Arabic: grows slice by slice (55b-1, 55b-2 …).
MESSAGE_MODULES = ("i18n", "errors", "sites", "site_masters", "consent_versions", "groupchart", "auth", "users", "dashboard", "patients", "appointments", "encounters", "billing",
                   "fields", "orders", "merge", "nphies_fhir",
                   # 55b-3: ward and front line
                   "nursing", "nursing_shift", "mar", "intake_output", "er", "ews", "pharmacy", "indents",
                   "verbal_orders", "downtime", "vitals_master",
                   # 55b-4a: EMR and diagnostics
                   "emr", "diagnostics", "lab", "imaging", "clinical_notes", "critical", "allergies", "order_sets",
                   "interactions", "lab_rejections", "assessments",
                   # 55b-4b: dental and operation theatre
                   "dental", "dental_lab", "ot", "ot_tariff", "ot_pac", "ot_schedule", "ot_case", "ot_billing",
                   # 55b-4c: IVF
                   "ivf", "ivf_cycles", "ivf_lab", "ivf_billing", "ivf_donors", "ivf_consents",
                   # 55b-5a: inpatients
                   "ipd", "ipd.setup", "ipd.emr", "ipd.adt_views", "ipd.billing", "ipd.transfers",
                   "ipd.housekeeping", "ipd.summary",
                   # 55b-5b: insurance, reports, quality, privacy
                   "insurance", "nphies", "reports", "incidents", "infection", "kpis", "privacy", "retention",
                   # 55b-5c: setup screens
                   "master", "services", "drugs", "clinical_master", "vitals_master", "form_templates", "encounter_types", "numbering",
                   "price_lists", "codesets", "einvoice", "settings", "users", "employees", "doctors", "identity",
                   "recycle", "inventory", "inv_master", "purchase", "receiving", "payables", "stock", "vendors",
                   "consignment", "diag_master", "interactions",
                   # 58a: Blood Bank
                   "blood_bank", "blood_bank.masters", "blood_bank.donors",
                   # 58b: Blood Bank collection, processing and stock
                   "blood_bank.collection", "blood_bank.processing", "blood_bank.units", "blood_bank.lab_tests",
                   "blood_bank.requests", "blood_bank.patient_lab", "blood_bank.issue", "blood_bank.transfusion",
                   # 59: CSSD
                   "cssd", "cssd.masters", "cssd.process", "cssd.qc", "cssd.requests", "cssd.loaners", "cssd.quality", "cssd.dashboard",
                    # M1: Obstetrics / antenatal care
                    "obstetrics", "labour", "postnatal", "nicu", "icu", "clinpharm", "pom", "controlled", "compounding", "protocols", "pathology", "microbiology", "mortuary", "medrecords", "rehab", "contracts", "oncology", "bill_cancel", "cashier", "receipts", "advances", "corporate", "reconcile", "pettycash", "gl", "gl_post", "gl_reports", "hr", "hr_plan", "hr_recruit", "hr_payroll", "hr_perf", "hr_exit", "lab_qc", "dietary", "dialysis", "dialysis_orders", "dialysis_billing", "ambulance", "homecare", "telemedicine", "rpm", "assets", "assets_pm", "helpdesk", "sw_licences", "frontdesk", "facilities", "bi_builder", "portal", "icu_bundles", "rad_safety", "onc_ext", "governance", "portal_extras", "hr_attendance", "icu_infusions", "dialysis_ext", "kiosk", "gl_extras", "mobile", "uploads")
MESSAGE_CALLS = {"flash", "RuleError", "abort", "json_error"}


def _flat(node):
    """The parts of a message expression: str literals, and None for each value (f-string field, variable, call)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.JoinedStr):
        out = []
        for part in node.values:
            out.extend([str(part.value)] if isinstance(part, ast.Constant) else [None])
        return out
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _flat(node.left), _flat(node.right)
        if left is not None and right is not None and any(isinstance(x, str) for x in left + right):
            return left + right
    return None


def _message_keys(node):
    """Catalogue keys of a message argument: a literal, an f-string or a concatenation ({0}, {1} … for its values);
    each side of `a or b` and of `a if c else b`."""
    if isinstance(node, ast.BoolOp):
        return [k for v in node.values for k in _message_keys(v)]
    if isinstance(node, ast.IfExp):
        return _message_keys(node.body) + _message_keys(node.orelse)
    parts = _flat(node)
    if not parts or not any(isinstance(x, str) for x in parts):
        return []
    out, n = [], 0
    for x in parts:
        if x is None:
            out.append("{%d}" % n)
            n += 1
        else:
            out.append(x)
    return ["".join(out)]


MESSAGE_LISTS = ("errors", "problems", "warnings", "issues", "out")
# functions that return a reason shown to the user (e.g. password_problem, couple_visit_error, check_value)
MESSAGE_RETURNS = re.compile(r"(problem|problems|_error)$|^check_value$")


def python_messages(modules=None):
    """{message key: [module]} of flash("…"), RuleError("…"), abort(code, "…") and json_error("…") calls, and of the
    validation lists a form flashes afterwards (`errors.append("…")`, `problems.append("…")`)."""
    names = modules if modules is not None else MESSAGE_MODULES
    found = {}
    for name in names:
        path = os.path.join(_HERE, *name.split(".")) + ".py"
        if not os.path.exists(path):  # a package: its __init__.py
            path = os.path.join(_HERE, *name.split("."), "__init__.py")
        if not os.path.exists(path):
            raise FileNotFoundError(f"MESSAGE_MODULES names a missing module: {name}")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        for fdef in ast.walk(tree):
            if isinstance(fdef, ast.FunctionDef) and MESSAGE_RETURNS.search(fdef.name):
                for ret in ast.walk(fdef):
                    if isinstance(ret, ast.Return) and ret.value is not None:
                        for key in _message_keys(ret.value):
                            if re.search("[A-Za-z]{2} [A-Za-z]", key) and key.strip() != "{0}":
                                found.setdefault(key, []).append(name)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            # form validation lists shown later as flashed errors: errors.append("…") / problems.append("…")
            listed = (fn == "append" and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name)
                      and node.func.value.id in MESSAGE_LISTS and node.args)
            if not listed and (fn not in MESSAGE_CALLS or not node.args):
                continue
            arg = node.args[1] if fn == "abort" and len(node.args) > 1 else node.args[0]
            for key in _message_keys(arg):
                if re.search("[A-Za-z]{2}", key) and key.strip() != "{0}":
                    found.setdefault(key, []).append(name)
    from .errors import MESSAGES
    for text in MESSAGES.values():
        found.setdefault(text, []).append("errors")
    return found


JS_CALL = re.compile(r"""\bhmsT\(\s*(?P<q>["'])(?P<text>(?:\\.|(?!(?P=q)).)+)(?P=q)\s*\)""")


def js_texts():
    """English texts the scripts look up with hmsT('…')."""
    folder = os.path.join(_HERE, "static")
    out = set()
    for name in os.listdir(folder):
        if name.endswith(".js"):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                for m in JS_CALL.finditer(f.read()):
                    out.add(m.group("text").replace("\\'", "'").replace('\\"', '"'))
    return out


_js = {}


def js_catalogue(code=None):
    """{English: translation} of the script texts for base.html (empty in English)."""
    code = code or lang()
    if code == "en":
        return {}
    if code not in _js:
        cat = catalogue(code)
        _js[code] = {t: cat[t] for t in sorted(js_texts()) if t in cat}
    return _js[code]


def clinical_texts():
    """Values of the clinical modules shown through tr() (55b-4)."""
    from . import allergies, critical, diagnostics, emr, imaging, interactions, lab, lab_rejections
    return (set(emr.TABS.values()) | set(diagnostics.SECTIONS) | set(diagnostics.LAB_STEPS)
            | set(diagnostics.IMAGING_STEPS) | set(diagnostics.FLAG_LABEL.values()) | {label for _k, label, _s in imaging.TABS}
            | set(lab.LOG_STATUSES) | set(critical.METHODS) | set(allergies.TYPES) | set(allergies.SEVERITIES)
            | set(allergies.CLOSE_STATUS) | set(allergies.REACTIONS) | set(interactions.SEVERITIES)
            | set(lab_rejections.STAGES) | {"Draft", "Pending", "Resulted", "Rejected", "Ordered", "Collected",
                                           "Authorised", "Notified", "Acknowledged", "Open", "Interaction",
                                           "Duplicate", "Inpatient", "Emergency", "Outpatient"})


def surgical_texts():
    """Values of dental and the operation theatre shown through tr() (55b-4b)."""
    from . import dental, dental_lab, ot, ot_case, ot_pac, ot_schedule, ot_tariff
    return (set(dental.SURFACES.values()) | set(dental.QUICK) | set(dental_lab.LAB_STATUS) | set(dental_lab.IMPRESSIONS)
            | set(dental_lab.ITEMS) | set(dental_lab.PRIORITIES) | set(dental_lab.TRYIN_RESULTS.values())
            | set(ot.STATUSES) | set(ot.URGENCIES) | set(ot_tariff.PARTS.values()) | set(ot_tariff.GRADES)
            | set(ot_tariff.SIDES) | set(ot_pac.DECISIONS) | set(ot_pac.COMORBIDITIES) | set(ot_pac.KINDS.values())
            | {t for _k, t in ot_schedule.CHECKS} | {t for _k, t in ot_case.SIGN_IN + ot_case.TIME_OUT + ot_case.SIGN_OUT}
            | set(ot_case.AIRWAYS) | set(ot_case.DESTINATIONS)
            | {"Active", "Resolved", "Planned", "Done", "Cancelled", "Signed", "Pending", "Withdrawn", "In-house",
               "External"})


def ivf_texts():
    """Values of IVF shown through tr() (55b-4c)."""
    from . import ivf_billing, ivf_consents, ivf_cycles, ivf_donors, ivf_lab
    return (set(ivf_cycles.CYCLE_TYPES) | set(ivf_cycles.STATUS_LABEL.values()) | set(ivf_cycles.SPERM_SOURCES)
            | set(ivf_cycles.DIFFICULTY) | set(ivf_cycles.DAY1) | set(ivf_cycles.END_STATES) | set(ivf_cycles.END_STATES.values())
            | set(ivf_lab.SPERM_SOURCES) | set(ivf_lab.PREP_METHODS) | set(ivf_lab.BOOKING_KINDS)
            | set(ivf_billing.STAGES.values()) | set(ivf_donors.DONOR_TYPES) | set(ivf_donors.STATUSES)
            | set(ivf_consents.SIGNERS.values()) | {v[0] for v in ivf_consents.KINDS.values()}
            | {"Active", "Unlinked", "Planned", "Stimulation", "Culture", "Transferred", "Completed", "Cancelled",
               "Frozen", "Used", "Discarded", "Arrested", "Prepared", "Signed", "Withdrawn", "Pending", "Booked", "Done",
               "Normal", "Abnormal", "Released", "Quarantine"})


def inpatient_texts():
    """Values of the inpatient modules shown through tr() (55b-5a)."""
    from . import ipd
    return (set(ipd.BASES) | set(ipd.PRIORITIES) | set(ipd.TRANSFER_TYPES) | set(ipd.EXTRA) | set(ipd.ADM_TYPES)
            | set(ipd.DISCHARGE_TYPES) | set(ipd.CURRENT) | set(ipd.OCCUPANCY) | set(ipd.BED_STATES) | set(ipd.GENDERS)
            | {"Discharged", "Cancelled", "Pending", "In progress", "Done", "Rejected", "Completed", "Draft",
               "Verified", "Requested", "Acknowledged", "Admitted"})


def management_texts():
    """Values of insurance, quality and privacy shown through tr() (55b-5b)."""
    from . import incidents, infection, insurance, nphies, privacy
    return (set(insurance.PREAUTH_STATUSES) | set(insurance.PREAUTH_SOURCES) | set(insurance.CLAIM_STATUSES)
            | set(nphies.MSG_TYPES) | set(nphies.MSG_STATUSES) | {"Sending"} | set(incidents.KINDS) | set(incidents.HARMS)
            | set(incidents.STATUSES) | set(incidents.ACTION_KINDS) | set(infection.TYPES) | set(infection.HAI_TYPES)
            | set(infection.HAI_STATUSES) | set(privacy.METHODS) | set(privacy.GIVEN_BY)
            | {"Informed", "Given", "Declined", "Withdrawn", "Open", "Done", "Ended", "Active", "Eligible",
               "Ineligible", "Error", "Pending"})


# Modules whose render_template("inv/…") calls pass display texts (titles, column headings, tabs, buttons) (55b-5c).
SCREEN_MODULES = ("purchase", "receiving", "payables", "stock", "vendors", "inv_master", "consignment")
SCREEN_KWARGS = {"title", "help", "subtitle", "empty", "search_hint", "lines_title", "cols", "new", "buttons", "facts",
                 "totals", "fields", "tabs", "actions", "extra", "label"}
_CODE_LIKE = re.compile(r"^[a-z0-9_./:\-]*$|^%|^#")


def screen_texts(modules=None):
    """Display texts passed to the generic inventory screens (inv/list, inv/doc_form, inv/doc_view)."""
    found = set()
    for name in modules if modules is not None else SCREEN_MODULES:
        path = os.path.join(_HERE, name + ".py")
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read())
        consts = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                consts[node.targets[0].id] = node.value

        def collect(node, depth=0):
            if depth > 3:
                return
            for sub in ast.walk(node):
                if isinstance(sub, ast.Name) and sub.id in consts and sub.id.isupper():
                    collect(consts[sub.id], depth + 1)
                for key in _message_keys(sub) if isinstance(sub, (ast.Constant, ast.JoinedStr)) else []:
                    if (re.search("[A-Za-z]{2}", key) and not _CODE_LIKE.match(key) and key == key.strip()
                            and key != "{0}"):
                        found.add(key)

        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "render_template" and node.args):
                continue
            first = node.args[0]
            if not (isinstance(first, ast.Constant) and str(first.value).startswith("inv/")):
                continue
            for kw in node.keywords:
                if kw.arg in SCREEN_KWARGS:
                    collect(kw.value)
    return found


def setup_texts():
    """Values of the setup screens shown through tr() (55b-5c)."""
    from . import encounter_types, form_templates, inv_master, inventory, numbering, purchase, stock, vitals_master
    from .modules import USER_TYPES
    return (set(inventory.ITEM_TYPES) | set(inventory.PAYMENT_MODES) | set(inventory.STATUS_CLASS)
            | set(inv_master.STORE_TYPES) | set(vitals_master.INPUT_TYPES.values()) | set(form_templates.TYPES.values())
            | set(form_templates.VISIT_TYPES.values()) | set(form_templates.GENDERS) | set(form_templates.AGE_UNITS)
            | set(form_templates.ELEMENTS.values()) | set(encounter_types.BASE_TYPES.values()) | numbering.screen_texts() | set(stock.ADJ_REASONS)
            | set(stock.REQ_TABS) | set(purchase.PRIORITIES) | set(purchase.PR_TABS) | set(purchase.RFQ_TABS)
            | set(purchase.PO_TABS) | set(USER_TYPES) | {"Active", "Inactive"})


def missing(code="ar"):
    cat = catalogue(code)
    texts = (set(template_texts()) | module_texts() | variable_texts() | set(python_messages()) | js_texts()
             | screen_texts())
    return sorted(t for t in texts if t not in cat)


def pin_lang(code):
    """Fix the language for the rest of this request (patient prints: English layout, bilingual labels, English dates,
    whoever prints them). Returns '' so a template can call it inline."""
    g.lang = code if code in LANGUAGES else DEFAULT
    return ""


def name_ar(mrn):
    """The patient's Arabic full name (registration fields), for bilingual prints; '' when not recorded."""
    if not mrn:
        return ""
    from .db import get_db
    row = get_db().execute("SELECT full_name_ar FROM patients WHERE mrn = ?", (mrn,)).fetchone()
    return (row["full_name_ar"] or "") if row else ""


# --- Arabic digits in what users type ------------------------------------------------------
# Arabic-Indic (٠١٢…) and Eastern Arabic-Indic (۰۱۲…) digits, and the Arabic decimal point, become 0-9 / "." in every
# form, query and JSON value, so a phone, ID number, MRN, amount or barcode typed on an Arabic keyboard is stored and
# searched the same as one typed with Western digits. Letters are untouched; password fields are left as typed.
DIGITS = str.maketrans({**{chr(0x0660 + i): str(i) for i in range(10)},
                        **{chr(0x06F0 + i): str(i) for i in range(10)}, "\u066b": "."})


def western_digits(value):
    return value.translate(DIGITS) if isinstance(value, str) else value


def _keep_as_typed(key):
    return "password" in (key or "").lower()


def _norm_multidict(md):
    from werkzeug.datastructures import ImmutableMultiDict
    pairs = list(md.items(multi=True))
    if not any(isinstance(v, str) and v != v.translate(DIGITS) for _k, v in pairs):
        return md
    return ImmutableMultiDict([(k, v if _keep_as_typed(k) else western_digits(v)) for k, v in pairs])


def _norm_json(value, key=None):
    if isinstance(value, str):
        return value if _keep_as_typed(key) else western_digits(value)
    if isinstance(value, list):
        return [_norm_json(v, key) for v in value]
    if isinstance(value, dict):
        return {k: _norm_json(v, k) for k, v in value.items()}
    return value


def request_class():
    from flask import Request
    from werkzeug.utils import cached_property

    class HayahRequest(Request):
        """Request whose form / args / JSON values have Western digits (see DIGITS)."""

        @cached_property
        def args(self):
            return _norm_multidict(Request.args.__get__(self, type(self)))

        def _load_form_data(self):
            super()._load_form_data()
            self.__dict__["form"] = _norm_multidict(self.__dict__["form"])

        def get_json(self, *args, **kwargs):
            return _norm_json(super().get_json(*args, **kwargs))

    return HayahRequest


def register(app):
    app.request_class = request_class()
    app.register_blueprint(bp)
    app.jinja_env.globals.update(tr=tr, ar=ar, bi=bi, lang=lang, text_dir=text_dir, LANGUAGES=LANGUAGES,
                                 name_ar=name_ar, pin_lang=pin_lang, msg=message, js_catalogue=js_catalogue)
    app.jinja_env.filters["nice_date"] = nice_date
    app.jinja_env.filters["time12"] = time12

    @app.cli.command("i18n-missing")
    @click.option("--lang", "code", default="ar", show_default=True)
    def i18n_missing(code):
        """List interface texts that have no translation yet."""
        rows = missing(code)
        for t in rows:
            click.echo(t)
        click.echo(f"{len(rows)} text(s) without a translation in {code}.json", err=True)
