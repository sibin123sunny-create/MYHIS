"""Application modules, their side menus, and per-user privileges.

Every side menu has a key and the actions that apply to it (view, create, edit, ...).
A login gets privileges per menu and action in User Management (table user_privileges);
administrators have every privilege. A user sees a module when they may view at least one
of its menus, and a menu when they may view it.

Each request belongs to at most one menu (by blueprint or endpoint); opening any page of a
menu needs its "view" privilege. Other actions are checked by the views with `require()`
or the `@requires(menu, action)` decorator.
"""
import functools

from flask import abort, g, request

from .errors import signed_out_response

ACTIONS = {
    "view": "View", "create": "Create", "edit": "Edit", "delete": "Delete", "print": "Print",
    "cancel": "Cancel", "consult": "Consult", "restore": "Restore", "verify": "Verify",
    "confidential": "Confidential", "level1": "Auth L1", "level2": "Auth L2", "level3": "Auth L3",
    "approve": "Approve", "acknowledge": "Acknowledge", "supervise": "Supervise", "discharge": "Discharge",
    "register": "Register", "merge": "Merge",
    "investigate": "Investigate", "close": "Close", "isolate": "Isolate", "hai": "HAI", "record": "Record",
    "export": "Export", "run": "Run", "resend": "Resend", "release": "Release", "override": "Override", "restrict": "Restrict",
    "discard": "Discard", "authorise": "Authorise", "issue": "Issue", "administer": "Administer",
}
ACTION_HELP = {
    "restrict": "set a patient record VIP / Confidential, and open restricted records without breaking the glass",
    "administer": "give chemotherapy at the bedside with a second licensed person's verification (Oncology)",
    "cancel": "cancel appointments, encounters or bills",
    "consult": "write consultation notes, prescribe, add clinical reports, call tokens and complete the visit",
    "create": "create records (in Billing: invoices for ordered services; in Pharmacy: dispense and bill medicines)",
    "restore": "bring back deleted records",
    "delete": "delete (soft) records entered in error",
    "verify": "verify notes of templates that need verification (written by someone else)",
    "confidential": "see confidential headings of notes written by others",
    "acknowledge": "acknowledge critical lab results of their patients, with the action taken",
    "discharge": "discharge inpatients (after billing clearance) and advise discharge",
    "supervise": "see overdue critical results of every doctor (lab supervisor / head of department) and record the escalation",
    "merge": "merge a duplicate patient record into the record kept (moves all its visits and records)",
    "register": "register ER patients quickly (also unknown patients) and identify them later",
    "level1": "authorise results at level 1 (the levels are set in Master → Diagnostics Setup)",
    "level2": "authorise results at level 2",
    "level3": "authorise results at level 3 (final)",
    "investigate": "investigate incidents (root cause, actions)",
    "close": "close or reject incidents",
    "isolate": "start and end isolation precautions",
    "hai": "record and confirm hospital-acquired infections",
    "record": "record privacy notices given and consents",
    "export": "export a patient's personal data (PDPL)",
    "run": "run retention, recovery bundles or scheduled jobs by hand",
    "resend": "resend or skip interface (HL7) messages",
    "release": "release tested blood from quarantine to stock (not the person who entered the results); release a sterilization load (not its operator)",
    "override": "ask for or verify (second person) a manual release of blood before testing is complete; emergency issue without cross-match; early release of an implant load before its biological indicator",
    "discard": "discard blood units with a reason",
    "authorise": "authorise blood bank test results entered by another lab user (Donor Tests, Cross-match)",
    "issue": "issue reserved blood to the ward (Blood Requests); issue sterile packs and record their use (CSSD)",
    "approve": "approve or reject purchase requests, purchase orders, goods receipts, purchase returns and supplier invoices; "
               "issue store requests from the main store; record the medical committee's MTP decision (ANC)",
}

MODULES = {
    "front_office": {
        "title": "Front Office",
        "desc": "Patient registration, appointments, encounters and billing",
        "icon": "🏥",
        "menu": [
            {"key": "fo_dashboard", "label": "Dashboard", "endpoint": "dashboard.front_office",
             "endpoints": ["dashboard.front_office"], "actions": ["view"]},
            {"key": "appointments", "label": "Appointment", "endpoint": "appointments.index",
             "blueprints": ["appointments"],
             "actions": ["view", "create", "edit", "cancel", "consult", "print"]},
            {"key": "doctor_schedule", "label": "Doctor Schedules", "endpoint": "fo.schedules",
             "endpoints": ["fo.schedules", "fo.schedule", "fo.session_stop", "fo.week_print", "fo.block_save", "fo.block_remove",
                           "fo.affected", "fo.affected_cancel"], "actions": ["view", "edit", "print"]},
            {"key": "appointment_waitlist", "label": "Waitlist", "endpoint": "fo.waitlist",
             "endpoints": ["fo.waitlist", "fo.waitlist_new", "fo.waitlist_offer", "fo.waitlist_book", "fo.waitlist_remove"],
             "actions": ["view", "create", "edit"]},
            {"key": "appointment_referrals", "label": "Referrals", "endpoint": "fo.referrals",
             "endpoints": ["fo.referrals", "fo.referral_new", "fo.referral_cancel"], "actions": ["view", "create", "edit"]},
            {"key": "kiosk", "label": "Self Check-in Kiosk", "endpoint": "kiosk.home",
             "endpoints": ["kiosk.start", "kiosk.home", "kiosk.identify", "kiosk.reset", "kiosk.checkin", "kiosk.token", "kiosk.exit"],
             "actions": ["view"]},
            {"key": "noshow_report", "label": "No-shows", "endpoint": "fo.noshows",
             "endpoints": ["fo.noshows", "fo.noshow_override"], "actions": ["view", "edit", "override"]},
            {"key": "patients", "label": "Patient Registration", "endpoint": "patients.index",
             "blueprints": ["patients"], "endpoints": ["fo.family_add", "fo.family_remove", "fo.family_policy", "fo.restrict", "fo.identifier_add", "fo.identifier_remove"],
             "actions": ["view", "create", "edit", "delete", "print", "restrict"]},
            {"key": "portal_admin", "label": "Patient Portal", "endpoint": "portaladmin.admin", "blueprints": ["portaladmin"],
             "actions": ["view", "create", "edit"]},
            {"key": "patient_merge", "label": "Merge Records", "endpoint": "merge.page", "blueprints": ["merge"],
             "actions": ["view", "merge"]},
            {"key": "encounters", "label": "Encounter", "endpoint": "encounters.index",
             "blueprints": ["encounters"],
             "actions": ["view", "create", "edit", "cancel", "consult", "print"]},
            {"key": "billing", "label": "Billing", "endpoint": "billing.index", "blueprints": ["billing", "billcancel", "receipts", "advances"],
             "actions": ["view", "create", "edit", "cancel", "approve", "print"]},
            {"key": "cashier_shifts", "label": "Cashier Shift", "endpoint": "cashier.index", "blueprints": ["cashier"],
             "actions": ["view", "create", "edit", "approve"]},
            {"key": "corporate_accounts", "label": "Corporate Accounts", "endpoint": "corporate.index", "blueprints": ["corporate"],
             "actions": ["view", "create", "edit"]},
            {"key": "lab_reports", "label": "Lab Reports", "endpoint": "lab.reports",
             "endpoints": ["lab.reports", "lab.report_print"], "actions": ["view", "print"]},
        ],
    },
    "adt": {
        "title": "ADT",
        "desc": "Admission requests, admissions, bed allocation, transfers and discharges",
        "icon": "🛏️",
        "menu": [
            {"key": "adt_dashboard", "label": "Dashboard", "endpoint": "adt.dashboard",
             "endpoints": ["adt.dashboard"], "actions": ["view"]},
            {"key": "adt_requests", "label": "Admission Requests", "endpoint": "adt.requests",
             "endpoints": ["adt.requests", "adt.admit", "adt.cancel_request", "adt.acknowledge_request"],
             "actions": ["view", "create", "cancel", "acknowledge"]},
            {"key": "adt_inpatients", "label": "Inpatients", "endpoint": "adt.inpatients", "blueprints": ["adt"],
             "actions": ["view", "edit", "discharge", "cancel", "print"]},
            {"key": "adt_transfers", "label": "Transfer Requests", "endpoint": "adt.transfers",
             "endpoints": ["adt.transfers", "adt.reject_transfer"], "actions": ["view", "edit"]},
            {"key": "adt_beds", "label": "Bed Board", "endpoint": "adt.beds",
             "endpoints": ["adt.beds", "adt.block_bed"], "actions": ["view", "edit"]},
            {"key": "adt_census", "label": "Daily Census", "endpoint": "adt.census_view",
             "endpoints": ["adt.census_view"], "actions": ["view", "print"]},
        ],
    },
    "ip_billing": {
        "title": "IP Billing",
        "desc": "Inpatient accounts: deposits, charges, final bill and billing clearance",
        "icon": "🧾",
        "menu": [
            {"key": "ip_billing", "label": "Final Billing", "endpoint": "ipbilling.index", "blueprints": ["ipbilling"],
             "actions": ["view", "create", "edit", "approve", "print"]},
        ],
    },
    "insurance": {
        "title": "Insurance & Claims",
        "desc": "Pre-authorisation from OT and IVF estimates, claim submission and reconciliation",
        "icon": "📑",
        "menu": [
            {"key": "ins_eligibility", "label": "Eligibility", "endpoint": "elig.index", "blueprints": ["elig"],
             "actions": ["view", "create"]},
            {"key": "ins_preauth", "label": "Pre-authorisation", "endpoint": "preauth.index", "blueprints": ["preauth"],
             "actions": ["view", "create", "edit", "approve", "cancel"]},
            {"key": "ins_claims", "label": "Claims", "endpoint": "claims.index", "blueprints": ["claims"],
             "actions": ["view", "create", "edit", "approve", "cancel", "print"]},
            {"key": "nphies_messages", "label": "NPHIES Messages", "endpoint": "nphies_msg.index", "blueprints": ["nphies_msg"],
             "actions": ["view", "create", "edit"]},
        ],
    },
    "quality": {
        "title": "Quality & Safety",
        "desc": "Incident reporting and investigation, infection control and accreditation KPIs (CBAHI / JCI)",
        "icon": "🛡",
        "menu": [
            {"key": "incidents", "label": "Incidents", "endpoint": "incidents.index",
             "endpoints": ["incidents.index", "incidents.view", "incidents.investigate", "incidents.analysis",
                           "incidents.add_action", "incidents.action_status", "incidents.close", "incidents.reject",
                           "incidents.print_view"],
             "actions": ["view", "investigate", "close", "print"]},
            {"key": "infection_control", "label": "Infection Control", "endpoint": "infection.index",
             "endpoints": ["infection.index", "infection.isolate_mrn", "infection.hai", "infection.hai_new",
                           "infection.hai_status"],
             "actions": ["view", "isolate", "hai"]},
            {"key": "patient_experience", "label": "Patient Experience", "endpoint": "prodoc.experience",
             "endpoints": ["prodoc.experience"], "actions": ["view"]},
            {"key": "hh_audits", "label": "Hand Hygiene Audits", "endpoint": "gov.hand_hygiene", "endpoints": ["gov.hand_hygiene"],
             "actions": ["view", "create"]},
            {"key": "accreditation", "label": "Accreditation Self-assessment", "endpoint": "gov.accreditation",
             "endpoints": ["gov.accreditation", "gov.assessment", "gov.score", "gov.evidence"], "actions": ["view", "edit"]},
            {"key": "quality_kpis", "label": "Quality KPIs", "endpoint": "kpis.index", "blueprints": ["kpis"],
             "actions": ["view", "print"]},
        ],
    },
    "privacy": {
        "title": "Privacy (PDPL)",
        "desc": "Patient privacy notice and consents, data access requests, data retention",
        "icon": "🔒",
        "menu": [
            {"key": "privacy_consents", "label": "Privacy Consents", "endpoint": "privacy.index",
             "endpoints": ["privacy.index", "privacy.patient", "privacy.record", "privacy.withdraw", "privacy.print_form",
                           "privacy.export"],
             "actions": ["view", "record", "print", "export"]},
            {"key": "privacy_breaches", "label": "Data Breaches", "endpoint": "gov.breaches",
             "endpoints": ["gov.breaches", "gov.breach", "gov.breach_step"], "actions": ["view", "edit"]},
            {"key": "restricted_access", "label": "Restricted Record Access", "endpoint": "fo.access_report",
             "endpoints": ["fo.access_report"], "actions": ["view"]},
            {"key": "privacy_notice", "label": "Privacy Notice", "endpoint": "privacy.notice_view",
             "endpoints": ["privacy.notice_view", "privacy.publish", "privacy.save_purposes"],
             "actions": ["view", "edit"]},
            {"key": "privacy_retention", "label": "Data Retention", "endpoint": "retention.index", "blueprints": ["retention"],
             "actions": ["view", "edit", "run"]},
        ],
    },
    "reports": {
        "title": "Reports & BI",
        "desc": "Hospital analytics: bed occupancy, ALOS, ER waiting times, revenue and IVF outcomes",
        "icon": "📊",
        "menu": [
            {"key": "bi_overview", "label": "Executive Summary", "endpoint": "reports.overview",
             "endpoints": ["reports.overview", "reports.overview_print"], "actions": ["view", "print"]},
            {"key": "bi_occupancy", "label": "Occupancy & ALOS", "endpoint": "reports.occupancy",
             "endpoints": ["reports.occupancy", "reports.occupancy_print"], "actions": ["view", "print"]},
            {"key": "bi_er", "label": "ER Waiting Times", "endpoint": "reports.er",
             "endpoints": ["reports.er", "reports.er_print"], "actions": ["view", "print"]},
            {"key": "bi_revenue", "label": "Revenue & Collections", "endpoint": "reports.revenue",
             "endpoints": ["reports.revenue", "reports.revenue_print"], "actions": ["view", "print"]},
            {"key": "bi_ivf", "label": "IVF Outcomes", "endpoint": "reports.ivf",
             "endpoints": ["reports.ivf", "reports.ivf_print"], "actions": ["view", "print"]},
            {"key": "bi_builder", "label": "Report Builder", "endpoint": "bi.builder",
             "endpoints": ["bi.builder", "bi.save", "bi.delete"], "actions": ["view", "create", "edit", "confidential", "export"]},
            {"key": "bi_moh", "label": "MOH Statistical Return", "endpoint": "bi.moh",
             "endpoints": ["bi.moh", "bi.moh_prepare", "bi.moh_view", "bi.moh_approve", "bi.moh_submit"],
             "actions": ["view", "create", "approve", "print"]},
        ],
    },
    "housekeeping": {
        "title": "Housekeeping & Facilities",
        "desc": "Bed and area cleaning, linen and laundry, healthcare waste, facility rounds",
        "icon": "🧹",
        "menu": [
            {"key": "fac_dashboard", "label": "Dashboard", "endpoint": "fac.dashboard", "endpoints": ["fac.dashboard"],
             "actions": ["view"]},
            {"key": "housekeeping", "label": "Bed Cleaning", "endpoint": "housekeeping.index", "blueprints": ["housekeeping"],
             "actions": ["view", "edit"]},
            {"key": "hk_cleaning", "label": "Cleaning Schedules", "endpoint": "fac.cleaning",
             "endpoints": ["fac.cleaning", "fac.task_done", "fac.task_missed", "fac.task_inspect", "fac.area_save"],
             "actions": ["view", "create", "edit", "approve"]},
            {"key": "hk_linen", "label": "Linen & Laundry", "endpoint": "fac.linen",
             "endpoints": ["fac.linen", "fac.linen_item_save", "fac.linen_par_save", "fac.linen_move", "fac.linen_batch_new",
                           "fac.linen_batch_clean"], "actions": ["view", "create", "edit"]},
            {"key": "hk_waste", "label": "Healthcare Waste", "endpoint": "fac.waste",
             "endpoints": ["fac.waste", "fac.waste_bag", "fac.waste_contractor_save", "fac.waste_manifest", "fac.manifest_view",
                           "fac.manifest_close", "fac.manifest_certificate"], "actions": ["view", "create", "edit"]},
            {"key": "fac_rounds", "label": "Facility Rounds", "endpoint": "fac.rounds",
             "endpoints": ["fac.rounds", "fac.point_save", "fac.reading", "fac.generator_test"], "actions": ["view", "create", "edit"]},
        ],
    },
    "dietary": {
        "title": "Dietary & Nutrition",
        "desc": "Diet orders, nutritional screening, meal trays, kitchen production and intake tracking",
        "icon": "🍽️",
        "menu": [
            {"key": "dietary", "label": "Dietary & Nutrition", "endpoint": "dietary.index", "blueprints": ["dietary"],
             "actions": ["view", "create", "edit", "print"]},
        ],
    },
    "dialysis": {
        "title": "Dialysis & Nephrology",
        "desc": "Haemodialysis chair scheduling, serology isolation, session flowsheets, vascular access, Kt/V and water QC",
        "icon": "🩸",
        "menu": [
            {"key": "dialysis", "label": "Dialysis", "endpoint": "dialysis.index", "blueprints": ["dialysis", "dialx"],
             "actions": ["view", "create", "edit", "print"]},
        ],
    },
    "obstetrics": {
        "title": "Obstetrics",
        "desc": "Antenatal care, labour and delivery, postnatal care",
        "icon": "🤰",
        "menu": [
            {"key": "anc", "label": "ANC (Antenatal)", "endpoint": "obstetrics.index", "blueprints": ["obstetrics"],
             "actions": ["view", "create", "edit", "approve", "print"]},
            {"key": "labour", "label": "Labour & Delivery", "endpoint": "labour.index", "blueprints": ["labour"],
             "actions": ["view", "create", "edit", "print"]},
            {"key": "postnatal", "label": "Postnatal Care", "endpoint": "postnatal.index", "blueprints": ["postnatal"],
             "actions": ["view", "create", "edit", "print"]},
        ],
    },
    "rehabilitation": {
        "title": "Rehabilitation",
        "desc": "Physiotherapy, occupational and speech therapy: referrals, sessions, appointments",
        "icon": "🦽",
        "menu": [
            {"key": "rehab", "label": "Rehabilitation", "endpoint": "rehab.index", "blueprints": ["rehab"],
             "actions": ["view", "create", "edit", "print"]},
        ],
    },
    "medical_records": {
        "title": "Medical Records",
        "desc": "Chart deficiencies, coding and coder queries, release of information",
        "icon": "🗂️",
        "menu": [
            {"key": "medical_records", "label": "Medical Records", "endpoint": "mr.index", "blueprints": ["mr"],
             "actions": ["view", "create", "edit", "approve", "release"]},
        ],
    },
    "mortuary": {
        "title": "Mortuary",
        "desc": "Death records, cause-of-death certificates, fridge slots and body release",
        "icon": "🕊️",
        "menu": [
            {"key": "mortuary", "label": "Deaths & Mortuary", "endpoint": "mortuary.index", "blueprints": ["mortuary"],
             "actions": ["view", "create", "edit", "verify", "release", "print"]},
        ],
    },
    "finance": {
        "title": "Finance",
        "desc": "Card settlements and bank deposits of the cashier hand-over, petty cash, and (later) the general ledger",
        "icon": "🏦",
        "menu": [
            {"key": "finance_recon", "label": "Card & Bank Reconciliation", "endpoint": "recon.index", "blueprints": ["recon"],
             "actions": ["view", "create", "approve"]},
            {"key": "petty_cash", "label": "Petty Cash", "endpoint": "pettycash.index", "blueprints": ["pettycash"],
             "actions": ["view", "create", "approve"]},
            {"key": "gl_journals", "label": "Journal Vouchers", "endpoint": "gl.journals", "group": "General Ledger",
             "endpoints": ["gl.journals", "gl.journal", "gl.periods", "gl.postings", "gl.bank_rec", "glx.eos"], "actions": ["view", "create", "approve"]},
            {"key": "gl_reports", "label": "Trial Balance", "endpoint": "gl.trial_balance", "group": "General Ledger",
             "endpoints": ["gl.trial_balance", "gl.ledger", "glreports.income", "glreports.balance", "glreports.vat", "glx.budgets"],
             "actions": ["view"]},
            {"key": "gl_accounts", "label": "Chart of Accounts", "endpoint": "gl.accounts", "group": "General Ledger",
             "endpoints": ["gl.accounts"], "actions": ["view", "edit"]},
        ],
    },
    "hr": {
        "title": "Human Resources",
        "desc": "Staff file, salaries and leave (built on Personnel → Employees), payroll",
        "icon": "🧑‍💼",
        "menu": [
            {"key": "hr_staff", "label": "Staff File", "endpoint": "hr.index", "endpoints": ["hr.index", "hr.staff"],
             "actions": ["view", "edit"]},
            {"key": "hr_leave", "label": "Leave", "endpoint": "hr.leave", "endpoints": ["hr.leave"],
             "actions": ["view", "create", "approve"]},
            {"key": "hr_attendance", "label": "Rosters & Attendance", "endpoint": "hratt.index",
             "endpoints": ["hratt.index", "hratt.shifts", "hratt.holidays", "hratt.holiday_delete", "hratt.records", "hratt.correct"],
             "actions": ["view", "edit", "approve"]},
            {"key": "hr_budget", "label": "Workforce & Budget", "endpoint": "hrplan.index", "blueprints": ["hrplan"],
             "actions": ["view", "create", "approve"]},
            {"key": "hr_payroll", "label": "Payroll", "endpoint": "hrpay.index",
             "endpoints": ["hrpay.index", "hrpay.run", "hrpay.wps", "hrpay.payslip", "hrpay.loans"], "actions": ["view", "create", "approve"]},
            {"key": "hr_perf", "label": "Performance & Development", "endpoint": "hrperf.index", "endpoints": ["hrperf.index"],
             "actions": ["view", "create", "approve"]},
            {"key": "hr_exit", "label": "Separation", "endpoint": "hrexit.index", "endpoints": ["hrexit.index", "hrexit.view"],
             "actions": ["view", "create"]},
            {"key": "hr_recruit", "label": "Recruitment", "endpoint": "hrrec.index", "endpoints": ["hrrec.index", "hrrec.requisition", "hrrec.candidate"],
             "actions": ["view", "create", "approve"]},
        ],
    },
    "oncology": {
        "title": "Oncology",
        "desc": "Cancer episodes and staging, chemotherapy regimens, cycle orders, administration, oral chemotherapy and toxicity",
        "icon": "🎗️",
        "menu": [
            {"key": "oncology", "label": "Oncology", "endpoint": "onc.index", "blueprints": ["onc", "oncx"],
             "actions": ["view", "create", "edit", "verify", "administer", "print"]},
        ],
    },
    "critical_care": {
        "title": "Critical Care",
        "desc": "Adult ICU episodes, flowsheet, devices and scores",
        "icon": "🫀",
        "menu": [
            {"key": "icu", "label": "ICU", "endpoint": "icu.index", "blueprints": ["icu", "icub", "icuinf"],
             "actions": ["view", "create", "edit", "print"]},
        ],
    },
    "neonatal": {
        "title": "Neonatal ICU",
        "desc": "NICU episodes, flowsheet and neonatal alerts",
        "icon": "👶",
        "menu": [
            {"key": "nicu", "label": "NICU", "endpoint": "nicu.index", "blueprints": ["nicu"],
             "actions": ["view", "create", "edit", "print"]},
        ],
    },
    "emergency": {
        "title": "Emergency",
        "desc": "ER tracking board by triage level and waiting time, quick registration of unknown patients, bays",
        "icon": "🚑",
        "menu": [
            {"key": "er_board", "label": "ER Board", "endpoint": "er.board", "blueprints": ["er"],
             "actions": ["view", "register", "edit"]},
        ],
    },
    "ambulance": {
        "title": "Ambulance & Fleet",
        "desc": "Vehicle register, shift readiness checks and equipment / medication checklists",
        "icon": "🚐",
        "menu": [
            {"key": "ambulance", "label": "Ambulance & Fleet", "endpoint": "ambulance.index",
             "blueprints": ["ambulance"], "actions": ["view", "create", "edit", "print", "override"]},
        ],
    },
    "homecare": {
        "title": "Home Healthcare",
        "desc": "Home care enrolment, care plans and home visits",
        "icon": "🏠",
        "menu": [
            {"key": "homecare", "label": "Home Healthcare", "endpoint": "homecare.index",
             "blueprints": ["homecare"], "actions": ["view", "create", "edit", "print"]},
        ],
    },
    "telemedicine": {
        "title": "Telemedicine",
        "desc": "Video / phone consultations with consent and notes",
        "icon": "🎥",
        "menu": [
            {"key": "telemedicine", "label": "Telemedicine", "endpoint": "telemedicine.index",
             "blueprints": ["telemedicine", "rpm"], "actions": ["view", "create", "edit", "print"]},
        ],
    },
    "assets": {
        "title": "Biomedical, IT & Assets",
        "desc": "Asset register, contracts, preventive maintenance, recalls, disposal, software licences and reports",
        "icon": "BM",
        "menu": [
            {"key": "assets", "label": "Assets", "endpoint": "assets.index",
             "endpoints": ["assets.index", "assets.export_csv", "assets.new", "assets.edit", "assets.view", "assets.accept",
                           "assets.move", "assets.tag"],
             "actions": ["view", "create", "edit", "approve", "print"]},
            {"key": "asset_contracts", "label": "Asset Contracts", "endpoint": "assets.contracts",
             "endpoints": ["assets.contracts", "assets.contract_new", "assets.contract_view", "assets.contract_edit",
                           "assets.contract_approve", "assets.contract_terminate", "assets.contract_add_asset",
                           "assets.contract_remove_asset", "assets.contract_visit", "assets.visit_file"],
             "actions": ["view", "create", "edit", "approve"]},
            {"key": "asset_pm", "label": "PM / Work Orders", "endpoint": "assets.work_orders",
             "endpoints": ["assets.pm_plans", "assets.pm_plan_new", "assets.pm_plan_toggle", "assets.work_orders",
                           "assets.generate_due_wos", "assets.work_order_new", "assets.work_order_view",
                           "assets.work_order_start", "assets.work_order_complete", "assets.work_order_close",
                           "assets.work_order_issue_part", "assets.wo_certificate"],
             "actions": ["view", "create", "edit", "print"]},
            {"key": "asset_recalls", "label": "Recalls, Disposal & Depreciation", "endpoint": "assets.recalls",
             "endpoints": ["assets.recalls", "assets.recall_new", "assets.recall_view", "assets.recall_review",
                           "assets.recall_action", "assets.disposal_request", "assets.disposal_decide",
                           "assets.disposal_complete", "assets.disposal_file", "assets.depreciation"],
             "actions": ["view", "create", "edit", "approve"]},
            {"key": "sw_licences", "label": "Software Licences", "endpoint": "sw_licences.index",
             "blueprints": ["sw_licences"], "actions": ["view", "create", "edit", "approve"]},
            {"key": "asset_reports", "label": "Asset Reports", "endpoint": "assets.dashboard",
             "endpoints": ["assets.dashboard", "assets.reports"], "actions": ["view", "print"]},
        ],
    },
    "helpdesk": {
        "title": "Service Desk",
        "desc": "Biomedical and IT tickets raised by any staff member, with SLA",
        "icon": "HD",
        "menu": [
            {"key": "helpdesk_biomed", "label": "Biomedical Tickets", "endpoint": "helpdesk.biomed",
             "endpoints": ["helpdesk.biomed"], "actions": ["view", "edit"]},
            {"key": "helpdesk_it", "label": "IT Tickets", "endpoint": "helpdesk.it",
             "endpoints": ["helpdesk.it"], "actions": ["view", "edit"]},
            {"key": "helpdesk_facilities", "label": "Facility Tickets", "endpoint": "helpdesk.facilities",
             "endpoints": ["helpdesk.facilities"], "actions": ["view", "edit"]},
        ],
    },
    "ot": {
        "title": "Operation Theatre",
        "desc": "Surgery requests with estimates, pre-anaesthesia check, theatre schedule, surgery records and charges",
        "icon": "🔪",
        "menu": [
            {"key": "ot_requests", "label": "Surgery Requests", "endpoint": "ot.index", "blueprints": ["ot"],
             "actions": ["view"]},
            {"key": "ot_pac", "label": "Pre-anaesthesia Check", "endpoint": "otpac.index", "blueprints": ["otpac"],
             "actions": ["view", "create"]},
            {"key": "ot_schedule", "label": "OT Schedule", "endpoint": "otsched.index", "blueprints": ["otsched"],
             "actions": ["view", "edit"]},
            {"key": "ot_case", "label": "Theatre Cases", "endpoint": "otcase.index", "blueprints": ["otcase"],
             "actions": ["view", "edit"]},
            {"key": "ot_billing", "label": "OT Charges", "endpoint": "otbill.index", "blueprints": ["otbill"],
             "actions": ["view", "edit"]},
            {"key": "ot_reports", "label": "OT Reports", "endpoint": "otreport.index", "blueprints": ["otreport"],
             "actions": ["view"]},
        ],
    },
    "nursing": {
        "title": "Nursing",
        "desc": "Vital signs after check-in, scored assessments (fall risk, pain, triage, …) and nurses notes",
        "icon": "💉",
        "menu": [
            {"key": "nursing_triage", "label": "Vitals", "endpoint": "nursing.index",
             "blueprints": ["nursing"], "actions": ["view", "create", "delete"]},
            {"key": "downtime", "label": "Downtime View", "endpoint": "downtime.index", "blueprints": ["downtime"],
             "actions": ["view", "print"]},
            {"key": "nursing_ews", "label": "Early Warning", "endpoint": "ews.board", "endpoints": ["ews.board"],
             "actions": ["view"]},
            {"key": "nursing_assessments", "label": "Vital Templates", "endpoint": "assessments.index",
             "blueprints": ["assessments"], "actions": ["view", "create", "delete"]},
            {"key": "nursing_notes", "label": "Nurses Notes", "endpoint": "notes.nursing",
             "endpoints": ["notes.nursing"], "actions": ["view", "create", "delete", "verify", "confidential"]},
            {"key": "nursing_my", "label": "My Patients", "endpoint": "wardnursing.my_patients",
             "endpoints": ["wardnursing.my_patients", "wardnursing.save_notes", "wardnursing.hand_over",
                           "wardnursing.receive"], "actions": ["view", "create"]},
            {"key": "nursing_mar", "label": "Medication Chart (MAR)", "endpoint": "mar.station", "blueprints": ["mar", "pcanurse"],
             "actions": ["view", "create", "delete", "print"]},
            {"key": "nursing_transfusion", "label": "Blood Transfusion", "endpoint": "bbtx.index", "blueprints": ["bbtx"],
             "actions": ["view", "edit"]},
            {"key": "nursing_io", "label": "Intake / Output", "endpoint": "io.station", "blueprints": ["io"],
             "actions": ["view", "create", "delete", "print"]},
            {"key": "nursing_verbal", "label": "Verbal Orders", "endpoint": "verbal.station", "blueprints": ["verbal"],
             "actions": ["view", "create"]},
            {"key": "nursing_indent", "label": "Patient Indent", "endpoint": "indent.index", "blueprints": ["indent"],
             "actions": ["view", "create", "print"]},
            {"key": "ot_preop", "label": "Pre-op Checklist", "endpoint": "otpreop.index", "blueprints": ["otpreop"],
             "actions": ["view", "edit"]},
            {"key": "nursing_assign", "label": "Patient Assignment", "endpoint": "wardnursing.assign",
             "endpoints": ["wardnursing.assign", "wardnursing.assign_save"], "actions": ["view", "edit"]},
            {"key": "nursing_handover", "label": "Shift Handover", "endpoint": "wardnursing.handover",
             "endpoints": ["wardnursing.handover", "wardnursing.handover_print"], "actions": ["view", "print"]},
        ],
    },
    "emr": {
        "title": "EMR",
        "desc": "Doctor's patient list, consultation, service orders, notes, medications and clinical reports",
        "icon": "🩺",
        "menu": [
            {"key": "emr_patients", "label": "Patient List", "endpoint": "emr.index", "blueprints": ["emr", "groupchart", "orders", "drugsearch", "allergies", "ipemr", "dental", "dlabdoc", "otdoc", "ordersetuse", "bbreqdoc", "pom", "tpndoc", "pcadoc", "mrdoc", "rehabdoc", "dietdoc", "dialysisdoc", "prodoc"],
             "actions": ["view", "consult", "print", "verify", "confidential"]},
            {"key": "emr_verbal", "label": "Verbal Orders", "endpoint": "verbalverify.index", "blueprints": ["verbalverify"],
             "actions": ["view", "verify"]},
            {"key": "emr_critical", "label": "Critical Results", "endpoint": "critical.doctor_list",
             "endpoints": ["critical.doctor_list", "critical.acknowledge"], "actions": ["view", "acknowledge", "supervise"]},
            {"key": "emr_ews", "label": "Early Warning Alerts", "endpoint": "ews.doctor_list",
             "endpoints": ["ews.doctor_list", "ews.acknowledge"], "actions": ["view", "acknowledge"]},
        ],
    },
    "ivf": {
        "title": "IVF Management",
        "desc": "Couples, treatment cycles, embryology and cryo storage",
        "icon": "🧬",
        "menu": [
            {"key": "ivf_couples", "label": "Couples", "endpoint": "ivf.index", "blueprints": ["ivf"],
             "actions": ["view", "create", "edit"]},
            {"key": "ivf_cycles", "label": "Treatment Cycles", "endpoint": "ivfcycle.index", "blueprints": ["ivfcycle"],
             "actions": ["view", "create", "edit", "cancel", "print"]},
            {"key": "ivf_embryology", "label": "Embryology & Cryo", "endpoint": "embryology.cryo",
             "blueprints": ["embryology"], "actions": ["view", "edit"]},
            {"key": "ivf_donors", "label": "Donors", "endpoint": "ivfdonor.index", "blueprints": ["ivfdonor"],
             "actions": ["view", "create", "edit"]},
            {"key": "ivf_consent_forms", "label": "Consent Forms", "endpoint": "ivfconsentforms.forms",
             "blueprints": ["ivfconsentforms"], "actions": ["view", "edit"]},
            {"key": "ivf_packages", "label": "Packages", "endpoint": "ivfpkg.index", "blueprints": ["ivfpkg"],
             "actions": ["view", "create", "edit"]},
        ],
    },
    "cssd": {
        "title": "CSSD",
        "desc": "Central sterile services: instrument sets, washing, packing, sterilization loads, sterile store",
        "icon": "🧼",
        "menu": [
            {"key": "cssd_process", "label": "Sterile Processing", "endpoint": "cssd.index",
             "blueprints": ["cssd", "cssdqc", "cssdalloc", "cssdloan", "cssdnc", "cssddash"],
             "actions": ["view", "edit", "release", "override", "issue"]},
            {"key": "cssd_requests", "label": "Set Requests", "endpoint": "cssdreq.index", "blueprints": ["cssdreq"],
             "actions": ["view", "create", "acknowledge"]},
        ],
    },
    "blood_bank": {
        "title": "Blood Bank",
        "desc": "Donors, screening, collection, processing, stock, cross-matching and blood issue",
        "icon": "🩸",
        "menu": [
            {"key": "bb_donors", "label": "Donors & Screening", "endpoint": "bbdonor.index",
             "blueprints": ["bbdonor"], "actions": ["view", "create", "edit", "verify"]},
            {"key": "bb_collection", "label": "Blood Collection", "endpoint": "bbcollect.index",
             "blueprints": ["bbcollect"], "actions": ["view", "create", "print"]},
            {"key": "bb_processing", "label": "Processing & Testing", "endpoint": "bbproc.index",
             "blueprints": ["bbproc"], "actions": ["view", "edit", "release", "override"]},
            {"key": "bb_stock", "label": "Blood Stock", "endpoint": "bbstock.index",
             "blueprints": ["bbstock"], "actions": ["view", "discard", "print"]},
            {"key": "bb_requests", "label": "Blood Requests", "endpoint": "bbreq.index",
             "blueprints": ["bbreq", "bbissue"], "actions": ["view", "edit", "issue", "override"]},
        ],
    },
    "service_mgmt": {
        "title": "Service Management",
        "desc": "Laboratory, Radiology, Cardiology, Dental Lab and IVF Lab worklists",
        "icon": "🧪",
        "menu": [
            {"key": "lab_collection", "label": "Sample Collection", "group": "Laboratory", "endpoint": "lab.collection",
             "endpoints": ["lab.collection", "lab.labels"], "actions": ["view", "create", "print"]},
            {"key": "lab_dispatch", "label": "Sample Dispatch", "group": "Laboratory", "endpoint": "lab.dispatch",
             "endpoints": ["lab.dispatch"], "actions": ["view", "edit"]},
            {"key": "lab_acceptance", "label": "Sample Acceptance", "group": "Laboratory", "endpoint": "lab.acceptance",
             "endpoints": ["lab.acceptance", "lab.reject"], "actions": ["view", "edit"]},
            {"key": "lab_samplelog", "label": "Sample Log", "group": "Laboratory", "endpoint": "lab.sample_log",
             "endpoints": ["lab.sample_log", "lab.sample_view"], "actions": ["view"]},
            {"key": "lab_rejections", "label": "Rejection Statistics", "group": "Laboratory", "endpoint": "lab.rejections",
             "endpoints": ["lab.rejections", "lab.rejections_print"], "actions": ["view", "print"]},
            {"key": "lab_results", "label": "Result Entry", "group": "Laboratory", "endpoint": "lab.results",
             "endpoints": ["lab.results", "lab.entry", "lab.reject_accepted"], "actions": ["view", "create"]},
            {"key": "lab_authorise", "label": "Result Authorisation", "group": "Laboratory", "endpoint": "lab.authorise",
             "endpoints": ["lab.authorise", "lab.authorise_result"], "actions": ["view", "level1", "level2", "level3"]},
            {"key": "lab_qc", "label": "Quality Control", "group": "Laboratory", "endpoint": "labqc.index", "blueprints": ["labqc"],
             "actions": ["view", "create", "approve"]},
            {"key": "microbiology", "label": "Microbiology", "group": "Laboratory", "endpoint": "micro.index",
             "blueprints": ["micro"], "actions": ["view", "create", "authorise", "print"]},
            {"key": "histopathology", "label": "Histopathology & Cytology", "group": "Laboratory",
             "endpoint": "pathology.index", "blueprints": ["pathology"], "actions": ["view", "create", "authorise", "print"]},
            {"key": "lab_donor_tests", "label": "Donor Tests", "group": "Laboratory", "endpoint": "bblab.index",
             "blueprints": ["bblab"], "actions": ["view", "edit", "authorise"]},
            {"key": "lab_crossmatch", "label": "Cross-match", "group": "Laboratory", "endpoint": "bbxlab.index",
             "blueprints": ["bbxlab"], "actions": ["view", "edit", "authorise"]},
            {"key": "lab_critical", "label": "Critical Results", "group": "Laboratory", "endpoint": "critical.lab_list",
             "endpoints": ["critical.lab_list", "critical.notify"], "actions": ["view", "edit", "supervise"]},
            {"key": "rad_worklist", "label": "Worklist & Reporting", "group": "Radiology", "endpoint": "radiology.worklist",
             "endpoints": ["radiology.worklist", "radiology.step", "radiology.report", "radiology.print_report",
                           "radx.schedule", "radx.book", "radx.unbook", "radx.downtime", "radx.screen", "radx.dose", "radx.doses",
                           "radx.finding", "radx.call"],
             "actions": ["view", "edit", "create", "print"]},
            {"key": "rad_authorise", "label": "Result Authorisation", "group": "Radiology", "endpoint": "radiology.authorise",
             "endpoints": ["radiology.authorise", "radiology.authorise_result", "radx.approve", "radx.drl_save"],
             "actions": ["view", "level1", "level2", "level3"]},
            {"key": "card_worklist", "label": "Worklist & Reporting", "group": "Cardiology", "endpoint": "cardiology.worklist",
             "endpoints": ["cardiology.worklist", "cardiology.step", "cardiology.report", "cardiology.print_report"],
             "actions": ["view", "edit", "create", "print"]},
            {"key": "card_authorise", "label": "Result Authorisation", "group": "Cardiology", "endpoint": "cardiology.authorise",
             "endpoints": ["cardiology.authorise", "cardiology.authorise_result"], "actions": ["view", "level1", "level2", "level3"]},
            {"key": "ivflab", "label": "IVF Lab Worklist", "group": "IVF Lab", "endpoint": "ivflab.worklist",
             "blueprints": ["ivflab"], "actions": ["view", "edit"]},
            {"key": "dlab_orders", "label": "Lab Cases", "group": "Dental Lab", "endpoint": "dlab.worklist", "blueprints": ["dlab"],
             "actions": ["view", "edit"]},
            {"key": "dlab_work", "label": "My Lab Work", "group": "Dental Lab", "endpoint": "dlab.my_work",
             "endpoints": ["dlab.my_work", "dlab.task_done"], "actions": ["view", "edit"]},
        ],
    },
    "pharmacy": {
        "title": "Pharmacy",
        "desc": "Outpatient and Inpatient panels: dispense and bill medicines from the pharmacy stores",
        "icon": "💊",
        "menu": [
            {"key": "pharmacy_op", "label": "Outpatient Panel", "endpoint": "pharmacy.index", "blueprints": ["pharmacy"],
             "actions": ["view", "create", "edit", "cancel", "print"]},
            {"key": "pharmacy_ip", "label": "Inpatient Panel", "endpoint": "ippharmacy.index", "blueprints": ["ippharmacy"],
             "actions": ["view", "create", "edit", "cancel", "print"]},
            {"key": "pharmacy_verify", "label": "Medication Verification", "endpoint": "clinpharm.index",
             "blueprints": ["clinpharm", "amr", "adr"], "actions": ["view", "verify", "edit", "approve"]},
            {"key": "controlled_drugs", "label": "Controlled Drugs", "endpoint": "controlled.index",
             "blueprints": ["controlled"], "actions": ["view", "create"]},
            {"key": "pharmacy_compounding", "label": "IV & TPN Compounding", "endpoint": "compound.index",
             "blueprints": ["compound"], "actions": ["view", "create", "verify", "release"]},
        ],
    },
    "inventory": {
        "title": "Purchase & Inventory",
        "desc": "Purchase requests, quotations, orders, goods receipts, supplier invoices and payments; vendors; stock",
        "icon": "📦",
        "menu": [
            {"key": "inv_pr", "label": "Purchase Requests", "group": "Purchase", "endpoint": "pr.index",
             "blueprints": ["pr"], "actions": ["view", "create", "edit", "approve", "cancel"]},
            {"key": "inv_rfq", "label": "Quotations (RFQ)", "group": "Purchase", "endpoint": "rfq.index",
             "blueprints": ["rfq"], "actions": ["view", "create", "edit", "cancel"]},
            {"key": "inv_po", "label": "Purchase Orders", "group": "Purchase", "endpoint": "po.index",
             "blueprints": ["po"], "actions": ["view", "create", "edit", "approve", "cancel", "print"]},
            {"key": "inv_grn", "label": "Goods Receipt (GRN)", "group": "Purchase", "endpoint": "grn.index",
             "blueprints": ["grn"], "actions": ["view", "create", "edit", "approve", "cancel", "print"]},
            {"key": "inv_returns", "label": "Purchase Returns", "group": "Purchase", "endpoint": "preturn.index",
             "blueprints": ["preturn"], "actions": ["view", "create", "approve", "cancel"]},
            {"key": "inv_invoices", "label": "Supplier Invoices", "group": "Accounts payable", "endpoint": "sinvoice.index",
             "blueprints": ["sinvoice"], "actions": ["view", "create", "approve", "cancel"]},
            {"key": "inv_consignment", "label": "Consignment", "group": "Accounts payable", "endpoint": "consign.index",
             "blueprints": ["consign"], "actions": ["view", "create"]},
            {"key": "inv_payments", "label": "Supplier Payments", "group": "Accounts payable", "endpoint": "spay.index",
             "blueprints": ["spay"], "actions": ["view", "create", "print"]},
            {"key": "inv_stock", "label": "Stock", "group": "Stock", "endpoint": "stock.index",
             "blueprints": ["stock"], "actions": ["view"],
             "children": [{"label": "Stock levels", "endpoint": "stock.index"},
                          {"label": "Expiry", "endpoint": "stock.expiry"},
                          {"label": "Movements", "endpoint": "stock.moves"}]},
            {"key": "inv_entry", "label": "Stock Entry", "group": "Stock", "endpoint": "stockentry.index",
             "blueprints": ["stockentry"], "actions": ["view", "create"]},
            {"key": "inv_requests", "label": "Store Requests", "group": "Stock", "endpoint": "storereq.index",
             "blueprints": ["storereq"], "actions": ["view", "create", "approve", "cancel"]},
            {"key": "inv_transfers", "label": "Stock Transfers", "group": "Stock", "endpoint": "transfers.index",
             "blueprints": ["transfers"], "actions": ["view", "create"]},
            {"key": "inv_adjust", "label": "Stock Adjustments", "group": "Stock", "endpoint": "adjust.index",
             "blueprints": ["adjust"], "actions": ["view", "create"]},
            {"key": "vendors", "label": "Vendor Master", "group": "Vendors", "endpoint": "vendors.index",
             "blueprints": ["vendors"], "actions": ["view", "create", "edit"]},
            {"key": "vendor_eval", "label": "Vendor Evaluation", "group": "Vendors", "endpoint": "vendors.evaluation",
             "endpoints": ["vendors.evaluation", "vendors.evaluate"], "actions": ["view", "create"]},
        ],
    },
    "master": {
        "title": "Master",
        "desc": "Settings, departments, clinics, vitals, templates, chief complaints, ICD-10, items, stores & taxes, services, diagnostics setup and deleted records",
        "icon": "🗂",
        "menu": [
            {"key": "settings", "label": "Settings", "endpoint": "settings.fields", "blueprints": ["settings"],
             "actions": ["view", "edit"],
             "children": [{"label": "Registration fields", "endpoint": "settings.fields"},
                          {"label": "Dropdown lists", "endpoint": "settings.lookups"}]},
            {"key": "departments", "label": "Department", "endpoint": "master.departments",
             "endpoints": ["master.departments"], "actions": ["view", "create", "edit"]},
            {"key": "clinics", "label": "Clinics (Specialty)", "endpoint": "master.clinics",
             "endpoints": ["master.clinics"], "actions": ["view", "create", "edit"]},
            {"key": "encounter_types", "label": "Encounter Types", "endpoint": "enctypes.index",
             "blueprints": ["enctypes"], "actions": ["view", "create", "edit"]},
            {"key": "number_series", "label": "Number Series", "endpoint": "numbering.index", "blueprints": ["numbering"],
             "actions": ["view", "edit"]},
            {"key": "dental_master", "label": "Dental Setup", "endpoint": "dentalmaster.setup",
             "blueprints": ["dentalmaster"], "actions": ["view", "create", "edit"]},
            {"key": "vital_params", "label": "Vitals", "endpoint": "vitalmaster.params",
             "endpoints": ["vitalmaster.params"], "actions": ["view", "create", "edit"]},
            {"key": "vital_categories", "label": "Vital Category", "endpoint": "vitalmaster.categories",
             "endpoints": ["vitalmaster.categories"], "actions": ["view", "create", "edit"]},
            {"key": "vital_templates", "label": "Vital Templates", "endpoint": "vitalmaster.templates",
             "endpoints": ["vitalmaster.templates", "vitalmaster.template_version"], "actions": ["view", "create", "edit"]},
            {"key": "form_templates", "label": "Templates", "endpoint": "formtemplates.index",
             "blueprints": ["formtemplates"], "actions": ["view", "create", "edit"]},
            {"key": "order_sets", "label": "Order Sets", "endpoint": "ordersets.index", "blueprints": ["ordersets"],
             "actions": ["view", "create", "edit"]},
            {"key": "chief_complaints", "label": "Chief Complaints", "endpoint": "clinicalmaster.complaints",
             "endpoints": ["clinicalmaster.complaints"], "actions": ["view", "create", "edit"]},
            {"key": "icd10", "label": "ICD-10 Codes", "endpoint": "clinicalmaster.icd10",
             "endpoints": ["clinicalmaster.icd10", "clinicalmaster.icd10_import"], "actions": ["view", "create", "edit"]},
            {"key": "code_sets", "label": "Code Sets", "endpoint": "codesets.index", "blueprints": ["codesets"],
             "actions": ["view", "create", "edit"]},
            {"key": "einvoicing", "label": "E-invoicing (ZATCA)", "endpoint": "einvoice.index", "blueprints": ["einvoice"],
             "actions": ["view", "edit"]},
            {"key": "nphies_setup", "label": "NPHIES", "endpoint": "nphies.settings_view", "blueprints": ["nphies"],
             "actions": ["view", "create", "edit"]},
            {"key": "drug_generics", "label": "Generic Master", "group": "Pharmacy", "endpoint": "drugs.generics",
             "endpoints": ["drugs.generics"], "actions": ["view", "create", "edit"]},
            {"key": "drug_doses", "label": "Recommended Dose", "group": "Pharmacy", "endpoint": "drugs.doses",
             "endpoints": ["drugs.doses", "drugs.dose_locations"], "actions": ["view", "create", "edit"]},
            {"key": "drug_items", "label": "Item Master", "group": "Pharmacy", "endpoint": "drugs.items",
             "endpoints": ["drugs.items"], "actions": ["view", "create", "edit"]},
            {"key": "mar_times", "label": "Dose Times", "endpoint": "martimes.index", "blueprints": ["martimes"],
             "actions": ["view", "edit"]},
            {"key": "drug_interactions", "label": "Drug Interactions", "endpoint": "interactions.index",
             "blueprints": ["interactions"], "actions": ["view", "create", "edit"]},
            {"key": "inv_setup", "label": "Stores & Taxes", "endpoint": "invmaster.stores",
             "blueprints": ["invmaster"], "actions": ["view", "create", "edit"],
             "children": [{"label": "Stores", "endpoint": "invmaster.stores"},
                          {"label": "Tax Master", "endpoint": "invmaster.taxes"}]},
            {"key": "ip_setup", "label": "Bed Master", "endpoint": "ipsetup.hierarchy", "blueprints": ["ipsetup"],
             "actions": ["view", "create", "edit"],
             "children": [{"label": "Hierarchy", "endpoint": "ipsetup.hierarchy"},
                          {"label": "Bed Categories", "endpoint": "ipsetup.categories"},
                          {"label": "Buildings & Floors", "endpoint": "ipsetup.buildings"},
                          {"label": "Nursing Stations", "endpoint": "ipsetup.stations"},
                          {"label": "Units / Wards", "endpoint": "ipsetup.wards"},
                          {"label": "Rooms", "endpoint": "ipsetup.rooms"},
                          {"label": "Beds", "endpoint": "ipsetup.beds"}]},
            {"key": "services", "label": "Service Master", "endpoint": "services.index", "blueprints": ["services"],
             "actions": ["view", "create", "edit"]},
            {"key": "price_lists", "label": "Price Lists", "endpoint": "pricelists.index", "blueprints": ["pricelists"],
             "actions": ["view", "create", "edit"]},
            {"key": "payer_contracts", "label": "Payer Contracts", "endpoint": "contracts.index", "blueprints": ["contracts"],
             "actions": ["view", "create", "edit"]},
            {"key": "ot_tariff", "label": "OT Tariff", "endpoint": "ottariff.index", "blueprints": ["ottariff"],
             "actions": ["view", "edit"]},
            {"key": "cssd_setup", "label": "CSSD Setup", "endpoint": "cssdmaster.sets", "blueprints": ["cssdmaster"],
             "actions": ["view", "create", "edit"],
             "children": [{"label": "Instrument sets", "endpoint": "cssdmaster.sets"},
                          {"label": "Machines", "endpoint": "cssdmaster.machines"},
                          {"label": "Packaging", "endpoint": "cssdmaster.packaging"},
                          {"label": "Locations", "endpoint": "cssdmaster.locations"},
                          {"label": "Storage bins", "endpoint": "cssdmaster.bins"},
                          {"label": "Checklists", "endpoint": "cssdmaster.checklists"}]},
            {"key": "bb_master", "label": "Blood Bank Setup", "endpoint": "bbmaster.products", "blueprints": ["bbmaster"],
             "actions": ["view", "create", "edit"],
             "children": [{"label": "ISBT Products", "endpoint": "bbmaster.products"},
                          {"label": "Donor Questionnaire", "endpoint": "bbmaster.questions"},
                          {"label": "Blood Bags", "endpoint": "bbmaster.bags"},
                          {"label": "Infection Tests", "endpoint": "bbmaster.tests"},
                          {"label": "Settings", "endpoint": "bbmaster.settings"}]},
            {"key": "diag_setup", "label": "Diagnostics Setup", "endpoint": "diagmaster.lab_tests",
             "blueprints": ["diagmaster"], "actions": ["view", "create", "edit"],
             "children": [{"label": "Lab tests", "endpoint": "diagmaster.lab_tests"},
                          {"label": "Rooms & resources", "endpoint": "diagmaster.resources"},
                          {"label": "Workflow & PACS", "endpoint": "diagmaster.settings"}]},
            {"key": "recycle_bin", "label": "Deleted Records", "endpoint": "recycle.index",
             "blueprints": ["recycle"], "actions": ["view", "restore"]},
        ],
    },
    "personnel": {
        "title": "Personnel",
        "desc": "Doctors and employees",
        "icon": "👥",
        "menu": [
            {"key": "doctors", "label": "Doctors", "endpoint": "doctors.index", "blueprints": ["doctors"],
             "actions": ["view", "create", "edit"]},
            {"key": "employees", "label": "Employees", "endpoint": "employees.index", "blueprints": ["employees", "licences"],
             "actions": ["view", "create", "edit"]},
        ],
    },
    "user_management": {
        "title": "User Management",
        "desc": "HIS logins and their privileges",
        "icon": "🔐",
        "menu": [
            {"key": "users", "label": "Users", "endpoint": "users.index", "blueprints": ["users"],
             "actions": ["view", "create", "edit"]},
            {"key": "facilities", "label": "Facilities", "endpoint": "sites.index", "endpoints": ["sites.index", "sites.edit", "sites.entity", "sites.groups"],
             "actions": ["view", "edit"]},
            {"key": "audit_trail", "label": "Audit Trail", "endpoint": "audittrail.index", "blueprints": ["audittrail"],
             "actions": ["view", "edit"]},
            {"key": "dr_backup", "label": "Backup & Recovery", "endpoint": "dr.index", "blueprints": ["dr"],
             "actions": ["view", "run", "edit"]},
            {"key": "jobs", "label": "Scheduled Jobs", "endpoint": "jobs.index", "blueprints": ["jobs"],
             "actions": ["view", "run", "edit"]},
            {"key": "hl7", "label": "Interfaces (HL7)", "endpoint": "hl7.index", "blueprints": ["hl7"],
             "actions": ["view", "resend"]},
        ],
    },
}

MENUS = {item["key"]: {**item, "module": mk} for mk, m in MODULES.items() for item in m["menu"]}
ALL_PRIVILEGES = {(k, a) for k, item in MENUS.items() for a in item["actions"]}

USER_TYPES = ["Doctor", "Non MD", "Nurse", "Normal User"]
# Employee types that can have a doctor profile (take appointments). Non MD covers social
# workers, dietitians, respiratory therapists, physiotherapists and similar consultants.
CLINICIAN_TYPES = ("Doctor", "Non MD")


# Masters that all facilities use together (E2-4 rule 18). With several facilities changing them needs the group right; who only works
# at one facility can still read them. Some of these pages also hold rooms or theatres of one facility (split in E5).
GROUP_MENUS = {"settings", "departments", "encounter_types", "dental_master", "vital_params", "vital_categories", "vital_templates",
               "form_templates", "order_sets", "chief_complaints", "icd10", "code_sets", "drug_generics", "drug_doses", "drug_items",
               "mar_times", "drug_interactions", "inv_setup", "services", "price_lists", "payer_contracts", "ot_tariff", "cssd_setup",
               "bb_master", "diag_setup", "vendors", "ivf_packages", "ivf_consent_forms", "privacy_notice", "privacy_retention",
               "gl_accounts", "dr_backup", "jobs", "hl7", "audit_trail", "facilities"}


def group_editor():
    """May this user change what all facilities share? Always with one facility; else administrators and logins with the mark."""
    user = g.get("user")
    return not g.get("several_facilities") or (user is not None and (user["role"] == "admin" or bool(user["group_editor"])))


def user_privileges(user):
    """Set of (menu, action) the user holds. Cached per request."""
    if user is None:
        return set()
    if user["role"] == "admin":
        return set(ALL_PRIVILEGES)
    cache = g.setdefault("_privs", {})
    if user["id"] not in cache:
        from .db import get_db
        rows = get_db().execute("SELECT menu, action FROM user_privileges WHERE user_id = ?", (user["id"],))
        cache[user["id"]] = {(r["menu"], r["action"]) for r in rows} & ALL_PRIVILEGES
        if g.get("several_facilities") and not user["group_editor"]:
            cache[user["id"]] = {(m, a) for m, a in cache[user["id"]] if m not in GROUP_MENUS or a in ("view", "print")}
    return cache[user["id"]]


def can(menu, action="view"):
    """`menu` may be a tuple: any one of those menus will do (lookups shared by several menus)."""
    privs = user_privileges(g.get("user"))
    if isinstance(menu, tuple):
        return any((m, action) in privs for m in menu)
    return (menu, action) in privs


def require(menu, action):
    if not can(menu, action):
        abort(403)


def requires(menu, action):
    """View decorator: signed in and holding the privilege."""
    def decorator(view):
        @functools.wraps(view)
        def wrapped(**kwargs):
            if g.user is None:
                return signed_out_response()
            require(menu, action)
            return view(**kwargs)
        return wrapped
    return decorator


def status_action(status):
    """Privilege needed to move an appointment to `status`."""
    return {"Completed": "consult", "Cancelled": "cancel"}.get(status, "edit")


def can_set_status(status):
    return can("appointments", status_action(status))


def user_modules(user):
    privs = user_privileges(user)
    return [mk for mk, m in MODULES.items() if any((i["key"], "view") in privs for i in m["menu"])]


def has_module(module):
    return module in user_modules(g.get("user"))


def menu_for(ep):
    """The menu an endpoint belongs to (by endpoint, then by blueprint), or None."""
    ep = ep or ""
    bp = ep.rsplit(".", 1)[0] if "." in ep else ""
    for key, item in MENUS.items():
        if ep in item.get("endpoints", []):
            return key
    for key, item in MENUS.items():
        if bp in item.get("blueprints", []):
            return key
    return None


def current_menu():
    return menu_for(request.endpoint)


def current_module():
    menu = current_menu()
    return MENUS[menu]["module"] if menu else None


def menu_item_active(item):
    return current_menu() == item["key"]


PUBLIC_ENDPOINTS = {"auth.login", "static", "auth.mfa", "i18n.set_language", "bbeq.fill",
                    # patient portal (P-1 … P-6): its own sign-in; every page checks the portal session itself
                    "portal.login", "portal.activate", "portal.logout", "portal.home", "portal.appointments", "portal.book",
                    "portal.cancel", "portal.results", "portal.medications", "portal.bills", "portal.pay", "portal.profile",
                    "portal.switch", "portalx.discharge", "portalx.survey", "portalx.questionnaires", "portalpd.diary",
                    "icub.feed"}  # ICU monitor feed: a device key, never a sign-in (I3)  # auth.mfa checks pending sign-in; bbeq.fill checks token


# Lookups (JSON) of one menu that another menu's pages use too; each view checks the menus itself
# (@requires with a tuple). Verbal orders by nurses use the EMR's service, drug and allergy lookups.
ORDER_LOOKUP_MENUS = ("emr_patients", "nursing_verbal")
# The service and drug pickers only (no patient data): also the order set master. Never the allergy check.
PICKER_MENUS = ORDER_LOOKUP_MENUS + ("order_sets",)
SHARED_ENDPOINTS = {"orders.services_json", "drugsearch.search", "drugsearch.generic_doses", "allergies.check",
                    "dlab.print_order", "otdoc.view", "otdoc.print_estimate", "otdoc.print_consent",
                    "bbreqdoc.view", "bbreqdoc.label", "bbreqdoc.cancel",  # blood request: EMR or blood bank
                    "micro.antibiogram", "micro.alerts",  # microbiology or infection control
                    "rehab.approvals",
                    "dialysis.today", "dialysis.arrive",  # dialysis or front office (encounters)
                    "dialysis.approvals",  # dialysis, billing or pre-authorisation
                    "contracts.desk"}  # insurance approvals desk: billing or pre-authorisation  # rehabilitation sessions approved by the insurer: billing or pre-authorisation

# Pages for any signed-in user (no menu): own account, sign out, the home dashboard.
SIGNED_IN_ENDPOINTS = {"sites.switch", "auth.account", "auth.logout", "auth.tab_check", "dashboard.index", "auth.mfa_setup", "auth.mfa_disable",
                       "auth.keepalive", "incidents.report", "incidents.mine", "gov.breach_report",  # every staff member reports incidents
                       "hr.my_leave", "hr.my_team", "hrrec.my_interviews", "hratt.my", "hratt.team", "hratt.overtime", "m.home",
                       "hrpay.my_payslips", "hrperf.my_hr", "hrexit.resign",
                       "helpdesk.new", "helpdesk.mine",
                       "fo.break_glass"}  # every staff member raises Biomedical / IT tickets (BIT-4)  # own leave; line managers decide their team's (HR1)

# Endpoints outside every menu that check permission on the record itself; the value says where. An endpoint that
# is in none of these sets and in no menu is refused (403) – add it to a menu or classify it here, with its check.
SELF_CHECKED_ENDPOINTS = {
    "consentver.index": "ot_tariff view (surgery) or ivf_consent_forms view (IVF); saving: the menu's edit at every chosen location",
    "m.nurse": "nursing_mar view (@requires): staff mobile – my patients and doses due",
    "m.nurse_patient": "nursing_mar view (@requires): staff mobile – a patient's doses due (recorded through mar.record)",
    "m.doctor": "emr_patients view (@requires): staff mobile – my patient list",
    "m.doctor_patient": "emr_patients view (@requires): staff mobile – a patient's results, medicines and notes",
    "fo.referral_letter": "appointments view or emr_patients view, and frontdesk.may_open(patient)",
    "helpdesk.view": "helpdesk.may_see(ticket): the requester, or the team's menu view",
    "helpdesk.comment": "helpdesk.may_see(ticket); internal notes only with the team's edit",
    "helpdesk.cancel": "the requester (before work starts) or the team's edit",
    "helpdesk.confirm": "the requester confirms the fix or reopens within 7 days",
    "helpdesk.assign": "helpdesk.may_work(ticket): the team's menu edit",
    "helpdesk.status_change": "helpdesk.may_work(ticket): the team's menu edit",
    "helpdesk.attachment": "helpdesk.may_see(ticket)",
    "hrperf.letter": "hr_perf.letter: an issued letter of your own, or hr_perf view",
    "infection.isolate": "infection.may_isolate(): infection_control isolate, emr_patients consult or nursing_triage create",
    "dietmeal.meals": "dietary.requester_role(): emr_patients consult (doctor) or nursing_triage create (nurse)",
    "dietmeal.nurse_diet": "nursing_triage create (the nurse writes a doctor's diet order; the dietitian accepts it)",
    "infection.end_isolation": "infection.may_isolate(): infection_control isolate, emr_patients consult or nursing_triage create",
    "critical.escalate": "supervisor(): critical-value supervise action",
    "diag.file": "send_file → may_see(result): section staff, doctors once authorised",
    "invapi.items": "an inventory menu, pharmacy OP / IP or nursing indent view",
    "ivfconsent.prepare_cycle": "@requires('ivf_cycles', 'edit')",
    "ivfconsent.prepare_donor": "@requires('ivf_donors', 'edit')",
    "ivfconsent.print_consent": "_scope_require(consent, 'print'): ivf_cycles or ivf_donors by the consent's owner",
    "ivfconsent.scan": "_scope_require(consent, 'view')",
    "ivfconsent.sign": "_scope_require(consent, 'edit')",
    "ivfconsent.withdraw": "_scope_require(consent, 'edit')",
    "lab.sample_label": "@requires('lab_collection', 'print')",
    "notes.correct": "get_note → can_view_notes; can_correct (author, editable visit, can fill)",
    "notes.delete": "get_note → can_view_notes; can_delete (nursing_notes delete / emr_patients consult)",
    "notes.fill": "can_fill(template type) on the visit",
    "notes.verify": "get_note → can_view_notes; can_verify (verify action of the note's menu)",
    "notes.view": "get_note → can_view_notes",
}


def enforce_menu_access():
    """before_request hook. Fail closed: every endpoint except PUBLIC_ENDPOINTS needs a signed-in user; then it must
    be a shared lookup, a signed-in page or a self-checked view (they check permission themselves), or belong to a
    menu whose view privilege the user has (actions are checked by @requires). Anything else gets 403."""
    if request.endpoint is None or request.endpoint in PUBLIC_ENDPOINTS:
        return None  # unknown URLs fall through to the 404 page
    if g.get("user") is None:
        return signed_out_response()
    ep = request.endpoint
    if ep in SHARED_ENDPOINTS or ep in SIGNED_IN_ENDPOINTS or ep in SELF_CHECKED_ENDPOINTS:
        return None  # shared lookups and self-checked views check permission themselves
    menu = menu_for(ep)
    if menu is None:
        abort(403)  # fail closed: an endpoint nobody classified is not reachable
    if not can(menu, "view"):
        abort(403)
    return None


def register(app):
    app.before_request(enforce_menu_access)

    @app.context_processor
    def inject():
        return {
            "MODULES": MODULES,
            "ACTIONS": ACTIONS,
            "my_modules": user_modules(g.get("user")),
            "cur_module": current_module(),
            "has_module": has_module,
            "menu_item_active": menu_item_active,
            "can": can,
            "can_set_status": can_set_status,
        }
