"""Patient registration field registry.

Every field on the registration form is declared here once. Admins can then switch each
field visible/hidden, mark it mandatory, rename its label and give it a default value
(Settings → Registration fields). The form, validation and patient profile all read this.

To add a new field: append a Field below. Its database column is created automatically
on the next start-up.
"""
from dataclasses import dataclass

from flask import g

from .db import get_db
from .dbapi import columns


@dataclass(frozen=True)
class Field:
    key: str                  # form name and database column
    label: str
    section: str
    type: str = "text"        # text | textarea | date | select | email | tel | checkbox | photo | list
    lookup: str | None = None  # dropdown list category for type=select
    visible: bool = True      # factory default
    mandatory: bool = False   # factory default
    lock: bool = False        # always visible + mandatory (cannot be changed)
    list: str | None = None   # for row fields of a repeating list ("documents", "insurance")
    span: int = 1             # grid columns taken on the form
    rtl: bool = False         # right-to-left text (Arabic)
    hint: str = ""            # shown on the settings page


SECTIONS = {
    "personal": "Personal details",
    "identification": "Identification",
    "contact_home": "Contact – Home",
    "contact_business": "Contact – Business",
    "kin": "Next of kin",
    "kin_home": "Next of kin – Home address",
    "kin_business": "Next of kin – Business address",
    "insurance": "Insurance",
    "medical": "Medical & notes",
}

# Repeating lists: list field key -> child table
LIST_TABLES = {"documents": "patient_documents", "insurance": "patient_insurance"}


def _contact(prefix, section, overrides=None, mandatory=()):
    overrides = overrides or {}
    spec = [
        ("address1", "Address 1", "text", None, 2), ("address2", "Address 2", "text", None, 2),
        ("place", "Place / Area", "text", None, 1), ("city", "City / District", "text", None, 1),
        ("state", "State / Province", "text", None, 1), ("country", "Country", "select", "country", 1),
        ("zip", "Postal code", "text", None, 1), ("mobile", "Mobile", "tel", None, 1),
        ("phone", "Phone", "tel", None, 1), ("fax", "Fax", "tel", None, 1),
        ("email", "Email", "email", None, 2),
    ]
    return [
        Field(overrides.get(k, prefix + k), label, section, typ, lookup, span=span, mandatory=k in mandatory)
        for k, label, typ, lookup, span in spec
    ]


FIELDS: list[Field] = [
    # ---- Personal details -------------------------------------------------------------
    Field("photo", "Photo", "personal", "photo"),
    Field("title", "Title", "personal", "select", "title"),
    Field("first_name", "First name", "personal", lock=True),
    Field("middle_name", "Middle name", "personal"),
    Field("last_name", "Last name", "personal", mandatory=True),
    Field("family_name", "Family name", "personal"),
    Field("first_name_ar", "First name (Arabic)", "personal", rtl=True, visible=False),
    Field("middle_name_ar", "Middle name (Arabic)", "personal", rtl=True, visible=False),
    Field("last_name_ar", "Last name (Arabic)", "personal", rtl=True, visible=False),
    Field("family_name_ar", "Family name (Arabic)", "personal", rtl=True, visible=False),
    Field("date_of_birth", "Date of birth", "personal", "date", mandatory=True,
          hint="Age is calculated from it"),
    Field("gender", "Gender", "personal", "select", "gender", mandatory=True),
    Field("nationality", "Nationality", "personal", "select", "nationality"),
    Field("religion", "Religion", "personal", "select", "religion"),
    Field("mmn", "Mother's maiden name", "personal"),
    Field("patient_status", "Patient status", "personal", "select", "patient_status"),
    Field("marital_status", "Marital status", "personal", "select", "marital_status"),
    Field("living_arrangement", "Living arrangement", "personal", "select", "living_arrangement"),
    Field("preferred_language", "Preferred language", "personal", "select", "language"),
    Field("preferred_communication", "Preferred communication", "personal", "select", "communication"),
    Field("disability", "Disability", "personal", "select", "disability"),
    Field("race", "Race / Ethnicity", "personal", "select", "race", visible=False),
    Field("occupation", "Occupation", "personal", "select", "occupation"),
    Field("job_title", "Job title", "personal"),
    Field("organization", "Organization", "personal"),
    Field("education_level", "Education level", "personal", "select", "education"),
    Field("vip", "VIP", "personal", "checkbox"),
    Field("priority", "Priority", "personal", "checkbox"),

    # ---- Identification (repeating rows) --------------------------------------------
    Field("documents", "Identification documents", "identification", "list",
          hint="Mandatory = at least one document"),
    Field("doc_type", "Document type", "identification", "select", "document_type", list="documents", mandatory=True),
    Field("doc_value", "Document number", "identification", list="documents", mandatory=True),
    Field("doc_issue_date", "Issue date", "identification", "date", list="documents"),
    Field("doc_valid_from", "Valid from", "identification", "date", list="documents"),
    Field("doc_valid_to", "Valid to", "identification", "date", list="documents"),
    Field("doc_issued_place", "Issued place", "identification", list="documents"),

    # ---- Contact ------------------------------------------------------------------------
    *_contact("home_", "contact_home", overrides={"mobile": "phone", "email": "email"}, mandatory=("mobile",)),
    *_contact("business_", "contact_business"),

    # ---- Next of kin --------------------------------------------------------------------
    Field("kin_first_name", "First name", "kin"),
    Field("kin_middle_name", "Middle name", "kin", visible=False),
    Field("kin_last_name", "Last name", "kin"),
    Field("kin_family_name", "Family name", "kin", visible=False),
    Field("kin_gender", "Gender", "kin", "select", "gender"),
    Field("kin_relation", "Relation", "kin", "select", "relation"),
    *_contact("kin_home_", "kin_home"),
    *_contact("kin_business_", "kin_business"),

    # ---- Insurance (repeating rows) -------------------------------------------------------
    Field("insurance", "Insurance policies", "insurance", "list", hint="Mandatory = at least one policy"),
    Field("ins_tpa", "TPA", "insurance", list="insurance"),
    Field("ins_company", "Insurance company", "insurance", "select", "insurance_company", list="insurance", mandatory=True),
    Field("ins_plan", "Plan", "insurance", list="insurance"),
    Field("ins_code", "Code", "insurance", list="insurance"),
    Field("ins_policy_number", "Policy number", "insurance", list="insurance", mandatory=True),
    Field("ins_order", "Order", "insurance", "select", "policy_order", list="insurance"),
    Field("ins_membership_no", "Membership no.", "insurance", list="insurance"),
    Field("ins_employee_no", "Employee no.", "insurance", list="insurance"),
    Field("ins_dep_mem_no", "Dependent member no.", "insurance", list="insurance"),
    Field("ins_valid_from", "Valid from", "insurance", "date", list="insurance"),
    Field("ins_valid_to", "Valid to", "insurance", "date", list="insurance"),
    Field("ins_relation", "Relation to holder", "insurance", "select", "relation", list="insurance"),

    # ---- Medical --------------------------------------------------------------------------
    Field("blood_group", "Blood group", "medical", "select", "blood_group"),
    Field("allergies", "Known allergies", "medical", span=2),
    Field("notes", "Notes", "medical", "textarea", span=4),
]

BY_KEY = {f.key: f for f in FIELDS}
assert len(BY_KEY) == len(FIELDS), "duplicate field key"

# Columns stored directly on the patients table.
PATIENT_COLUMNS = [f for f in FIELDS if f.list is None and f.type not in ("list",)]


def list_fields(list_key):
    return [f for f in FIELDS if f.list == list_key]


def section_fields(section):
    """Top-level (non-row) fields of a section, in declared order."""
    return [f for f in FIELDS if f.section == section and f.list is None and f.type != "list"]


@dataclass(frozen=True)
class Cfg:
    visible: bool
    mandatory: bool
    label: str
    default: str | None


def config(refresh=False):
    """Effective per-field settings (factory defaults overlaid with admin choices)."""
    if not refresh and "field_cfg" in g:
        return g.field_cfg
    rows = {r["field_key"]: r for r in get_db().execute("SELECT * FROM field_settings")}
    out = {}
    for f in FIELDS:
        r = rows.get(f.key)
        vis = f.visible if r is None else bool(r["visible"])
        man = f.mandatory if r is None else bool(r["mandatory"])
        if f.lock:
            vis = man = True
        if f.type == "checkbox" or not vis:
            man = False
        out[f.key] = Cfg(vis, man, (r["label"] if r and r["label"] else f.label),
                         (r["default_value"] if r and r["default_value"] else FIELD_DEFAULTS.get(f.key)))
    # Row fields of a hidden list are hidden too.
    for f in FIELDS:
        if f.list and not out[f.list].visible:
            out[f.key] = Cfg(False, False, out[f.key].label, out[f.key].default)
    g.field_cfg = out
    return out


def section_visible(section, cfg):
    return any(cfg[f.key].visible for f in FIELDS if f.section == section)


def lookups():
    """The active dropdown values of this location: {category: [values]}."""
    from .site_masters import place
    db = get_db()
    fid, cache = place(db), g.setdefault("lookups", {})
    if fid not in cache:
        cache[fid] = _read_lookups(db, fid)
    return cache[fid]


def common_lookups():
    """The values every location has: what all of them share (a field's default) may only use these."""
    return _read_lookups(get_db(), None)


def _read_lookups(db, fid):
    from .site_masters import applies
    out = {}
    for r in db.execute(f"SELECT l.category, l.value FROM lookups l WHERE l.active = 1 AND {applies('lookups', 'l', fid)} ORDER BY l.category, l.sort, l.value"):
        out.setdefault(r["category"], []).append(r["value"])
    return _Missing(out)


class _Missing(dict):
    def __missing__(self, key):
        return []


LOOKUP_CATEGORIES = {
    "title": ("Title", ["Mr", "Mrs", "Ms", "Miss", "Dr", "Master", "Baby"]),
    "gender": ("Gender", ["Male", "Female", "Other"]),
    "nationality": ("Nationality", ["Indian", "Saudi", "Emirati", "Egyptian", "Pakistani",
                                    "Bangladeshi", "Filipino", "Sri Lankan", "Nepali", "Other"]),
    "country": ("Country", ["India", "Saudi Arabia", "United Arab Emirates", "Qatar", "Oman", "Kuwait",
                            "Bahrain", "Egypt", "Pakistan", "Bangladesh", "Philippines", "Sri Lanka",
                            "Nepal", "United Kingdom", "United States", "Other"]),
    "religion": ("Religion", ["Islam", "Hinduism", "Christianity", "Buddhism", "Sikhism", "Jainism",
                              "Judaism", "Other", "Prefer not to say"]),
    "patient_status": ("Patient status", ["Valid", "Inactive", "Deceased"]),
    # IP nursing shifts: "Name (HH:MM-HH:MM)"; the times pick the current shift for shift notes and handovers
    "nursing_shift": ("Nursing shifts", ["Morning (07:00-14:00)", "Evening (14:00-21:00)", "Night (21:00-07:00)"]),
    # Intake / output chart categories
    "io_intake": ("Fluid intake", ["Oral", "IV fluids", "IV medicines / infusions", "Blood products", "Enteral feed (NG / PEG)",
                                    "Other"]),
    "io_output": ("Fluid output", ["Urine", "Drain", "Nasogastric aspirate", "Vomit", "Stool (liquid)", "Blood loss", "Other"]),
    "marital_status": ("Marital status", ["Single", "Married", "Divorced", "Widowed", "Separated"]),
    "living_arrangement": ("Living arrangement", ["Alone", "With family", "With spouse/partner",
                                                  "Care home", "Homeless", "Other"]),
    "language": ("Language", ["English", "Arabic", "Hindi", "Malayalam", "Tamil", "Urdu", "Bengali", "Other"]),
    "communication": ("Communication method", ["Mobile call", "SMS", "WhatsApp", "Email", "Post"]),
    "disability": ("Disability", ["None", "Visual", "Hearing", "Speech", "Physical", "Intellectual", "Other"]),
    "race": ("Race / Ethnicity", ["Asian", "Arab", "African", "European", "Other", "Prefer not to say"]),
    "occupation": ("Occupation", ["Employed", "Self-employed", "Student", "Homemaker", "Retired",
                                  "Unemployed", "Child", "Other"]),
    "education": ("Education level", ["None", "Primary", "Secondary", "Higher secondary", "Diploma",
                                       "Graduate", "Postgraduate", "Doctorate"]),
    "blood_group": ("Blood group", ["A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-"]),
    "relation": ("Relation", ["Self", "Spouse", "Father", "Mother", "Son", "Daughter", "Brother",
                              "Sister", "Guardian", "Friend", "Employer", "Other"]),
    "document_type": ("Document type", ["National ID", "Passport", "Aadhaar", "Iqama / Residence permit",
                                        "Driving licence", "Voter ID", "Other",
                                        # Saudi types: format rules and unique per patient (identity.RULES)
                                        "Saudi National ID", "Iqama", "Border Number", "GCC ID"]),
    "insurance_company": ("Insurance company", ["Self pay", "Corporate scheme", "Government scheme"]),
    "policy_order": ("Policy order", ["Primary", "Secondary", "Tertiary"]),
    "payer_type": ("Encounter payer", ["Self pay", "Insurance", "Corporate"]),
    "referral_source": ("Referral source", ["Self", "Doctor", "Hospital", "Health camp", "Other"]),
    "payment_mode": ("Payment mode", ["Cash", "Card", "mada", "Apple Pay", "STC Pay", "UPI", "Bank transfer", "Insurance / corporate credit"]),
    "med_route": ("Medication route", ["Oral", "IV", "IM", "SC", "Topical", "Inhalation", "Eye drops",
                                       "Ear drops", "Nasal", "Rectal", "Other"]),
    "med_frequency": ("Medication frequency", ["OD (once daily)", "BD (twice daily)", "TDS (three times daily)",
                                               "QID (four times daily)", "HS (at bedtime)", "SOS (as needed)",
                                               "Stat (once now)", "Weekly"]),
    "dosage_form": ("Dosage form", ["Tablet", "Capsule", "Syrup", "Suspension", "Drops", "Injection",
                                    "IV Infusion", "Inhaler", "Nebuliser solution", "Cream", "Ointment", "Gel",
                                    "Eye drops", "Ear drops", "Nasal spray", "Suppository", "Patch", "Sachet"]),
    "sample_type": ("Lab sample type", ["Blood – EDTA (purple)", "Blood – Plain / SST (red / yellow)",
                                        "Blood – Fluoride (grey)", "Blood – Citrate (blue)", "Blood culture bottle",
                                        "Urine", "Urine – sterile container", "Stool", "Sputum", "Swab",
                                        "Tissue (formalin)", "Body fluid", "Other"]),
    "ivf_procedure_room": ("IVF procedure room", ["Procedure Room 1", "Procedure Room 2", "OT 1"]),
    "dental_image_type": ("Dental image type", ["IOPA X-ray", "Bitewing X-ray", "OPG", "Lateral ceph", "CBCT report",
                                                 "Intraoral photo", "Extraoral photo", "Other"]),
    "dental_lab_work": ("Dental lab work type", ["Crown", "Bridge", "Veneer", "Inlay / onlay", "Implant crown",
                                                 "Complete denture", "Partial denture", "Night guard", "Orthodontic appliance"]),
    "dental_lab_material": ("Dental lab material", ["Zirconia", "PFM (porcelain fused to metal)", "Lithium disilicate (E.max)",
                                                    "Full metal", "Acrylic", "Flexible (valplast)", "Composite"]),
    "dental_lab_task": ("Dental lab task", ["Model & die", "Wax-up / CAD design", "Framework / casting", "Milling",
                                            "Ceramic layering", "Denture setup", "Finishing & polishing", "Quality check"]),
    "ivf_donor_test": ("IVF donor screening test", ["HIV 1 & 2", "HBsAg", "Anti-HCV", "VDRL / syphilis",
                                                     "Blood group & Rh", "Thalassaemia screen (HbA2)", "Karyotype"]),
    "ivf_protocol": ("IVF stimulation protocol", ["Antagonist", "Long agonist", "Short agonist", "Mild / minimal stimulation",
                                                  "Natural cycle", "HRT (frozen transfer)"]),
    "er_bay": ("ER bay", ["Resus 1", "Resus 2", "Bay 1", "Bay 2", "Bay 3", "Bay 4", "Bay 5", "Bay 6",
                          "Observation 1", "Observation 2", "Chair area"]),
    "bill_cancel_reason": ("Bill line cancellation reason", ["Ordered in error", "Patient declined", "Duplicate",
                                                             "Service not available", "Not done (sample / procedure)",
                                                             "Price correction", "Other"]),
    "sample_reject_reason": ("Lab sample rejection reason", ["Haemolysed", "Clotted", "Insufficient quantity (QNS)",
                                                             "Wrong container / tube", "Unlabelled / mislabelled",
                                                             "Leaked / broken", "Delayed transport", "Lipaemic",
                                                             "Contaminated", "Other"]),
    "helpdesk_category_biomed": ("Biomedical ticket category", ["Not working", "Error / alarm", "Damaged", "Calibration / accuracy", "Accessory missing", "Other"]),
    "helpdesk_category_it": ("IT ticket category", ["Hardware", "Software", "Account / password", "Network", "Access request", "Printer", "Other"]),
    "helpdesk_category_facilities": ("Facilities ticket category", ["Air conditioning / temperature", "Electrical / power", "Medical gas",
                                                                   "Water / plumbing", "Lift", "Lighting", "Door / lock", "Other"]),
    "incident_category": ("Incident category", ["Medication error", "Patient fall", "Patient identification",
                                                 "Pressure injury", "Infection control", "Blood / transfusion",
                                                 "Surgery / procedure", "Diagnostic / lab", "Equipment / device",
                                                 "Documentation", "Communication / handover", "Delay in care",
                                                 "Violence / aggression", "Security", "Facility / environment",
                                                 "Needle-stick / staff injury", "Sterilization / CSSD", "Other"]),
    "report_type": ("Clinical report type", ["Laboratory", "Radiology", "Cardiology (ECG / Echo)", "Pathology",
                                             "Discharge summary", "Other"]),
    "hc_zone": ("Home care zone", ["North", "South", "East", "West", "Central"]),
}

# The code, one shared patient record or a safety rule relies on these: the same everywhere (stage SM-2).
COMMON_LISTS = {"gender", "patient_status", "document_type", "relation", "insurance_company", "policy_order", "blood_group", "payer_type", "payment_mode",
                "ivf_donor_test"}

FIELD_DEFAULTS = {"ins_order": "Primary", "patient_status": "Valid"}


def ensure_schema(db):
    """Create/extend patient tables so every registry field has a column."""
    if db.engine != "postgresql":  # there hms/pg/schema.json already holds them
        _extend_tables(db)
    for cat, (_label, values) in LOOKUP_CATEGORIES.items():
        db.executemany(
            "INSERT OR IGNORE INTO lookups (category, value, sort) VALUES (?, ?, ?)",
            [(cat, v, i) for i, v in enumerate(values)],
        )


def _extend_tables(db):
    def add_missing(table, fields):
        have = columns(db, table)
        for f in fields:
            if f.key not in have:
                coltype = "INTEGER NOT NULL DEFAULT 0" if f.type == "checkbox" else "TEXT"
                db.execute(f"ALTER TABLE {table} ADD COLUMN {f.key} {coltype}")

    add_missing("patients", [f for f in PATIENT_COLUMNS if f.type != "photo"])
    for list_key, table in LIST_TABLES.items():
        db.execute(
            f"""CREATE TABLE IF NOT EXISTS {table} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
                    sort INTEGER NOT NULL DEFAULT 0)"""
        )
        db.execute(f"CREATE INDEX IF NOT EXISTS idx_{table}_patient ON {table}(patient_id)")
        add_missing(table, list_fields(list_key))
    db.execute("CREATE INDEX IF NOT EXISTS idx_patients_phone ON patients(phone)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_patients_name ON patients(full_name)")


def full_names(d):
    """(full_name, full_name_ar) from a dict holding the name parts."""
    parts = ("first_name", "middle_name", "last_name", "family_name")
    en = " ".join(str(d[k]).strip() for k in parts if d.get(k))
    ar = " ".join(str(d[k + "_ar"]).strip() for k in parts if d.get(k + "_ar")) or None
    return en, ar


def visible_list_fields(list_key, cfg):
    return [f for f in list_fields(list_key) if cfg[f.key].visible]
