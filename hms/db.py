import math
import os
import re
from datetime import date, timedelta

import click
from flask import current_app, g, has_request_context, request
from werkzeug.security import generate_password_hash

from . import dbapi


def get_db():
    if "db" not in g:
        db = dbapi.connect(current_app.config["DATABASE"], current_app.config["DATABASE_URL"])
        from . import sites
        sites.apply(db)  # whose rows this connection sees (E2)
        if has_request_context() and request.method == "POST" and not g.get("busy"):
            view = current_app.view_functions.get(request.endpoint) if request.endpoint else None
            db.parallel = bool(getattr(view, "parallel_save", False))
            # Take the write lock before the first read: views read then write (next document number,
            # stock on hand, bill totals), and two requests must not interleave between the two steps.
            # Other writers wait up to the busy timeout; readers are not blocked (WAL).
            try:
                db.begin_write()
            except BaseException:
                db.close()  # never a request that goes on without its lock
                raise
        g.db = db
    return g.db


def parallel_save(view):
    """Mark a POST view whose saves may run beside those of other marked views on PostgreSQL (57d-4). Only after each thing it reads
    and then changes is locked with `db.lock` / `db.lock_row`, and with a test of several users at once. Unmarked views save alone,
    as SQLite always does."""
    view.parallel_save = True
    return view


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def audit(action, entity, entity_id=None, detail=None, anonymous=False):
    """Append to the tamper-evident audit trail (`security.chain_insert`: user, time, address, chained hash).
    `anonymous` (anonymous incident reports only): no user and no address are kept."""
    from .security import chain_insert
    chain_insert(get_db(), action, entity, entity_id, detail, anonymous=anonymous)


DEFAULT_DEPARTMENTS = [
    "General Medicine", "Pediatrics", "Cardiology", "Orthopedics",
    "Gynecology", "Dermatology", "ENT", "Ophthalmology", "Neurology", "Emergency",
]


ALL_MODULES = "front_office,master,personnel"

# Columns added after the first release: (table, column, SQL type).
EXTRA_COLUMNS = [
    ("number_series", "overflow", "TEXT NOT NULL DEFAULT 'Longer' CHECK (overflow IN ('Longer', 'Letter'))"),  # 26 Dec
    ("user_sessions", "working_facility", "INTEGER"),  # E2-2: chosen at sign-in, changed in the header
    ("patient_access_breaks", "scope", "TEXT NOT NULL DEFAULT 'Restricted record'"),  # E2-3
    ("users", "group_editor", "INTEGER NOT NULL DEFAULT 0"),  # E2-4
    ("audit_log", "facility", "INTEGER"),              # E2-2 rule 11: empty while there is one facility
    # in schema.sql since December 2026 but not here: databases made before that never got them (found by pg-copy --check, 25 Dec)
    ("hr_profiles", "manager_id", "INTEGER REFERENCES users(id)"), ("hr_profiles", "probation_end", "TEXT"),
    ("med_administrations", "allergy_note", "TEXT"),
    ("dialysis_patients", "modality", "TEXT NOT NULL DEFAULT 'HD'"),  # HD / PD (peritoneal dialysis)
    ("icu_episodes", "unit", "TEXT NOT NULL DEFAULT 'ICU'"),  # ICU2: ICU / CCU / PICU
    ("icu_obs", "rhythm", "TEXT"),  # ICU2: CCU cardiac rhythm
    ("icu_obs", "chest_pain", "INTEGER"),  # ICU2: CCU chest pain 0–10
    ("hr_profiles", "religion", "TEXT"),  # HRA: Ramadan hours (Labour Law art. 98) apply to Muslim staff
    ("onc_episodes", "diagnosed_on", "TEXT"),  # ONC2: date of diagnosis for survival (else the episode date)
    ("assets", "test_equipment", "INTEGER NOT NULL DEFAULT 0"),  # BIT-3: calibration reference equipment
    ("inv_stores", "is_biomed", "INTEGER NOT NULL DEFAULT 0"),   # BIT-3: biomedical sub-store
    ("inv_stores", "is_it", "INTEGER NOT NULL DEFAULT 0"),       # BIT-3: IT sub-store
    ("appointments", "referral_id", "INTEGER REFERENCES appointment_referrals(id)"),  # FO-6
    ("appointments", "cancel_source", "TEXT"),        # FO-2 / FO-6: Patient / Hospital (hospital cancellations never count)
    ("appointments", "late_cancel", "INTEGER NOT NULL DEFAULT 0"),  # FO-6: cancelled within the cut-off
    ("appointments", "cancelled_at", "TEXT"),
    ("appointments", "cancel_reason", "TEXT"),
    ("patients", "restricted", "TEXT"),               # FO-5: VIP / Confidential (NULL = not restricted)
    ("patients", "restricted_reason", "TEXT"),
    ("assets", "last_pm_at", "TEXT"),                  # BIT-3: last passed preventive maintenance
    ("assets", "last_calibration_at", "TEXT"),         # BIT-3: last calibration and its result
    ("assets", "last_calibration_result", "TEXT"),
    ("assets", "residual_value", "REAL"),              # BIT-6: depreciation stops at cost − residual
    ("assets", "disposed_at", "TEXT"),
    ("asset_disposals", "disposed_by", "INTEGER REFERENCES users(id)"),  # BIT-6: condemn (approved_*) then dispose
    ("asset_disposals", "data_wipe_file", "TEXT"),     # BIT-6: data-wipe certificate upload (NCA)
    ("amb_vehicles", "has_incubator", "INTEGER NOT NULL DEFAULT 0"),  # AMB-3: incubator on board
    ("ob_pregnancies", "outcome", "TEXT"),          # M3-3 structured outcome (Delivered / miscarriage / … / Termination)
    ("ob_pregnancies", "outcome_date", "TEXT"),
    ("ob_pregnancies", "end_gest_weeks", "INTEGER"),
    ("ob_pregnancies", "management", "TEXT"),
    # phase 51 (NPHIES transactions): live workflow state on preauths, claims, and denial codes
    ("insurance_preauths", "nphies_status", "TEXT"),
    ("micro_cases", "amend_reason", "TEXT"),
    ("cashier_shifts", "deposit_id", "INTEGER REFERENCES bank_deposits(id)"),  # FA4: the bank deposit of its cash
    ("gl_lines", "reconciled_on", "TEXT"),  # GL3: bank statement date the line was matched on
    ("hr_profiles", "position_id", "INTEGER REFERENCES hr_positions(id)"),  # HR2: the budgeted post the employee holds
    ("hr_profiles", "probation_confirmed", "INTEGER NOT NULL DEFAULT 0"),  # HR5: probation review decided Confirm
    ("encounters", "corporate_id", "INTEGER REFERENCES corporate_accounts(id)"),  # FA3: the company paying (payer Corporate)
    ("bills", "corporate_id", "INTEGER REFERENCES corporate_accounts(id)"),  # FA3: copied from the visit in recalc
    ("payments", "receipt_no", "TEXT"),  # FA1: RCT… receipt / RFV… refund voucher number
    ("payments", "print_count", "INTEGER NOT NULL DEFAULT 0"),  # FA1: reprints marked COPY
    ("bills", "discount_reason", "TEXT"),  # FA1: why the discount was given
    ("compliance_settings", "discount_authority_required", "INTEGER NOT NULL DEFAULT 0"),  # FA1
    ("compliance_settings", "cash_refund_limit", "REAL"),  # FA1: refunds above it not in cash (default 5000)
    ("payments", "shift_id", "INTEGER REFERENCES cashier_shifts(id)"),  # CS: the cashier shift that took / refunded it
    ("compliance_settings", "refund_approval_limit", "REAL"),  # BC: line cancellations above it need a supervisor
    ("compliance_settings", "require_cashier_shift", "INTEGER NOT NULL DEFAULT 0"),  # CS: collect only with an open shift
    ("bills", "patient_share", "REAL NOT NULL DEFAULT 0"),  # PS: the patient's co-payment on an insurance bill
    ("bills", "share_care", "TEXT"),  # PS: care type whose rule set it (cap per visit)
    ("payments", "payer", "TEXT NOT NULL DEFAULT 'Patient'"),  # PS: Patient / Insurer (remittances)
    ("encounters", "share_category", "TEXT"),  # PS: Primary care / Specialist (referred / not referred)
    ("drug_generics", "hazardous", "INTEGER"),  # ONC: NIOSH hazardous drug (CBAHI MM.28); NULL = not set
    ("path_cases", "case_type", "TEXT"),  # HP2: Biopsy / Resection / Cytology (turnaround target)
    ("path_cases", "template_id", "INTEGER REFERENCES path_templates(id)"),  # HP2: organ synoptic template
    ("path_cases", "malignant", "INTEGER NOT NULL DEFAULT 0"),
    ("path_cases", "unexpected", "INTEGER NOT NULL DEFAULT 0"),
    ("path_cases", "icdo_topography", "TEXT"),
    ("path_cases", "icdo_morphology", "TEXT"),
    ("path_cases", "frozen_concordance", "TEXT"),
    ("micro_organisms", "group_name", "TEXT"),  # MB2: Enterobacterales, Pseudomonas, … (panel + cascade)
    ("micro_antibiotics", "generic_id", "INTEGER REFERENCES drug_generics(id)"),  # MB2: link to pharmacy (bug–drug mismatch)
    ("micro_ast", "forced", "INTEGER NOT NULL DEFAULT 0"),  # MB2: reported despite a cascade rule  # MB2: reason while a final report is reopened for amendment
    ("service_orders", "approval_status", "TEXT"),  # PC: Required / Requested / Approved / Rejected / Not covered / Notify / Cash
    ("service_orders", "preauth_id", "INTEGER REFERENCES insurance_preauths(id)"),
    ("service_orders", "approval_no", "TEXT"),
    ("encounters", "eligibility_override", "TEXT"),  # PC: reason for billing an ineligible policy
    ("medications", "approval_status", "TEXT"),  # PC: insurer approval of a medicine (contract rule)
    ("medications", "approval_no", "TEXT"),
    ("admissions", "preauth_id", "INTEGER REFERENCES insurance_preauths(id)"),  # PC3: pre-approval / notification
    ("insurance_preauths", "nphies_msg_id", "INTEGER REFERENCES nphies_messages(id)"),
    ("insurance_claims", "nphies_status", "TEXT"),
    ("insurance_claims", "nphies_msg_id", "INTEGER REFERENCES nphies_messages(id)"),
    ("insurance_claims", "resubmitted_from_id", "INTEGER REFERENCES insurance_claims(id)"),
    ("insurance_claim_bills", "denial_code", "TEXT"),
    # phase 50 (NPHIES foundation): SBS on encounter types / bed categories; code snapshots on bill items
    ("encounter_types", "sbs_code", "TEXT"), ("ip_bed_categories", "sbs_code", "TEXT"),
    ("bill_items", "code_system", "TEXT"), ("bill_items", "item_code", "TEXT"),
    # phase 47: national code sets on the masters; the diagnosis system copied with each diagnosis
    ("services", "sbs_code", "TEXT"), ("drug_items", "sfda_code", "TEXT"), ("lab_parameters", "loinc_code", "TEXT"),
    ("encounter_diagnoses", "code_system", "TEXT NOT NULL DEFAULT 'ICD-10'"),
    ("compliance_settings", "diagnosis_code_system", "TEXT NOT NULL DEFAULT 'ICD-10'"),
    # phase 46 (NCA ECC): tamper-evident audit trail, two-step sign-in, idle timeout
    ("audit_log", "ip", "TEXT"), ("audit_log", "detail", "TEXT"), ("audit_log", "prev_hash", "TEXT"),
    ("audit_log", "hash", "TEXT"),
    ("users", "mfa_secret", "TEXT"), ("users", "mfa_enabled_at", "TEXT"), ("users", "mfa_last_step", "INTEGER"),
    ("compliance_settings", "idle_minutes", "INTEGER NOT NULL DEFAULT 30"),
    ("compliance_settings", "mfa_policy", "TEXT NOT NULL DEFAULT 'Off'"),
    ("compliance_settings", "audit_key_fp", "TEXT"),
    ("encounters", "encounter_type_id", "INTEGER REFERENCES encounter_types(id)"),  # Normal / Emergency / Dental ...
    ("encounters", "encounter_type_name", "TEXT"),  # the type's name when the visit was opened
    ("encounter_types", "couple_visit", "INTEGER NOT NULL DEFAULT 0"),  # IVF: one encounter per partner
    ("ivf_cycles", "package_id", "INTEGER REFERENCES ivf_packages(id)"),  # IVF billing package
    ("ivf_cycles", "bill_id", "INTEGER REFERENCES bills(id)"),  # the cycle's IVF bill (IVB…)
    ("ivf_cycles", "egg_donor_id", "INTEGER REFERENCES ivf_donors(id)"),  # donor eggs
    ("ivf_cycles", "sperm_donor_id", "INTEGER REFERENCES ivf_donors(id)"),  # donor sperm
    ("ivf_cycles", "sperm_sample_id", "INTEGER REFERENCES ivf_donor_samples(id)"),  # the donor vial thawed
    ("ivf_cycles", "opu_room", "TEXT"),  # IVF Lab: egg collection procedure room, embryologist, witness
    ("ivf_cycles", "opu_embryologist_id", "INTEGER REFERENCES users(id)"),
    ("ivf_cycles", "opu_witness_id", "INTEGER REFERENCES users(id)"),
    ("ivf_cycles", "et_room", "TEXT"),  # embryo transfer procedure room, embryologist (catheter), witness
    ("ivf_cycles", "et_embryologist_id", "INTEGER REFERENCES users(id)"),
    ("ivf_cycles", "et_witness_id", "INTEGER REFERENCES users(id)"),
    ("ivf_embryos", "insemination_id", "INTEGER REFERENCES ivf_inseminations(id)"),
    ("ot_requests", "asa", "INTEGER"),  # from the pre-anaesthesia check-up (tariff: ASA III+ extra)
    ("ot_requests", "scheduled_start", "TEXT"),  # OT booking (theatre_id = the theatre booked)
    ("ot_requests", "scheduled_end", "TEXT"),
    ("ot_requests", "anaesthetist_id", "INTEGER REFERENCES doctors(id)"),
    ("ot_requests", "scrub_nurse", "TEXT"),
    ("ot_requests", "team_note", "TEXT"),
    ("ot_requests", "schedule_override", "TEXT"),  # emergency booked before check-up / consents: why
    ("ot_requests", "scheduled_by", "INTEGER REFERENCES users(id)"),
    ("ot_requests", "scheduled_at", "TEXT"),
    ("ot_requests", "postpone_reason", "TEXT"),
    ("ot_anaesthesia_types", "consent_needed", "INTEGER NOT NULL DEFAULT 1"),  # local anaesthesia: no separate consent
    ("services", "surgery_grade", "TEXT"),  # Minor / Intermediate / Major / Super-major (OT tariff)
    ("services", "surgery_minutes", "INTEGER"),  # usual duration
    ("ip_bed_categories", "surgery_pct", "REAL NOT NULL DEFAULT 0"),  # surgery charge + % for patients in this room
    ("ip_wards", "gender", "TEXT NOT NULL DEFAULT 'Any'"),  # Any / Male / Female: who the unit takes
    ("ip_rooms", "gender", "TEXT NOT NULL DEFAULT 'Any'"),
    ("patients", "unidentified", "INTEGER NOT NULL DEFAULT 0"),
    ("patients", "merged_into_id", "INTEGER REFERENCES patients(id)"),  # merged duplicate → the record kept
    ("patients", "merged_at", "TEXT"),
    ("patients", "merged_by", "INTEGER REFERENCES users(id)"),
    ("patients", "merge_reason", "TEXT"),  # ER: registered as unknown, identified later
    ("patients", "estimated_age", "INTEGER NOT NULL DEFAULT 0"),  # date of birth estimated from the age
    # phase 56b (PDPL retention): anonymised by the retention job; a hold keeps the record (legal case …)
    ("patients", "anonymised_at", "TEXT"), ("patients", "anonymised_by", "INTEGER REFERENCES users(id)"),
    ("patients", "retention_hold", "TEXT"), ("patients", "retention_hold_by", "INTEGER REFERENCES users(id)"),
    ("patients", "retention_hold_at", "TEXT"),
    ("encounters", "er_bay", "TEXT"),  # ER bay (dropdown list er_bay), one open ER visit per bay
    ("encounters", "er_arrival_mode", "TEXT"),
    ("admission_requests", "acknowledged_at", "TEXT"),  # ADT has seen the request (information only)
    ("admission_requests", "acknowledged_by", "INTEGER REFERENCES users(id)"),
    ("bills", "transferred_to_bill_id", "INTEGER REFERENCES bills(id)"),  # ER bill moved onto the IP account
    ("bill_items", "from_bill_id", "INTEGER REFERENCES bills(id)"),  # moved from this ER bill (undone if cancelled)
    ("bill_items", "er_encounter_id", "INTEGER REFERENCES encounters(id)"),  # charge brought over from an ER visit
    ("encounters", "er_trauma", "INTEGER NOT NULL DEFAULT 0"),  # ER flags
    ("encounters", "er_mlc", "INTEGER NOT NULL DEFAULT 0"),  # medico-legal case
    ("encounters", "er_mlc_no", "TEXT"),
    ("encounters", "er_mlc_note", "TEXT"),  # police station / officer informed, when
    ("encounters", "er_disposition", "TEXT"),  # Discharged / Admitted / Transferred out / LAMA / Absconded / Deceased
    ("encounters", "er_disposition_note", "TEXT"),
    ("encounters", "er_disposition_at", "TEXT"),
    ("encounters", "er_disposition_by", "INTEGER REFERENCES users(id)"),  # Walk-in / Ambulance / Police / Referred / Other
    ("dental_lab_orders", "lab_type", "TEXT NOT NULL DEFAULT 'In-house'"),  # In-house / External (vendor)
    ("dental_lab_orders", "vendor_id", "INTEGER REFERENCES vendors(id)"),
    ("dental_lab_orders", "units", "INTEGER"),
    ("dental_lab_orders", "expected_cost", "REAL"),  # rate card at acknowledgement
    ("dental_lab_orders", "actual_cost", "REAL"),
    ("dental_lab_orders", "cost_note", "TEXT"),
    ("dental_lab_orders", "sent_out_at", "TEXT"),
    ("dental_lab_orders", "sent_out_by", "INTEGER REFERENCES users(id)"),
    ("dental_lab_orders", "sent_out_note", "TEXT"),
    ("dental_lab_orders", "received_back_at", "TEXT"),
    ("dental_lab_orders", "received_back_by", "INTEGER REFERENCES users(id)"),
    ("ivf_cycles", "payer_type", "TEXT"),  # IVF bill payer (Self pay / Insurance …) and the female partner's policy
    ("ivf_cycles", "insurance_id", "INTEGER REFERENCES patient_insurance(id)"),
    ("ivf_donor_samples", "quarantine_until", "TEXT"),  # donor sperm: released after a retest past this date
    ("ivf_donor_samples", "released_at", "TEXT"),
    ("ivf_donor_samples", "released_by", "INTEGER REFERENCES users(id)"),
    ("ivf_donor_samples", "release_note", "TEXT"),
    ("ivf_consent_templates", "valid_days", "INTEGER"),  # consent validity (NULL: no end)
    ("ivf_consents", "valid_until", "TEXT"),
    ("ivf_embryos", "frozen_by", "INTEGER REFERENCES users(id)"),  # freezing / thawing, double-witnessed
    ("ivf_embryos", "frozen_witness_id", "INTEGER REFERENCES users(id)"),
    ("ivf_embryos", "thawed_by", "INTEGER REFERENCES users(id)"),
    ("ivf_embryos", "thaw_witness_id", "INTEGER REFERENCES users(id)"),
    ("encounters", "couple_id", "INTEGER REFERENCES ivf_couples(id)"),  # couple visit
    ("encounters", "partner_encounter_id", "INTEGER REFERENCES encounters(id)"),  # the other partner's encounter
    ("ip_stations", "floor_id", "INTEGER REFERENCES ip_floors(id)"),  # Bed Master hierarchy
    ("ip_beds", "room_id", "INTEGER REFERENCES ip_rooms(id)"),
    ("admissions", "arrived_at", "TEXT"),    # the ward nurse received the patient in the bed
    ("bed_stays", "transfer_type", "TEXT"),  # Permanent / Hold / Return / Held / Temporary (NULL: admission)
    ("admissions", "arrived_by", "INTEGER REFERENCES users(id)"),
    ("admission_request_orders", "executed_at", "TEXT"),  # the nurse executed the admission order
    ("admission_request_orders", "executed_by", "INTEGER REFERENCES users(id)"),
    ("users", "user_type", "TEXT"),          # Doctor | Non MD | Nurse | Normal User
    ("users", "modules", "TEXT"),            # comma list: front_office,master,personnel
    ("users", "employee_no", "TEXT"),
    ("users", "designation", "TEXT"),
    ("users", "phone", "TEXT"),
    ("users", "email", "TEXT"),
    ("users", "can_login", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "language", "TEXT NOT NULL DEFAULT 'en'"),  # interface language (i18n.LANGUAGES)
    ("ot_consent_templates", "body_ar", "TEXT"), ("ot_consents", "body_ar", "TEXT"),  # Arabic text (phase 55)
    ("ivf_consent_templates", "body_ar", "TEXT"), ("ivf_consents", "body_ar", "TEXT"),
    ("departments", "code", "TEXT"),
    ("departments", "active", "INTEGER NOT NULL DEFAULT 1"),
    ("doctors", "clinic_id", "INTEGER REFERENCES clinics(id)"),
    # Appointments booked for someone not registered yet (patient_id NULL until registration).
    ("appointments", "guest_name", "TEXT"),
    ("appointments", "guest_phone", "TEXT"),
    ("appointments", "guest_gender", "TEXT"),
    ("appointments", "guest_age", "INTEGER"),
    # Encounter queue tokens.
    ("encounters", "token_no", "INTEGER"),
    ("encounters", "called_at", "TEXT"),
    ("encounters", "call_count", "INTEGER NOT NULL DEFAULT 0"),
    # Front office's note to the doctor.
    ("encounters", "doctor_note", "TEXT"),
    ("encounters", "doctor_note_by", "INTEGER REFERENCES users(id)"),
    ("encounters", "doctor_note_at", "TEXT"),
    ("vitals", "category_id", "INTEGER REFERENCES vital_categories(id)"),
    ("vital_params", "is_mandatory", "INTEGER NOT NULL DEFAULT 0"),
    # EMR entry: free-text complaint details next to the complaints picked from the master.
    ("encounters", "complaint_text", "TEXT"),
    ("encounters", "emr_completed_at", "TEXT"),   # consultation → orders → medicines finished by the doctor
    ("encounters", "emr_completed_by", "INTEGER REFERENCES users(id)"),
    # The doctor's structured follow-up recommendation, visible to the front office after the visit.
    ("encounters", "follow_up", "TEXT"),          # Yes / No (empty: not recorded)
    ("encounters", "follow_up_interval", "TEXT"), # As needed / 3 days / 1 week / 2 weeks / 1 month / 3 months
    ("encounters", "follow_up_advice", "TEXT"),   # what the doctor told the patient to do and why
    ("encounters", "follow_up_by", "INTEGER REFERENCES users(id)"),
    ("encounters", "follow_up_at", "TEXT"),
    # Bill lines that come from an EMR service order.
    ("bill_items", "order_id", "INTEGER REFERENCES service_orders(id)"),
    # Medications prescribed from the drug masters (generic, recommended dose, brand).
    ("medications", "generic_id", "INTEGER REFERENCES drug_generics(id)"),
    ("medications", "dose_id", "INTEGER REFERENCES drug_doses(id)"),
    ("medications", "item_id", "INTEGER REFERENCES drug_items(id)"),
    # Bill types: the consultation bill made at check-in, services invoices made by the front office
    # from EMR orders, and pharmacy invoices for dispensed medicines.
    ("bills", "bill_type", "TEXT NOT NULL DEFAULT 'Consultation'"),
    ("bill_items", "medication_id", "INTEGER REFERENCES medications(id)"),
    ("bill_items", "item_id", "INTEGER REFERENCES drug_items(id)"),
    # Pharmacy: Pending (prescribed in a visit) → Dispensed (billed) or Not dispensed.
    ("medications", "dispense_status", "TEXT"),
    ("medications", "dispense_note", "TEXT"),
    ("medications", "bill_id", "INTEGER REFERENCES bills(id)"),
    # Service Management: which worklist a category goes to, the lab sample type of a service and the
    # progress of a billed order (lab: Collected → Dispatched → Accepted → Resulted → Authorised;
    # imaging: Acknowledged → Arrived → In progress → Completed → Resulted → Authorised).
    ("service_categories", "section", "TEXT"),
    ("services", "sample_type", "TEXT"),
    ("service_orders", "work_status", "TEXT"),
    ("service_orders", "work_note", "TEXT"),
    ("service_orders", "sample_id", "INTEGER REFERENCES lab_samples(id)"),
    ("lab_samples", "recollect_of", "INTEGER REFERENCES lab_samples(id)"),  # the rejected sample it replaces
    ("lab_samples", "reject_code", "TEXT"),        # reason from the list (Master → Settings → dropdown lists)
    ("lab_samples", "rejected_stage", "TEXT"),     # Acceptance | Result entry
    ("patients", "allergy_status", "TEXT"),        # 'NKA': checked, no known allergies (else not recorded)
    ("patients", "allergy_checked_by", "INTEGER REFERENCES users(id)"),
    ("patients", "allergy_checked_at", "TEXT"),
    ("lab_parameters", "crit_low", "REAL"),        # below: critical (LL)
    ("diag_settings", "crit_escalate_min", "INTEGER NOT NULL DEFAULT 30"),  # critical result overdue after (minutes)
    ("diag_settings", "label_size", "TEXT NOT NULL DEFAULT '50x25'"),
    # the payer's price list a bill / service order was priced from (price_lists.resolve)
    ("bills", "price_list_id", "INTEGER REFERENCES price_lists(id)"),
    # consignment stock: vendor-owned until used; consumption invoiced once (stock_moves.invoice_id)
    ("grns", "consignment", "INTEGER NOT NULL DEFAULT 0"),
    ("stock_batches", "consignment", "INTEGER NOT NULL DEFAULT 0"),
    ("stock_moves", "invoice_id", "INTEGER REFERENCES supplier_invoices(id)"),
    ("purchase_returns", "consignment", "INTEGER NOT NULL DEFAULT 0"),
    ("supplier_invoices", "consignment", "INTEGER NOT NULL DEFAULT 0"),
    # the sub-store a nursing station keeps its consumables in (patient indents)
    ("ip_stations", "store_id", "INTEGER REFERENCES inv_stores(id)"),
    ("service_orders", "price_list_id", "INTEGER REFERENCES price_lists(id)"),  # Laboratory: sample label size (lab.LABEL_SIZES)
    ("critical_alerts", "escalated_by", "INTEGER REFERENCES users(id)"),
    ("critical_alerts", "escalated_at", "TEXT"),
    ("critical_alerts", "escalated_to", "TEXT"),
    ("critical_alerts", "escalate_note", "TEXT"),
    ("lab_parameters", "crit_high", "REAL"),       # above: critical (HH)
    ("lab_parameters", "crit_options", "TEXT"),    # Option choices that are critical (C), separated by |
    ("service_orders", "accession_no", "TEXT"),
    ("service_orders", "resource_id", "INTEGER REFERENCES diag_resources(id)"),
    ("service_orders", "acknowledged_by", "INTEGER REFERENCES users(id)"),
    ("service_orders", "acknowledged_at", "TEXT"),
    ("service_orders", "arrived_at", "TEXT"),
    ("service_orders", "started_by", "INTEGER REFERENCES users(id)"),
    ("service_orders", "started_at", "TEXT"),
    ("service_orders", "completed_by", "INTEGER REFERENCES users(id)"),
    ("service_orders", "completed_at", "TEXT"),
    # Item Master for every item type (purchase, stock and sale).
    ("drug_items", "item_type", "TEXT NOT NULL DEFAULT 'Medicine'"),
    ("drug_items", "uom", "TEXT"),
    ("drug_items", "tax_group_id", "INTEGER REFERENCES tax_groups(id)"),
    ("drug_items", "hsn_code", "TEXT"),
    ("drug_items", "reorder_level", "REAL NOT NULL DEFAULT 0"),
    ("drug_items", "track_expiry", "INTEGER NOT NULL DEFAULT 1"),
    ("drug_items", "barcode", "TEXT"),
    # Closed-loop MAR (plan phase 52): wristband + medicine barcode five-rights verification
    ("med_administrations", "patient_scanned", "INTEGER NOT NULL DEFAULT 0"),
    ("med_administrations", "patient_scan_code", "TEXT"),
    ("med_administrations", "med_scanned", "INTEGER NOT NULL DEFAULT 0"),
    ("med_administrations", "med_scan_code", "TEXT"),
    ("med_administrations", "scanned_item_id", "INTEGER REFERENCES drug_items(id)"),
    ("med_administrations", "five_rights", "TEXT"),
    ("med_administrations", "barcode_warnings", "TEXT"),
    ("med_administrations", "override_reason", "TEXT"),
    # Early warning (plan phase 53a): NEWS2 stored with the vitals set when it is saved
    ("vitals", "ews_score", "INTEGER"),
    ("vitals", "ews_risk", "TEXT"),                    # Low | Low-medium | Medium | High | Incomplete | Not scored
    ("vitals", "ews_sepsis", "INTEGER NOT NULL DEFAULT 0"),
    ("vitals", "ews_detail", "TEXT"),                  # JSON: points per parameter, missing inputs, sepsis reason
    # Order sets (plan phase 53b): the set an order / prescription was placed from
    ("service_orders", "order_set_id", "INTEGER REFERENCES order_sets(id)"),
    ("medications", "order_set_id", "INTEGER REFERENCES order_sets(id)"),
    ("medications", "verify_status", "TEXT"),  # CP1: NULL waiting, Verified, Clarification needed, Rejected
    ("medications", "verified_by", "INTEGER REFERENCES users(id)"),
    ("medications", "verified_at", "TEXT"),
    ("medications", "verify_note", "TEXT"),
    ("drug_generics", "high_alert", "INTEGER NOT NULL DEFAULT 0"),
    ("drug_generics", "lasa", "INTEGER NOT NULL DEFAULT 0"),
    ("compliance_settings", "require_rx_verification", "INTEGER NOT NULL DEFAULT 0"),
    ("med_administrations", "unverified_reason", "TEXT"),  # CP1: given before pharmacist verification
    ("medications", "supply", "TEXT"),  # CP2: NULL = pharmacy, 'Patient''s own'
    ("drug_generics", "controlled", "TEXT"),  # CP3: Narcotic / Psychotropic / Controlled (SFDA schedules)
    ("med_administrations", "double_check_by", "INTEGER REFERENCES users(id)"),  # CP3: second nurse (high-alert)
    ("bill_items", "cd_witness_id", "INTEGER REFERENCES users(id)"),  # CP3: witness when a controlled drug is issued
    ("drug_generics", "restricted_amr", "INTEGER NOT NULL DEFAULT 0"),  # CP5: restricted antimicrobial
    ("medications", "amr_status", "TEXT"),  # CP5: stewardship approval (Approved / Declined)
    # Infection control (plan phase 54b): the bed was left by a patient in isolation
    ("bed_cleaning", "terminal", "INTEGER NOT NULL DEFAULT 0"),
    # store hierarchy (a sub-store is supplied by a main store) and the pharmacy panel a store serves
    ("inv_stores", "main_store_id", "INTEGER REFERENCES inv_stores(id)"),
    ("inv_stores", "pharmacy_panel", "TEXT"),          # OP | IP: the panel dispenses from this store
    ("inv_stores", "is_blood_bank", "INTEGER NOT NULL DEFAULT 0"),  # Blood bank sub-store for empty bags (phase 58a)
    ("stock_batches", "sale_price", "REAL"),          # selling price per unit of this batch
    ("stock_batches", "tax_group_id", "INTEGER REFERENCES tax_groups(id)"),
    ("stock_transfers", "request_id", "INTEGER REFERENCES store_requests(id)"),
    ("bills", "store_id", "INTEGER REFERENCES inv_stores(id)"),   # pharmacy invoices: the store issued from
    # Blood Bank 58b-2: units released manually (two people) before the infection tests are complete
    ("bb_units", "untested", "INTEGER NOT NULL DEFAULT 0"),
    ("bb_units", "manual_release_id", "INTEGER REFERENCES bb_manual_releases(id)"),
    # Blood Bank 58b-3: separation time limit per product; donor tests entered and authorised in the Laboratory
    ("bb_isbt_products", "separation_hours", "INTEGER"),          # NULL = no limit
    ("bb_settings", "result_source", "TEXT NOT NULL DEFAULT 'Laboratory'"),   # Laboratory | Blood Bank
    ("bb_donation_tests", "status", "TEXT NOT NULL DEFAULT 'Authorised'"),    # Entered | Authorised | Returned
    ("bb_donation_tests", "authorised_by", "INTEGER REFERENCES users(id)"),
    ("bb_donation_tests", "authorised_at", "TEXT"),
    ("bb_collections", "lab_received_at", "TEXT"),
    ("bb_collections", "lab_received_by", "INTEGER REFERENCES users(id)"),
    ("bb_collections", "grouping_status", "TEXT"),                # Entered | Authorised
    ("bb_collections", "grouping_authorised_by", "INTEGER REFERENCES users(id)"),
    ("bb_collections", "grouping_authorised_at", "TEXT"),
    # Blood Bank 58c: patient sample validity, two-sample rule, transfusion completion and return windows
    ("bb_settings", "sample_valid_hours", "INTEGER NOT NULL DEFAULT 72"),
    ("bb_settings", "two_sample_rule", "INTEGER NOT NULL DEFAULT 1"),
    ("bb_settings", "completion_hours", "INTEGER NOT NULL DEFAULT 4"),
    ("bb_settings", "return_minutes", "INTEGER NOT NULL DEFAULT 30"),
    # Blood Bank 58c-2: a released unit recalled after its donor was blocked on a reactive result
    ("bb_units", "recall_at", "TEXT"),
    ("bb_units", "recall_reason", "TEXT"),
    ("inv_stores", "is_cssd", "INTEGER NOT NULL DEFAULT 0"),   # CSSD sub-store: packaging, indicators, instruments (59a)
    ("cssd_packs", "inspection_id", "INTEGER REFERENCES cssd_inspections(id)"),  # 59b-1
    ("cssd_packs", "version_id", "INTEGER REFERENCES cssd_set_versions(id)"),
    ("cssd_packs", "checklist_json", "TEXT"),
    ("cssd_packs", "receipt_id", "INTEGER REFERENCES cssd_receipts(id)"),
    ("cssd_packs", "bin_id", "INTEGER REFERENCES cssd_bins(id)"),                 # 59c-1: sterile store location
    ("cssd_packs", "reserved_ot_request_id", "INTEGER REFERENCES ot_requests(id)"),  # 59c-1: reserved for a surgery
    ("cssd_packs", "reserved_at", "TEXT"),
    ("cssd_packs", "reserved_by", "INTEGER REFERENCES users(id)"),
    ("cssd_packs", "request_id", "INTEGER REFERENCES cssd_requests(id)"),        # 59c-2: issued for a department request
    ("cssd_packs", "ack_at", "TEXT"),                                            # 59c-2: received at the destination
    ("cssd_packs", "ack_by", "INTEGER REFERENCES users(id)"),
    ("cssd_sets", "vendor_id", "INTEGER REFERENCES vendors(id)"),                 # 59c-3: a vendor's loaner set
    ("compliance_settings", "require_cssd_licence", "INTEGER NOT NULL DEFAULT 0"),  # 59d: CSSD release needs a licence
    # Dietary fixes (21 Dec): who ordered the diet, allergen groups excluded, NRS-2002 screening, admission-order diet
    ("diet_orders", "source", "TEXT"),            # Doctor | Dietitian (protocol)
    ("diet_orders", "doctor_id", "INTEGER REFERENCES doctors(id)"),  # responsible doctor
    ("diet_orders", "exclusions", "TEXT"),        # allergen groups excluded, comma-separated
    ("diet_trays", "exclusions", "TEXT"),
    ("nutrition_screens", "tool", "TEXT"),        # NRS-2002 (older rows: the first in-house score)
    ("nutrition_screens", "bmi_under_20", "INTEGER"),
    ("nutrition_screens", "lost_weight", "INTEGER"),
    ("nutrition_screens", "nrs_status", "INTEGER"),    # impaired nutritional status 0-3
    ("nutrition_screens", "nrs_severity", "INTEGER"),  # severity of disease 0-3
    ("nutrition_screens", "age_point", "INTEGER"),     # 1 when 70 or older
    ("nutrition_screens", "next_due", "TEXT"),         # re-screen date (not at risk: 7 days)
    ("admission_requests", "diet_type_id", "INTEGER REFERENCES diet_types(id)"),
    ("admission_requests", "diet_consistency", "TEXT"),
    ("admission_requests", "diet_exclusions", "TEXT"),
    ("admission_requests", "diet_note", "TEXT"),
    # Dialysis improvements (21 Dec): serology schedule (MOH / GDIPC dialysis IPC guideline), prescription signed by the
    # nephrologist, session charge, urea for Kt/V, the "unknown viral status" chair
    ("dialysis_patients", "hbv_status", "TEXT"),        # Susceptible | Vaccine immune | Naturally immune | HBsAg positive | Unknown
    ("dialysis_patients", "last_hbsag", "TEXT"),
    ("dialysis_patients", "last_anti_hbs", "TEXT"),
    ("dialysis_patients", "last_anti_hcv", "TEXT"),
    ("dialysis_patients", "last_alt", "TEXT"),
    ("dialysis_patients", "blood_flow_ml_min", "INTEGER"),
    ("dialysis_patients", "dialysate", "TEXT"),
    ("dialysis_patients", "presc_doctor_id", "INTEGER REFERENCES doctors(id)"),
    ("dialysis_patients", "presc_signed_by", "INTEGER REFERENCES users(id)"),
    ("dialysis_patients", "presc_signed_at", "TEXT"),
    ("dialysis_chairs", "unknown_status", "INTEGER NOT NULL DEFAULT 0"),
    ("dialysis_sessions", "encounter_id", "INTEGER REFERENCES encounters(id)"),
    ("dialysis_sessions", "order_id", "INTEGER REFERENCES service_orders(id)"),
    ("dialysis_sessions", "pre_urea", "REAL"),
    ("dialysis_sessions", "post_urea", "REAL"),
    ("dialysis_water_qc", "warnings", "TEXT"),
    # Dialysis D1-D3 (21 Dec): order from the EMR, recurring booking, session visit and bill with sections
    ("dialysis_sessions", "dorder_id", "INTEGER REFERENCES dialysis_orders(id)"),  # the dialysis order it was booked from
    ("dialysis_sessions", "modality", "TEXT"),
    ("dialysis_sessions", "approval_id", "INTEGER REFERENCES dialysis_approvals(id)"),
    ("dialysis_sessions", "bill_id", "INTEGER REFERENCES bills(id)"),        # the session's Dialysis bill (OP)
    ("dialysis_sessions", "visit_created", "INTEGER NOT NULL DEFAULT 0"),   # 1: the unit opened the session's visit
    ("dialysis_sessions", "arrived_at", "TEXT"),
    ("dialysis_sessions", "arrived_by", "INTEGER REFERENCES users(id)"),
    ("dialysis_sessions", "change_note", "TEXT"),                           # reschedule / missed / cancel reason
    ("dialysis_session_meds", "order_med_id", "INTEGER REFERENCES dialysis_order_meds(id)"),
    ("medications", "dialysis_order_med_id", "INTEGER REFERENCES dialysis_order_meds(id)"),
    ("inv_stores", "is_dialysis", "INTEGER NOT NULL DEFAULT 0"),  # dialysis sub-store: dialysers, lines, EPO …
    # Ambulance AMB-2: the highest level this vehicle is equipped / staffed for (dispatch refuses under-level).
    ("amb_vehicles", "service_level", "TEXT NOT NULL DEFAULT 'BLS'"),
    # Ambulance AMB-5: the vehicle's stock sub-store, linked checklist items and the transport charge.
    ("inv_stores", "is_ambulance", "INTEGER NOT NULL DEFAULT 0"),
    ("amb_vehicles", "store_id", "INTEGER REFERENCES inv_stores(id)"),
    ("amb_checklist_items", "item_id", "INTEGER REFERENCES drug_items(id)"),
    ("amb_transfer_medicines", "item_id", "INTEGER REFERENCES drug_items(id)"),
    ("amb_trips", "charge_order_id", "INTEGER REFERENCES service_orders(id)"),
    # Ambulance AMB-6: fleet odometer, document expiry, disinfection state and trip kilometres.
    ("amb_vehicles", "odometer_km", "INTEGER NOT NULL DEFAULT 0"),
    ("amb_vehicles", "mvpi_expiry", "TEXT"),
    ("amb_vehicles", "operating_permit_expiry", "TEXT"),
    ("amb_vehicles", "needs_disinfection", "INTEGER NOT NULL DEFAULT 0"),
    ("amb_trips", "start_km", "INTEGER"),
    ("amb_trips", "end_km", "INTEGER"),
    # TM-2: a telemedicine appointment and the meeting link released after payment.
    ("appointments", "telemedicine", "INTEGER NOT NULL DEFAULT 0"),
    ("tm_sessions", "appointment_id", "INTEGER REFERENCES appointments(id)"),
    ("tm_sessions", "link_released_at", "TEXT"),
    ("tm_sessions", "link_printed_at", "TEXT"),
    ("tm_monitor_readings", "enrolment_id", "INTEGER REFERENCES tm_rpm_enrolments(id)"),  # TM-3
    # Home care P1: clinician gender matching, guardian consent, GPS proof of visit and the hold reason.
    ("users", "gender", "TEXT"),
    ("users", "authority_role", "TEXT"),      # Medical director | Technical supervisor
    ("users", "secondment_until", "TEXT"),    # MOH secondment limit: the end of the placement
    ("patient_merges", "undone_at", "TEXT"),
    ("patient_merges", "undone_by", "INTEGER REFERENCES users(id)"),
    ("patient_merges", "undo_note", "TEXT"),
    ("hc_enrolments", "preferred_clinician_gender", "TEXT"),
    ("hc_enrolments", "consent_relation", "TEXT"),
    ("hc_enrolments", "guardian_id_type", "TEXT"),
    ("hc_enrolments", "guardian_id_no", "TEXT"),
    ("hc_enrolments", "consent_method", "TEXT"),
    ("hc_enrolments", "hold_reason", "TEXT"),
    ("hc_enrolments", "national_address", "TEXT"),  # Saudi National Address for home visits (GPS is on the visit)
    ("hc_visits", "checkin_lat", "REAL"),
    ("hc_visits", "checkin_lng", "REAL"),
    ("hc_visits", "checkout_lat", "REAL"),
    ("hc_visits", "checkout_lng", "REAL"),
    ("hc_visits", "sample_id", "INTEGER REFERENCES lab_samples(id)"),  # home collection/dispatch
    ("hc_visits", "cold_box_temp_c", "REAL"),      # collection temperature
    ("hc_visits", "cold_box_handoff_c", "REAL"),   # temperature at the lab hand-off
    ("hc_visits", "route_order", "INTEGER"),       # HHC-4a: position on the clinician's day route
    ("hc_visits", "checked_out_at", "TEXT"),       # HHC-4b
    ("hc_visits", "missed_reason", "TEXT"),
    ("hc_visits", "no_home_meds", "INTEGER NOT NULL DEFAULT 0"),  # HHC-4c
    ("hc_visits", "meds_reviewed_by", "INTEGER REFERENCES users(id)"),
    ("hc_visits", "meds_reviewed_at", "TEXT"),
    ("hc_enrolments", "zone", "TEXT"),             # HHC-4a (dropdown list hc_zone)
    ("hc_enrolments", "distance_km", "REAL"),
    ("hc_enrolments", "distance_reason", "TEXT"),  # needed beyond the 50 km MOH coverage radius
    ("drug_items", "requires_cold", "INTEGER NOT NULL DEFAULT 0"),  # HHC-3: refrigerated delivery
    ("einvoices", "portion", "TEXT"),  # P1 split invoicing: 'Patient' share / 'Insurer' share (NULL = whole bill)
    # OT Track B: what a payer's surgery package covers beyond a single non-bilateral procedure.
    ("price_list_surgery_packages", "stay_days", "INTEGER NOT NULL DEFAULT 0"),
    ("price_list_surgery_packages", "room_category_id", "INTEGER REFERENCES ip_bed_categories(id)"),
    ("price_list_surgery_packages", "multi_procedures", "INTEGER NOT NULL DEFAULT 0"),
    ("price_list_surgery_packages", "bilateral", "INTEGER NOT NULL DEFAULT 0"),
    # Stage SM: a version for some locations and the common record it was made from
    ("price_lists", "based_on_id", "INTEGER REFERENCES price_lists(id)"),
    ("payer_contracts", "based_on_id", "INTEGER REFERENCES payer_contracts(id)"),
    ("form_templates", "based_on_id", "INTEGER REFERENCES form_templates(id)"),
    ("vital_templates", "based_on_id", "INTEGER REFERENCES vital_templates(id)"),
    ("order_sets", "based_on_id", "INTEGER REFERENCES order_sets(id)"),
    # Insurer master: the address a Standard tax invoice prints (VAT number is already there).
    ("nphies_payers", "address", "TEXT"),
    # Dental Track B: the external lab invoice in Payables and the PACS link of an image.
    ("dental_lab_orders", "supplier_invoice_id", "INTEGER REFERENCES supplier_invoices(id)"),
    ("dental_images", "pacs_url", "TEXT"),
    # Code sets Track B: LOINC on whole lab tests / panels.
    ("services", "loinc_code", "TEXT"),
    # SNOMED CT on the diagnosis master and its snapshot in the encounter.
    ("icd10_codes", "snomed_code", "TEXT"),
    ("encounter_diagnoses", "snomed_code", "TEXT"),
    # AR-DRG grouping variables on an inpatient claim (the grouper itself is licensed software).
    ("insurance_claims", "drg_code", "TEXT"),
    ("insurance_claims", "drg_description", "TEXT"),
    ("insurance_claims", "drg_weight", "REAL"),
    ("insurance_claims", "mdc", "TEXT"),
    # Ambulance gap fixes (22 Dec): a lower level than the risk score needs a reason; the new destination of a
    # diversion; a private trip's self-pay bill.
    ("amb_requests", "level_reason", "TEXT"),
    ("amb_trips", "divert_to", "TEXT"),
    ("amb_trips", "charge_bill_id", "INTEGER REFERENCES bills(id)"),
]


# Indexes on child rows read by their parent (DATABASE.md 7.1). Created in migrate() after EXTRA_COLUMNS,
# so they also work on databases where the column was added later. (table, columns); name = ix_<table>_<cols>.
EXTRA_INDEXES = [
    ("encounters", "encounter_type_id"), ("encounters", "couple_id"),
    ("dialysis_sessions", "dorder_id"), ("dialysis_sessions", "encounter_id"), ("dialysis_session_meds", "order_med_id"),
    # purchasing documents
    ("pr_lines", "pr_id"), ("rfq_lines", "rfq_id"), ("po_lines", "po_id"), ("grn_lines", "grn_id"),
    ("purchase_return_lines", "return_id"), ("store_request_lines", "request_id"), ("tax_components", "group_id"),
    ("grns", "po_id"), ("supplier_payments", "invoice_id"),
    # billing, lab collection, invoice cancel / returns
    ("service_orders", "bill_id"), ("service_orders", "sample_id"), ("bill_items", "order_id"),
    ("bill_items", "medication_id"), ("dispense_batches", "bill_item_id"), ("medications", "bill_id"),
    # chart and ADT
    ("lab_samples", "encounter_id"), ("medications", "encounter_id"), ("admissions", "patient_id"),
    ("patient_photos", "patient_id"), ("clinical_reports", "encounter_id"), ("critical_alerts", "order_id"),
    ("diag_result_files", "result_id"), ("admission_requests", "patient_id"),
    # record history, audit reports, batch traceability
    ("audit_log", "entity, entity_id"), ("audit_log", "at"), ("stock_moves", "batch_id"), ("stock_moves", "invoice_id"),
    # lab reports by collection date (Sample Log, Rejection Statistics)
    ("lab_samples", "collected_at"),
    ("mar_scan_logs", "med_administration_id"),
    ("cssd_packs", "bin_id"), ("cssd_packs", "reserved_ot_request_id"),   # CSSD 59c-1 (columns added later)
    ("cssd_packs", "request_id"),                                          # CSSD 59c-2
]


def index_name(table, cols):
    return "ix_" + table + "_" + "_".join(c.strip() for c in cols.split(","))


def _has_unique(db, table, column):
    """True if `column` has its own UNIQUE constraint in the table definition."""
    for idx in db.execute(f"PRAGMA index_list({table})").fetchall():
        if idx["unique"] and idx["origin"] == "u":
            cols = [r["name"] for r in db.execute(f"PRAGMA index_info({idx['name']})")]
            if cols == [column]:
                return True
    return False


def _drop_not_null(db, table, column, unique=False):
    """SQLite can't drop NOT NULL (or, with unique=True, a column's UNIQUE) in place: rebuild
    `table` once from its schema.sql definition, keeping ids and data. Returns True if rebuilt
    (its indexes must then be recreated)."""
    info = {r["name"]: r for r in db.execute(f"PRAGMA table_info({table})")}
    if not (_has_unique(db, table, column) if unique else info[column]["notnull"]):
        return False
    return _rebuild(db, table)


def _rebuild_for(db, table, needle):
    """Rebuild `table` from schema.sql when its stored definition lacks `needle` (e.g. a new CHECK value)."""
    sql = db.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
    return sql is not None and needle not in sql[0] and _rebuild(db, table)


# Columns that used to default to UTC (datetime('now')); everything else was always local time.
LOCAL_TIME_COLUMNS = [("users", "created_at"), ("patients", "created_at"), ("appointments", "created_at"),
                      ("audit_log", "at"), ("login_attempts", "at"), ("patient_photos", "created_at")]
UTC_DEFAULT = "DEFAULT (datetime('now'))"
LOCAL_DEFAULT = "DEFAULT (datetime('now', 'localtime'))"


def _utc_tables(db):
    """Tables whose stored definition still has the UTC default (taken before schema.sql / rebuilds)."""
    names = {t for t, _ in LOCAL_TIME_COLUMNS}
    return {r["name"] for r in db.execute("SELECT name, sql FROM sqlite_master WHERE type = 'table'")
            if r["name"] in names and UTC_DEFAULT in (r["sql"] or "")}


def _localise_timestamps(db, utc_tables):
    """One-time switch from UTC to local time (IMPLEMENTATION_PLAN 0.5): convert the stored values written in UTC
    (the default-filled columns above, patients.updated_at and every deleted_at) and change the column defaults
    in place. SQLite can't ALTER a default; its documented way is editing the stored CREATE TABLE text with
    writable_schema (no table rebuild, so columns added at run time are kept). One transaction: all or nothing."""
    if not utc_tables:
        return False
    from .recycle import DELETABLE
    from .security import drop_triggers
    db.commit()
    db.begin_write()
    drop_triggers(db)  # the audit times are rewritten once; the chain is rebuilt afterwards (security.ensure_chain)
    if "audit_log" in utc_tables and "hash" in {r["name"] for r in db.execute("PRAGMA table_info(audit_log)")}:
        db.execute("UPDATE audit_log SET prev_hash = NULL, hash = NULL")
    for table, col in LOCAL_TIME_COLUMNS:
        if table in utc_tables:
            db.execute(f"UPDATE {table} SET {col} = datetime({col}, 'localtime') WHERE {col} IS NOT NULL")
    cols = lambda t: {r["name"] for r in db.execute(f"PRAGMA table_info({t})")}
    if "patients" in utc_tables and "updated_at" in cols("patients"):
        db.execute("UPDATE patients SET updated_at = datetime(updated_at, 'localtime') WHERE updated_at IS NOT NULL")
    if "patients" in utc_tables:  # soft deletes were stamped in UTC too (recycle.soft_delete)
        for spec in DELETABLE.values():
            if "deleted_at" in cols(spec["table"]):
                db.execute(f"UPDATE {spec['table']} SET deleted_at = datetime(deleted_at, 'localtime') "
                           "WHERE deleted_at IS NOT NULL")
    version = db.execute("PRAGMA schema_version").fetchone()[0]
    db.execute("PRAGMA writable_schema = ON")
    marks = ", ".join("?" for _ in utc_tables)
    db.execute(f"UPDATE sqlite_master SET sql = replace(sql, ?, ?) WHERE type = 'table' AND name IN ({marks})",
               (UTC_DEFAULT, LOCAL_DEFAULT, *sorted(utc_tables)))
    db.execute(f"PRAGMA schema_version = {version + 1}")
    db.execute("PRAGMA writable_schema = OFF")
    db.commit()
    check = db.execute("PRAGMA integrity_check").fetchone()[0]
    if check != "ok":
        raise RuntimeError(f"Database check failed after switching timestamps to local time: {check}")
    return True


def _rebuild(db, table):
    info = {r["name"]: r for r in db.execute(f"PRAGMA table_info({table})")}
    with current_app.open_resource("schema.sql") as f:
        schema = f.read().decode("utf8")
    create = re.search(rf"CREATE TABLE IF NOT EXISTS {table} \(.*?\n\);", schema, re.S).group(0)
    create = create.replace(f"CREATE TABLE IF NOT EXISTS {table}", f"CREATE TABLE {table}_new")
    db.commit()
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute(f"DROP TABLE IF EXISTS {table}_new")
    db.execute(create)
    have = {r["name"] for r in db.execute(f"PRAGMA table_info({table}_new)")}
    for t, col, typ in EXTRA_COLUMNS:  # columns added after the table was first created
        if t == table and col not in have:
            db.execute(f"ALTER TABLE {table}_new ADD COLUMN {col} {typ}")
            have.add(col)
    cols = ", ".join(c for c in info if c in have)
    db.executescript(f"""
        BEGIN;
        INSERT INTO {table}_new ({cols}) SELECT {cols} FROM {table};
        DROP TABLE {table};
        ALTER TABLE {table}_new RENAME TO {table};
        COMMIT;
        PRAGMA foreign_keys = ON;
    """)
    return True


def _fix_asset_wo_parts(db):
    """OpenCode's draft `asset_wo_parts` pointed at a table that doesn't exist (inv_items): rebuild it, while still
    empty, to point at the Item Master (drug_items)."""
    sql = (db.execute("SELECT sql FROM sqlite_master WHERE name = 'asset_wo_parts'").fetchone() or [""])[0] or ""
    if "inv_items" in sql and not db.execute("SELECT 1 FROM asset_wo_parts").fetchone():
        db.execute("DROP TABLE asset_wo_parts")
        db.execute("""CREATE TABLE asset_wo_parts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, work_order_id INTEGER NOT NULL REFERENCES asset_work_orders(id),
            item_id INTEGER NOT NULL REFERENCES drug_items(id), batch_id INTEGER REFERENCES stock_batches(id),
            qty REAL NOT NULL, cost REAL NOT NULL DEFAULT 0,
            issued_at TEXT NOT NULL DEFAULT (datetime('now','localtime')), issued_by INTEGER REFERENCES users(id))""")
        db.execute("CREATE INDEX IF NOT EXISTS ix_asset_wo_parts_wo ON asset_wo_parts(work_order_id)")

def _privileges_from_modules(db):
    """Before per-menu privileges, logins had a list of modules and a role. Give each login
    the privileges that matched what it could do then."""
    from .modules import MENUS
    for u in db.execute("SELECT * FROM users WHERE role != 'admin' AND username IS NOT NULL").fetchall():
        mods = set((u["modules"] or "").split(","))
        if "personnel" in mods:
            mods.add("user_management")  # personnel users managed logins until now
        grant = []
        for key, item in MENUS.items():
            if item["module"] not in mods:
                continue
            for action in item["actions"]:
                if (key, action) == ("patients", "delete"):
                    continue  # was administrators only
                if u["role"] == "doctor" and (key, action) in {
                        ("patients", "create"), ("patients", "edit"),
                        ("appointments", "create"), ("appointments", "cancel")}:
                    continue
                if u["role"] != "doctor" and (key, action) == ("appointments", "consult"):
                    continue
                grant.append((u["id"], key, action))
        db.executemany("INSERT OR IGNORE INTO user_privileges (user_id, menu, action) VALUES (?, ?, ?)", grant)


def missing_columns(db):
    """Columns this version uses that the database doesn't have: schema.sql changes a table only when it makes it, so a new column
    also belongs in EXTRA_COLUMNS. Compared with the structure `scripts/make_pg_schema.py` keeps."""
    from .pg import load
    return [f"{t}.{c}" for t, x in load()["tables"].items() if (have := dbapi.columns(db, t)) for c in x["columns"] if c not in have
            and not x["columns"][c].get("generated")]


def migrate():
    """Create missing tables/columns. Safe to run on every start."""
    from .fields import ensure_schema
    db = get_db()
    if db.engine == "sqlite" and dbapi.table_exists(db, "facilities") and db.execute("SELECT COUNT(*) FROM facilities").fetchone()[0] > 1:
        raise RuntimeError("This file is a backup of several facilities: it can't be used as the HIS's own database. "
                           "Put it into an empty PostgreSQL database with `flask --app hms pg-copy` (README, Restore).")
    pg = db.engine == "postgresql"  # upgrades of old SQLite files are skipped there; the starter data is the same
    if not pg:
        db.execute("PRAGMA journal_mode = WAL")  # stored in the file: readers no longer block the writer
    tables = dbapi.table_names(db)  # before anything is added
    had_privileges = "user_privileges" in tables
    had_users = "users" in tables
    had_encounters = "encounters" in tables
    had_bills = "bills" in tables
    had_vitals = "vitals" in tables
    had_assessments = "assessments" in tables
    had_notes = "clinical_notes" in tables
    had_icd = "icd10_codes" in tables
    had_code_sets = "code_catalogue" in tables
    had_services = "services" in tables
    had_drugs = "drug_generics" in tables
    had_diag = "diag_results" in tables
    had_inventory = "inv_stores" in tables
    had_store_requests = "store_requests" in tables
    had_consignment = "consignment" in dbapi.columns(db, "grns")
    had_sample_log = "lab_sample_tests" in tables
    had_critical = "critical_alerts" in tables
    had_ipd = "admissions" in tables
    had_arrival = had_ipd and "arrived_at" in dbapi.columns(db, "admissions")
    had_adt_dashboard = had_privileges and db.execute(
        "SELECT 1 FROM user_privileges WHERE menu IN ('adt_dashboard', 'adt_census') LIMIT 1").fetchone() is not None
    had_housekeeping = "bed_cleaning" in tables
    had_transfer_requests = "transfer_requests" in tables
    had_shift_notes = "nursing_shift_notes" in tables
    had_order_sets = "order_sets" in tables
    had_privacy = "privacy_notices" in tables
    had_retention = "retention_rules" in tables
    had_blood_bank = "bb_isbt_products" in tables
    had_ews = "ews_alerts" in tables
    had_mar = "med_administrations" in tables
    had_io = "io_entries" in tables
    had_verbal = "verbal_orders" in tables
    had_indents = "patient_indents" in tables
    had_enc_types = "encounter_types" in tables
    had_dental = "dental_treatments" in tables
    had_quarantine = "quarantine_until" in dbapi.columns(db, "ivf_donor_samples")
    had_sep_limit = "separation_hours" in dbapi.columns(db, "bb_isbt_products")
    had_bb_lab = "grouping_status" in dbapi.columns(db, "bb_collections")
    had_bb_issues = "bb_issues" in tables
    had_cssd = "cssd_sets" in tables
    had_cssd_requests = "cssd_requests" in tables
    had_ivf = "ivf_couples" in tables
    had_insurance = "insurance_claims" in tables
    had_nphies = "nphies_settings" in tables
    had_elig = "insurance_eligibilities" in tables
    had_ot = "ot_tariff" in tables
    had_ward_gender = "gender" in dbapi.columns(db, "ip_wards")
    had_req_ack = "acknowledged_at" in dbapi.columns(db, "admission_requests")
    had_er = "er_bay" in dbapi.columns(db, "encounters")
    had_price_lists = "price_lists" in tables
    had_rejection_stats = "ix_lab_samples_collected_at" in dbapi.index_names(db)
    had_interactions = "drug_interactions" in tables
    had_escalation = "escalated_at" in dbapi.columns(db, "critical_alerts")
    had_pharmacy = had_users and "dispense_status" in dbapi.columns(db, "medications")
    had_anc = "ob_pregnancies" in tables
    had_labour = "ob_labours" in tables
    had_postnatal = "ob_postnatal_visits" in tables
    had_verify = "verify_status" in dbapi.columns(db, "medications")
    had_cd = "cd_counts" in tables
    had_cmp = "cmp_orders" in tables
    had_path = "path_cases" in tables
    had_micro = "micro_cases" in tables
    had_contracts = "payer_contracts" in tables
    had_shifts = "cashier_shifts" in tables
    had_amb_crew = "amb_crew_shifts" in tables
    had_corporate = "corporate_accounts" in tables
    if pg:
        from .pg import upgrade
        upgrade(db.raw)  # tables, columns, keys, indexes, functions, triggers (57d-2)
        from . import sites
        sites.whole_group(db)
        if not sites.all_ids(db):
            db.see(1, [1])  # a new database: its first facility is made below
    else:
        utc_tables = _utc_tables(db)  # before schema.sql / rebuilds, which write the new local defaults
        with current_app.open_resource("schema.sql") as f:
            db.executescript(f.read().decode("utf8"))
        for table, col, typ in EXTRA_COLUMNS:
            have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
            if col not in have:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        from .facility_map import owned
        for table in dbapi.table_names(db):  # E2-1: everything there belongs to the one facility
            if owned(table) and not table.startswith("sqlite_") and "facility_id" not in dbapi.columns(db, table):
                db.execute(f"ALTER TABLE {table} ADD COLUMN facility_id INTEGER NOT NULL DEFAULT 1")
        if "facility_id" in dbapi.columns(db, "vital_template_answers"):  # shared like the questions (SM-2)
            db.execute("ALTER TABLE vital_template_answers DROP COLUMN facility_id")
        rebuilt = _drop_not_null(db, "users", "username")  # employees without a login
        rebuilt |= _drop_not_null(db, "appointments", "patient_id")  # booked before registration
        rebuilt |= _drop_not_null(db, "encounters", "appointment_id", unique=True)  # re-check-in after cancel
        rebuilt |= _drop_not_null(db, "drug_items", "dose_id")  # items that are not medicines
        rebuilt |= _drop_not_null(db, "verbal_orders", "admission_id")  # ER verbal orders (no admission)
        rebuilt |= _rebuild_for(db, "encounters", "'IP'")  # inpatient encounters (admissions)
        rebuilt |= _rebuild_for(db, "icd10_codes", "UNIQUE (code_system, code)")  # ICD-10-AM beside WHO ICD-10 (ids kept)
        rebuilt |= _rebuild_for(db, "rehab_lines", "NULL while waiting for the insurer")  # no order before the insurer's approval
        rebuilt |= _rebuild_for(db, "helpdesk_tickets", "'Facilities'")  # HK-4: Facilities team on the service desk
        if had_ipd:
            rebuilt |= _drop_not_null(db, "ip_beds", "ward_id")  # beds of rooms have no ward
        if rebuilt:
            with current_app.open_resource("schema.sql") as f:
                db.executescript(f.read().decode("utf8"))  # recreate indexes of rebuilt tables
        for table, cols in EXTRA_INDEXES:
            db.execute(f"CREATE INDEX IF NOT EXISTS {index_name(table, cols)} ON {table} ({cols})")
        if db.execute("SELECT 1 FROM payments WHERE receipt_no IS NOT NULL GROUP BY receipt_no HAVING COUNT(*) > 1").fetchone():
            click.echo("Payments: some receipt numbers exist twice, so the database can't refuse a double one (index left out).", err=True)
        else:
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_receipt ON payments(receipt_no) WHERE receipt_no IS NOT NULL")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_drug_items_barcode ON drug_items(barcode COLLATE NOCASE) "
                   "WHERE barcode IS NOT NULL")
    def fill():
        # Back-fill users created before user types and modules existed.
        db.execute("""UPDATE users SET user_type = CASE role WHEN 'doctor' THEN 'Doctor' ELSE 'Normal User' END
                      WHERE user_type IS NULL""")
        db.execute("UPDATE users SET modules = ? WHERE modules IS NULL AND role = 'admin'", (ALL_MODULES,))
        db.execute("UPDATE users SET modules = 'front_office' WHERE modules IS NULL")
        if had_users and not had_privileges:
            _privileges_from_modules(db)
        if had_ipd:  # beds set up before the Bed Master hierarchy (does nothing once a building exists)
            from .ipd import upgrade_bed_hierarchy
            upgrade_bed_hierarchy(db)
        if had_ipd and not had_arrival:  # patients admitted before arrival was recorded are in their beds
            db.execute("UPDATE admissions SET arrived_at = admitted_at WHERE arrived_at IS NULL")
        ensure_schema(db)
        have_pi = dbapi.columns(db, "patient_insurance")
        for col in ("eligibility_status", "eligibility_note", "eligibility_at"):  # PC: latest eligibility on the policy
            if col not in have_pi:
                db.execute(f"ALTER TABLE patient_insurance ADD COLUMN {col} TEXT")
        from .recycle import ensure_columns
        if not pg:
            ensure_columns(db)  # soft-delete columns (deleted, deleted_at, deleted_by)
            _localise_timestamps(db, utc_tables)
        if had_users and not had_encounters:
            from .encounters import backfill
            backfill(db)  # visits recorded before encounters existed
            # whoever could check in / complete appointments gets the same on encounters
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'encounters', action FROM user_privileges
                          WHERE menu = 'appointments' AND action IN ('view', 'edit', 'cancel', 'consult', 'print')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'encounters', 'create' FROM user_privileges
                          WHERE menu = 'appointments' AND action = 'edit'""")
        if had_users and not had_bills:
            # Billing for whoever creates encounters (front desk); EMR for whoever consults (doctors).
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT p.user_id, 'billing', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'edit' UNION SELECT 'print') a
                          WHERE p.menu = 'encounters' AND p.action = 'create'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT p.user_id, 'emr_patients', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'consult' UNION SELECT 'print') a
                          WHERE p.menu = 'encounters' AND p.action = 'consult'""")
        if had_users and not had_vitals:
            # Nurses record triage; whoever uses the EMR sees vitals there (no grant needed).
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT u.id, 'nursing_triage', a.action FROM users u
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'create' UNION SELECT 'delete') a
                          WHERE u.user_type = 'Nurse' AND u.username IS NOT NULL AND u.role != 'admin'""")
        from .nursing import convert_old_vitals, seed_vitals_master
        seed_vitals_master(db)  # default vitals and the General / Emergency categories
        from .nursing import add_ews_params
        add_ews_params(db)  # NEWS2 inputs (consciousness, air or oxygen) on databases seeded before phase 53a
        convert_old_vitals(db)  # sets recorded before the Vitals master (no category yet)
        from .assessments import seed_templates
        seed_templates(db)  # an example template (Morse Fall Scale) on first start
        if had_users and not had_assessments:
            # whoever records vitals fills in vital templates too
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_assessments', action FROM user_privileges
                          WHERE menu = 'nursing_triage'""")
        from .form_templates import seed_templates as seed_form_templates
        seed_form_templates(db)  # example doctor and nursing templates on first start
        from .form_templates import seed_round_note
        seed_round_note(db)  # inpatients: the doctor's daily round note
        from .mar import seed_times
        seed_times(db)  # MAR: dose times per frequency
        if had_users and not had_notes:
            # whoever records vitals writes nurses notes; doctors (EMR consult) verify and see confidential headings
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_notes', action FROM user_privileges
                          WHERE menu = 'nursing_triage' AND action IN ('view', 'create', 'delete')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT p.user_id, 'emr_patients', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'verify' AS action UNION SELECT 'confidential') a
                          WHERE p.menu = 'emr_patients' AND p.action = 'consult'""")
        from .clinical_master import seed_clinical_masters
        seed_clinical_masters(db)  # common chief complaints and ICD-10 codes on first start
        if had_users and not had_icd:
            # whoever maintains Master → Templates maintains the complaint and ICD-10 lists too
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT p.user_id, m.menu, p.action FROM user_privileges p
                          CROSS JOIN (SELECT 'chief_complaints' AS menu UNION SELECT 'icd10') m
                          WHERE p.menu = 'form_templates'""")
        from .services import seed_services
        seed_services(db)  # Lab, Radiology, Cardiology, OP Procedures, Surgery and sample services on first start
        from .pathology import seed_pathology
        seed_pathology(db)  # HP: Cytology sub-category and starter pathology services when their codes are free
        from .microbiology import seed_microbiology
        seed_microbiology(db)  # MB: organisms, antibiotics, starter culture services
        from .oncology import seed_oncology
        seed_oncology(db)  # ONC: regimen library, hazardous flag on chemotherapy generics
        from .mortuary import seed_mortuary
        seed_mortuary(db)  # MO: fridge slots F1-1 … F1-4
        from .rehab import seed_rehab
        seed_rehab(db)  # RH: rooms, therapy sub-categories and starter services
        from .ot_tariff import seed as seed_ot
        seed_ot(db)  # OT tariff rules, theatres, anaesthesia types
        from .ot_pac import seed as seed_ot_consents
        seed_ot_consents(db)  # OT consent texts
        db.execute("INSERT OR IGNORE INTO compliance_settings (id) VALUES (1)")
        from .dental import seed as seed_dental
        seed_dental(db)  # Dental service category, diagnoses and treatments when missing
        if had_users and not had_services:
            # whoever maintains Master → Templates maintains the Service Master too
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'services', action FROM user_privileges WHERE menu = 'form_templates'""")
        if had_users and not had_pharmacy:
            # services are now billed by the front office: whoever collects payments creates invoices
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'billing', 'create' FROM user_privileges WHERE menu = 'billing' AND action = 'edit'""")
        from .diagnostics import seed_diagnostics
        seed_diagnostics(db)  # sections of the service categories, lab parameters, rooms, settings on first start
        if had_users and not had_diag:
            # whoever maintains the Service Master sets up lab tests and rooms; doctors see results in the EMR
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'diag_setup', action FROM user_privileges WHERE menu = 'services'""")
            # whoever prints bills prints lab reports
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT p.user_id, 'lab_reports', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'print') a
                          WHERE p.menu = 'billing' AND p.action = 'print'""")
        if not had_critical:
            from .diagnostics import seed_critical_limits
            seed_critical_limits(db)  # typical critical limits for the default lab tests
        if had_users and not had_escalation:
            # senior result authorisers (level 2 / 3) supervise overdue critical results
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT p.user_id, m.menu, 'supervise' FROM user_privileges p
                          CROSS JOIN (SELECT 'lab_critical' AS menu UNION SELECT 'emr_critical') m
                          WHERE p.menu = 'lab_authorise' AND p.action IN ('level2', 'level3')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'emr_critical', 'view' FROM user_privileges
                          WHERE menu = 'lab_authorise' AND action IN ('level2', 'level3')""")
        if had_users and not had_order_sets:
            # order sets are clinical content: whoever maintains the templates maintains them
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'order_sets', action FROM user_privileges
                          WHERE menu = 'form_templates' AND action IN ('view', 'create', 'edit')""")
        if had_users and not had_ews:
            # Early warning: whoever records vitals sees the board; doctors (EMR) see and acknowledge the alerts
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_ews', 'view' FROM user_privileges WHERE menu = 'nursing_triage' AND action = 'view'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'emr_ews', 'view' FROM user_privileges WHERE menu = 'emr_patients' AND action = 'view'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'emr_ews', 'acknowledge' FROM user_privileges WHERE menu = 'emr_patients' AND action = 'consult'""")
        if had_users and not had_critical:
            # doctors who consult acknowledge critical results; result authorisers record whom they informed
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'emr_critical', 'view' FROM user_privileges WHERE menu = 'emr_patients' AND action = 'view'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'emr_critical', 'acknowledge' FROM user_privileges WHERE menu = 'emr_patients' AND action = 'consult'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT p.user_id, 'lab_critical', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'edit') a
                          WHERE p.menu IN ('lab_authorise', 'lab_results') AND p.action = 'view'""")
        from .drugs import seed_drugs
        seed_drugs(db)  # sample generics, recommended doses and brands on first start
        from .interactions import seed_interactions
        seed_interactions(db)  # starter list of common interactions on first start
        from .ipd import seed_ipd
        seed_ipd(db)  # bed categories, a nursing station, wards and beds on first start
        from .inventory import seed_inventory
        seed_inventory(db)  # stores, tax groups and their components on first start
        # allergies recorded before reactions were a list: their one reaction / severity becomes the first row
        db.execute("""INSERT INTO allergy_reactions (allergy_id, reaction, severity, created_by, created_at)
                      SELECT a.id, COALESCE(NULLIF(trim(a.reaction), ''), 'Not specified'), a.severity, a.created_by, a.created_at
                      FROM patient_allergies a WHERE NOT EXISTS (SELECT 1 FROM allergy_reactions r WHERE r.allergy_id = a.id)""")
        # tests of samples collected before lab_sample_tests existed (a rejected sample's tests only while awaiting recollection)
        if not pg:
            db.execute("""INSERT OR IGNORE INTO lab_sample_tests (sample_id, order_id)
                          SELECT sample_id, id FROM service_orders WHERE sample_id IS NOT NULL""")
            db.execute("""INSERT OR IGNORE INTO lab_sample_tests (sample_id, order_id)
                          SELECT s.id, o.id FROM service_orders o JOIN lab_samples s
                          ON o.work_note LIKE 'Sample ' || s.sample_no || ' rejected:%' WHERE s.status = 'Rejected'""")
        if had_users and not had_sample_log:
            # whoever works in the sample screens sees the sample log
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'lab_samplelog', 'view' FROM user_privileges
                          WHERE menu IN ('lab_collection', 'lab_dispatch', 'lab_acceptance') AND action = 'view'""")
        if had_users and not had_consignment:
            # whoever books supplier invoices sees consignment use and invoices it
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'inv_consignment', action FROM user_privileges
                          WHERE menu = 'inv_invoices' AND action IN ('view', 'create')""")
        if had_users and not had_ot:
            # whoever maintains the Service Master maintains the OT tariff
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'ot_tariff', action FROM user_privileges
                          WHERE menu = 'services' AND action IN ('view', 'edit')""")
        if not had_ot:  # room categories charge more for surgery in better rooms (editable in OT Tariff)
            from .ot_tariff import ROOM_PCT
            for name, pct in ROOM_PCT.items():
                db.execute("UPDATE ip_bed_categories SET surgery_pct = ? WHERE name = ?", (pct, name))
        if not had_ward_gender:  # existing male / female wards keep to their gender (by name)
            db.execute("UPDATE ip_wards SET gender = 'Female' WHERE lower(name) LIKE '%female%' OR lower(name) LIKE '%women%'")
            db.execute("""UPDATE ip_wards SET gender = 'Male' WHERE gender = 'Any'
                          AND (lower(name) LIKE '%male%' OR lower(name) LIKE '% men%' OR lower(name) LIKE 'men%')""")
        if had_users and not had_req_ack:
            # ADT staff who see admission requests acknowledge the ER ones
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'adt_requests', 'acknowledge' FROM user_privileges
                          WHERE menu = 'adt_requests' AND action = 'view'""")
        if had_users and not had_er:
            # the ER board is a front-line screen: whoever opens encounters works it (view / register / edit),
            # whoever records vitals sees it
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'er_board', CASE action WHEN 'create' THEN 'register' ELSE action END
                          FROM user_privileges WHERE menu = 'encounters' AND action IN ('view', 'create', 'edit')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'er_board', 'view' FROM user_privileges
                          WHERE menu = 'nursing_triage' AND action = 'view'""")
        if had_users and not had_price_lists:
            # whoever maintains the Service Master maintains the payer price lists
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'price_lists', action FROM user_privileges
                          WHERE menu = 'services' AND action IN ('view', 'create', 'edit')""")
        if had_users and not had_rejection_stats:
            # whoever sees the sample log sees the rejection statistics
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'lab_rejections', a.action FROM user_privileges
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'print') a
                          WHERE menu = 'lab_samplelog' AND user_privileges.action = 'view'""")
        if had_users and not had_store_requests:
            # the IP Panel works like the OP Panel; stock entry like adjustments; store requests like transfers
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'pharmacy_ip', action FROM user_privileges WHERE menu = 'pharmacy_op'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'inv_entry', action FROM user_privileges WHERE menu = 'inv_adjust'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'inv_requests', action FROM user_privileges WHERE menu = 'inv_transfers'""")
        if had_users and not had_inventory:
            # whoever maintains the Item Master sets up stores and taxes; pharmacists see the stock
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'inv_setup', action FROM user_privileges WHERE menu = 'drug_items'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'inv_stock', 'view' FROM user_privileges WHERE menu = 'pharmacy_op' AND action = 'view'""")
        if had_users and had_ipd and not had_adt_dashboard:
            # whoever works in ADT sees its dashboard and the daily census
            for menu, acts in (("adt_dashboard", "'view'"), ("adt_census", "'view', 'print'")):
                db.execute(f"""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                               SELECT DISTINCT p.user_id, ?, a.action FROM user_privileges p
                               JOIN (SELECT 'view' AS action UNION SELECT 'print') a ON a.action IN ({acts})
                               WHERE p.menu IN ('adt_requests', 'adt_inpatients', 'adt_beds') AND p.action = 'view'""", (menu,))
        if had_users and not had_ipd:
            # front office encounter staff run ADT; cashiers run IP billing; whoever keeps the Service Master sets up IP
            for menu, acts in (("adt_requests", "'view', 'create', 'cancel'"), ("adt_inpatients", "'view', 'edit', 'cancel', 'print'"),
                               ("adt_beds", "'view', 'edit'"), ("adt_dashboard", "'view'"), ("adt_census", "'view', 'print'")):
                db.execute(f"""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                               SELECT user_id, ?, action FROM user_privileges WHERE menu = 'encounters' AND action IN ({acts})""",
                           (menu,))
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'adt_inpatients', 'discharge' FROM user_privileges WHERE menu = 'encounters' AND action = 'edit'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'ip_billing', action FROM user_privileges
                          WHERE menu = 'billing' AND action IN ('view', 'create', 'edit', 'print')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'ip_billing', 'approve' FROM user_privileges WHERE menu = 'billing' AND action = 'cancel'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'ip_setup', action FROM user_privileges WHERE menu = 'services'""")
        if had_users and not had_interactions:
            # whoever maintains the Generic Master maintains the interaction list
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'drug_interactions', action FROM user_privileges WHERE menu = 'drug_generics'""")
        if had_users and not had_drugs:
            # whoever maintains Master → Templates maintains the drug masters too
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT p.user_id, m.menu, p.action FROM user_privileges p
                          CROSS JOIN (SELECT 'drug_generics' AS menu UNION SELECT 'drug_doses' UNION SELECT 'drug_items') m
                          WHERE p.menu = 'form_templates'""")
        if had_users and not had_housekeeping:
            # whoever runs the bed board gets Housekeeping with the same actions (after the ADT grants above)
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'housekeeping', action FROM user_privileges
                          WHERE menu = 'adt_beds' AND action IN ('view', 'edit')""")
        if had_users and not had_transfer_requests:
            # whoever manages inpatients in ADT sees (view) and rejects (edit) the ward's transfer requests
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'adt_transfers', action FROM user_privileges
                          WHERE menu = 'adt_inpatients' AND action IN ('view', 'edit')""")
        if had_users and not had_shift_notes:
            # nurses who record vitals get My Patients (view / create) and the station handover (view / print);
            # Patient Assignment (charge nurse) is granted by hand
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_my', action FROM user_privileges
                          WHERE menu = 'nursing_triage' AND action IN ('view', 'create')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_handover', a.action FROM user_privileges
                          JOIN (SELECT 'view' AS action UNION SELECT 'print') a WHERE menu = 'nursing_triage' AND
                          user_privileges.action = 'view'""")
        if had_users and not had_mar:
            # nurses who record vitals chart doses (view / create / print; delete with vitals delete);
            # whoever maintains the drug masters maintains the dose times
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_mar', a.action FROM user_privileges
                          CROSS JOIN (SELECT 'view' AS v, 'view' AS action UNION SELECT 'view', 'print'
                                UNION SELECT 'create', 'create' UNION SELECT 'delete', 'delete') a
                          WHERE menu = 'nursing_triage' AND user_privileges.action = a.v""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'mar_times', action FROM user_privileges
                          WHERE menu = 'drug_generics' AND action IN ('view', 'edit')""")
        if had_users and not had_io:
            # nurses who chart medicines chart fluids
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_io', action FROM user_privileges WHERE menu = 'nursing_mar'""")
        if had_users and not had_verbal:
            # nurses who chart medicines take verbal orders; doctors who consult verify them
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_verbal', action FROM user_privileges
                          WHERE menu = 'nursing_mar' AND action IN ('view', 'create')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'emr_verbal', a.action FROM user_privileges
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'verify') a
                          WHERE menu = 'emr_patients' AND user_privileges.action = 'consult'""")
        if had_users and not had_indents:
            # nurses who chart medicines raise patient indents
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'nursing_indent', action FROM user_privileges
                          WHERE menu = 'nursing_mar' AND action IN ('view', 'create', 'print')""")
        from .encounter_types import seed_types
        from .numbering import seed as seed_numbers
        seed_numbers(db)
        seed_types(db)  # Normal, Emergency, Follow Up, Dental, Ophthalmology on first start
        if not had_enc_types:
            from .encounter_types import upgrade as upgrade_enc_types
            upgrade_enc_types(db)  # doctors keep Normal / Emergency / Follow Up at their fee; visits get their type
            if had_users:  # whoever keeps clinics keeps encounter types
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT user_id, 'encounter_types', action FROM user_privileges WHERE menu = 'clinics'""")
        if had_users and not had_dental:  # whoever keeps the Service Master keeps the dental lists
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'dental_master', action FROM user_privileges
                          WHERE menu = 'services' AND action IN ('view', 'create', 'edit')""")
        if not had_quarantine:  # vials stored before the quarantine rules keep working: released, noted
            db.execute("""UPDATE ivf_donor_samples SET released_at = created_at,
                          release_note = 'Released on upgrade (stored before the quarantine rule)'
                          WHERE released_at IS NULL""")
        from .ivf_consents import seed_templates as seed_consent_forms
        seed_consent_forms(db)  # one IVF consent form per kind (missing kinds only)
        if not had_ivf:
            from .ivf import seed_type as seed_couple_type
            seed_couple_type(db)  # the IVF couple-visit type
            if had_users:  # whoever registers patients links couples
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT user_id, 'ivf_couples', action FROM user_privileges
                              WHERE menu = 'patients' AND action IN ('view', 'create', 'edit')""")
        if had_users and not had_anc:  # whoever consults patients records antenatal care
            for action in ("view", "create", "edit", "print"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'anc', ? FROM user_privileges
                              WHERE menu = 'emr_patients' AND action IN ('view', 'consult', 'print')""", (action,))
        if had_users and not had_labour:  # the antenatal team also runs the labour ward (M3)
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'labour', action FROM user_privileges
                          WHERE menu = 'anc' AND action IN ('view', 'create', 'edit', 'print')""")
        if not had_verify:  # CP1: medicines ordered before pharmacist verification count as verified
            db.execute("""UPDATE medications SET verify_status = 'Verified',
                          verify_note = 'Ordered before pharmacist verification was introduced'
                          WHERE dispense_status IS NOT NULL AND verify_status IS NULL""")
        if had_users and not had_verify:  # the inpatient pharmacists verify medicine orders (CP1)
            for action in ("view", "verify"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'pharmacy_verify', ? FROM user_privileges
                              WHERE menu = 'pharmacy_ip' AND action = 'view'""", (action,))
        if had_users and not had_corporate:  # the claims team (revenue cycle) runs the corporate accounts (FA3)
            for action in ("view", "create", "edit"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'corporate_accounts', ? FROM user_privileges
                              WHERE menu = 'ins_claims' AND action = 'view'""", (action,))
        if had_users and not had_shifts:  # cashiers (billing create) open and submit their shifts (CS)
            for action in ("view", "create"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'cashier_shifts', ? FROM user_privileges
                              WHERE menu = 'billing' AND action = 'create'""", (action,))
        if had_users and not had_contracts:  # price list editors maintain the payer contracts (PC)
            for action in ("view", "create", "edit"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'payer_contracts', ? FROM user_privileges
                              WHERE menu = 'price_lists' AND action = 'view'""", (action,))
        if had_users and not had_micro:  # the lab result entry team works the microbiology bench (MB)
            for action in ("view", "create"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'microbiology', ? FROM user_privileges
                              WHERE menu = 'lab_results' AND action = 'view'""", (action,))
        if had_users and not had_path:  # the lab result entry team works the histopathology bench (HP)
            for action in ("view", "create"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'histopathology', ? FROM user_privileges
                              WHERE menu = 'lab_results' AND action = 'view'""", (action,))
        if had_users and not had_cmp:  # the pharmacists compound IV admixtures and TPN (CP4)
            for action in ("view", "create", "verify", "release"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'pharmacy_compounding', ? FROM user_privileges
                              WHERE menu = 'pharmacy_ip' AND action = 'view'""", (action,))
        if had_users and not had_cd:  # the pharmacists keep the controlled drugs register (CP3)
            for action in ("view", "create"):
                db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                              SELECT DISTINCT user_id, 'controlled_drugs', ? FROM user_privileges
                              WHERE menu = 'pharmacy_ip' AND action = 'view'""", (action,))
        if had_users and not had_postnatal:  # the labour ward team follows mother and baby after delivery (M4)
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'postnatal', action FROM user_privileges
                          WHERE menu = 'labour' AND action IN ('view', 'create', 'edit', 'print')""")
        if had_users and not had_insurance:
            # whoever handles Billing or IP Billing gets Pre-authorisation and Claims
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'ins_preauth', action FROM user_privileges
                          WHERE menu IN ('billing', 'ip_billing') AND action IN ('view', 'create', 'edit', 'approve', 'cancel')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'ins_claims', action FROM user_privileges
                          WHERE menu IN ('billing', 'ip_billing') AND action IN ('view', 'create', 'edit', 'approve', 'cancel', 'print')""")
        if had_users and not had_code_sets:
            # whoever maintains ICD-10 codes or the Service Master maintains the national code sets
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'code_sets', action FROM user_privileges
                          WHERE menu IN ('icd10', 'services') AND action IN ('view', 'create', 'edit')""")
        if had_users and not had_nphies:
            # whoever manages claims sees NPHIES messages; whoever manages code sets sees NPHIES setup
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'nphies_messages', action FROM user_privileges
                          WHERE menu = 'ins_claims' AND action IN ('view', 'create', 'edit')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'nphies_messages', 'view' FROM user_privileges
                          WHERE menu = 'ins_preauth' AND action = 'view'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'nphies_setup', action FROM user_privileges
                          WHERE menu = 'code_sets' AND action IN ('view', 'create', 'edit')""")
        if had_users and not had_elig:
            # whoever creates encounters or manages pre-authorisations can run NPHIES eligibility checks
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'ins_eligibility', action FROM user_privileges
                          WHERE menu = 'ins_preauth' AND action IN ('view', 'create')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'ins_eligibility', action FROM user_privileges
                          WHERE menu = 'encounters' AND action IN ('view', 'create')""")
        from .privacy import seed as seed_privacy
        seed_privacy(db)  # PDPL: the draft privacy notice and the starter purposes (when empty)
        if had_users and not had_privacy:
            # whoever registers patients gives them the privacy notice and records their choices
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT p.user_id, 'privacy_consents', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'record' UNION SELECT 'print') a
                          WHERE p.menu = 'patients' AND p.action = 'create'""")
        from .retention import seed as seed_retention
        seed_retention(db)  # PDPL retention rules, off, with placeholder periods
        if had_users and not had_retention:
            # whoever records vitals or sees the EMR gets the downtime view (print / snapshot too)
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT p.user_id, 'downtime', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'print') a
                          WHERE p.menu IN ('nursing_triage', 'emr_patients') AND p.action = 'view'""")
        # Housekeeping was first an ADT menu (adt_housekeeping), then its own module: carry the privileges over
        db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                      SELECT user_id, 'housekeeping', action FROM user_privileges WHERE menu = 'adt_housekeeping'""")
        db.execute("DELETE FROM user_privileges WHERE menu = 'adt_housekeeping'")
        db.commit()
        from .security import ensure_chain
        ensure_chain(db)  # hash audit rows written before the chain, then the no-update / no-delete triggers
        from .einvoice import TRIGGERS as EINVOICE_TRIGGERS
        db.execute("INSERT OR IGNORE INTO einvoice_settings (id) VALUES (1)")
        db.execute("INSERT OR IGNORE INTO nphies_settings (id) VALUES (1)")
        db.execute("INSERT OR IGNORE INTO bb_settings (id) VALUES (1)")  # Blood Bank ISBT 128 facility number (58b)
        for t in EINVOICE_TRIGGERS if not pg else ():
            db.execute(t)
        db.commit()
        from .jobs import seed as seed_jobs
        seed_jobs(db)  # scheduled jobs (recovery bundle + off-site copies, downtime sheet) for `flask worker`
        from .blood_bank import seed as seed_blood_bank
        seed_blood_bank(db)  # Blood Bank ISBT products, sample questionnaire, empty bag link (when empty)
        from .blood_bank import seed_tti
        seed_tti(db)  # Blood Bank infection (TTI) screening tests (58b-2, when empty)
        if not had_sep_limit:  # 58b-3: starter separation limits (FFP and platelets within 8 h of collection)
            db.execute("""UPDATE bb_isbt_products SET separation_hours = 8
                          WHERE product_code IN ('E0664', 'E0758') AND separation_hours IS NULL""")
        from .obstetrics import seed_tests as seed_anc_tests
        seed_anc_tests(db)  # M2 antenatal test schedule (when empty; services mapped by the hospital)
        from .cssd import seed as seed_cssd
        seed_cssd(db)  # CSSD sub-store + items, packaging, machines, starter sets (phase 59a, when empty)
        from .gl import seed_gl
        seed_gl(db)
        from .hr import seed_hr
        seed_hr(db)  # HR1: Saudi Labour Law leave types (when missing)  # GL1: starter chart of accounts, cost centres from departments, this year's periods
        from .dietary import seed_dietary
        seed_dietary(db)  # Dietary & Nutrition: starter therapeutic & regular diet types (when empty)
        from .homecare import seed_bag
        seed_bag(db)  # HHC-4b: starter visit-bag checklist (when empty)
        from .dialysis import seed_dialysis
        seed_dialysis(db)  # Dialysis: starter haemodialysis & serology isolation chairs (when empty)
        from .dialysis_billing import seed_dialysis_billing
        seed_dialysis_billing(db)  # Dialysis D2: modality services, Dialysis encounter type, sub-store, consumables, kits
        from .ambulance import seed_ambulance
        seed_ambulance(db)  # Ambulance & Fleet: starter shift readiness checklist (when empty; menu is granted by hand)
        db.execute("INSERT OR IGNORE INTO frontdesk_settings (id) VALUES (1)")  # FO: front-desk rules
        db.execute("UPDATE patients SET restricted = 'VIP' WHERE vip = 1 AND restricted IS NULL")  # FO-5: old VIP tick
        from .assets import seed_assets
        from .facilities import seed_facilities
        seed_facilities(db)  # HK: rules row, starter cleaning areas
        db.execute("INSERT OR IGNORE INTO portal_settings (id) VALUES (1)")  # P: portal rules row
        db.execute("INSERT OR IGNORE INTO gov_settings (id) VALUES (1)")  # HH target
        db.execute("INSERT OR IGNORE INTO hr_attendance_settings (id) VALUES (1)")  # HRA grace / overtime / Ramadan
        # One-time grants of the 23 Dec menus to the users who already do that work (later changes are left alone):
        # Rosters & Attendance – HR file editors and nurse managers (view / edit), leave approvers (approve);
        # Self Check-in Kiosk – the front desk (whoever creates encounters).
        if not db.execute("SELECT 1 FROM upgrade_steps WHERE step = 'grant_hr_attendance_kiosk'").fetchone():
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT p.user_id, 'hr_attendance', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'edit') a
                          WHERE (p.menu = 'hr_staff' AND p.action = 'edit') OR (p.menu = 'nursing_assign' AND p.action = 'edit')""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'hr_attendance', a.action FROM user_privileges
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'approve') a
                          WHERE menu = 'hr_leave' AND user_privileges.action = 'approve'""")
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT user_id, 'kiosk', 'view' FROM user_privileges WHERE menu = 'encounters' AND action = 'create'""")
            db.execute("INSERT INTO upgrade_steps (step) VALUES ('grant_hr_attendance_kiosk')")
        if not db.execute("SELECT 1 FROM hr_shift_types").fetchone():  # HRA starter shifts
            db.executemany("INSERT INTO hr_shift_types (code, name, start_time, end_time, break_minutes) VALUES (?, ?, ?, ?, ?)",
                           [("M", "Morning", "07:00", "15:00", 30), ("E", "Evening", "15:00", "23:00", 30),
                            ("N", "Night", "23:00", "07:00", 30), ("D", "Day (office)", "08:00", "16:00", 60),
                            ("L", "Long day", "07:00", "19:00", 60)])
        from .hr_attendance import seed_holidays
        seed_holidays(db)
        seed_assets(db)  # BIT: helpdesk SLA starter rows
        if not pg:
            _fix_asset_wo_parts(db)
        if had_users and not had_cssd_requests:  # 59c-2: wards (patient indents) and the OT pre-op team ask the CSSD for sets
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT p.user_id, 'cssd_requests', a.action FROM user_privileges p
                          CROSS JOIN (SELECT 'view' AS action UNION SELECT 'create' UNION SELECT 'acknowledge') a
                          WHERE p.menu IN ('nursing_indent', 'ot_preop') AND p.action = 'view'""")
        if had_users and not had_cssd:  # whoever maintains Service Master maintains CSSD Setup; processing is granted by hand
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'cssd_setup', action FROM user_privileges
                          WHERE menu = 'services' AND action IN ('view', 'create', 'edit')""")
        if had_users and not had_amb_crew:  # AMB-3: existing ambulance editors may override competence with a reason
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'ambulance', 'override' FROM user_privileges
                          WHERE menu = 'ambulance' AND action = 'edit'""")
        if had_users and not had_bb_issues:  # 58c-2: nurses who give medicines (MAR) also give blood
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'nursing_transfusion', action FROM user_privileges
                          WHERE menu = 'nursing_mar' AND action IN ('view', 'create')""")
            db.execute("""UPDATE user_privileges SET action = 'edit' WHERE menu = 'nursing_transfusion' AND action = 'create'""")
        if not had_bb_lab:  # groupings recorded in the Blood Bank before lab authorisation existed count as authorised
            db.execute("""UPDATE bb_collections SET grouping_status = 'Authorised', grouping_authorised_by = grouped_by,
                          grouping_authorised_at = grouped_at WHERE abo_group IS NOT NULL AND grouping_status IS NULL""")
        if had_users and not had_blood_bank:
            # whoever maintains Service Master or Diagnostics Setup maintains Blood Bank Setup; donor/screening is granted by hand
            db.execute("""INSERT OR IGNORE INTO user_privileges (user_id, menu, action)
                          SELECT DISTINCT user_id, 'bb_master', action FROM user_privileges
                          WHERE menu IN ('services', 'diag_setup') AND action IN ('view', 'create', 'edit')""")
        db.commit()

    from . import sites
    places = sites.all_ids(db) if pg else []
    if len(places) > 1:  # each facility has its own privileges, settings and starter data (E2-2)
        for place in places:
            db.see(place, [place])
            fill()
        sites.whole_group(db)
    else:
        fill()
    sites.seed(db)
    db.commit()
    gaps = [] if pg else missing_columns(db)
    if gaps:
        current_app.logger.error("The database lacks columns this version uses (add them to db.EXTRA_COLUMNS): %s", ", ".join(gaps))
    from .dr import log_restore
    log_restore(db)  # first start after a disaster-recovery restore: audit row dr_restore


def admin_exists(db):
    has_users = dbapi.table_exists(db, "users")
    return has_users and db.execute("SELECT 1 FROM users WHERE username = 'admin'").fetchone() is not None


def init_db(admin_password=None):
    """Create tables, default departments and, if missing, the admin account with admin_password (or
    HMS_ADMIN_PASSWORD). Returns True if the admin account was created. The password is kept only as a hash."""
    db = get_db()
    migrate()
    db.executemany(
        "INSERT OR IGNORE INTO departments (name) VALUES (?)",
        [(d,) for d in DEFAULT_DEPARTMENTS],
    )
    created = False
    if not admin_exists(db):
        password = admin_password or os.environ.get("HMS_ADMIN_PASSWORD")
        if not password:
            raise ValueError("A password for the admin account is required (HMS_ADMIN_PASSWORD).")
        created = True
        db.execute(
            """INSERT INTO users (username, full_name, password_hash, role, user_type, modules)
               VALUES (?, ?, ?, 'admin', 'Normal User', ?)""",
            ("admin", "System Administrator", generate_password_hash(password), ALL_MODULES),
        )
    db.commit()
    return created


def seed_demo():
    """Fictional sample data for trying the system out."""
    db = get_db()
    dept = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM departments")}
    for name, code, d in [("General OPD", "GOPD", "General Medicine"), ("Cardiology Clinic", "CARD", "Cardiology"),
                          ("Pediatric Clinic", "PED", "Pediatrics"), ("Well Baby Clinic", "WBC", "Pediatrics")]:
        db.execute("INSERT OR IGNORE INTO clinics (name, code, department_id) VALUES (?, ?, ?)", (name, code, dept[d]))
    clinic = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM clinics")}
    doctors = [
        ("Dr. Asha Menon", "General Medicine", "General OPD", "MBBS, MD", 15, "09:00", "13:00", 300),
        ("Dr. Rahul Varma", "Cardiology", "Cardiology Clinic", "MD, DM (Cardiology)", 20, "10:00", "16:00", 800),
        ("Dr. Leena Joseph", "Pediatrics", "Pediatric Clinic", "MBBS, DCH", 15, "09:00", "17:00", 400),
    ]
    for name, d, c, spec, slot, start, end, fee in doctors:
        if not db.execute("SELECT 1 FROM doctors WHERE full_name = ?", (name,)).fetchone():
            db.execute(
                """INSERT INTO doctors (full_name, department_id, clinic_id, specialization, slot_minutes,
                   work_start, work_end, consultation_fee) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (name, dept[d], clinic[c], spec, slot, start, end, fee),
            )
        db.execute("UPDATE doctors SET clinic_id = ? WHERE full_name = ? AND clinic_id IS NULL", (clinic[c], name))
    from .encounter_types import map_defaults
    for d in db.execute("SELECT id, consultation_fee FROM doctors").fetchall():
        if not db.execute("SELECT 1 FROM doctor_fees WHERE doctor_id = ?", (d["id"],)).fetchone():
            map_defaults(db, d["id"], d["consultation_fee"])
    patients = [
        ("Mr", "Arun", "Kumar", "1985-04-12", "Male", "B+", "9800000001"),
        ("Mrs", "Meera", "Nair", "1992-11-03", "Female", "O+", "9800000002"),
        ("Master", "John", "Mathew", "2016-07-21", "Male", "A-", "9800000003"),
        ("Mrs", "Fatima", "Sheikh", "1970-01-30", "Female", "AB+", "9800000004"),
    ]
    for title, fn, ln, dob, gender, bg, phone in patients:
        if not db.execute("SELECT 1 FROM patients WHERE phone = ?", (phone,)).fetchone():
            db.execute(
                """INSERT INTO patients (mrn, full_name, title, first_name, last_name, date_of_birth,
                   gender, blood_group, phone, patient_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Valid')""",
                (next_mrn(db), f"{fn} {ln}", title, fn, ln, dob, gender, bg, phone),
            )
    db.commit()
    doc_ids = [r["id"] for r in db.execute("SELECT id FROM doctors ORDER BY id")]
    pat_ids = [r["id"] for r in db.execute("SELECT id FROM patients ORDER BY id")]
    today = date.today().isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    sample = [
        (pat_ids[0], doc_ids[0], today, "10:00", "Fever and cough"),
        (pat_ids[1], doc_ids[1], today, "11:00", "Chest pain follow-up"),
        (pat_ids[2], doc_ids[2], today, "09:30", "Vaccination"),
        (pat_ids[3], doc_ids[0], tomorrow, "09:15", "Diabetes review"),
    ]
    for p, d, day, t, reason in sample:
        db.execute(
            """INSERT OR IGNORE INTO appointments (patient_id, doctor_id, appt_date, appt_time, reason)
               VALUES (?, ?, ?, ?, ?)""",
            (p, d, day, t, reason),
        )
    db.commit()


def finite_float(raw):
    """float(raw) for a finite number; ValueError for text, "nan", "inf" or overflow (also usable as
    request.form.get(..., type=finite_float))."""
    v = float(raw)
    if not math.isfinite(v):
        raise ValueError("not a finite number")
    return v


def next_mrn(db):
    from .numbering import take
    return take(db, "mrn")


BACKUP_PREFIX = "hms-"


def copy_database(target):
    """Online copy of the live database to `target` (SQLite backup API: consistent while the app runs, WAL
    included), made one self-contained file and checked with PRAGMA integrity_check. Returns {table: rows};
    raises RuntimeError if the copy is damaged. From PostgreSQL the same kind of file is written, compared value by
    value (57d-6): recovery bundles, the standby's checks and the way back work alike for both."""
    if (current_app.config.get("DATABASE_URL") or "").strip():
        from .pg.data import export
        return export(current_app.config["DATABASE_URL"], target)
    src = dbapi.open_file(current_app.config["DATABASE"], timeout=dbapi.BUSY_SECONDS)
    dst = dbapi.open_file(target)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode = DELETE")  # the copy is one self-contained file
        check = dbapi.integrity_problem(dst)
        if check:
            raise RuntimeError(f"Backup copy failed the integrity check: {check}")
        tables = [r[0] for r in dst.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {t: dst.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
    finally:
        dst.close()
        src.close()


def move_into_place(src, dst, wait=5.0):
    """Rename a finished file or folder. On Windows a virus scanner or indexer can hold a new file open for a moment and
    the rename is refused (PermissionError): try again for up to `wait` seconds, then let the error through."""
    import time
    deadline = time.monotonic() + wait
    while True:
        try:
            return os.replace(src, dst)
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)


def backup(dest_dir, keep=14):
    """Copy the live database (SQLite online backup: consistent while the app runs, WAL included) and the
    uploads folder into <dest_dir>/hms-YYYYMMDD-HHMMSS/, check the copy with PRAGMA integrity_check and keep
    only the newest `keep` backups (0 = keep all). Work happens in a ".partial" folder that is renamed only
    when everything succeeded, so an interrupted run never counts as a backup.
    Returns (folder, {table: rows}). Raises RuntimeError if the copy is damaged."""
    import shutil
    from datetime import datetime
    os.makedirs(dest_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    final = os.path.join(dest_dir, BACKUP_PREFIX + stamp)
    n = 1
    while os.path.exists(final):  # two runs in the same second
        n += 1
        final = os.path.join(dest_dir, f"{BACKUP_PREFIX}{stamp}-{n}")
    work = final + ".partial"
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        counts = copy_database(os.path.join(work, "hms.sqlite"))
        uploads = current_app.config.get("UPLOAD_DIR")
        if uploads and os.path.isdir(uploads):
            shutil.copytree(uploads, os.path.join(work, "uploads"))
        with open(os.path.join(work, "manifest.txt"), "w", encoding="utf-8") as f:
            f.write(f"Ḥayāh backup {stamp}\nintegrity_check: ok\n\nrows per table\n")
            f.writelines(f"{t}\t{c}\n" for t, c in counts.items())
        move_into_place(work, final)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    if keep:
        done = sorted(d for d in os.listdir(dest_dir)
                      if d.startswith(BACKUP_PREFIX) and not d.endswith(".partial")
                      and os.path.isdir(os.path.join(dest_dir, d)))
        for old in done[:-keep]:
            shutil.rmtree(os.path.join(dest_dir, old), ignore_errors=True)
    return final, counts


def register(app):
    app.teardown_appcontext(close_db)

    @app.cli.command("backup-db")
    @click.option("--to", "dest", default=None,
                  help="Folder for the backups (default: instance/backups). Use a folder on another disk or server.")
    @click.option("--keep", default=14, show_default=True, help="How many backups to keep in that folder; 0 keeps all.")
    def backup_db_command(dest, keep):
        """Back up the database and uploaded files (safe while the app is running)."""
        dest = dest or os.path.join(current_app.instance_path, "backups")
        try:
            folder, counts = backup(dest, keep)
        except (RuntimeError, dbapi.Error, OSError) as e:
            raise click.ClickException(f"Backup failed: {e}")
        click.echo(f"Backup written to {folder} ({len(counts)} tables, integrity check ok).")

    @app.cli.command("init-db")
    def init_db_command():
        """Create the database tables and the admin account. The admin password comes from
        HMS_ADMIN_PASSWORD or is asked for (hidden input); it is never written to a file or printed."""
        from .auth import password_problem
        password = None
        if not admin_exists(get_db()):
            password = os.environ.get("HMS_ADMIN_PASSWORD")
            if not password:
                password = click.prompt("Password for the admin account", hide_input=True,
                                        confirmation_prompt=True, default="", show_default=False)
            problem = password_problem(password or "", "admin")
            if problem:
                raise click.ClickException(f"Admin password not accepted: {problem}")
        created = init_db(password)
        click.echo("Database initialised." + (" Admin account created: sign in as 'admin'." if created else ""))

    @app.cli.command("verify-audit")
    def verify_audit_command():
        """Check the audit trail's hash chain; prints the last hash (keep it outside the database, e.g. with backups)."""
        from .security import verify
        r = verify(get_db())
        if r["key_changed"]:
            click.echo("Warning: the secret key differs from the one the chain was started with.")
        if not r["ok"]:
            raise click.ClickException(f"Audit trail broken at row {r['broken_id']}: {r['reason']} ({r['rows']} rows read).")
        click.echo(f"Audit trail intact: {r['rows']} rows. Last hash {r['last_hash']}")

    @app.cli.command("seed-demo")
    def seed_demo_command():
        """Load fictional sample doctors, patients and appointments."""
        seed_demo()
        click.echo("Demo data loaded.")
