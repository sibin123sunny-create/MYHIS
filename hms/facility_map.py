"""Which tables belong to one facility and which to the whole group (stage E2-1, rule 2 in IMPLEMENTATION_PLAN.md).

A new table must be named here or it counts as **owned** and needs `facility_id INTEGER NOT NULL DEFAULT 1` in `schema.sql`
(test `test_every_table_has_an_owner`). Owned is the safe side: PostgreSQL shows its rows only at their facility.
"""

SHARED = {
    # the structure itself, sign-in, technical tables
    "org_groups legal_entities facilities user_facilities users user_sessions login_attempts mfa_recovery_codes nafath_requests upgrade_steps "
    "audit_log compliance_settings scheduled_jobs job_runs job_worker dr_bundles dr_copies hl7_messages field_settings number_series "
    "master_sites master_values master_texts facility_sets facility_set_members":
        "one system",
    # the person: one identity, one set of safety facts (rules 12, 13)
    "patients patient_allergies allergy_reactions patient_documents patient_photos patient_insurance patient_family_links patient_merges "
    "patient_identifiers patient_privacy_consents patient_isolations patient_access_breaks portal_accounts portal_activation_codes portal_settings":
        "one patient record",
    "privacy_notices privacy_purposes privacy_breaches retention_rules retention_runs": "privacy is a duty of the group",
    # code sets and standards: changed under group governance (rule 18; local versions come with E2-4)
    "code_catalogue icd10_codes lookups chief_complaints departments services service_categories service_subcategories lab_parameters "
    "drug_generics drug_items drug_doses drug_interactions med_frequency_times encounter_types tax_groups tax_components "
    "vital_params vital_categories vital_category_params vital_templates vital_template_questions vital_template_answers vital_template_bands "
    "form_templates form_headings order_sets order_set_lines dental_diagnoses dental_treatments diet_types "
    "micro_organisms micro_antibiotics micro_panels micro_intrinsic micro_cascade micro_incubation path_templates path_template_fields "
    "path_tat_targets onc_regimens onc_regimen_drugs ivf_consent_templates ot_consent_templates consent_versions ot_anaesthesia_types ob_anc_tests "
    "bb_isbt_products bb_questions bb_bag_types bb_tti_tests cssd_sets cssd_set_items cssd_set_versions cssd_packaging "
    "cssd_checklist_items cssd_service_sets acc_standards bi_reports hc_bag_items linen_items rad_drl amb_checklist_items ip_bed_categories":
        "group standard",
    # contracts and prices of the group
    "vendors vendor_contracts vendor_evaluations vendor_prices waste_contractors corporate_accounts payer_contracts payer_contract_rules "
    "payer_contract_shares price_lists price_list_items price_list_beds price_list_consultations price_list_packages "
    "price_list_surgery_packages ivf_packages ivf_package_items nphies_payers dental_lab_rates":
        "group contract",
    # people: one employee file and one payroll until group finance and HR (E4 / E5)
    "doctors doctor_fees practitioner_licences discount_authority": "one person, several places",
    "hr_appraisal_cycles hr_appraisals hr_approvals hr_attendance hr_attendance_settings hr_budgets hr_candidates hr_clearance hr_disciplinary "
    "hr_eos_provision_lines hr_eos_provisions hr_holidays hr_interview_scores hr_interviews hr_leave_adjustments hr_leave_types hr_leaves "
    "hr_letters hr_loans hr_offers hr_onboarding hr_payroll_runs hr_payslips hr_positions hr_probation_reviews hr_profiles hr_requisitions "
    "hr_rosters hr_salaries hr_separations hr_settlements hr_shift_types hr_training":
        "one HR office for the group (E5: per facility)",
    # one ledger until books per legal entity (E4)
    "bank_accounts gl_accounts gl_bank_recs gl_budgets gl_cost_centres gl_doc_state gl_exceptions gl_journals gl_lines gl_periods gl_posting_rules":
        "one ledger for the group (E4: per legal entity)",
}
WHY = {t: why for names, why in SHARED.items() for t in names.split()}


def owned(table):
    return table not in WHY


# Names, codes and single-row settings that every facility has for itself: PostgreSQL puts `facility_id` into these keys (rule 7).
# Document numbers stay unique in the whole group. SQLite has one facility, so its keys stay as they are.
PER_FACILITY = {
    "user_privileges": "user_id, menu, action",  # rule 8: what someone may do is decided per facility
    "amb_vehicles": "code", "clinics": "name", "cssd_bins": "code", "cssd_copies": "barcode", "cssd_locations": "name", "cssd_machines": "name",
    "diag_resources": "section, name", "dialysis_chairs": "code", "dialysis_kit_items": "modality, item_id", "asset_depreciation_runs": "period",
    "helpdesk_sla": "priority", "inv_stores": "name", "ip_buildings": "name", "ip_stations": "name", "ip_wards": "name", "moh_returns": "period",
    "mort_slots": "code", "ot_theatres": "name", "rehab_rooms": "name", "hk_areas": "name", "amb_staff": "user_id",
    "diag_settings": "section", "bb_settings": "id", "einvoice_settings": "id", "fac_settings": "id", "frontdesk_settings": "id",
    "einvoices": "icv",  # one invoice counter and hash chain per facility (E2-4)
    "gov_settings": "id", "lab_qc_settings": "id", "nphies_settings": "id", "ot_tariff": "id",
}
