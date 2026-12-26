# Ḥayāh — Database

<!-- doc-map:start -->
> **Document map** – the same block is at the top of every project document (change it with
> `scripts/sync_doc_map.py`). Start each session with `handoff.md` (newest section last), then `CLAUDE.md`.
>
> | Document | Holds | Update it when |
> |---|---|---|
> | [handoff.md](handoff.md) | Session handover: current state (§02), next step (§06), one dated section per session | At the end of every part / session |
> | [CLAUDE.md](CLAUDE.md) | Project guide: what is built, conventions, gotchas, standing user instructions, next work for OpenCode | A module, rule, convention or instruction changes |
> | [AGENTS.md](AGENTS.md) | Rules for every coding agent and the review checklist | A working rule changes |
> | [GEMINI.md](GEMINI.md) | Start page for Antigravity / Gemini agents | Pointers or rules for other agents change |
> | [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | Plan of every phase with numbered rules, and the decisions taken | Before building (the plan) and after (built note, decisions) |
> | [vision.md](vision.md) | Target module catalogue (Saudi-aligned) with the % built per module | A module's status changes |
> | [README.md](README.md) | Overview, module table, install / run / backup / production checklist | Modules or setup change |
> | [ARCHITECTURE.md](ARCHITECTURE.md) | Stack, layers, module files, flows, security, deployment | A module file, layer, flow or security pattern is added |
> | [DATABASE.md](DATABASE.md) | Data model: every table and column, ownership, privacy | The schema changes (keep the table count) |
> | [API.md](API.md) | Every route (catalogue §15), sign-in / privileges, JSON and error conventions | A route is added, changed or removed |
> | [DESIGN.md](DESIGN.md) | UI tokens, components, states and UX rules | A UI pattern or rule changes |
> | [TESTING.md](TESTING.md) | Test strategy, test count, how and when to run the suites | Tests are added (count) or test rules change |
> | [Daily Update.md](Daily%20Development/Daily%20Update.md) | Daily log, one heading per day | Every working day / push |
>
> **After a change, update in this order:** code + tests → `API.md` / `DATABASE.md` → `CLAUDE.md` (and `AGENTS.md` / `GEMINI.md` for rules) → `IMPLEMENTATION_PLAN.md` / `vision.md` → `README.md` / `ARCHITECTURE.md` if the shape changed → `TESTING.md` count → `handoff.md` section → `Daily Update.md`.
<!-- doc-map:end -->

The complete data model of Ḥayāh. Product scope comes from `CLAUDE.md`; layering, security and
operations come from `ARCHITECTURE.md`. The data dictionary in §13 is generated from a freshly initialised
database (`init_db`), so it matches `hms/schema.sql`, `EXTRA_COLUMNS` in `hms/db.py` and the registration
fields of `hms/fields.py` exactly. Regenerate it whenever the schema changes.

---

## 1. Technology

| Item | Choice |
|---|---|
| Engine | SQLite 3, one file `instance/hms.sqlite` |
| Journal | WAL (`PRAGMA journal_mode = WAL`, set by `migrate()`, stored in the file) |
| Integrity | `PRAGMA foreign_keys = ON` on every connection |
| Concurrency | 10-second busy timeout; one connection per request; one commit per request |
| Access | Python `sqlite3`, hand-written parameterised SQL, rows as `sqlite3.Row` |
| Size today | 548 tables, 41 domains |
| Growth path | PostgreSQL, decided 23 Dec 2026 for the multi-facility target (`ARCHITECTURE.md` §14.3, phase 57d; adapter, SQL port, schema and connection built; real use after the steps in `README.md`, *Moving to PostgreSQL*). Facility ownership is added after the port; types map TEXT → text / timestamp, REAL → numeric(12,2), INTEGER flags → boolean |

---

## 2. Modelling conventions

These rules apply to every table. A new table that breaks one needs a reason written here.

| Topic | Rule |
|---|---|
| Names | Plural snake_case tables (`service_orders`), singular columns; foreign keys `<entity>_id`; flags as adjectives (`active`, `deleted`) |
| Keys | `id INTEGER PRIMARY KEY AUTOINCREMENT` on every table (never reused, so audit references stay valid) |
| Business numbers | Human document numbers are separate unique TEXT columns: `mrn`, `encounter_no`, `bill_no`, `order_no`, `sample_no`, `pr_no`, `po_no`, `grn_no`, … generated from a prefix + year + sequence |
| Dates and times | ISO-8601 TEXT: `YYYY-MM-DD` and `YYYY-MM-DD HH:MM:SS`. Every stored time is local hospital time (`datetime('now','localtime')` or the app's `now()`), so date filters are string comparisons. The last UTC defaults (`users` / `patients` / `appointments.created_at`, `audit_log.at`, `login_attempts.at`, `patient_photos.created_at`, plus `patients.updated_at` and `deleted_at`) were switched by `migrate()` (`_localise_timestamps`, 09 Dec 2026), converting their old values once |
| Money | REAL rounded to 2 decimals at every write; totals recomputed from lines inside the same transaction. (PostgreSQL target: `numeric(12,2)`) |
| Quantities | REAL (fractional units allowed for liquids / weights) |
| Booleans | INTEGER 0 / 1 with `DEFAULT 0` or `1` |
| Status | TEXT with a `CHECK (status IN (...))` list where the set is closed; transitions enforced in the owning engine |
| Who / when | Each lifecycle step has its own pair: `created_by/created_at`, `approved_by/approved_at`, `arrived_by/arrived_at`, … (FK to `users`) |
| Snapshots | Clinical and financial rows copy names, codes, prices, tax detail (`tax_detail` JSON) and template structure when saved; masters can change without rewriting history |
| Soft delete | Records entered in error: `deleted`, `deleted_at`, `deleted_by` (via `recycle.py`); restorable. Masters: `active` flag, never deleted |
| Ledgers | Changes of quantity or money are rows (`stock_moves`, `payments`, `bed_stays`), never overwrites; balances such as `stock_batches.qty` and `bills.paid` are kept in step in the same transaction |
| JSON | Only for document-like content that is read and written whole: template layouts, note values, tax detail. Never for data that is filtered or joined |

---

## 3. Domains and ownership

Each table belongs to one module, which is the only code that writes it directly; other modules call the
owner's engine functions (`ARCHITECTURE.md` §3.3).

| Domain | Tables | Owner (code) | Menus that read / write |
|---|---|---|---|
| Identity, access, audit | users (+ mfa_secret, mfa_enabled_at, mfa_last_step, language `en` / `ar` – phase 55), user_privileges, audit_log (+ ip, detail, prev_hash, hash: HMAC-SHA256 chain keyed from SECRET_KEY; triggers `audit_log_no_update` / `audit_log_no_delete` refuse changes; `action = 'view'` rows for record pages), login_attempts, mfa_recovery_codes (user, hashed one-time recovery code, used_at), compliance_settings (+ idle_minutes, mfa_policy Off / Administrators / Everyone, audit_key_fp) | `auth.py`, `users.py`, `db.audit`, `security.py` | User Management, Account |
| Organisation and settings | departments, clinics, doctors, encounter_types, doctor_fees, field_settings, lookups | `master.py`, `doctors.py`, `encounter_types.py`, `settings.py` | Master, Personnel |
| Dental | dental_diagnoses, dental_treatments, dental_entries, perio_exams, perio_teeth, dental_images, dental_lab_rates, dental_lab_orders, dental_lab_assignments, dental_lab_tryins, dental_lab_events | `dental.py`, `dental_lab.py` | EMR, Master, Service Management |
| IVF | ivf_couples, ivf_cycles, ivf_scans, ivf_embryos, ivf_packages, ivf_package_items, ivf_charges, ivf_donors, ivf_donor_tests, ivf_donor_samples, ivf_consent_templates, ivf_consents, ivf_sperm_samples, ivf_inseminations, ivf_room_bookings | `ivf.py`, `ivf_cycles.py`, `ivf_billing.py`, `ivf_donors.py`, `ivf_consents.py`, `ivf_lab.py` | IVF Management |
| Obstetrics (ANC) | ob_pregnancies (one episode per pregnancy: LMP / EDD, gravida / para / abortus / living, notes, status Active / Closed, close reason / at / by), ob_anc_visits (visit date, gestational age weeks / days derived from LMP when omitted, weight, BP, fundal height, fetal heart, complaints, plan, next visit, recorded / updated by / at); M2: ob_risk_assessments (ticked risk factors JSON, other, note; latest counts), ob_anc_tests (antenatal test schedule: name, mapped service, from / to week, active), ob_investigations (pregnancy × test × service order, gestational week); M3-1: ob_labours (labour episode per pregnancy: status, onset, membranes, admission / ER visit), ob_partograph_entries (Labour Care Guide observations); M3-2: ob_deliveries (one per labour), ob_babies (per baby: APGAR, outcome, stillbirth type, neonatal death, baby's patient record); M3-3: ob_pregnancies.outcome / outcome_date / end_gest_weeks / management, ob_mtp_requests (MTP committee workflow); M4: ob_postnatal_visits (mother, per delivery), ob_newborn_checks (per baby); ob_rooming_in (baby × mother's admission: the cradle shown with her bed, active computed); nb_referrals (newborn referral visit, dependent policy, insurance account) | `obstetrics.py`, `labour.py` | Antenatal Care (`anc`), Labour & Delivery (`labour`) |
| Neonatal ICU | nicu_episodes (clinical episode on the baby's ADT admission: reason, birth gestation / weight, status Active / Discharged / Transferred / Died), nicu_obs (flowsheet: vitals, glucose, respiratory support, feeds, fluids, urine, bilirubin, phototherapy), nicu_growth (weight / length / head), nicu_screens (ROP, cranial ultrasound, hearing results) | `nicu.py` | NICU (`nicu`) |
| Adult ICU | icu_episodes (clinical episode on the ADT admission: source, reason, weight, outcome), icu_obs (flowsheet: vitals, GCS, RASS, CPOT, ventilation, ABG, vasopressor, glucose, in / out), icu_devices (invasive devices, insertion / removal), icu_apache (APACHE II inputs, one per episode), icu_sofa (daily SOFA inputs) | `icu.py` | ICU (`icu`) |
| Clinical pharmacy | pharm_interventions (pharmacist intervention on a medicine order: type, recommendation, prescriber response); pom_items (patient's own medicines: doctor's decision, pharmacist check, storage, disposal); cd_wastage, cd_counts (controlled drugs; the register is read from `stock_moves`); cmp_orders (IV admixture / TPN compounding); pca_orders + pca_obs (PCA order and nursing monitoring), amr_reviews (stewardship approval / 72-hour review), adr_reports (Saudi Vigilance); `drug_generics.restricted_amr`, `medications.amr_status`; `drug_generics.controlled`, `bill_items.cd_witness_id`, `med_administrations.double_check_by`; `medications.verify_status` / `verified_by` / `verified_at` / `verify_note` / `supply`, `drug_generics.high_alert` / `lasa`, `med_administrations.unverified_reason`, `compliance_settings.require_rx_verification` | `clinpharm.py`, `pom.py` | Medication Verification (`pharmacy_verify`), Patient List (`emr_patients`) |
| Histopathology & cytology | path_cases (case per billed Histopathology / Cytology order), path_specimens (parts), path_blocks, path_slides, path_frozen, path_addenda, path_loans; the signed-out report is the order's `diag_results` | `pathology.py` | Histopathology & Cytology (`histopathology`) |
| Microbiology | micro_organisms, micro_antibiotics (editable lists), micro_cases (case per billed Microbiology order), micro_isolates (organism, significance, alert markers), micro_ast (S / I / R per antibiotic, reported flag); reports go to the order's `diag_results` | `microbiology.py` | Microbiology (`microbiology`) |
| Mortuary | mort_deaths (one per patient: time, place, source, cause-of-death certificate, manner, medico-legal / police hold, autopsy), mort_corrections, mort_slots (fridge compartments), mort_bodies (tag, slot, identification, release) | `mortuary.py` | Deaths & Mortuary (`mortuary`) |
| Medical records | mr_coding (coder's abstract per visit), mr_queries (coder → doctor), mr_roi_requests (release of information); chart deficiencies are computed | `medrecords.py` | Medical Records (`medical_records`) |
| Rehabilitation | rehab_rooms, rehab_referrals, rehab_lines (service × units × sessions → service order; insurer approval: approved sessions / amount / number, cash order for the rest), rehab_assessments, rehab_goals, rehab_appointments, rehab_sessions, rehab_session_lines | `rehab.py` | Rehabilitation (`rehab`) |
| Payer contracts & approvals | payer_contracts, payer_contract_rules (service / sub-category / category / all medicines / inpatient admission, amount threshold, OP / IP / ER, Approval required / Not covered), insurance_preauth_items (per-item request and decision); columns `service_orders.approval_status / preauth_id / approval_no`, `medications.approval_status / approval_no`, `patient_insurance.eligibility_*`, `encounters.eligibility_override`, `admissions.preauth_id` | `contracts.py` | Payer Contracts (`payer_contracts`), approvals desk (billing / pre-auth) |
| Patients | patients (+ merged_into_id, merged_at, merged_by, merge_reason), patient_documents (Saudi National ID / Iqama / Border Number / GCC ID numbers stored normalised, unique across patients by `identity.check_documents`; no index, old data may hold duplicates), patient_insurance, patient_photos, patient_merges (keep_id, dup_id, keep_mrn, dup_mrn, reason, moved JSON of row ids per table.column, merged_at / by) | `patients.py`, `fields.py`, `merge.py` | Front Office |
| Operation theatre | ot_tariff (one row: assistant / multiple / bilateral / emergency / ASA III+ %, recovery rate, room_applies, emergency_applies), ot_theatres (theatre_type, first_hour_rate, extra_30_rate), ot_anaesthesia_types (basis Fixed / Percent, value), ot_requests (request_no SRQ…, patient, encounter, surgeon, assistant, urgency, planned date / minutes, diagnosis, planned anaesthesia, theatre, room category, blood / implants / equipment, status Requested → PAC done → Scheduled → In OT → Recovery → Completed / Postponed / Cancelled, estimate_total, estimate_json = lines + tariff values used), ot_request_procedures (service, code / name copied, side, is_primary), ot_requests.asa; ot_pac (pre-anaesthesia check-ups, history kept: anaesthetist, decision Fit / Fit with high risk / Deferred / Unfit + reason, ASA 1–6 + E, comorbidities, history, current medicines, airway (Mallampati, mouth opening, neck, dentition), vitals, investigations, planned anaesthesia, NPO, premedication), ot_consent_templates (kind surgery / anaesthesia / blood, title, body with placeholders, body_ar (Arabic text, same placeholders), version), ot_consents (request, kind, text copied (+ body_ar), status Pending / Signed / Withdrawn, signer + relation, witness, doctor, signed_on, withdraw reason); ot_anaesthesia_types.consent_needed; booking on ot_requests (theatre_id, scheduled_start / end, anaesthetist_id, scrub_nurse, team_note, schedule_override, scheduled_by / at, postpone_reason); ot_preop (one per request: the eight ward checks, vitals, note, checked_by / at, sent_at / by); ot_cases (one per request: sign_in / time_out / sign_out JSON + by, in_room_at, incision_at, surgery_end_at, out_of_room_at, anaesthesia given + airway, agents, start / end, fluids, blood, blood loss, urine; operation note findings, details, complications, implants, specimens, drains; recovery in / out, destination), ot_case_procedures (procedures done: service, code / name, side), ot_case_vitals (phase Intra-op / Recovery, at, BP, pulse, SpO2, EtCO2, pain, Aldrete, note); ot_charges (one per request: bill, total, computed_total, lines JSON with bill_item_id, tariff snapshot, adjust_reason, posted_at / by), ot_charge_items (implants / consumables issued: bill_item_id, item, store, qty, note); ot_implant_uses (59c-3 implant register: request, case, patient, item, description, GTIN, lot, serial, expiry, SFDA MDNR, qty, site, raw UDI, loaner, charge line, removed_at / reason); services.surgery_grade / surgery_minutes, ip_bed_categories.surgery_pct | `ot.py`, `ot_tariff.py` | Operation Theatre, EMR, Master |
| Emergency | er_code_blue (encounter_id, location, called_at, ended_at, outcome, team_leader, team, notes); (encounters with encounter_type 'ER': er_bay, er_arrival_mode, er_trauma, er_mlc, er_mlc_no, er_mlc_note, er_disposition / _note / _at / _by; admission_requests.acknowledged_at / _by; bills.transferred_to_bill_id; bill_items.from_bill_id, er_encounter_id; patients.unidentified, estimated_age) | `er.py` | Emergency |
| Appointments and encounters | appointments, encounters, encounter_complaints, encounter_diagnoses | `appointments.py`, `encounters.py`, `emr.py` | Front Office, EMR |
| Practitioner licences | practitioner_licences (user_id, authority SCFHS / MOH / Other, licence_no normalised, classification, specialty, valid_from, valid_to, verified_by / at, active 0 = removed; a renewal is a new row), compliance_settings (one row: require_doctor_licence, licence_warn_days, require_cssd_licence – 59d) | `identity.py` | Personnel |
| Billing | bills, bill_items, payments, price_lists, price_list_items, price_list_packages, price_list_surgery_packages, price_list_consultations (list × encounter type → consultation fee), price_list_beds (list × bed category → daily bed charge), payment_links, einvoice_submissions; einvoice_settings (one row: enabled, seller name EN / AR, VAT number, CR, national address, vat_rate), einvoices (bill_id, doc_type 388 invoice / 381 credit note, kind Simplified / Standard, portion Patient / Insurer for split invoicing, number TIN… / CRN…, uuid, icv unique counter, pih, hash, xml, qr TLV base64, totals JSON, buyer JSON, reason, ref_einvoice_id, issued_at / by; triggers `einvoices_no_update` / `_no_delete`; no patient_id column – buyer copied as JSON) | `billing.py`, `einvoice.py`, `price_lists.py` | Billing, IP Billing, Pharmacy, Master |
| Insurance & Claims | insurance_eligibilities, insurance_preauths, insurance_claims, insurance_claim_bills, insurance_remittances, insurance_remittance_lines, nphies_settings, nphies_payers, nphies_messages | `insurance.py`, `nphies.py` | Insurance & Claims, Master (NPHIES) |
| Clinical record | medications, clinical_reports, vitals, vital_values, assessments, assessment_answers, clinical_notes, nursing_intake, ews_alerts, patient_allergies, allergy_reactions, allergy_overrides, prescribing_overrides | `emr.py`, `nursing.py`, `clinical_notes.py`, `allergies.py`, `interactions.py`, `ews.py` | EMR, Nursing, Front Office (intake read), Pharmacy (read) |
| Clinical masters | vital_*, form_templates, form_headings, order_sets, order_set_lines, chief_complaints, icd10_codes (+ code_system ICD-10 / ICD-10-AM, unique per system and code; rebuilt from unique code), code_catalogue (system SBS / SFDA / LOINC, code, display, active; unique per system), drug_interactions; codes on masters: services.sbs_code, drug_items.sfda_code, lab_parameters.loinc_code; encounter_diagnoses.code_system copied at save | `vitals_master.py`, `form_templates.py`, `order_sets.py`, `clinical_master.py`, `interactions.py` | Master, EMR (order sets) |
| Services and orders | service_categories, service_subcategories, services, service_orders | `services.py`, `orders.py` | Master, EMR, Billing |
| Diagnostics | lab_parameters, diag_resources, diag_settings, lab_samples, lab_sample_tests, diag_results, diag_result_values, diag_result_auth, diag_result_files, critical_alerts | `diagnostics.py`, `lab.py`, `imaging.py`, `critical.py` | Service Management, EMR (results, critical) |
| Drugs and items | drug_generics, drug_doses, drug_items | `drugs.py`, `inv_master.py` | Master |
| Inventory and purchasing | inv_stores (+ is_blood_bank, is_cssd), tax_*, vendor*, purchase / rfq / po / grn / return / invoice / payment tables, stock_*, store_request*, dispense_batches | `inventory.py` (engine), `purchase.py`, `receiving.py`, `payables.py`, `stock.py`, `vendors.py` | Purchase & Inventory, Pharmacy |
| Blood bank | bb_isbt_products, bb_questions, bb_bag_types, bb_donors, bb_donations, bb_donor_blocks, bb_questionnaire_links, bb_questionnaires, bb_questionnaire_answers, bb_physical_exams, bb_settings, bb_collections, bb_units, bb_tti_tests, bb_donation_tests, bb_manual_releases, bb_requests, bb_request_items, bb_patient_samples, bb_crossmatches, bb_issues, bb_transfusion_vitals, bb_reactions, bb_bedside_logs | `blood_bank/` | Blood Bank, Master |
| CSSD | cssd_sets, cssd_set_items, cssd_copies, cssd_packaging, cssd_machines, cssd_locations, cssd_service_sets, cssd_washes, cssd_loads, cssd_packs, cssd_events, cssd_set_versions, cssd_receipts, cssd_receipt_lines, cssd_inspections, cssd_inspection_lines, cssd_checklist_items, cssd_qc_tests, cssd_repairs, cssd_bins, cssd_requests, cssd_request_lines, cssd_loaners, cssd_nonconformances, cssd_recalls, cssd_recall_notices, cssd_par_levels | `cssd/` | CSSD, Master |
| Ambulance & Fleet | amb_vehicles, amb_checklist_items, amb_checks, amb_check_lines, amb_requests, amb_trips, amb_staff, amb_crew_shifts, amb_crew_members, amb_trip_crew, amb_transfer_records, amb_transfer_vitals, amb_transfer_medicines, amb_transfer_events, amb_maint_plans, amb_work_orders, amb_fuel_log, amb_accidents, amb_disinfections | `ambulance.py` | Ambulance & Fleet |
| Home Healthcare | hc_enrolments, hc_care_plans, hc_visits, hc_deliveries | `homecare.py` | Home Healthcare |
| Telemedicine | tm_sessions, tm_link_messages, tm_monitor_readings; nafath_requests (`nafath.py`), rsd_events (`pharmacy.py`) | `telemedicine.py` | Telemedicine |
| Quality, safety, privacy & operations | incidents, incident_actions, patient_isolations, hai_cases, privacy_notices, privacy_purposes, patient_privacy_consents, retention_rules, retention_runs, dr_bundles, dr_copies, scheduled_jobs, job_runs, job_worker, hl7_messages | `incidents.py`, `infection.py`, `privacy.py`, `retention.py`, `dr.py`, `offsite.py`, `jobs.py`, `hl7.py` | Quality & Safety, Privacy, User Management / IT |
| Inpatients | ip_* bed master, admission_requests, admission_request_orders, admissions, bed_stays, bed_cleaning, discharge_summaries, transfer_requests | `ipd/` | ADT, Bed Master, Nursing (IP), EMR (IP), IP Billing |
| IP nursing | nurse_assignments, nursing_shift_notes, nursing_handovers, med_frequency_times, med_administrations, mar_scan_logs, io_entries, verbal_orders, patient_indents, patient_indent_lines | `nursing_shift.py`, `mar.py`, `intake_output.py`, `verbal_orders.py`, `indents.py` | Nursing (My Patients, Patient Assignment, Shift Handover, MAR, Intake / Output, Verbal Orders, Patient Indent); EMR (Verbal Orders); Master (Dose Times) |

---

## 4. Entity–relationship diagrams

Attributes are in §13; the diagrams show keys and cardinality only. `||--o{` = one to zero-or-many.

### 4.1 Patient, visit, orders and billing

```mermaid
erDiagram
    patients ||--o{ patient_documents : "identified by"
    patients ||--o{ patient_insurance : "covered by"
    patients ||--o{ appointments : books
    doctors  ||--o{ appointments : "is booked for"
    appointments |o--o| encounters : "checks in as"
    patients ||--o{ encounters : has
    doctors  ||--o{ encounters : sees
    patient_insurance |o--o{ encounters : "pays for"
    encounters ||--o{ encounter_complaints : records
    encounters ||--o{ encounter_diagnoses : records
    icd10_codes |o--o{ encounter_diagnoses : "coded as"
    encounters ||--o{ service_orders : orders
    services   ||--o{ service_orders : "ordered as"
    encounters ||--o{ medications : prescribes
    drug_generics |o--o{ medications : "generic of"
    drug_items |o--o{ medications : "brand of"
    encounters ||--o{ bills : "billed on"
    patients   ||--o{ bills : owes
    bills ||--o{ bill_items : contains
    bills ||--o{ payments : "settled by"
    service_orders |o--o{ bill_items : "charged as"
    medications |o--o{ bill_items : "dispensed as"
    drug_items |o--o{ bill_items : "sold as"
```

### 4.2 Clinical record and decision support

```mermaid
erDiagram
    encounters ||--o{ vitals : "measured in"
    vitals ||--o{ vital_values : holds
    vital_params ||--o{ vital_values : "value of"
    vital_categories ||--o{ vital_category_params : lists
    encounters ||--o{ assessments : scores
    vital_templates |o--o{ assessments : "copied from"
    assessments ||--o{ assessment_answers : holds
    encounters ||--o{ clinical_notes : documents
    form_templates |o--o{ clinical_notes : "copied from"
    form_templates ||--o{ form_headings : has
    patients ||--o{ patient_allergies : has
    patient_allergies ||--o{ allergy_reactions : causes
    patient_allergies ||--o{ allergy_overrides : "overridden by"
    medications ||--o{ prescribing_overrides : "justified by"
    drug_generics ||--o{ drug_doses : "dosed as"
    drug_doses ||--o{ drug_items : "sold as"
```

### 4.3 Diagnostics

```mermaid
erDiagram
    service_orders }o--o| lab_samples : "collected in"
    lab_samples ||--o{ lab_sample_tests : carried
    lab_samples |o--o{ lab_samples : "recollected as"
    service_orders ||--o| diag_results : "resulted by"
    diag_results ||--o{ diag_result_values : holds
    lab_parameters ||--o{ diag_result_values : "value of"
    diag_results ||--o{ diag_result_auth : "authorised by"
    diag_results ||--o{ diag_result_files : attaches
    diag_results ||--o| critical_alerts : raises
    diag_resources |o--o{ service_orders : "performed in"
```

### 4.4 Inpatients

```mermaid
erDiagram
    ip_buildings ||--o{ ip_floors : has
    ip_floors ||--o{ ip_stations : has
    ip_stations ||--o{ ip_wards : "has units"
    ip_stations ||--o{ ip_rooms : "has rooms"
    ip_wards |o--o{ ip_beds : contains
    ip_rooms |o--o{ ip_beds : contains
    ip_bed_categories ||--o{ ip_beds : prices
    encounters ||--o{ admission_requests : "requests from"
    admission_requests ||--o{ admission_request_orders : "orders with"
    admission_requests |o--o| admissions : "fulfilled by"
    encounters ||--|| admissions : "IP encounter of"
    admissions ||--|| bills : "running account"
    admissions ||--o{ bed_stays : occupies
    ip_beds ||--o{ bed_stays : "occupied by"
```

### 4.5 Purchasing and stock

```mermaid
erDiagram
    purchase_requests ||--o{ pr_lines : has
    purchase_requests |o--o{ rfqs : "quoted by"
    rfqs ||--o{ rfq_lines : has
    rfqs ||--o{ rfq_vendors : invites
    rfq_lines ||--o{ rfq_quotes : receives
    vendors ||--o{ purchase_orders : supplies
    purchase_orders ||--o{ po_lines : has
    purchase_orders ||--o{ grns : "received by"
    grns ||--o{ grn_lines : has
    grn_lines |o--|| stock_batches : creates
    inv_stores ||--o{ stock_batches : holds
    drug_items ||--o{ stock_batches : "stocked as"
    stock_batches ||--o{ stock_moves : "moved by"
    grns ||--o{ purchase_returns : "returned from"
    vendors ||--o{ supplier_invoices : bills
    supplier_invoices |o--o{ grns : matches
    supplier_invoices |o--o{ stock_moves : "bills consignment use"
    supplier_invoices ||--o{ supplier_payments : "paid by"
    inv_stores |o--o{ inv_stores : "main store of"
    store_requests ||--o{ store_request_lines : has
    store_requests |o--o{ stock_transfers : "issued by"
    bill_items ||--o{ dispense_batches : "taken from"
    stock_batches ||--o{ dispense_batches : supplies
```

---

## 5. How the model supports the user journeys

| Journey | Rows written (in one transaction per step) |
|---|---|
| Book → register → check in | `appointments` (may hold only name + mobile) → `patients` (+ documents, insurance) → `encounters` (token) + `bills` (consultation) + `bill_items` |
| Doctor consultation | `encounter_complaints`, `clinical_notes`, `encounter_diagnoses`, `service_orders`, `medications` (+ overrides), `encounters.emr_completed_*` |
| Front-office billing | `bills` + `bill_items` from unbilled `service_orders`; `payments`; cancel sets status + reason and is blocked while `service_orders.work_status` shows work |
| Lab | `lab_samples` + `service_orders.sample_id` → accept / reject (`lab_sample_tests` keeps history) → `diag_results` + values → `diag_result_auth` per level → `critical_alerts` when flagged |
| Radiology / cardiology | `service_orders` work fields (accession, room, times) → `diag_results` (report, files) → authorisation |
| Pharmacy | `bills` (PHM) + `bill_items` (`medication_id`) + `dispense_batches` + `stock_moves`, `stock_batches.qty` decreased first-expiry-first |
| Admission | `admission_requests` (+ orders) → IP `encounters` + `admissions` + `bed_stays` + IP `bills` (+ deposit `payments`) → nurse sets `arrived_at`, executes orders → transfers close / open `bed_stays` → discharge advised → final bill → clearance → discharged |
| Purchase to pay | `purchase_requests` → `rfqs` → `purchase_orders` → `grns` → approval writes `stock_batches` + `stock_moves` → `supplier_invoices` → `supplier_payments` |
| Consignment | `grns.consignment` → `stock_batches.consignment` (vendor-owned, left out of the stock value); use = `stock_moves` Dispense / Dispense return / Adjustment of those batches; the supplier invoice (`supplier_invoices.consignment`) stamps `stock_moves.invoice_id` (each use once, cleared on reject / cancel); unused stock back on `purchase_returns.consignment` (no set-off) |
| Every write | `audit_log` row; deletions are soft |

---

## 6. Constraints and validation

### 6.1 In the database

| Kind | Where |
|---|---|
| Primary keys | Every table |
| Foreign keys | Every `_id` reference (§13 Key column); enforced with `foreign_keys = ON`. No cascading deletes: rows are never hard-deleted |
| NOT NULL | Identity columns, document numbers, statuses, required clinical fields, amounts |
| UNIQUE | Business numbers (`mrn`, `bill_no`, …); natural keys of masters (`services.code`, `icd10_codes(code_system, code)`, `drug_items.code`, `lookups(category, value)`); one-to-one links (`encounters.appointment_id`, `admissions.encounter_id`, `diag_results.order_id`, `critical_alerts.result_id`); no double booking (`appointments(doctor_id, appt_date, appt_time)`) |
| CHECK | Closed value sets (statuses, encounter type, roles, charge basis, occupancy, severities) — listed per table in §13 |
| DEFAULTs | Status starting values, flags, creation time |

### 6.2 In the engines (SQLite cannot express them, or they need context)

- State transitions (e.g. a GRN posts stock only from *Pending* to *Approved*; a bill with started work cannot be cancelled).
- Exactly one location per bed: `ward_id` xor `room_id`; room bed count ≤ occupancy capacity; `bed_no` unique per station.
- One open `bed_stays` row per admission and per bed (`to_at IS NULL`).
- Stock never negative; issues pick batches first-expiry-first.
- Amount consistency: `bills.net = gross − discount`, `bills.paid = SUM(payments.amount)`.
- Allergy / interaction overrides require a reason row before the medication or dispense is saved.
- Date ranges: `valid_to ≥ valid_from`, expiry after manufacture, admission times in order.

Rule of thumb: put a rule in the database when it is a property of one row or one column set and can never
have exceptions; otherwise put it in the owning engine and cover it with a test.

---

## 7. Indexes

### 7.1 Current

Every primary key and UNIQUE constraint is indexed automatically. Explicit indexes (listed per table in §13)
follow the real queries:

| Query path | Index |
|---|---|
| Patient search by name / phone; hide deleted | `patients(full_name)`, `patients(phone)`, `patients(deleted)` |
| Doctor's day list and free slots | `appointments(doctor_id, appt_date)`, `encounters(doctor_id, encounter_at)` |
| Everything about one patient (chart, banner, previous visits) | `(patient_id, <time or status>)` on encounters, medications, vitals, assessments, clinical_notes, clinical_reports, service_orders, encounter_diagnoses, patient_allergies, critical_alerts |
| Everything about one encounter | `encounter_id` on vitals, assessments, clinical_notes, complaints, diagnoses, service_orders, bills |
| Worklists by status | `lab_samples(status, collected_at)`, `diag_results(section, status)`, `critical_alerts(status, created_at)`, `admission_requests(status, requested_at)`, `admissions(status)`, `amb_vehicles(status, active)`, `amb_checks(result)` |
| Fleet dashboard and one vehicle's checked-at history | `amb_checks(vehicle_id, checked_at DESC)`, `amb_checklist_items(active, section, sort)`, `amb_check_lines(check_id)` |
| Dispatch board: waiting requests by urgency / wait, a vehicle's current trip | `amb_requests(status, urgency, requested_at)`, `amb_requests(patient_id)`, `amb_trips(vehicle_id, status)`, `amb_trips(request_id)`, `amb_trips(status)` |
| Stock issue first-expiry-first; stock ledger | `stock_batches(store_id, item_id, expiry_date)`, `stock_moves(item_id, store_id, at)` |
| Bed board and census | `bed_stays(bed_id, to_at)`, `bed_stays(admission_id)` |
| Sign-in lockout | `login_attempts(username, at)`, `login_attempts(ip, at)` |

### 7.2 Child rows read by their parent (`EXTRA_INDEXES` in `hms/db.py`)

Created by `migrate()` after `EXTRA_COLUMNS` (`CREATE INDEX IF NOT EXISTS ix_<table>_<columns>`), so they also
appear on upgraded databases where the column was added later:

| Index | Used by |
|---|---|
| `pr_lines(pr_id)`, `rfq_lines(rfq_id)`, `po_lines(po_id)`, `grn_lines(grn_id)`, `purchase_return_lines(return_id)`, `store_request_lines(request_id)`, `tax_components(group_id)`, `grns(po_id)`, `supplier_payments(invoice_id)` | Opening any purchasing document |
| `service_orders(bill_id)`, `service_orders(sample_id)`, `bill_items(order_id)`, `bill_items(medication_id)`, `dispense_batches(bill_item_id)`, `medications(bill_id)` | Billing, lab collection list, invoice cancel / returns |
| `lab_samples(encounter_id)`, `medications(encounter_id)`, `admissions(patient_id)`, `patient_photos(patient_id)`, `clinical_reports(encounter_id)`, `critical_alerts(order_id)`, `diag_result_files(result_id)`, `admission_requests(patient_id)` | Chart and ADT views |
| `audit_log(entity, entity_id)`, `audit_log(at)` | Record history, audit reports |
| `stock_moves(batch_id)` | Batch traceability |

Not indexed on purpose: the many `*_by` user columns (only displayed, never filtered) and references to small
master tables (departments, clinics, tax groups, vital parameters).

---

## 8. Authorisation and row-level rules

SQLite has no users or row-level security; the application is the only database client and enforces access
(`ARCHITECTURE.md` §7). The data model supports it as follows.

### 8.1 Privilege model

- `user_privileges(user_id, menu, action)` — one row per granted action; menus and actions are declared in
  `hms/modules.py`. `users.role = 'admin'` holds every privilege.
- Every route checks `requires(menu, action)`; the privilege, not the table, is the unit of access.

### 8.2 Row-level rules (enforced in queries / engines)

| Rule | Implementation |
|---|---|
| Soft-deleted rows are invisible except in Deleted Records | `WHERE deleted = 0` on every read of a deletable table |
| A doctor login sees only their own appointments and critical alerts | Filter on `doctor_id = users.doctor_id` unless the user has the broader privilege (e.g. `emr_critical:supervise`) |
| Confidential note headings | Headings marked confidential in notes written by others are shown only with the `confidential` action |
| Closed visits are read-only | Editable until 23:59 of the closing day (`encounters.closed_at`), then only with *Edit visit* |
| IP account is closed after the final bill | No new `bill_items` on a bill once `admissions.final_at` is set |
| Stores per session | Pharmacy and store screens show only the chosen store's batches |
| Nursing station scope | IP nursing lists filter by the selected station |

### 8.3 Future (PostgreSQL)

When moving to PostgreSQL, keep the application as the only client but add defence in depth: the app connects
as a role without DDL rights; `audit_log` is insert-only for that role; a read-only role serves reporting. Row-
level security policies are only worth adding if another client (portal, mobile API) gets direct database access.

---

## 9. Sensitive data

### 9.1 Classification

| Class | Tables / columns | Handling |
|---|---|---|
| Patient identity (PII) | `patients` names (EN / AR), date of birth, contacts, addresses, next of kin; `patient_documents.doc_value` (national ID, Iqama, passport); `patient_insurance` policy / membership numbers; photos | Shown only to users with the menu privilege; never in URLs (ids only), logs or exports without purpose |
| Health data (PHI) | Encounters, complaints, diagnoses, notes, vitals, assessments, medications, allergies, orders, results, reports, admissions | As above; prints audited; confidential headings restricted |
| Financial | Bills, payments, supplier invoices and payments | Billing / payables privileges only |
| Credentials | `users.password_hash` (salted hash, never the password); `instance/secret_key` | Never displayed or exported; admin password never written in files |
| Security records | `audit_log`, `login_attempts` (username, IP address) | Admin only; retained per policy; `login_attempts` pruned after 30 days |

### 9.2 Rules

- **Minimum necessary:** search results and JSON endpoints return only the columns the screen needs.
- **No hard delete of clinical data:** corrections are new rows or soft deletes with who / when; legal retention
  is a hospital policy applied by archiving, not by the application deleting rows.
- **Encryption at rest:** the database file, WAL files, uploads and backups live on an encrypted volume
  (BitLocker / LUKS); backups are encrypted before leaving the server.
- **Exports and support copies:** a copy of the database for support or testing must be de-identified (names,
  contacts, document numbers replaced) unless covered by an agreement.
- **Free-text fields** (notes, reasons) may contain PHI and are handled as PHI.

---

## 10. Migration and seed strategy

### 10.1 Migrations

`db.migrate()` runs on every start and is idempotent:

1. `PRAGMA journal_mode = WAL`.
2. Apply `schema.sql` (`CREATE TABLE / INDEX IF NOT EXISTS`) — creates new tables, never alters existing ones.
3. Add missing columns from `EXTRA_COLUMNS` (`ALTER TABLE … ADD COLUMN`) and registration fields from `fields.py`.
4. Rebuild a table when SQLite cannot alter it (dropping NOT NULL, changing a CHECK) with `_drop_not_null` /
   `_rebuild`: create `<table>_new`, copy, drop, rename — inside a transaction with foreign keys off.
5. One-time data upgrades guarded by `had_<thing>` checks taken **before** step 2 (e.g. back-filling
   `arrived_at`, moving beds into rooms, granting a new menu to existing users).
6. Indexes on columns added in step 3, and the child-row indexes in `EXTRA_INDEXES`, are created after it, not in
   `schema.sql` (the script runs before the ALTER).

Rules: never rename or drop a column in place (add the new one, copy, stop using the old one — expand /
contract); every migration has a test that upgrades an old-shape database; take a backup before a release
that changes the schema.

**PostgreSQL (57d-2, connection 57d-1b; real use after the steps in `README.md`, *Moving to PostgreSQL*):** `hms/pg/schema.json` is generated from the migrated SQLite database by `scripts/make_pg_schema.py`;
`hms.pg.upgrade()` creates or completes the tables, functions and triggers. Rules: `IMPLEMENTATION_PLAN.md` → *Phase 57d-2*.

### 10.2 Seeds

| Seed | When | Content |
|---|---|---|
| Reference data | Fresh install, only into empty tables | Departments, lookups, vital parameters / categories, Morse Fall Scale, form templates (incl. Daily Round Note), chief complaints, ICD-10 subset, service catalogue and lab parameters, diagnostic rooms / settings, generics / doses / items, stores (incl. Blood Bank and CSSD Sub-Stores), tax groups, drug interactions, bed categories and sample bed hierarchy, starter ISBT products, donor questionnaire and blood bag type, CSSD starter sets, machines, packaging, locations, bins and checklists |
| Administrator | `flask --app hms init-db` | One `admin` login; the password is entered by the installer or taken from `HMS_ADMIN_PASSWORD`, never stored in files |
| Demo data | `flask --app hms seed-demo`, development / training only | Doctors, patients, appointments |
| Tests | Each test | Fresh temporary database with `init_db` + `seed_demo` |

Seed functions only fill empty tables, so a hospital's edited masters are never overwritten by an upgrade.

---

## 11. Backup and recovery

| Item | Practice |
|---|---|
| Method | `flask --app hms backup-db [--to <folder>] [--keep N]` (`db.backup`): SQLite online backup — consistent while the app runs, WAL included — into `hms-YYYYMMDD-HHMMSS/` holding `hms.sqlite` (one self-contained file), `uploads/` and `manifest.txt` (integrity result, rows per table). Built in a `.partial` folder that is renamed only on success; keeps the newest N (default 14, 0 = all). Never copy the live `.sqlite` file by hand (WAL holds recent commits) |
| What | `hms.sqlite` and `instance/uploads/`. Not `instance/secret_key`: restoring with a new key only signs users out, and leaving the key out keeps it on the server |
| When | Nightly, before every release, and before any manual data fix |
| Retention | e.g. 14 daily, 8 weekly, 12 monthly — set by hospital policy |
| Where | Off the server (second machine or offline media), encrypted |
| Verification | The command runs `PRAGMA integrity_check` on every copy and fails if it isn't ok; monthly test restore into a separate instance and open a patient chart |
| Recovery objectives (MVP) | RPO ≤ 24 h (nightly), RTO ≤ 2 h (restore file + start service). Shorter RPO later with more frequent backups or PostgreSQL WAL archiving |
| Point-in-time | Not available on SQLite; the audit log and soft deletes cover most "undo" needs |

---

## 12. Known gaps and planned clean-up

Recorded so they are fixed deliberately, not copied into new tables:

| Gap | Plan |
|---|---|
| Money stored as REAL | Always round at write; becomes `numeric(12,2)` on PostgreSQL |
| `users` holds both employees and logins; `role` keeps legacy values (`receptionist`, `doctor`) next to privileges | Keep; privileges decide access. Split into `employees` + `logins` only if HR features need it |
| Legacy columns kept for old data: `patients.allergies` (free text, superseded by `patient_allergies`), `ip_beds.room_no` (superseded by `ip_rooms`) | Read-only; drop with an expand / contract migration once no screen uses them |
| Future Roadmap modules (maternity / NICU, ICU, mortuary, oncology, …) | Design tables in §13 before implementing, following §2 |

---

## 13. Data dictionary

Generated from a fresh database. *Null* = whether the column accepts NULL; *Key* shows PK, foreign key target
(→ table) and single-column uniqueness. Multi-column unique keys, CHECK constraints and explicit indexes follow
each table.


### CSSD

#### `cssd_bins`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| code | TEXT | no |  | unique |
| rack | TEXT | no |  |  |
| shelf | TEXT | yes |  |  |
| bin | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

#### `cssd_checklist_items`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| stage | TEXT | no |  |  |
| text | TEXT | no |  |  |
| sort | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

#### `cssd_copies`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| barcode | TEXT | no |  | unique |
| set_id | INTEGER | no |  | → cssd_sets |
| status | TEXT | no | 'Dirty' |  |
| pack_id | INTEGER | yes |  |  |
| last_wash_id | INTEGER | yes |  |  |
| location | TEXT | yes |  |  |
| updated_at | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

Indexes: `(set_id)`, `(status)`.

#### `cssd_events`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| copy_id | INTEGER | no |  | → cssd_copies |
| pack_id | INTEGER | yes |  | → cssd_packs |
| event | TEXT | no |  |  |
| department_id | INTEGER | yes |  | → departments |
| note | TEXT | yes |  |  |
| at | TEXT | no | datetime('now', 'localtime') |  |
| by_user | INTEGER | yes |  | → users |

Indexes: `(copy_id)`.

#### `cssd_inspection_lines`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| inspection_id | INTEGER | no |  | → cssd_inspections |
| name | TEXT | no |  |  |
| item_id | INTEGER | yes |  | → drug_items |
| expected | INTEGER | no |  |  |
| found | INTEGER | no |  |  |
| damaged | INTEGER | no | 0 |  |

Indexes: `(inspection_id)`.

#### `cssd_inspections`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| copy_id | INTEGER | no |  | → cssd_copies |
| version_id | INTEGER | yes |  | → cssd_set_versions |
| wash_id | INTEGER | yes |  | → cssd_washes |
| result | TEXT | no |  |  |
| dry | INTEGER | no | 1 |  |
| note | TEXT | yes |  |  |
| inspected_at | TEXT | no | datetime('now', 'localtime') |  |
| inspected_by | INTEGER | yes |  | → users |

Indexes: `(copy_id)`.

#### `cssd_loads`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| load_no | TEXT | no |  | unique |
| machine_id | INTEGER | no |  | → cssd_machines |
| program | TEXT | yes |  |  |
| cycle_no | TEXT | no |  |  |
| implant | INTEGER | no | 0 |  |
| bi_used | INTEGER | no | 0 |  |
| bi_lot | TEXT | yes |  |  |
| store_id | INTEGER | yes |  | → inv_stores |
| status | TEXT | no | 'Running' |  |
| physical_ok | INTEGER | yes |  |  |
| external_ci_ok | INTEGER | yes |  |  |
| internal_ci_ok | INTEGER | yes |  |  |
| pcd_ok | INTEGER | yes |  |  |
| bi_result | TEXT | yes |  |  |
| bi_read_at | TEXT | yes |  |  |
| bi_read_by | INTEGER | yes |  | → users |
| result_note | TEXT | yes |  |  |
| started_at | TEXT | no | datetime('now', 'localtime') |  |
| started_by | INTEGER | yes |  | → users |
| checked_at | TEXT | yes |  |  |
| checked_by | INTEGER | yes |  | → users |
| released_at | TEXT | yes |  |  |
| released_by | INTEGER | yes |  | → users |
| early_release | INTEGER | no | 0 |  |
| early_reason | TEXT | yes |  |  |

Indexes: `(machine_id, started_at)`.

#### `cssd_locations`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| kind | TEXT | no |  |  |
| department_id | INTEGER | yes |  | → departments |
| theatre_id | INTEGER | yes |  | → ot_theatres |
| clinic_id | INTEGER | yes |  | → clinics |
| station_id | INTEGER | yes |  | → ip_stations |
| active | INTEGER | no | 1 |  |

#### `cssd_loaners`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| loaner_no | TEXT | no |  | unique |
| vendor_id | INTEGER | no |  | → vendors |
| ot_request_id | INTEGER | yes |  | → ot_requests |
| set_id | INTEGER | no |  | → cssd_sets |
| copy_id | INTEGER | no |  | → cssd_copies |
| name | TEXT | no |  |  |
| implant | INTEGER | no | 1 |  |
| due_back | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| status | TEXT | no | 'Received' |  |
| received_at | TEXT | no | datetime('now', 'localtime') |  |
| received_by | INTEGER | yes |  | → users |
| checked_by | INTEGER | yes |  | → users |
| returned_at | TEXT | yes |  |  |
| returned_by | INTEGER | yes |  | → users |
| return_count_ok | INTEGER | yes |  |  |
| return_note | TEXT | yes |  |  |
| collected_by | TEXT | yes |  |  |

Indexes: `(ot_request_id)`.

#### `cssd_machines`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| kind | TEXT | no |  |  |
| programs | TEXT | yes |  |  |
| bi_item_id | INTEGER | yes |  | → drug_items |
| location | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |

#### `cssd_nonconformances`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| nc_no | TEXT | no |  | unique |
| kind | TEXT | no |  |  |
| description | TEXT | no |  |  |
| immediate_action | TEXT | yes |  |  |
| load_id | INTEGER | yes |  | → cssd_loads |
| pack_id | INTEGER | yes |  | → cssd_packs |
| copy_id | INTEGER | yes |  | → cssd_copies |
| recall_id | INTEGER | yes |  |  |
| patient_id | INTEGER | yes |  | → patients |
| incident_id | INTEGER | no |  | → incidents |
| raised_at | TEXT | no | datetime('now', 'localtime') |  |
| raised_by | INTEGER | yes |  | → users |

Indexes: `(incident_id)`, `(patient_id)`.

#### `cssd_packaging`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| shelf_life_days | INTEGER | no | 30 |  |
| item_id | INTEGER | yes |  | → drug_items |
| item_qty | INTEGER | no | 1 |  |
| active | INTEGER | no | 1 |  |

#### `cssd_packs`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pack_no | TEXT | no |  | unique |
| copy_id | INTEGER | no |  | → cssd_copies |
| set_id | INTEGER | no |  | → cssd_sets |
| wash_id | INTEGER | yes |  | → cssd_washes |
| packaging_id | INTEGER | yes |  | → cssd_packaging |
| store_id | INTEGER | yes |  | → inv_stores |
| count_ok | INTEGER | no | 1 |  |
| count_note | TEXT | yes |  |  |
| packed_at | TEXT | no | datetime('now', 'localtime') |  |
| packed_by | INTEGER | yes |  | → users |
| checked_by | INTEGER | yes |  | → users |
| load_id | INTEGER | yes |  | → cssd_loads |
| sterilized_at | TEXT | yes |  |  |
| expires_at | TEXT | yes |  |  |
| status | TEXT | no | 'Packed' |  |
| issued_to | INTEGER | yes |  | → departments |
| location_id | INTEGER | yes |  | → cssd_locations |
| ot_request_id | INTEGER | yes |  | → ot_requests |
| service_order_id | INTEGER | yes |  | → service_orders |
| issued_at | TEXT | yes |  |  |
| issued_by | INTEGER | yes |  | → users |
| received_by_name | TEXT | yes |  |  |
| used_at | TEXT | yes |  |  |
| used_by | INTEGER | yes |  | → users |
| patient_id | INTEGER | yes |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| ot_case_id | INTEGER | yes |  | → ot_cases |
| inspection_id | INTEGER | yes |  | → cssd_inspections |
| version_id | INTEGER | yes |  | → cssd_set_versions |
| checklist_json | TEXT | yes |  |  |
| receipt_id | INTEGER | yes |  | → cssd_receipts |
| bin_id | INTEGER | yes |  | → cssd_bins |
| reserved_ot_request_id | INTEGER | yes |  | → ot_requests |
| reserved_at | TEXT | yes |  |  |
| reserved_by | INTEGER | yes |  | → users |
| request_id | INTEGER | yes |  | → cssd_requests |
| ack_at | TEXT | yes |  |  |
| ack_by | INTEGER | yes |  | → users |

Indexes: `(copy_id)`, `(load_id)`, `(patient_id)`, `(status)`, `(ot_request_id)`, `(service_order_id)`, `(bin_id)`,
`(reserved_ot_request_id)`, `(request_id)`.

#### `cssd_qc_tests`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| machine_id | INTEGER | no |  | → cssd_machines |
| test | TEXT | no |  |  |
| result | TEXT | no |  |  |
| cycle_no | TEXT | yes |  |  |
| lot | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| done_at | TEXT | no | datetime('now', 'localtime') |  |
| done_by | INTEGER | yes |  | → users |

Indexes: `(machine_id, test, done_at)`.

#### `cssd_par_levels`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| location_id | INTEGER | no |  | → cssd_locations |
| set_id | INTEGER | no |  | → cssd_sets |
| qty | INTEGER | no | 1 |  |
| updated_at | TEXT | no | datetime('now', 'localtime') |  |
| updated_by | INTEGER | yes |  | → users |

Unique: `(location_id, set_id)`.

Indexes: `(set_id)`.

#### `cssd_recall_notices`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| recall_id | INTEGER | no |  | → cssd_recalls |
| pack_id | INTEGER | yes |  | → cssd_packs |
| patient_id | INTEGER | yes |  | → patients |
| kind | TEXT | no |  |  |
| notify_whom | TEXT | yes |  |  |
| notified_to | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| notified_at | TEXT | yes |  |  |
| notified_by | INTEGER | yes |  | → users |

Indexes: `(recall_id)`, `(patient_id)`.

#### `cssd_recalls`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| recall_no | TEXT | no |  | unique |
| load_id | INTEGER | no |  | unique → cssd_loads |
| reason | TEXT | no |  |  |
| source_load_id | INTEGER | yes |  | → cssd_loads |
| status | TEXT | no | 'Open' |  |
| nc_id | INTEGER | yes |  | → cssd_nonconformances |
| opened_at | TEXT | no | datetime('now', 'localtime') |  |
| opened_by | INTEGER | yes |  | → users |
| close_note | TEXT | yes |  |  |
| closed_at | TEXT | yes |  |  |
| closed_by | INTEGER | yes |  | → users |

#### `cssd_receipt_lines`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| receipt_id | INTEGER | no |  | → cssd_receipts |
| copy_id | INTEGER | no |  | → cssd_copies |
| pack_id | INTEGER | yes |  | → cssd_packs |
| pack_outcome | TEXT | yes |  |  |

Indexes: `(receipt_id)`, `(copy_id)`.

#### `cssd_receipts`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| receipt_no | TEXT | no |  | unique |
| department_id | INTEGER | yes |  | → departments |
| location_id | INTEGER | yes |  | → cssd_locations |
| note | TEXT | yes |  |  |
| received_at | TEXT | no | datetime('now', 'localtime') |  |
| received_by | INTEGER | yes |  | → users |

#### `cssd_repairs`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| set_id | INTEGER | no |  | → cssd_sets |
| copy_id | INTEGER | yes |  | → cssd_copies |
| inspection_id | INTEGER | yes |  | → cssd_inspections |
| instrument | TEXT | no |  |  |
| item_id | INTEGER | yes |  | → drug_items |
| qty | INTEGER | no | 1 |  |
| reason | TEXT | no |  |  |
| status | TEXT | no | 'Open' |  |
| vendor | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |
| closed_at | TEXT | yes |  |  |

Indexes: `(copy_id)`, `(status)`.

#### `cssd_request_lines`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → cssd_requests |
| set_id | INTEGER | no |  | → cssd_sets |
| qty | INTEGER | no | 1 |  |
| issued_qty | INTEGER | no | 0 |  |

Indexes: `(request_id)`.

#### `cssd_requests`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_no | TEXT | no |  | unique |
| location_id | INTEGER | no |  | → cssd_locations |
| department_id | INTEGER | yes |  | → departments |
| priority | TEXT | no | 'Routine' |  |
| needed_by | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| status | TEXT | no | 'Requested' |  |
| requested_at | TEXT | no | datetime('now', 'localtime') |  |
| requested_by | INTEGER | yes |  | → users |
| decided_at | TEXT | yes |  |  |
| decided_by | INTEGER | yes |  | → users |
| reject_reason | TEXT | yes |  |  |
| received_at | TEXT | yes |  |  |
| received_by | INTEGER | yes |  | → users |

Indexes: `(status)`.

#### `cssd_service_sets`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| service_id | INTEGER | no |  | → services |
| set_id | INTEGER | no |  | → cssd_sets |
| qty | INTEGER | no | 1 |  |

Unique: `(service_id, set_id)`.

Indexes: `(set_id)`.

#### `cssd_set_items`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| set_id | INTEGER | no |  | → cssd_sets |
| name | TEXT | no |  |  |
| qty | INTEGER | no | 1 |  |
| item_id | INTEGER | yes |  | → drug_items |
| sort | INTEGER | no | 0 |  |

Indexes: `(set_id)`.

#### `cssd_set_versions`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| set_id | INTEGER | no |  | → cssd_sets |
| version_no | INTEGER | no |  |  |
| items_json | TEXT | no |  |  |
| note | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Unique: `(set_id, version_no)`.

#### `cssd_sets`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| code | TEXT | no |  | unique |
| name | TEXT | no |  |  |
| name_ar | TEXT | yes |  |  |
| department_id | INTEGER | yes |  | → departments |
| packaging_id | INTEGER | yes |  | → cssd_packaging |
| implant | INTEGER | no | 0 |  |
| notes | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| vendor_id | INTEGER | yes |  | → vendors |

#### `cssd_washes`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| machine_id | INTEGER | no |  | → cssd_machines |
| cycle_no | TEXT | no |  |  |
| result | TEXT | no |  |  |
| note | TEXT | yes |  |  |
| done_at | TEXT | no | datetime('now', 'localtime') |  |
| done_by | INTEGER | yes |  | → users |

### Identity, access and audit

#### `users`

Employees; those with `can_login = 1` are logins (username, password hash, role).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| username | TEXT | yes |  | unique |
| full_name | TEXT | no |  |  |
| password_hash | TEXT | yes |  |  |
| role | TEXT | no |  |  |
| doctor_id | INTEGER | yes |  | → doctors |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| user_type | TEXT | yes |  |  |
| modules | TEXT | yes |  |  |
| employee_no | TEXT | yes |  |  |
| designation | TEXT | yes |  |  |
| phone | TEXT | yes |  |  |
| email | TEXT | yes |  |  |
| can_login | INTEGER | no | 1 |  |
| mfa_secret | TEXT | yes |  |  |
| mfa_enabled_at | TEXT | yes |  |  |
| mfa_last_step | INTEGER | yes |  |  |
| language | TEXT | no | 'en' |  |

#### `user_privileges`

One row per user, menu and action granted (view, create, edit, approve, …).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| user_id | INTEGER | no |  | PK |
| menu | TEXT | no |  | PK |
| action | TEXT | no |  | PK |

- Unique: (user_id, menu, action)

#### `user_sessions`

Server-side session register (security audit, 21 Dec; OWASP ASVS 3.3.1): one row per sign-in (random `sid`, also in
the signed session cookie), `last_seen` (refreshed at most once a minute), `ended_at` / `ended_reason` (signed out,
idle, expired 8 hours after sign-in), address and browser. A cookie whose session row has ended no longer signs in,
so a copied cookie dies at sign-out.

#### `audit_log`

Append-only trail: who did which action to which entity, when.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| user_id | INTEGER | yes |  | → users |
| action | TEXT | no |  |  |
| entity | TEXT | no |  |  |
| entity_id | INTEGER | yes |  |  |
| at | TEXT | no | datetime('now', 'localtime') |  |
| ip | TEXT | yes |  |  |
| detail | TEXT | yes |  |  |
| prev_hash | TEXT | yes |  |  |
| hash | TEXT | yes |  |  |

Indexes: `(at)`; `(entity, entity_id)`.

#### `login_attempts`

Sign-in attempts for the lockout rule; pruned after 30 days.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| username | TEXT | no |  |  |
| ip | TEXT | yes |  |  |
| ok | INTEGER | no | 0 |  |
| at | TEXT | no | datetime('now', 'localtime') |  |

- Indexes: idx_login_attempts_ip (ip, at); idx_login_attempts_user (username, at)

### Organisation and settings

#### `departments`

Hospital departments.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| code | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |

#### `clinics`

OPD clinics / specialties under a department.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| code | TEXT | yes |  |  |
| department_id | INTEGER | no |  | → departments |
| description | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |

#### `doctors`

Doctor scheduling profile (clinic, OPD hours, slot length); linked to a login via `users.doctor_id`. Fees per
encounter type are in `doctor_fees`; `consultation_fee` keeps the first type's fee (shown on appointments).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| full_name | TEXT | no |  |  |
| department_id | INTEGER | yes |  | → departments |
| specialization | TEXT | yes |  |  |
| phone | TEXT | yes |  |  |
| email | TEXT | yes |  |  |
| slot_minutes | INTEGER | no | 15 |  |
| work_start | TEXT | no | '09:00' |  |
| work_end | TEXT | no | '17:00' |  |
| consultation_fee | REAL | no | 0 |  |
| active | INTEGER | no | 1 |  |
| clinic_id | INTEGER | yes |  | → clinics |

#### `number_series`

One row per number series (`numbering.SERIES`, 97): `key` (primary key), `prefix`, `date_part` ('', YY, YYYY, YYMM, YYYYMM), `separator`, `digits`,
`reset_every` (Never / Yearly / Monthly), `overflow` (after the last number: Longer = 100000, Letter = A00001), `next_value` (empty: found from the existing numbers at first use), `period` (year / month it belongs to),
`updated_at`. Changed only by `numbering.take` and Master → Number Series (audited).

#### `encounter_types`

Master → Encounter Types (Normal, Emergency, Follow Up, Dental, Ophthalmology, …). Each runs as an OP or ER visit
(`base_type`: number prefix, emergency vitals); `follow_up` types are offered first for a follow-up visit.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| base_type | TEXT | no | 'OP' |  |
| follow_up | INTEGER | no | 0 |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| couple_visit | INTEGER | no | 0 |  |
| sbs_code | TEXT | yes |  | Saudi Billing System code |

- `couple_visit` (starter type "IVF"): opens an encounter for both partners of the patient's couple.
- Checks: `CHECK (base_type IN ('OP', 'ER'))`

#### `doctor_fees`

The encounter types a doctor sees and the consultation fee for each (set on the doctor form). The encounter form
offers only these; the consultation bill line takes the fee.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| doctor_id | INTEGER | no |  | → doctors |
| encounter_type_id | INTEGER | no |  | → encounter_types |
| fee | REAL | no | 0 |  |

- Unique: (doctor_id, encounter_type_id)

#### `ivf_couples`

Front Office → IVF Couples: two registered patients linked as a couple (couple number CPL2026000001). The female
partner is the treatment patient. Unlinking keeps the row (status Unlinked) and its visits.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| couple_no | TEXT | no |  | unique |
| female_id | INTEGER | no |  | → patients |
| male_id | INTEGER | no |  | → patients |
| married_since | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| status | TEXT | no | 'Active' |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| unlinked_at | TEXT | yes |  |  |
| unlinked_by | INTEGER | yes |  | → users |
| unlink_reason | TEXT | yes |  |  |

- Checks: `CHECK (status IN ('Active', 'Unlinked'))`
- Indexes: ux_ivf_couples_female (female_id) WHERE status = 'Active', unique; ux_ivf_couples_male (male_id) WHERE
  status = 'Active', unique (one active couple per patient)

#### `ivf_cycles`

IVF Management → Treatment Cycles: one treatment cycle of a couple (IVF2026000001). Status Planned → Stimulation →
Culture → Transferred → Completed, or Cancelled (before retrieval / thaw). Partners are copied from the couple.
Retrieval (`opu_*`, egg counts, sperm), transfer (`et_*`; IUI: insemination), outcome (`beta_*`, `clinical_pregnancy`,
`sacs`), `no_transfer_reason` when closed without a transfer. One open cycle per couple (checked by the app).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| cycle_no | TEXT | no |  | unique |
| couple_id | INTEGER | no |  | → ivf_couples |
| female_id | INTEGER | no |  | → patients |
| male_id | INTEGER | no |  | → patients |
| doctor_id | INTEGER | no |  | → doctors |
| cycle_type | TEXT | no |  |  |
| protocol | TEXT | yes |  |  |
| lmp_date | TEXT | yes |  |  |
| start_date | TEXT | yes |  |  |
| plan_notes | TEXT | yes |  |  |
| status | TEXT | no | 'Planned' |  |
| trigger_at | TEXT | yes |  |  |
| trigger_drug | TEXT | yes |  |  |
| opu_at | TEXT | yes |  |  |
| opu_doctor_id | INTEGER | yes |  | → doctors |
| oocytes | INTEGER | yes |  |  |
| mii | INTEGER | yes |  |  |
| mi | INTEGER | yes |  |  |
| gv | INTEGER | yes |  |  |
| degenerated | INTEGER | yes |  |  |
| sperm_source | TEXT | yes |  |  |
| sperm_count | REAL | yes |  |  |
| sperm_motility | REAL | yes |  |  |
| opu_notes | TEXT | yes |  |  |
| et_at | TEXT | yes |  |  |
| et_doctor_id | INTEGER | yes |  | → doctors |
| et_count | INTEGER | yes |  |  |
| et_difficulty | TEXT | yes |  |  |
| et_notes | TEXT | yes |  |  |
| beta_date | TEXT | yes |  |  |
| beta_value | REAL | yes |  |  |
| beta_result | TEXT | yes |  |  |
| clinical_pregnancy | TEXT | yes |  |  |
| sacs | INTEGER | yes |  |  |
| outcome_notes | TEXT | yes |  |  |
| no_transfer_reason | TEXT | yes |  |  |
| completed_at | TEXT | yes |  |  |
| cancel_reason | TEXT | yes |  |  |
| cancelled_at | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |
| package_id | INTEGER | yes |  | → ivf_packages |
| bill_id | INTEGER | yes |  | → bills |
| egg_donor_id | INTEGER | yes |  | → ivf_donors |
| sperm_donor_id | INTEGER | yes |  | → ivf_donors |
| sperm_sample_id | INTEGER | yes |  | → ivf_donor_samples |
| opu_room | TEXT | yes |  |  |
| opu_embryologist_id | INTEGER | yes |  | → users |
| opu_witness_id | INTEGER | yes |  | → users |
| et_room | TEXT | yes |  |  |
| et_embryologist_id | INTEGER | yes |  | → users |
| et_witness_id | INTEGER | yes |  | → users |
| payer_type | TEXT | yes |  |  |
| insurance_id | INTEGER | yes |  | → patient_insurance |

Indexes: `(couple_id)`.

#### `ivf_packages`, `ivf_package_items`, `ivf_charges`

IVF Management → Packages. `ivf_packages` (name unique, cycle_type, notes, active) prices a cycle by stage in
`ivf_package_items` (package_id, stage Start / Retrieval / Transfer / Freezing / Thaw, description, amount, per_embryo;
unique (package_id, stage)). `ivf_charges` records each charge posted on the cycle's IVF bill (cycle_id,
package_item_id, embryo_id for per-embryo stages, bill_id, bill_item_id, stage, amount, posted_at / by); unique
ux_ivf_charges_once (cycle_id, package_item_id, COALESCE(embryo_id, 0)) so a stage is charged once; rows are deleted
when the IVF bill is cancelled, so the next cycle step posts them again. `price_list_packages` (list_id,
package_item_id, price; unique per list and stage) holds a price list's IVF package prices: the cycle's payer selects
the list (`price_lists.resolve`), `package_price` falls back to the package amount; copying a list copies them.
`price_list_surgery_packages` (list_id, service_id of a Surgery service, price; unique per list and service) holds a
payer's flat price for an operation: `ot_tariff.compute` uses it instead of the itemised tariff when the surgery is
that one procedure and not bilateral (`package_for`); the estimate / charge snapshot keeps `package`, `tariff_lines`,
`tariff_total` or the `package_note` saying why it wasn't used; copying a list copies them.

#### `ivf_donors`, `ivf_donor_tests`, `ivf_donor_samples`

IVF Management → Donors. `ivf_donors`: donor_code (DNR…, unique; the only identity recipients see), donor_type Oocyte /
Sperm, confidential full_name / phone / id_number, date_of_birth, non-identifying traits (blood_group, height_cm,
weight_kg, complexion, eye_colour, hair_colour, ethnicity, education), occupation, notes, use_limit (cycles, cancelled
ones don't count), status Screening / Eligible / Not eligible / Retired (+ status_reason), screening_valid_until.
`ivf_donor_tests`: donor_id, test (dropdown list `ivf_donor_test`), tested_on, abnormal, result, recorded_by / at.
`ivf_donor_samples`: frozen sperm vials – donor_id, label (unique, DNR…-V3), collected_on, tank / canister / position,
count_m, motility, status Frozen / Used / Discarded, used_cycle_id, used_at, discard_reason, quarantine_until
(collected + 180 days), released_at / released_by / release_note (only released vials can be thawed; vials stored
before the rule were released on upgrade). Indexes on donor_id.

#### `ivf_consent_templates`, `ivf_consents`

IVF Management → Consent Forms. `ivf_consent_templates`: one per `kind` (unique: treatment, retrieval, transfer, cryo,
donor_use, iui, fet, donor), title, body with placeholders, body_ar (Arabic text, printed under the English; phase 55), version (raised when the text changes), required (its
step is refused until signed), active, valid_days (NULL = no end), updated_at / by. `ivf_consents`: kind, cycle_id + couple_id or donor_id, title,
version and body (+ body_ar) copied at preparation, embryos_max (transfer), storage_years (cryo), status Pending / Signed /
Withdrawn, signed_on, signed_female / signed_male / signed_donor, witness, doctor_id, file + original_name (scan),
recorded_by / at, withdrawn_at / by, withdraw_reason, created_at / by, valid_until (set at signing: cryo = signed +
storage years, else the form's valid_days; an expired consent counts as unsigned). Indexes on cycle_id, donor_id.

#### `dental_diagnoses`, `dental_treatments`, `dental_entries`

Dental chart. `dental_diagnoses` (name unique, icd_code, sort_order, active); `dental_treatments` (name unique,
service_id → services – billed when done, per_tooth, lab_work, marks_missing, sort_order, active); both seeded with a
Service Master category *Dental* (services D001…). `dental_entries`: patient_id, encounter_id, kind Diagnosis /
Treatment, teeth (FDI numbers, ascending, comma separated), scope (Teeth / Full mouth / Upper arch / Lower arch /
Quadrant n / Primary – full), surfaces (MODBL), diagnosis_id / name or treatment_id / name (copied), per_tooth,
lab_work, marks_missing, diagnosis_entry_id (the treatment's diagnosis), qty, estimate, status Active / Resolved
(diagnosis) or Planned / Done / Cancelled (treatment), notes, done_at / by / done_encounter_id, service_order_id,
closed_reason / by / at, created_at / by. Index on patient_id.

#### `perio_exams`, `perio_teeth`

Periodontal chart. `perio_exams`: patient_id, encounter_id, notes, created_at / by (one per recording; exams are kept
and compared). `perio_teeth`: exam_id, tooth (FDI, permanent; unique per exam), pd1–pd6 (probing depth mm) and gm1–gm6
(gingival margin mm, recession positive; CAL = PD + GM) for sites MB, B, DB, DL, L, ML, bop and plaque ('010000' per
site), mobility 0–3, furcation 0–3. Teeth missing on the dental chart are not recorded. Index on exam_id.

#### `dental_images`, `dental_lab_rates`

`dental_images`: patient_id, encounter_id, kind (list `dental_image_type`: IOPA, bitewing, OPG, ceph, CBCT report,
photos), teeth (FDI, ascending), taken_on, notes, file (instance/uploads) / original_name, uploaded_by / at, deleted
(soft delete, kind `dental_image`). `dental_lab_rates`: vendor_id (NULL = in-house) → vendors, work_type, material
(NULL = any), rate, per_unit (× teeth on the order), active; unique per lab / work / material.

#### `dental_lab_orders`, `dental_lab_assignments`, `dental_lab_tryins`, `dental_lab_events`

Dental Lab. `dental_lab_orders`: order_no (DLO…, unique), patient_id, encounter_id, doctor_id, entry_id (the lab-work
treatment), work_type / material (dropdown lists `dental_lab_work`, `dental_lab_material`), teeth, shade, impression,
items_sent, instructions, priority, due_date, status Ordered / Received / Acknowledged / In progress / Try-in /
Dispatched / Fitted / Returned / Cancelled, received_at / by + items_received + receipt_note, acknowledged_at / by +
promised_date, returned_reason, remakes, dispatched_at / by / note, fitted_at / by / fit_note, cancel_reason,
created_at / by, updated_at; indexes on patient_id, status. `dental_lab_assignments`: order_id, technician_id → users,
task (list `dental_lab_task`), note, status Assigned / Done, assigned_at / by, done_at, done_note. Orders also keep
lab_type In-house / External, vendor_id, units, expected_cost (rate card at acknowledgement), actual_cost, cost_note,
sent_out_at / by / note and received_back_at / by (external cases).
`dental_lab_tryins`: order_id, round (unique per order), stage, note, sent_at / by, result Approved / Adjust / Remake,
doctor_note, result_at / by. `dental_lab_events`: the case timeline (order_id, event, note, at, by_user).

#### `ivf_sperm_samples`, `ivf_inseminations`

Service Management → IVF Lab. `ivf_sperm_samples`: cycle_id, sample_no (SPM…, unique), source, donor_sample_id (the
donor vial thawed), collected_at, abstinence_days, volume_ml, conc_m, motility_pre, morphology_pct, prep_method,
conc_post, motility_post, notes, status Prepared / Used / Discarded, embryologist_id, witness_id, created_at.
`ivf_room_bookings`: cycle_id, room (list `ivf_procedure_room`), kind Egg collection / Embryo transfer / IUI,
start_at / end_at (local `YYYY-MM-DD HH:MM:SS`; overlaps in a room refused), status Booked / Done / Cancelled, notes,
cancel_reason, created_at / by; indexes on cycle_id and (room, start_at). `ivf_embryos` also keeps frozen_by,
frozen_witness_id, thawed_by, thaw_witness_id. `ivf_inseminations`: cycle_id, inseminated_at, ivf_count, icsi_count, sperm_sample_id, embryologist_id, witness_id,
notes, created_at; `ivf_embryos.insemination_id` links each embryo to its insemination. Indexes on cycle_id.

#### `ivf_scans`

Monitoring visits of a cycle (stimulation or FET endometrial preparation).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| cycle_id | INTEGER | no |  | → ivf_cycles |
| scan_date | TEXT | no |  |  |
| stim_day | INTEGER | yes |  |  |
| e2 | REAL | yes |  |  |
| lh | REAL | yes |  |  |
| p4 | REAL | yes |  |  |
| endometrium_mm | REAL | yes |  |  |
| follicles_right | TEXT | yes |  |  |
| follicles_left | TEXT | yes |  |  |
| medication | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| deleted | INTEGER | no | 0 |  |
| deleted_by | INTEGER | yes |  | → users |
| deleted_at | TEXT | yes |  |  |

Indexes: `(cycle_id)`.

#### `ivf_embryos`

Embryos, numbered per cycle (IVF2026000001-E3). `cycle_id` = the cycle that made it; `current_cycle_id` = the cycle
using it (the same, or the FET cycle that thawed it); `couple_id` keeps it with the couple. Insemination IVF / ICSI;
grades `day1` (2PN …), `day3`, `day5`; status Culture → Transferred / Frozen (`frozen_at`, `device_label`, `tank`,
`canister`, `position`) / Discarded (`discard_reason`) / Arrested; a thawed embryo returns to Culture with `thawed_at`.
Unique (cycle_id, embryo_no); indexes on cycle_id, current_cycle_id, (couple_id, status)..

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| cycle_id | INTEGER | no |  | → ivf_cycles |
| current_cycle_id | INTEGER | no |  | → ivf_cycles |
| couple_id | INTEGER | no |  | → ivf_couples |
| embryo_no | INTEGER | no |  |  |
| insemination | TEXT | no |  |  |
| day1 | TEXT | yes |  |  |
| day3 | TEXT | yes |  |  |
| day5 | TEXT | yes |  |  |
| status | TEXT | no | 'Culture' |  |
| frozen_at | TEXT | yes |  |  |
| device_label | TEXT | yes |  |  |
| tank | TEXT | yes |  |  |
| canister | TEXT | yes |  |  |
| position | TEXT | yes |  |  |
| thawed_at | TEXT | yes |  |  |
| discard_reason | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |
| insemination_id | INTEGER | yes |  | → ivf_inseminations |
| frozen_by | INTEGER | yes |  | → users |
| frozen_witness_id | INTEGER | yes |  | → users |
| thawed_by | INTEGER | yes |  | → users |
| thaw_witness_id | INTEGER | yes |  | → users |

Indexes: `(couple_id, status)`; `(current_cycle_id)`; `(cycle_id)`.

#### `field_settings`

Registration-field configuration (shown, required, label) overriding the defaults in `fields.py`.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| field_key | TEXT | no |  | PK |
| visible | INTEGER | no |  |  |
| mandatory | INTEGER | no |  |  |
| label | TEXT | yes |  |  |
| default_value | TEXT | yes |  |  |

#### `lookups`

Editable dropdown values by category (title, religion, document type, sample reject reason, …).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| category | TEXT | no |  |  |
| value | TEXT | no |  |  |
| sort | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

- Unique: (category, value)

### Patients

#### `patients`

Patient master: MRN, names (EN / AR), demographics, contacts, next of kin, allergy status. Demographic columns come from `fields.py`.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| mrn | TEXT | no |  | unique |
| full_name | TEXT | no |  |  |
| full_name_ar | TEXT | yes |  |  |
| photo | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| unidentified | INTEGER | no | 0 |  |
| merged_into_id | INTEGER | yes |  | → patients |
| merged_at | TEXT | yes |  |  |
| merged_by | INTEGER | yes |  | → users |
| merge_reason | TEXT | yes |  |  |
| estimated_age | INTEGER | no | 0 |  |
| anonymised_at | TEXT | yes |  |  |
| anonymised_by | INTEGER | yes |  | → users |
| retention_hold | TEXT | yes |  |  |
| retention_hold_by | INTEGER | yes |  | → users |
| retention_hold_at | TEXT | yes |  |  |
| allergy_status | TEXT | yes |  |  |
| allergy_checked_by | INTEGER | yes |  | → users |
| allergy_checked_at | TEXT | yes |  |  |
| title | TEXT | yes |  |  |
| first_name | TEXT | yes |  |  |
| middle_name | TEXT | yes |  |  |
| last_name | TEXT | yes |  |  |
| family_name | TEXT | yes |  |  |
| first_name_ar | TEXT | yes |  |  |
| middle_name_ar | TEXT | yes |  |  |
| last_name_ar | TEXT | yes |  |  |
| family_name_ar | TEXT | yes |  |  |
| date_of_birth | TEXT | yes |  |  |
| gender | TEXT | yes |  |  |
| nationality | TEXT | yes |  |  |
| religion | TEXT | yes |  |  |
| mmn | TEXT | yes |  |  |
| patient_status | TEXT | yes |  |  |
| marital_status | TEXT | yes |  |  |
| living_arrangement | TEXT | yes |  |  |
| preferred_language | TEXT | yes |  |  |
| preferred_communication | TEXT | yes |  |  |
| disability | TEXT | yes |  |  |
| race | TEXT | yes |  |  |
| occupation | TEXT | yes |  |  |
| job_title | TEXT | yes |  |  |
| organization | TEXT | yes |  |  |
| education_level | TEXT | yes |  |  |
| vip | INTEGER | no | 0 |  |
| priority | INTEGER | no | 0 |  |
| home_address1 | TEXT | yes |  |  |
| home_address2 | TEXT | yes |  |  |
| home_place | TEXT | yes |  |  |
| home_city | TEXT | yes |  |  |
| home_state | TEXT | yes |  |  |
| home_country | TEXT | yes |  |  |
| home_zip | TEXT | yes |  |  |
| phone | TEXT | yes |  |  |
| home_phone | TEXT | yes |  |  |
| home_fax | TEXT | yes |  |  |
| email | TEXT | yes |  |  |
| business_address1 | TEXT | yes |  |  |
| business_address2 | TEXT | yes |  |  |
| business_place | TEXT | yes |  |  |
| business_city | TEXT | yes |  |  |
| business_state | TEXT | yes |  |  |
| business_country | TEXT | yes |  |  |
| business_zip | TEXT | yes |  |  |
| business_mobile | TEXT | yes |  |  |
| business_phone | TEXT | yes |  |  |
| business_fax | TEXT | yes |  |  |
| business_email | TEXT | yes |  |  |
| kin_first_name | TEXT | yes |  |  |
| kin_middle_name | TEXT | yes |  |  |
| kin_last_name | TEXT | yes |  |  |
| kin_family_name | TEXT | yes |  |  |
| kin_gender | TEXT | yes |  |  |
| kin_relation | TEXT | yes |  |  |
| kin_home_address1 | TEXT | yes |  |  |
| kin_home_address2 | TEXT | yes |  |  |
| kin_home_place | TEXT | yes |  |  |
| kin_home_city | TEXT | yes |  |  |
| kin_home_state | TEXT | yes |  |  |
| kin_home_country | TEXT | yes |  |  |
| kin_home_zip | TEXT | yes |  |  |
| kin_home_mobile | TEXT | yes |  |  |
| kin_home_phone | TEXT | yes |  |  |
| kin_home_fax | TEXT | yes |  |  |
| kin_home_email | TEXT | yes |  |  |
| kin_business_address1 | TEXT | yes |  |  |
| kin_business_address2 | TEXT | yes |  |  |
| kin_business_place | TEXT | yes |  |  |
| kin_business_city | TEXT | yes |  |  |
| kin_business_state | TEXT | yes |  |  |
| kin_business_country | TEXT | yes |  |  |
| kin_business_zip | TEXT | yes |  |  |
| kin_business_mobile | TEXT | yes |  |  |
| kin_business_phone | TEXT | yes |  |  |
| kin_business_fax | TEXT | yes |  |  |
| kin_business_email | TEXT | yes |  |  |
| blood_group | TEXT | yes |  |  |
| allergies | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

Indexes: `(deleted)`; `(full_name)`; `(phone)`.

#### `patient_documents`

Identification documents (national ID, Iqama, passport) per patient.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| sort | INTEGER | no | 0 |  |
| doc_type | TEXT | yes |  |  |
| doc_value | TEXT | yes |  |  |
| doc_issue_date | TEXT | yes |  |  |
| doc_valid_from | TEXT | yes |  |  |
| doc_valid_to | TEXT | yes |  |  |
| doc_issued_place | TEXT | yes |  |  |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

- Indexes: idx_patient_documents_deleted (deleted); idx_patient_documents_patient (patient_id)

#### `patient_insurance`

Insurance cover rows per patient (company, plan, policy, validity).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| sort | INTEGER | no | 0 |  |
| ins_tpa | TEXT | yes |  |  |
| ins_company | TEXT | yes |  |  |
| ins_plan | TEXT | yes |  |  |
| ins_code | TEXT | yes |  |  |
| ins_policy_number | TEXT | yes |  |  |
| ins_order | TEXT | yes |  |  |
| ins_membership_no | TEXT | yes |  |  |
| ins_employee_no | TEXT | yes |  |  |
| ins_dep_mem_no | TEXT | yes |  |  |
| ins_valid_from | TEXT | yes |  |  |
| ins_valid_to | TEXT | yes |  |  |
| ins_relation | TEXT | yes |  |  |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

- Indexes: idx_patient_insurance_deleted (deleted); idx_patient_insurance_patient (patient_id)

#### `patient_photos`

Removed or replaced patient photos, kept for restore.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| photo | TEXT | no |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

- Indexes: idx_patient_photos_deleted (deleted); ix_patient_photos_patient_id (patient_id)

### Appointments and encounters

#### `appointments`

Booked slots per doctor; may precede registration (unregistered name / mobile).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | yes |  | → patients |
| doctor_id | INTEGER | no |  | → doctors |
| appt_date | TEXT | no |  |  |
| appt_time | TEXT | no |  |  |
| status | TEXT | no | 'Scheduled' |  |
| reason | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| guest_name | TEXT | yes |  |  |
| guest_phone | TEXT | yes |  |  |
| guest_gender | TEXT | yes |  |  |
| guest_age | INTEGER | yes |  |  |

- Unique: (doctor_id, appt_date, appt_time)
- Checks: `CHECK (status IN ('Scheduled', 'Checked-in', 'Completed', 'Cancelled', 'No-show'))`
- Indexes: idx_appt_doctor_day (doctor_id, appt_date); idx_appt_patient (patient_id); uq_appt_slot (doctor_id, appt_date, appt_time)

#### `encounters`

A visit: OP, ER or IP. Token, visit type, payer, status, EMR completion.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| encounter_no | TEXT | no |  | unique |
| encounter_type | TEXT | no | 'OP' |  |
| patient_id | INTEGER | no |  | → patients |
| appointment_id | INTEGER | yes |  | → appointments, unique |
| doctor_id | INTEGER | no |  | → doctors |
| department_id | INTEGER | yes |  | → departments |
| clinic_id | INTEGER | yes |  | → clinics |
| visit_type | TEXT | no | 'New' |  |
| payer_type | TEXT | yes |  |  |
| insurance_id | INTEGER | yes |  | → patient_insurance |
| referral_source | TEXT | yes |  |  |
| referred_by | TEXT | yes |  |  |
| chief_complaint | TEXT | yes |  |  (shown as *Reason for visit*: from the appointment or typed at the desk; doctor only) |
| notes | TEXT | yes |  |  |
| status | TEXT | no | 'Open' |  |
| cancel_reason | TEXT | yes |  |  |
| encounter_at | TEXT | no | datetime('now', 'localtime') |  |
| closed_at | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| token_no | INTEGER | yes |  |  |
| called_at | TEXT | yes |  |  |
| call_count | INTEGER | no | 0 |  |
| doctor_note | TEXT | yes |  |  |
| doctor_note_by | INTEGER | yes |  | → users |
| doctor_note_at | TEXT | yes |  |  |
| encounter_type_id | INTEGER | yes |  | → encounter_types |
| encounter_type_name | TEXT | yes |  |  |
| er_bay | TEXT | yes |  |  |
| er_arrival_mode | TEXT | yes |  |  |
| er_trauma | INTEGER | no | 0 |  |
| er_mlc | INTEGER | no | 0 |  |
| er_mlc_no | TEXT | yes |  |  |
| er_mlc_note | TEXT | yes |  |  |
| er_disposition | TEXT | yes |  |  |
| er_disposition_note | TEXT | yes |  |  |
| er_disposition_at | TEXT | yes |  |  |
| er_disposition_by | INTEGER | yes |  | → users |
| couple_id | INTEGER | yes |  | → ivf_couples |
| partner_encounter_id | INTEGER | yes |  | → encounters |
| complaint_text | TEXT | yes |  |  |
| emr_completed_at | TEXT | yes |  |  |
| emr_completed_by | INTEGER | yes |  | → users |
| follow_up | TEXT | yes |  |  (Yes / No: the doctor's structured recommendation, empty when not recorded) |
| follow_up_interval | TEXT | yes |  |  (As needed / 3 days / 1 week / 2 weeks / 1 month / 3 months; set only when follow_up is Yes) |
| follow_up_advice | TEXT | yes |  |  (what the doctor told the patient to do and why) |
| follow_up_by | INTEGER | yes |  | → users |
| follow_up_at | TEXT | yes |  |  |

Indexes: `(couple_id)`; `(encounter_type_id)`; `(doctor_id, encounter_at)`; `(patient_id)`.

#### `encounter_complaints`

Chief complaints chosen for an encounter (name copied).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| encounter_id | INTEGER | no |  | → encounters |
| complaint_id | INTEGER | yes |  | → chief_complaints |
| name | TEXT | no |  |  |
| duration | INTEGER | yes |  |  |
| duration_unit | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |

- Indexes: idx_enc_complaints (encounter_id)

#### `encounter_diagnoses`

ICD-10 diagnoses of an encounter (code and text copied; primary / secondary, provisional / final).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| encounter_id | INTEGER | no |  | → encounters |
| patient_id | INTEGER | no |  | → patients |
| icd_id | INTEGER | yes |  | → icd10_codes |
| code | TEXT | no |  |  |
| description | TEXT | no |  |  |
| dx_type | TEXT | no | 'Secondary' |  |
| certainty | TEXT | no | 'Provisional' |  |
| remark | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| code_system | TEXT | no | 'ICD-10' |  |

Indexes: `(patient_id)`; `(encounter_id)`.

### Billing

#### `bills`

Invoices: per encounter (OP), pharmacy (PHM), the running IP account (IPB) or an IVF cycle's package charges (bill_type IVF,
IVB). Gross, discount, net, paid, status.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| bill_no | TEXT | no |  | unique |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| payer_type | TEXT | yes |  |  |
| insurance_id | INTEGER | yes |  | → patient_insurance |
| gross | REAL | no | 0 |  |
| discount | REAL | no | 0 |  |
| net | REAL | no | 0 |  |
| paid | REAL | no | 0 |  |
| status | TEXT | no | 'Unpaid' |  |
| cancel_reason | TEXT | yes |  |  |
| bill_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| transferred_to_bill_id | INTEGER | yes |  | → bills |
| bill_type | TEXT | no | 'Consultation' |  |
| price_list_id | INTEGER | yes |  | → price_lists |
| store_id | INTEGER | yes |  | → inv_stores |

Indexes: `(bill_at)`; `(encounter_id)`; `(patient_id)`.

#### `bill_items`

Invoice lines; service, medication or stock item with copied name, quantity and price.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| bill_id | INTEGER | no |  | → bills |
| service | TEXT | no |  |  |
| description | TEXT | no |  |  |
| qty | REAL | no | 1 |  |
| rate | REAL | no | 0 |  |
| amount | REAL | no | 0 |  |
| code_system | TEXT | yes |  |  |
| item_code | TEXT | yes |  |  |
| from_bill_id | INTEGER | yes |  | → bills |
| er_encounter_id | INTEGER | yes |  | → encounters |
| order_id | INTEGER | yes |  | → service_orders |
| medication_id | INTEGER | yes |  | → medications |
| item_id | INTEGER | yes |  | → drug_items |

Indexes: `(medication_id)`; `(order_id)`; `(bill_id)`.

#### `payments`

Money received on a bill (deposits included); refunds are negative.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| bill_id | INTEGER | no |  | → bills |
| amount | REAL | no |  |  |
| mode | TEXT | no |  |  |
| reference | TEXT | yes |  |  |
| paid_at | TEXT | no | datetime('now', 'localtime') |  |
| received_by | INTEGER | yes |  | → users |

- Indexes: idx_pay_bill (bill_id)

#### `price_lists`

Prices agreed with a payer: a payer type (`payer_type` list) and, for insurance, optionally one company
(`insurance_company` list); valid between two dates (open ends allowed). One active list in force per payer type /
company at a time. `price_lists.resolve` picks the company's list, else the payer type's general list.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| payer_type | TEXT | no |  |  |
| insurance_company | TEXT | yes |  |  |
| valid_from | TEXT | yes |  |  |
| valid_to | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| notes | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| updated_at | TEXT | yes |  |  |

#### `price_list_items`

A list's price for one service or one stock item (exactly one of the two). Absent = the master price applies.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| list_id | INTEGER | no |  | → price_lists |
| service_id | INTEGER | yes |  | → services |
| item_id | INTEGER | yes |  | → drug_items |
| price | REAL | no |  |  |

- Checks: `CHECK (price >= 0)`, `CHECK ((service_id IS NULL) != (item_id IS NULL))`
- Indexes: idx_price_list_items_list (list_id); uq_price_list_service (list_id, service_id) unique, partial;
  uq_price_list_item (list_id, item_id) unique, partial

### Clinical record (EMR and nursing)

#### `medications`

Prescriptions: generic → dose → optional brand or free text; active until stopped.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| drug | TEXT | no |  |  |
| dose | TEXT | yes |  |  |
| route | TEXT | yes |  |  |
| frequency | TEXT | yes |  |  |
| duration | TEXT | yes |  |  |
| instructions | TEXT | yes |  |  |
| start_date | TEXT | no | date('now', 'localtime') |  |
| status | TEXT | no | 'Active' |  |
| stop_reason | TEXT | yes |  |  |
| stopped_at | TEXT | yes |  |  |
| stopped_by | INTEGER | yes |  | → users |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| generic_id | INTEGER | yes |  | → drug_generics |
| dose_id | INTEGER | yes |  | → drug_doses |
| item_id | INTEGER | yes |  | → drug_items |
| dispense_status | TEXT | yes |  |  |
| dispense_note | TEXT | yes |  |  |
| bill_id | INTEGER | yes |  | → bills |
| order_set_id | INTEGER | yes |  | → order_sets (prescribed from an order set, phase 53b) |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

- Checks: `CHECK (status IN ('Active', 'Stopped'))`
- Indexes: idx_med_patient (patient_id, status); idx_medications_deleted (deleted); ix_medications_bill_id (bill_id); ix_medications_encounter_id (encounter_id)

#### `clinical_reports`

Uploaded / typed clinical reports.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| report_type | TEXT | no |  |  |
| title | TEXT | no |  |  |
| report_date | TEXT | no |  |  |
| result | TEXT | yes |  |  |
| abnormal | INTEGER | no | 0 |  |
| file | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

- Indexes: idx_clinical_reports_deleted (deleted); idx_report_patient (patient_id, report_date); ix_clinical_reports_encounter_id (encounter_id)

#### `nursing_intake`

The structured personal / social history taken by the nurse once per visit (one row kept and updated; shown to the doctor on the EMR chart and to the front office on the encounter). Marital status comes from the Settings dropdown list.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| encounter_id | INTEGER | no |  | → encounters, unique |
| patient_id | INTEGER | no |  | → patients |
| marital_status | TEXT | yes |  |  |
| occupation | TEXT | yes |  |  |
| smoking | TEXT | yes |  |  (Never / Former / Current / Unknown) |
| alcohol | TEXT | yes |  |  (Never / Former / Current / Unknown) |
| substance_use | TEXT | yes |  |  (Never / Former / Current / Unknown) |
| activity | TEXT | yes |  |  (Sedentary / Light / Moderate / Active / Unknown) |
| social_notes | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| updated_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |

- Indexes: idx_nursing_intake_patient (patient_id)

#### `vitals`

A set of vital signs recorded for an encounter.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| bp_systolic | INTEGER | yes |  |  |
| bp_diastolic | INTEGER | yes |  |  |
| pulse | INTEGER | yes |  |  |
| temperature | REAL | yes |  |  |
| resp_rate | INTEGER | yes |  |  |
| spo2 | INTEGER | yes |  |  |
| weight_kg | REAL | yes |  |  |
| height_cm | REAL | yes |  |  |
| blood_sugar | INTEGER | yes |  |  |
| pain_score | INTEGER | yes |  |  |
| fall_risk | TEXT | yes |  |  |
| triage_level | INTEGER | yes |  |  |
| notes | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |
| category_id | INTEGER | yes |  | → vital_categories |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |
| ews_score | INTEGER | yes |  | NEWS2 total (phase 53a); NULL when incomplete / not scored |
| ews_risk | TEXT | yes |  | Low / Low-medium / Medium / High / Incomplete / Not scored (under 16); NULL = no NEWS2 input in the set |
| ews_sepsis | INTEGER | no | 0 | sepsis screen positive |
| ews_detail | TEXT | yes |  | JSON: points per parameter, missing inputs, sepsis reason |

- Indexes: idx_vitals_deleted (deleted); idx_vitals_encounter (encounter_id); idx_vitals_patient (patient_id, recorded_at)
- Built-in vitals `consciousness` (ACVPU) and `oxygen` (Air / Oxygen) are the NEWS2 inputs besides RR, SpO₂, systolic
  BP, pulse and temperature; `nursing.add_ews_params` adds them to older databases. The score is stored when the set
  is saved (`ews.score_set`) and never recomputed.

#### `vital_values`

One value per vital parameter in a set.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| vitals_id | INTEGER | no |  | PK |
| param_id | INTEGER | no |  | PK |
| value_num | REAL | yes |  |  |
| value_text | TEXT | yes |  |  |

- Unique: (vitals_id, param_id)

#### `assessments`

A scored template (e.g. Morse Fall Scale) filled in for an encounter; questions copied.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| template_id | INTEGER | yes |  | → vital_templates |
| template_name | TEXT | no |  |  |
| total_score | REAL | no |  |  |
| result | TEXT | yes |  |  |
| flag | TEXT | no | '' |  |
| notes | TEXT | yes |  |  |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| recorded_by | INTEGER | yes |  | → users |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

- Indexes: idx_assessments_deleted (deleted); idx_assessments_encounter (encounter_id); idx_assessments_patient (patient_id, recorded_at)

#### `assessment_answers`

The answers of an assessment.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| assessment_id | INTEGER | no |  | PK |
| sort_order | INTEGER | no |  | PK |
| question | TEXT | no |  |  |
| answer | TEXT | no |  |  |
| score | REAL | no |  |  |

- Unique: (assessment_id, sort_order)

#### `clinical_notes`

Template notes (doctor, nurse, round notes) with copied structure and JSON values; verification.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| template_id | INTEGER | yes |  | → form_templates |
| template_name | TEXT | no |  |  |
| template_type | TEXT | no |  |  |
| claim_applicable | INTEGER | no | 0 |  |
| structure | TEXT | no |  |  |
| vals | TEXT | no | '{}' |  |
| status | TEXT | no | 'Saved' |  |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| recorded_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| verified_at | TEXT | yes |  |  |
| verified_by | INTEGER | yes |  | → users |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

- Indexes: idx_clinical_notes_deleted (deleted); idx_clinical_notes_encounter (encounter_id); idx_clinical_notes_patient (patient_id, recorded_at)

#### `patient_allergies`

Allergies to a generic, drug class, food or other; severity = worst active reaction; NKA lives on `patients`.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| allergen_type | TEXT | no |  |  |
| allergen | TEXT | no |  |  |
| generic_id | INTEGER | yes |  | → drug_generics |
| drug_class | TEXT | yes |  |  |
| severity | TEXT | no |  |  |
| reaction | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| status | TEXT | no | 'Active' |  |
| status_reason | TEXT | yes |  |  |
| status_by | INTEGER | yes |  | → users |
| status_at | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Checks: `CHECK (allergen_type IN ('Drug', 'Drug class', 'Food', 'Other'))`; `CHECK (severity IN ('Mild', 'Moderate', 'Severe', 'Life-threatening'))`; `CHECK (status IN ('Active', 'Resolved', 'Entered in error'))`
- Indexes: idx_allergy_patient (patient_id, status)

#### `allergy_reactions`

Reactions of an allergy, each with its severity.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| allergy_id | INTEGER | no |  | → patient_allergies |
| reaction | TEXT | no |  |  |
| severity | TEXT | no |  |  |
| status | TEXT | no | 'Active' |  |
| status_reason | TEXT | yes |  |  |
| status_by | INTEGER | yes |  | → users |
| status_at | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Checks: `CHECK (severity IN ('Mild', 'Moderate', 'Severe', 'Life-threatening'))`; `CHECK (status IN ('Active', 'Entered in error'))`
- Indexes: idx_allergy_reactions (allergy_id, status)

#### `allergy_overrides`

Reason given for prescribing or dispensing despite an allergy match.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| allergy_id | INTEGER | no |  | → patient_allergies |
| context | TEXT | no |  |  |
| medication_id | INTEGER | yes |  | → medications |
| bill_id | INTEGER | yes |  | → bills |
| drug | TEXT | no |  |  |
| allergy | TEXT | no |  |  |
| reason | TEXT | no |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Checks: `CHECK (context IN ('Prescribe', 'Dispense'))`
- Indexes: idx_allergy_override_patient (patient_id)

#### `prescribing_overrides`

Reason given for prescribing despite an interaction or duplicate therapy.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| medication_id | INTEGER | yes |  | → medications |
| kind | TEXT | no |  |  |
| severity | TEXT | no |  |  |
| drug | TEXT | no |  |  |
| with_drug | TEXT | no |  |  |
| detail | TEXT | no |  |  |
| reason | TEXT | no |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Checks: `CHECK (kind IN ('Interaction', 'Duplicate'))`
- Indexes: idx_rx_override_med (medication_id); idx_rx_override_patient (patient_id)

### Clinical masters

#### `vital_params`

Vital signs that can be recorded (code, unit, normal range).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| code | TEXT | no |  | unique |
| name | TEXT | no |  |  |
| short_name | TEXT | yes |  |  |
| unit | TEXT | yes |  |  |
| input_type | TEXT | no | 'number' |  |
| decimals | INTEGER | no | 0 |  |
| min_value | REAL | yes |  |  |
| max_value | REAL | yes |  |  |
| normal_low | REAL | yes |  |  |
| normal_high | REAL | yes |  |  |
| critical_low | REAL | yes |  |  |
| critical_high | REAL | yes |  |  |
| options | TEXT | yes |  |  |
| abnormal_options | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| builtin | INTEGER | no | 0 |  |
| is_mandatory | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

#### `vital_categories`

Sets of vitals per setting (General OP, Emergency triage).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| triage | INTEGER | no | 0 |  |
| encounter_type | TEXT | yes |  |  |
| department_id | INTEGER | yes |  | → departments |
| is_default | INTEGER | no | 0 |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

#### `vital_category_params`

Which vitals a category contains, in order.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| category_id | INTEGER | no |  | PK |
| param_id | INTEGER | no |  | PK |

- Unique: (category_id, param_id)

#### `vital_templates`

Scored questionnaires.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| description | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

#### `vital_template_questions`

Questions of a scored template.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| template_id | INTEGER | no |  | → vital_templates |
| question | TEXT | no |  |  |
| sort_order | INTEGER | no | 0 |  |

#### `vital_template_answers`

Answers and their scores.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| question_id | INTEGER | no |  | → vital_template_questions |
| answer | TEXT | no |  |  |
| score | REAL | no | 0 |  |
| sort_order | INTEGER | no | 0 |  |

#### `vital_template_bands`

Score bands and their interpretation.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| template_id | INTEGER | no |  | → vital_templates |
| min_score | REAL | yes |  |  |
| max_score | REAL | yes |  |  |
| result | TEXT | no |  |  |
| flag | TEXT | no | '' |  |

#### `form_templates`

Form-builder templates for EMR and nursing notes.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| template_type | TEXT | no |  |  |
| visit_type | TEXT | no | 'ALL' |  |
| verification_required | INTEGER | no | 0 |  |
| claim_applicable | INTEGER | no | 0 |  |
| copy_note | INTEGER | no | 0 |  |
| genders | TEXT | yes |  |  |
| age_from | INTEGER | yes |  |  |
| age_from_unit | TEXT | yes |  |  |
| age_to | INTEGER | yes |  |  |
| age_to_unit | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| updated_at | TEXT | yes |  |  |

#### `form_headings`

Headings of a template; layout as JSON.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| template_id | INTEGER | no |  | → form_templates |
| heading | TEXT | no |  |  |
| confidential | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| genders | TEXT | yes |  |  |
| age_from | INTEGER | yes |  |  |
| age_from_unit | TEXT | yes |  |  |
| age_to | INTEGER | yes |  |  |
| age_to_unit | TEXT | yes |  |  |
| layout | TEXT | no | '[]' |  |
| sort_order | INTEGER | no | 0 |  |

- Indexes: idx_form_headings_template (template_id, sort_order)

#### `chief_complaints`

Chief complaint master.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| code | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

#### `icd10_codes`

ICD-10 codes (seeded subset, CSV import).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| code | TEXT | no |  |  |
| description | TEXT | no |  |  |
| active | INTEGER | no | 1 |  |
| code_system | TEXT | no | 'ICD-10' |  |

#### `drug_interactions`

Interaction pairs (generic or drug-class sides) with severity and advice.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| a_type | TEXT | no |  |  |
| a_value | TEXT | no |  |  |
| b_type | TEXT | no |  |  |
| b_value | TEXT | no |  |  |
| severity | TEXT | no |  |  |
| effect | TEXT | no |  |  |
| advice | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Checks: `CHECK (a_type IN ('Generic', 'Drug class'))`; `CHECK (b_type IN ('Generic', 'Drug class'))`; `CHECK (severity IN ('Minor', 'Moderate', 'Major', 'Contraindicated'))`

### Services and orders

#### `service_categories`

Lab, Radiology, Cardiology, OP Procedures, Surgery; worklist section and department.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| code | TEXT | yes |  |  |
| department_id | INTEGER | yes |  | → departments |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| section | TEXT | yes |  |  |

#### `service_subcategories`

Sub-categories of a category.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| category_id | INTEGER | no |  | → service_categories |
| name | TEXT | no |  |  |
| code | TEXT | yes |  |  |
| department_id | INTEGER | yes |  | → departments |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

- Unique: (category_id, name)

#### `services`

Orderable services with code and price.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| code | TEXT | no |  | unique |
| name | TEXT | no |  |  |
| category_id | INTEGER | no |  | → service_categories |
| subcategory_id | INTEGER | yes |  | → service_subcategories |
| department_id | INTEGER | yes |  | → departments |
| price | REAL | no | 0 |  |
| instructions | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| sbs_code | TEXT | yes |  |  |
| surgery_grade | TEXT | yes |  |  |
| surgery_minutes | INTEGER | yes |  |  |
| sample_type | TEXT | yes |  |  |

Indexes: `(category_id, subcategory_id)`.

#### `service_orders`

Services ordered for an encounter (name, price copied); requisition number, priority, billing and work status.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| order_no | TEXT | no |  |  |
| encounter_id | INTEGER | no |  | → encounters |
| patient_id | INTEGER | no |  | → patients |
| service_id | INTEGER | yes |  | → services |
| service_code | TEXT | no |  |  |
| service_name | TEXT | no |  |  |
| category_name | TEXT | no |  |  |
| subcategory_name | TEXT | yes |  |  |
| department_id | INTEGER | yes |  | → departments |
| qty | INTEGER | no | 1 |  |
| rate | REAL | no | 0 |  |
| amount | REAL | no | 0 |  |
| priority | TEXT | no | 'Routine' |  |
| note | TEXT | yes |  |  |
| status | TEXT | no | 'Ordered' |  |
| bill_id | INTEGER | yes |  | → bills |
| ordered_by | INTEGER | yes |  | → users |
| ordered_at | TEXT | no | datetime('now', 'localtime') |  |
| cancelled_by | INTEGER | yes |  | → users |
| cancelled_at | TEXT | yes |  |  |
| cancel_reason | TEXT | yes |  |  |
| work_status | TEXT | yes |  |  |
| work_note | TEXT | yes |  |  |
| sample_id | INTEGER | yes |  | → lab_samples |
| accession_no | TEXT | yes |  |  |
| resource_id | INTEGER | yes |  | → diag_resources |
| acknowledged_by | INTEGER | yes |  | → users |
| acknowledged_at | TEXT | yes |  |  |
| arrived_at | TEXT | yes |  |  |
| started_by | INTEGER | yes |  | → users |
| started_at | TEXT | yes |  |  |
| completed_by | INTEGER | yes |  | → users |
| completed_at | TEXT | yes |  |  |
| price_list_id | INTEGER | yes |  | → price_lists |
| order_set_id | INTEGER | yes |  | → order_sets (ordered from an order set, phase 53b) |

- Indexes: idx_orders_encounter (encounter_id); idx_orders_no (order_no); idx_orders_patient (patient_id, ordered_at); ix_service_orders_bill_id (bill_id); ix_service_orders_sample_id (sample_id)

#### `order_sets`

Order sets for CPOE (phase 53b): Master → Order Sets. Never deleted (active flag).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | UNIQUE (NOCASE) |
| description | TEXT | yes |  |  |
| department_id | INTEGER | yes |  | → departments (suggested for its visits) |
| diagnosis_codes | TEXT | yes |  | ICD-10 prefixes, comma separated (suggested for matching diagnoses) |
| active | INTEGER | no | 1 |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| updated_at | TEXT | yes |  |  |

#### `order_set_lines`

The services and medicines of a set (definitions, not clinical records: removed lines are deleted).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| set_id | INTEGER | no |  | → order_sets |
| kind | TEXT | no |  | CHECK service / medicine |
| service_id | INTEGER | yes |  | → services |
| qty | INTEGER | no | 1 |  |
| priority, note | TEXT | yes |  | service: Routine / Urgent / STAT, clinical note |
| generic_id, dose_id, item_id | INTEGER | yes |  | → drug_generics / drug_doses / drug_items |
| drug, dose, route, frequency, duration, instructions | TEXT | yes |  | medicine |
| sort_order | INTEGER | no | 0 |  |

- Indexes: idx_order_set_lines_set (set_id, sort_order)

### Diagnostics (lab, radiology, cardiology)

#### `lab_parameters`

Result parameters of a lab service: unit, reference and critical ranges, options.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| service_id | INTEGER | no |  | → services |
| name | TEXT | no |  |  |
| unit | TEXT | yes |  |  |
| value_type | TEXT | no | 'Numeric' |  |
| options | TEXT | yes |  |  |
| ref_low | REAL | yes |  |  |
| ref_high | REAL | yes |  |  |
| ref_text | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| loinc_code | TEXT | yes |  |  |
| crit_low | REAL | yes |  |  |
| crit_high | REAL | yes |  |  |
| crit_options | TEXT | yes |  |  |

Indexes: `(service_id, sort_order)`.

#### `diag_resources`

Rooms / machines performing imaging and cardiology services.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| section | TEXT | no |  |  |
| name | TEXT | no |  |  |
| modality | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

- Unique: (section, name)

#### `diag_settings`

Per section: authorisation levels (1–3), PACS link, critical escalation minutes.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| section | TEXT | no |  | PK |
| auth_levels | INTEGER | no | 1 |  |
| level1_name | TEXT | yes |  |  |
| level2_name | TEXT | yes |  |  |
| level3_name | TEXT | yes |  |  |
| distinct_users | INTEGER | no | 1 |  |
| pacs_url | TEXT | yes |  |  |
| crit_escalate_min | INTEGER | no | 30 |  |
| label_size | TEXT | no | '50x25' | Laboratory: sample label size (50x25 / 38x25 / 60x40 mm) |

#### `lab_samples`

Samples per type per collection: collect → dispatch → accept / reject; recollection chain.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| sample_no | TEXT | no |  | unique |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| sample_type | TEXT | yes |  |  |
| status | TEXT | no | 'Collected' |  |
| collected_by | INTEGER | yes |  | → users |
| collected_at | TEXT | no | datetime('now', 'localtime') |  |
| dispatched_by | INTEGER | yes |  | → users |
| dispatched_at | TEXT | yes |  |  |
| accepted_by | INTEGER | yes |  | → users |
| accepted_at | TEXT | yes |  |  |
| rejected_by | INTEGER | yes |  | → users |
| rejected_at | TEXT | yes |  |  |
| reject_reason | TEXT | yes |  |  |
| recollect_of | INTEGER | yes |  | → lab_samples |
| reject_code | TEXT | yes |  |  |
| rejected_stage | TEXT | yes |  |  |

- Indexes: idx_lab_samples_status (status, collected_at); ix_lab_samples_encounter_id (encounter_id); ix_lab_samples_collected_at (collected_at)

#### `lab_sample_tests`

Every test a sample carried (kept after rejection).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| sample_id | INTEGER | no |  | PK |
| order_id | INTEGER | no |  | PK |

- Unique: (sample_id, order_id)
- Indexes: idx_lab_sample_tests_order (order_id)

#### `diag_results`

Result of an order: values and / or report, status through authorisation.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| order_id | INTEGER | no |  | → service_orders · unique |
| section | TEXT | no |  |  |
| source | TEXT | no | 'Manual' |  |
| findings | TEXT | yes |  |  |
| impression | TEXT | yes |  |  |
| comment | TEXT | yes |  |  |
| status | TEXT | no | 'Draft' |  |
| levels_required | INTEGER | no | 1 |  |
| level_done | INTEGER | no | 0 |  |
| returned_reason | TEXT | yes |  |  |
| entered_by | INTEGER | yes |  | → users |
| entered_at | TEXT | no | datetime('now', 'localtime') |  |
| submitted_at | TEXT | yes |  |  |
| authorised_at | TEXT | yes |  |  |

- Indexes: idx_diag_results_status (section, status)

#### `diag_result_values`

Parameter values with flags (H, L, HH, LL, C).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| result_id | INTEGER | no |  | → diag_results |
| parameter_id | INTEGER | yes |  | → lab_parameters |
| name | TEXT | no |  |  |
| unit | TEXT | yes |  |  |
| value | TEXT | yes |  |  |
| ref_range | TEXT | yes |  |  |
| flag | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |

- Indexes: idx_diag_values_result (result_id)

#### `diag_result_auth`

Authorisation trail per level.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| result_id | INTEGER | no |  | → diag_results |
| level | INTEGER | no |  |  |
| action | TEXT | no |  |  |
| remark | TEXT | yes |  |  |
| user_id | INTEGER | no |  | → users |
| at | TEXT | no | datetime('now', 'localtime') |  |

- Indexes: idx_diag_auth_result (result_id)

#### `diag_result_files`

Files attached to a result.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| result_id | INTEGER | no |  | → diag_results |
| file | TEXT | no |  |  |
| original_name | TEXT | yes |  |  |
| kind | TEXT | no | 'image' |  |
| uploaded_by | INTEGER | yes |  | → users |
| uploaded_at | TEXT | no | datetime('now', 'localtime') |  |

- Indexes: ix_diag_result_files_result_id (result_id)

#### `critical_alerts`

Critical result workflow: Open → Notified → Acknowledged; escalation.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| result_id | INTEGER | no |  | → diag_results · unique |
| order_id | INTEGER | no |  | → service_orders |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| doctor_id | INTEGER | yes |  | → doctors |
| summary | TEXT | no |  |  |
| status | TEXT | no | 'Open' |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| notified_by | INTEGER | yes |  | → users |
| notified_at | TEXT | yes |  |  |
| notified_to | TEXT | yes |  |  |
| notify_method | TEXT | yes |  |  |
| read_back | INTEGER | no | 0 |  |
| notify_note | TEXT | yes |  |  |
| acknowledged_by | INTEGER | yes |  | → users |
| acknowledged_at | TEXT | yes |  |  |
| ack_note | TEXT | yes |  |  |
| escalated_by | INTEGER | yes |  | → users |
| escalated_at | TEXT | yes |  |  |
| escalated_to | TEXT | yes |  |  |
| escalate_note | TEXT | yes |  |  |

- Indexes: idx_critical_patient (patient_id, status); idx_critical_status (status, created_at); ix_critical_alerts_order_id (order_id)

### Drugs and items

#### `drug_generics`

Generic names with drug class.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| code | TEXT | yes |  |  |
| drug_class | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |

#### `drug_doses`

Recommended doses (strength, form, route, frequency) of a generic.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| generic_id | INTEGER | no |  | → drug_generics |
| strength | TEXT | no |  |  |
| dosage_form | TEXT | no |  |  |
| route | TEXT | yes |  |  |
| default_dose | TEXT | yes |  |  |
| default_frequency | TEXT | yes |  |  |
| default_duration | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

- Unique: (generic_id, strength, dosage_form)
- Indexes: idx_drug_doses_generic (generic_id, sort_order)

#### `drug_items`

Item Master: medicines (brands of a dose) and every other stocked item; tax group, prices.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| dose_id | INTEGER | yes |  | → drug_doses |
| code | TEXT | yes |  | unique |
| brand_name | TEXT | no |  |  |
| manufacturer | TEXT | yes |  |  |
| pack | TEXT | yes |  |  |
| price | REAL | no | 0 |  |
| active | INTEGER | no | 1 |  |
| item_type | TEXT | no | 'Medicine' |  |
| uom | TEXT | yes |  |  |
| tax_group_id | INTEGER | yes |  | → tax_groups |
| hsn_code | TEXT | yes |  |  |
| reorder_level | REAL | no | 0 |  |
| track_expiry | INTEGER | no | 1 |  |
| barcode | TEXT | yes |  | unique |
| sfda_code | TEXT | yes |  |  |

Indexes: `(dose_id)`.

### Inventory and purchasing

#### `inv_stores`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| code | TEXT | yes |  |  |
| store_type | TEXT | no | 'Sub' |  |
| is_pharmacy | INTEGER | no | 0 |  |
| department_id | INTEGER | yes |  | → departments |
| active | INTEGER | no | 1 |  |
| main_store_id | INTEGER | yes |  | → inv_stores |
| pharmacy_panel | TEXT | yes |  |  |
| is_blood_bank | INTEGER | no | 0 |  |
| is_cssd | INTEGER | no | 0 |  |

#### `tax_groups`

Tax groups (e.g. VAT 15%).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

#### `tax_components`

Components of a tax group.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| group_id | INTEGER | no |  | → tax_groups |
| name | TEXT | no |  |  |
| rate | REAL | no | 0 |  |
| sort_order | INTEGER | no | 0 |  |

- Indexes: ix_tax_components_group_id (group_id)

#### `vendors`

Supplier master.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| code | TEXT | no |  | unique |
| name | TEXT | no |  |  |
| contact_person | TEXT | yes |  |  |
| phone | TEXT | yes |  |  |
| email | TEXT | yes |  |  |
| address | TEXT | yes |  |  |
| tax_no | TEXT | yes |  |  |
| payment_terms_days | INTEGER | no | 30 |  |
| bank_details | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

#### `vendor_contracts`

Contracts with vendors and validity.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| vendor_id | INTEGER | no |  | → vendors |
| contract_no | TEXT | yes |  |  |
| title | TEXT | no |  |  |
| start_date | TEXT | no |  |  |
| end_date | TEXT | no |  |  |
| terms | TEXT | yes |  |  |
| file | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

#### `vendor_prices`

Agreed item prices per vendor.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| vendor_id | INTEGER | no |  | → vendors |
| item_id | INTEGER | no |  | → drug_items |
| rate | REAL | no |  |  |
| discount_pct | REAL | no | 0 |  |
| valid_from | TEXT | no |  |  |
| valid_to | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |

- Indexes: idx_vendor_prices (item_id, vendor_id)

#### `vendor_evaluations`

Periodic vendor scores.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| vendor_id | INTEGER | no |  | → vendors |
| period_from | TEXT | no |  |  |
| period_to | TEXT | no |  |  |
| quality | INTEGER | no |  |  |
| delivery | INTEGER | no |  |  |
| price | INTEGER | no |  |  |
| service | INTEGER | no |  |  |
| remarks | TEXT | yes |  |  |
| evaluated_by | INTEGER | yes |  | → users |
| evaluated_at | TEXT | no | datetime('now', 'localtime') |  |

#### `purchase_requests`

Purchase requests (PR).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pr_no | TEXT | no |  | unique |
| store_id | INTEGER | no |  | → inv_stores |
| required_by | TEXT | yes |  |  |
| priority | TEXT | no | 'Normal' |  |
| remarks | TEXT | yes |  |  |
| status | TEXT | no | 'Draft' |  |
| decision_note | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| approved_by | INTEGER | yes |  | → users |
| approved_at | TEXT | yes |  |  |

#### `pr_lines`

PR lines.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pr_id | INTEGER | no |  | → purchase_requests |
| item_id | INTEGER | no |  | → drug_items |
| qty | REAL | no |  |  |
| remarks | TEXT | yes |  |  |

- Indexes: ix_pr_lines_pr_id (pr_id)

#### `rfqs`

Requests for quotation.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| rfq_no | TEXT | no |  | unique |
| pr_id | INTEGER | yes |  | → purchase_requests |
| store_id | INTEGER | no |  | → inv_stores |
| due_date | TEXT | yes |  |  |
| remarks | TEXT | yes |  |  |
| status | TEXT | no | 'Open' |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

#### `rfq_lines`

RFQ lines.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| rfq_id | INTEGER | no |  | → rfqs |
| item_id | INTEGER | no |  | → drug_items |
| qty | REAL | no |  |  |
| pr_line_id | INTEGER | yes |  | → pr_lines |

- Indexes: ix_rfq_lines_rfq_id (rfq_id)

#### `rfq_vendors`

Vendors invited to an RFQ.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| rfq_id | INTEGER | no |  | → rfqs |
| vendor_id | INTEGER | no |  | → vendors |
| quote_ref | TEXT | yes |  |  |
| quoted_at | TEXT | yes |  |  |
| delivery_days | INTEGER | yes |  |  |
| remarks | TEXT | yes |  |  |

- Unique: (rfq_id, vendor_id)

#### `rfq_quotes`

Quoted price per RFQ line and vendor; selection.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| rfq_line_id | INTEGER | no |  | → rfq_lines |
| vendor_id | INTEGER | no |  | → vendors |
| rate | REAL | no |  |  |
| discount_pct | REAL | no | 0 |  |
| tax_group_id | INTEGER | yes |  | → tax_groups |
| selected | INTEGER | no | 0 |  |

- Unique: (rfq_line_id, vendor_id)

#### `purchase_orders`

Purchase orders (PO).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| po_no | TEXT | no |  | unique |
| vendor_id | INTEGER | no |  | → vendors |
| store_id | INTEGER | no |  | → inv_stores |
| pr_id | INTEGER | yes |  | → purchase_requests |
| rfq_id | INTEGER | yes |  | → rfqs |
| order_date | TEXT | no | date('now', 'localtime') |  |
| expected_date | TEXT | yes |  |  |
| terms | TEXT | yes |  |  |
| remarks | TEXT | yes |  |  |
| status | TEXT | no | 'Draft' |  |
| gross | REAL | no | 0 |  |
| discount | REAL | no | 0 |  |
| tax | REAL | no | 0 |  |
| net | REAL | no | 0 |  |
| decision_note | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| approved_by | INTEGER | yes |  | → users |
| approved_at | TEXT | yes |  |  |

#### `po_lines`

PO lines with ordered and received quantities.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| po_id | INTEGER | no |  | → purchase_orders |
| item_id | INTEGER | no |  | → drug_items |
| qty | REAL | no |  |  |
| rate | REAL | no | 0 |  |
| discount_pct | REAL | no | 0 |  |
| tax_group_id | INTEGER | yes |  | → tax_groups |
| tax_rate | REAL | no | 0 |  |
| tax_amount | REAL | no | 0 |  |
| tax_detail | TEXT | yes |  |  |
| amount | REAL | no | 0 |  |
| received_qty | REAL | no | 0 |  |
| pr_line_id | INTEGER | yes |  | → pr_lines |

- Indexes: ix_po_lines_po_id (po_id)

#### `grns`

Goods receipt notes.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| grn_no | TEXT | no |  | unique |
| po_id | INTEGER | yes |  | → purchase_orders |
| vendor_id | INTEGER | no |  | → vendors |
| store_id | INTEGER | no |  | → inv_stores |
| supplier_doc_no | TEXT | yes |  |  |
| supplier_doc_date | TEXT | yes |  |  |
| received_date | TEXT | no | date('now', 'localtime') |  |
| remarks | TEXT | yes |  |  |
| status | TEXT | no | 'Draft' |  |
| gross | REAL | no | 0 |  |
| discount | REAL | no | 0 |  |
| tax | REAL | no | 0 |  |
| net | REAL | no | 0 |  |
| invoice_id | INTEGER | yes |  | → supplier_invoices |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| approved_by | INTEGER | yes |  | → users |
| approved_at | TEXT | yes |  |  |
| consignment | INTEGER | no | 0 |  |

- Indexes: ix_grns_po_id (po_id)

#### `grn_lines`

GRN lines: batch, expiry, free and rejected quantities.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| grn_id | INTEGER | no |  | → grns |
| po_line_id | INTEGER | yes |  | → po_lines |
| item_id | INTEGER | no |  | → drug_items |
| batch_no | TEXT | yes |  |  |
| expiry_date | TEXT | yes |  |  |
| qty | REAL | no |  |  |
| free_qty | REAL | no | 0 |  |
| rejected_qty | REAL | no | 0 |  |
| rate | REAL | no | 0 |  |
| discount_pct | REAL | no | 0 |  |
| tax_group_id | INTEGER | yes |  | → tax_groups |
| tax_rate | REAL | no | 0 |  |
| tax_amount | REAL | no | 0 |  |
| tax_detail | TEXT | yes |  |  |
| amount | REAL | no | 0 |  |
| mrp | REAL | yes |  |  |
| batch_id | INTEGER | yes |  | → stock_batches |

- Indexes: ix_grn_lines_grn_id (grn_id)

#### `stock_batches`

On-hand quantity per store, item and batch, with expiry and prices.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| store_id | INTEGER | no |  | → inv_stores |
| item_id | INTEGER | no |  | → drug_items |
| batch_no | TEXT | yes |  |  |
| expiry_date | TEXT | yes |  |  |
| qty | REAL | no | 0 |  |
| cost_rate | REAL | no | 0 |  |
| mrp | REAL | yes |  |  |
| vendor_id | INTEGER | yes |  | → vendors |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| sale_price | REAL | yes |  |  |
| tax_group_id | INTEGER | yes |  | → tax_groups |
| consignment | INTEGER | no | 0 |  |

- Indexes: idx_stock_batches (store_id, item_id, expiry_date)

#### `stock_moves`

Stock ledger: every quantity change with its reason and reference.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| at | TEXT | no | datetime('now', 'localtime') |  |
| store_id | INTEGER | no |  | → inv_stores |
| item_id | INTEGER | no |  | → drug_items |
| batch_id | INTEGER | yes |  | → stock_batches |
| qty | REAL | no |  |  |
| kind | TEXT | no |  |  |
| ref_no | TEXT | yes |  |  |
| ref_id | INTEGER | yes |  |  |
| note | TEXT | yes |  |  |
| user_id | INTEGER | yes |  | → users |
| invoice_id | INTEGER | yes |  | → supplier_invoices |

- Indexes: idx_stock_moves (item_id, store_id, at); ix_stock_moves_batch_id (batch_id); ix_stock_moves_invoice_id (invoice_id)

#### `purchase_returns`

Returns to supplier (debit notes).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| return_no | TEXT | no |  | unique |
| vendor_id | INTEGER | no |  | → vendors |
| store_id | INTEGER | no |  | → inv_stores |
| grn_id | INTEGER | yes |  | → grns |
| reason | TEXT | no |  |  |
| status | TEXT | no | 'Draft' |  |
| tax | REAL | no | 0 |  |
| net | REAL | no | 0 |  |
| invoice_id | INTEGER | yes |  | → supplier_invoices |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| approved_by | INTEGER | yes |  | → users |
| approved_at | TEXT | yes |  |  |
| consignment | INTEGER | no | 0 |  |

#### `purchase_return_lines`

Return lines.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| return_id | INTEGER | no |  | → purchase_returns |
| batch_id | INTEGER | no |  | → stock_batches |
| item_id | INTEGER | no |  | → drug_items |
| qty | REAL | no |  |  |
| rate | REAL | no | 0 |  |
| tax_rate | REAL | no | 0 |  |
| tax_amount | REAL | no | 0 |  |
| tax_detail | TEXT | yes |  |  |
| amount | REAL | no | 0 |  |

- Indexes: ix_purchase_return_lines_return_id (return_id)

#### `supplier_invoices`

Supplier invoices matched to GRNs.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| doc_no | TEXT | no |  | unique |
| vendor_id | INTEGER | no |  | → vendors |
| supplier_invoice_no | TEXT | no |  |  |
| invoice_date | TEXT | no |  |  |
| due_date | TEXT | yes |  |  |
| grn_total | REAL | no | 0 |  |
| invoice_amount | REAL | no | 0 |  |
| returns_total | REAL | no | 0 |  |
| payable | REAL | no | 0 |  |
| paid | REAL | no | 0 |  |
| status | TEXT | no | 'Pending' |  |
| remarks | TEXT | yes |  |  |
| decision_note | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| approved_by | INTEGER | yes |  | → users |
| approved_at | TEXT | yes |  |  |
| consignment | INTEGER | no | 0 |  |

#### `supplier_payments`

Payments to suppliers.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pay_no | TEXT | no |  | unique |
| invoice_id | INTEGER | no |  | → supplier_invoices |
| vendor_id | INTEGER | no |  | → vendors |
| amount | REAL | no |  |  |
| mode | TEXT | no |  |  |
| reference | TEXT | yes |  |  |
| paid_on | TEXT | no | date('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Indexes: ix_supplier_payments_invoice_id (invoice_id)

#### `stock_transfers`

Transfers Main → Sub (optionally fulfilling a store request).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| transfer_no | TEXT | no |  | unique |
| from_store_id | INTEGER | no |  | → inv_stores |
| to_store_id | INTEGER | no |  | → inv_stores |
| remarks | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| request_id | INTEGER | yes |  | → store_requests |

#### `stock_adjustments`

Stock adjustments and expiry write-offs.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| adj_no | TEXT | no |  | unique |
| store_id | INTEGER | no |  | → inv_stores |
| reason | TEXT | no |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

#### `stock_entries`

Manual stock entry (opening stock, local purchase).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| entry_no | TEXT | no |  | unique |
| store_id | INTEGER | no |  | → inv_stores |
| vendor_id | INTEGER | yes |  | → vendors |
| reference | TEXT | yes |  |  |
| remarks | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

#### `store_requests`

Sub-store requests to its main store.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| req_no | TEXT | no |  | unique |
| from_store_id | INTEGER | no |  | → inv_stores |
| to_store_id | INTEGER | no |  | → inv_stores |
| priority | TEXT | no | 'Normal' |  |
| remarks | TEXT | yes |  |  |
| status | TEXT | no | 'Pending' |  |
| decision_note | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| closed_by | INTEGER | yes |  | → users |
| closed_at | TEXT | yes |  |  |

#### `store_request_lines`

Requested and issued quantities.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → store_requests |
| item_id | INTEGER | no |  | → drug_items |
| qty | REAL | no |  |  |
| issued_qty | REAL | no | 0 |  |
| remarks | TEXT | yes |  |  |

- Indexes: ix_store_request_lines_request_id (request_id)

#### `dispense_batches`

Batches a dispensed bill line was taken from (for returns).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| bill_item_id | INTEGER | no |  | → bill_items |
| batch_id | INTEGER | no |  | → stock_batches |
| qty | REAL | no |  |  |

- Indexes: ix_dispense_batches_bill_item_id (bill_item_id)

### Inpatients (IPD)

#### `ip_bed_categories`

Bed categories: charge basis (per day / per hour), rate, minimum hours, deposit.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| charge_basis | TEXT | no | 'Per day' |  |
| rate | REAL | no | 0 |  |
| min_hours | INTEGER | no | 1 |  |
| deposit_required | INTEGER | no | 0 |  |
| deposit_amount | REAL | no | 0 |  |
| active | INTEGER | no | 1 |  |
| sbs_code | TEXT | yes |  |  |
| surgery_pct | REAL | no | 0 |  |

#### `ip_buildings`

Buildings.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| code | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |

#### `ip_floors`

Floors of a building.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| building_id | INTEGER | no |  | → ip_buildings |
| name | TEXT | no |  |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

- Unique: (building_id, name)

#### `ip_stations`

Nursing stations on a floor.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| code | TEXT | yes |  |  |
| floor_id | INTEGER | yes |  | → ip_floors |
| active | INTEGER | no | 1 |  |
| store_id | INTEGER | yes |  | → inv_stores (sub-store for patient indents) |

#### `ip_wards`

Units / wards of a station (beds directly, e.g. ICU).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| station_id | INTEGER | no |  | → ip_stations |
| department_id | INTEGER | yes |  | → departments |
| floor | TEXT | yes |  |  |
| gender | TEXT | no | 'Any' | Any / Male / Female: who the unit takes (set by name on upgrade) |
| active | INTEGER | no | 1 |  |

#### `ip_rooms`

Rooms of a station (Single / Dual / Triple / Multi).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| station_id | INTEGER | no |  | → ip_stations |
| room_no | TEXT | no |  |  |
| occupancy | TEXT | no | 'Single' |  |
| capacity | INTEGER | no | 1 |  |
| department_id | INTEGER | yes |  | → departments |
| gender | TEXT | no | 'Any' | Any / Male / Female (hard rule); an Any shared room prefers its occupants' gender |
| active | INTEGER | no | 1 |  |

- Unique: (station_id, room_no)
- Checks: `CHECK (occupancy IN ('Single', 'Dual', 'Triple', 'Multi'))`

#### `ip_beds`

Beds: in a ward or a room, category, blocked reason.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| ward_id | INTEGER | yes |  | → ip_wards |
| room_id | INTEGER | yes |  | → ip_rooms |
| bed_no | TEXT | no |  |  |
| room_no | TEXT | yes |  |  |
| category_id | INTEGER | no |  | → ip_bed_categories |
| blocked_reason | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |

- Unique: (ward_id, bed_no)

#### `admission_requests`

Doctor's request for admission from the EMR.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| doctor_id | INTEGER | no |  | → doctors |
| department_id | INTEGER | yes |  | → departments |
| category_id | INTEGER | yes |  | → ip_bed_categories |
| priority | TEXT | no | 'Routine' |  |
| expected_date | TEXT | yes |  |  |
| reason | TEXT | no |  |  |
| notes | TEXT | yes |  |  |
| status | TEXT | no | 'Requested' |  |
| cancel_reason | TEXT | yes |  |  |
| admission_id | INTEGER | yes |  | → admissions |
| requested_by | INTEGER | yes |  | → users |
| requested_at | TEXT | no | datetime('now', 'localtime') |  |
| acknowledged_at | TEXT | yes |  |  |
| acknowledged_by | INTEGER | yes |  | → users |

Indexes: `(patient_id)`; `(status, requested_at)`.

#### `admission_request_orders`

Services / medicines ordered with the request; executed by the ward nurse.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → admission_requests |
| kind | TEXT | no |  |  |
| service_id | INTEGER | yes |  | → services |
| service_code | TEXT | yes |  |  |
| service_name | TEXT | yes |  |  |
| category_name | TEXT | yes |  |  |
| qty | INTEGER | no | 1 |  |
| priority | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| generic_id | INTEGER | yes |  | → drug_generics |
| dose_id | INTEGER | yes |  | → drug_doses |
| item_id | INTEGER | yes |  | → drug_items |
| drug | TEXT | yes |  |  |
| dose | TEXT | yes |  |  |
| route | TEXT | yes |  |  |
| frequency | TEXT | yes |  |  |
| duration | TEXT | yes |  |  |
| instructions | TEXT | yes |  |  |
| allergy_reason | TEXT | yes |  |  |
| interaction_reason | TEXT | yes |  |  |
| status | TEXT | no | 'Pending' |  |
| order_id | INTEGER | yes |  | → service_orders |
| medication_id | INTEGER | yes |  | → medications |
| status_note | TEXT | yes |  |  |
| executed_at | TEXT | yes |  |  |
| executed_by | INTEGER | yes |  | → users |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Checks: `CHECK (kind IN ('service', 'medicine'))`; `CHECK (status IN ('Pending', 'Placed', 'Removed', 'Not placed'))`
- Indexes: idx_adm_req_orders (request_id, status)

#### `admissions`

Admission details of an IP encounter: status, arrival, discharge, final bill, clearance.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| encounter_id | INTEGER | no |  | → encounters · unique |
| patient_id | INTEGER | no |  | → patients |
| request_id | INTEGER | yes |  | → admission_requests |
| bill_id | INTEGER | yes |  | → bills |
| admission_type | TEXT | no | 'Planned' |  |
| reason | TEXT | yes |  |  |
| status | TEXT | no | 'Admitted' |  |
| admitted_at | TEXT | no | datetime('now', 'localtime') |  |
| admitted_by | INTEGER | yes |  | → users |
| arrived_at | TEXT | yes |  |  |
| arrived_by | INTEGER | yes |  | → users |
| advised_at | TEXT | yes |  |  |
| advised_by | INTEGER | yes |  | → users |
| discharge_type | TEXT | yes |  |  |
| discharge_note | TEXT | yes |  |  |
| final_at | TEXT | yes |  |  |
| final_by | INTEGER | yes |  | → users |
| cleared_at | TEXT | yes |  |  |
| cleared_by | INTEGER | yes |  | → users |
| clearance_note | TEXT | yes |  |  |
| discharged_at | TEXT | yes |  |  |
| discharged_by | INTEGER | yes |  | → users |
| cancel_reason | TEXT | yes |  |  |

- Checks: `CHECK (admission_type IN ('Planned', 'Emergency', 'Day care'))`; `CHECK (status IN ('Admitted', 'Discharge advised', 'Discharged', 'Cancelled'))`
- Indexes: idx_admissions_status (status); ix_admissions_patient_id (patient_id)

#### `bed_stays`

Bed occupancy periods with copied charge basis and rate.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| admission_id | INTEGER | no |  | → admissions |
| bed_id | INTEGER | no |  | → ip_beds |
| category | TEXT | no |  |  |
| charge_basis | TEXT | no |  |  |
| rate | REAL | no |  |  |
| min_hours | INTEGER | no | 1 |  |
| from_at | TEXT | no |  |  |
| to_at | TEXT | yes |  |  |
| reason | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| transfer_type | TEXT | yes |  | NULL admission; Permanent / Hold / Return (transfer to this bed); Held (bed kept during a Hold, charged); Temporary (OT / procedure bed, not charged) |

- The patient's current stay is the latest one that is not Held / Temporary (`ipd.MAIN_STAY`); open Held / Temporary
  stays are listed by `ipd.extra_stays`. Bed charges: one own bed a day, a Held bed charged on its own, Temporary free.
- Indexes: idx_bed_stays_adm (admission_id); idx_bed_stays_bed (bed_id, to_at)

#### `bed_cleaning`

Housekeeping jobs: a bed left by a patient (discharge, transfer, cancelled admission after arrival) is *Cleaning*
until its job is Done. At most one open job per bed.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| bed_id | INTEGER | no |  | → ip_beds |
| admission_id | INTEGER | yes |  | → admissions |
| reason | TEXT | no |  | CHECK Discharge / Transfer / Cancelled admission |
| status | TEXT | no | 'Pending' | CHECK Pending / In progress / Done |
| requested_at | TEXT | no | datetime('now', 'localtime') |  |
| started_at | TEXT | yes |  |  |
| started_by | INTEGER | yes |  | → users |
| done_at | TEXT | yes |  |  |
| done_by | INTEGER | yes |  | → users |
| note | TEXT | yes |  |  |
| terminal | INTEGER | no | 0 | the patient was in isolation: terminal clean (phase 54b; reason in `note`) |

- Indexes: idx_bed_cleaning_status (status, bed_id); uq_bed_cleaning_open (bed_id) WHERE status != 'Done'

#### `transfer_requests`

The ward (doctor from the IP chart, nurse from the Nursing IP list) asks ADT for a transfer; ADT does it (Done, with
the new bed stay) or rejects it with a note. Discharge / cancelled admission cancel an open request.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| admission_id | INTEGER | no |  | → admissions |
| from_bed_id | INTEGER | no |  | → ip_beds |
| to_category_id | INTEGER | yes |  | → ip_bed_categories |
| to_station_id | INTEGER | yes |  | → ip_stations |
| reason | TEXT | no |  |  |
| transfer_type | TEXT | no | 'Permanent' | CHECK Permanent / Hold / Temporary |
| priority | TEXT | no | 'Routine' | CHECK Routine / Urgent / Emergency |
| status | TEXT | no | 'Requested' | CHECK Requested / Done / Rejected / Cancelled |
| requested_at | TEXT | no | datetime('now', 'localtime') |  |
| requested_by | INTEGER | yes |  | → users |
| decided_at | TEXT | yes |  |  |
| decided_by | INTEGER | yes |  | → users |
| decision_note | TEXT | yes |  |  |
| bed_stay_id | INTEGER | yes |  | → bed_stays (the stay the transfer opened) |

- Indexes: idx_transfer_requests_status (status, requested_at); idx_transfer_requests_adm (admission_id);
  uq_transfer_requests_open (admission_id) WHERE status = 'Requested'

#### `nurse_assignments`

Admitted patients assigned to staff nurses (users of type Nurse): one current assignment per admission; ended when
reassigned, unassigned, handed over, discharged or cancelled.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| admission_id | INTEGER | no |  | → admissions |
| nurse_id | INTEGER | no |  | → users |
| assigned_at | TEXT | no | datetime('now', 'localtime') |  |
| assigned_by | INTEGER | yes |  | → users |
| handover_id | INTEGER | yes |  | → nursing_handovers (came by a handover) |
| ended_at | TEXT | yes |  |  |
| ended_by | INTEGER | yes |  | → users |
| end_reason | TEXT | yes |  | CHECK Reassigned / Unassigned / Handover / Discharged / Cancelled |

- Indexes: idx_nurse_assignments_nurse (nurse_id, ended_at); idx_nurse_assignments_adm (admission_id);
  uq_nurse_assignments_open (admission_id) WHERE ended_at IS NULL

#### `nursing_shift_notes`

A nurse's note on a patient for one shift (one per nurse, patient and shift; saving again updates it).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| admission_id | INTEGER | no |  | → admissions |
| shift | TEXT | no |  | name from the `nursing_shift` list |
| shift_date | TEXT | no |  | the day the shift began |
| condition | TEXT | no |  | condition and events this shift |
| pending | TEXT | yes |  | to watch / do next shift |
| written_by | INTEGER | no |  | → users |
| written_at | TEXT | no | datetime('now', 'localtime') |  |
| updated_at | TEXT | yes |  |  |
| deleted | INTEGER | no | 0 |  |

- Indexes: idx_nursing_shift_notes_adm (admission_id, shift_date);
  uq_nursing_shift_notes (admission_id, shift_date, shift, written_by) WHERE deleted = 0

#### `nursing_handovers`

A nurse handing patients to the next nurse; the patients' new assignments point here (`nurse_assignments.handover_id`).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| from_nurse_id | INTEGER | no |  | → users |
| to_nurse_id | INTEGER | no |  | → users |
| shift | TEXT | no |  |  |
| shift_date | TEXT | no |  |  |
| note | TEXT | yes |  |  |
| handed_at | TEXT | no | datetime('now', 'localtime') |  |
| received_at | TEXT | yes |  | the incoming nurse acknowledged it |

- Indexes: idx_nursing_handovers_to (to_nurse_id, received_at)

#### `med_frequency_times`

When each medication frequency is given on the ward (Master → Dose Times). Doses are computed from these, not stored.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| frequency | TEXT | no |  | UNIQUE; a value of the `med_frequency` list |
| kind | TEXT | no | 'Scheduled' | CHECK Scheduled / PRN / STAT |
| times | TEXT | yes |  | 'HH:MM|HH:MM' (Scheduled) |
| every_days | INTEGER | no | 1 | 7 = weekly, counted from the start day |
| active | INTEGER | no | 1 |  |

#### `med_administrations`

A recorded dose of an inpatient's medication (MAR); soft-deleted when entered in error.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| medication_id | INTEGER | no |  | → medications |
| admission_id | INTEGER | no |  | → admissions |
| scheduled_at | TEXT | no |  | the dose time (PRN: when given) |
| status | TEXT | no |  | CHECK Given / Held / Refused / Missed |
| given_at | TEXT | yes |  |  |
| dose | TEXT | yes |  | given doses only |
| route | TEXT | yes |  | given doses only |
| reason | TEXT | yes |  | held / refused / missed |
| allergy_note | TEXT | yes |  | given despite a matching allergy: which, and why |
| patient_scanned | INTEGER | no | 0 | 1 if patient wristband MRN matched |
| patient_scan_code | TEXT | yes |  | scanned wristband barcode |
| med_scanned | INTEGER | no | 0 | 1 if medicine barcode was scanned |
| med_scan_code | TEXT | yes |  | scanned medicine barcode / GTIN |
| scanned_item_id | INTEGER | yes |  | → drug_items |
| five_rights | TEXT | yes |  | JSON summary of Five-Rights check |
| barcode_warnings | TEXT | yes |  | closed-loop warnings raised |
| override_reason | TEXT | yes |  | nurse override reason for barcode warning |
| recorded_by | INTEGER | yes |  | → users |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| deleted, deleted_at, deleted_by | | | | soft delete (`recycle`) |

- Indexes: idx_med_administrations_adm (admission_id, scheduled_at); idx_med_administrations_med (medication_id);
  uq_med_administrations_dose (medication_id, scheduled_at) WHERE deleted = 0

#### `io_entries`

Intake / output chart of an admission: one measured intake or output in mL at the time it was measured. Totals per
shift and fluid day (from the first nursing shift's start, 07:00 by default) are computed. Soft-deleted (`recycle`).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| admission_id | INTEGER | no |  | → admissions |
| measured_at | TEXT | no |  |  |
| direction | TEXT | no |  | 'Intake' / 'Output' |
| category | TEXT | no |  | from the `io_intake` / `io_output` lists |
| detail | TEXT | yes |  |  |
| volume_ml | REAL | no |  | ≥ 0 |
| note | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

- Indexes: idx_io_entries_adm (admission_id, measured_at)

#### `verbal_orders`

A service or medicine a nurse ordered for an inpatient (or, with admission_id NULL, a patient in the ER) on a doctor's
word (phone or in person). The order itself is a
normal `service_orders` / `medications` row and takes effect at once; this row waits for the named doctor's
verification.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| admission_id | INTEGER | yes |  | → admissions (NULL: ER visit) |
| encounter_id | INTEGER | no |  | → encounters |
| patient_id | INTEGER | no |  | → patients |
| doctor_id | INTEGER | no |  | → doctors (who gave the order) |
| kind | TEXT | no |  | 'Service' / 'Medicine' |
| service_order_id | INTEGER | yes |  | → service_orders |
| medication_id | INTEGER | yes |  | → medications |
| description | TEXT | no |  | copied when ordered |
| read_back | INTEGER | no | 1 |  |
| ordered_by | INTEGER | yes |  | → users (the nurse) |
| ordered_at | TEXT | no | datetime('now', 'localtime') |  |
| status | TEXT | no | 'Pending' | 'Pending' / 'Verified' |
| verified_by | INTEGER | yes |  | → users |
| verified_at | TEXT | yes |  |  |
| verify_note | TEXT | yes |  |  |

- Indexes: idx_verbal_orders_doctor (doctor_id, status); idx_verbal_orders_adm (admission_id)

#### `patient_indents`

Consumables used on an inpatient: issued from the nursing station's sub-store (`ip_stations.store_id`) onto the IP
account, with a store request to the main store for the same items (replacement).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| indent_no | TEXT | no |  | unique (IND…) |
| admission_id | INTEGER | no |  | → admissions |
| patient_id | INTEGER | no |  | → patients |
| station_id | INTEGER | no |  | → ip_stations |
| store_id | INTEGER | no |  | → inv_stores (the station's sub-store) |
| bill_id | INTEGER | yes |  | → bills (the IP account) |
| request_id | INTEGER | yes |  | → store_requests (replacement) |
| remarks | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Indexes: idx_patient_indents_adm (admission_id)

#### `patient_indent_lines`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| indent_id | INTEGER | no |  | → patient_indents |
| item_id | INTEGER | no |  | → drug_items |
| qty | REAL | no |  |  |
| bill_item_id | INTEGER | yes |  | → bill_items (the charge; batches in dispense_batches) |

- Indexes: idx_patient_indent_lines_indent (indent_id)

#### `discharge_summaries`

The doctor's discharge summary of an admission (one per admission). Opened as a Draft when discharge is advised,
sections copied as text from the chart (later chart changes don't alter it); Verified is needed to discharge.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| admission_id | INTEGER | no |  | UNIQUE → admissions |
| status | TEXT | no | 'Draft' | CHECK Draft / Verified |
| diagnoses, presenting, course, procedures, investigations, condition, medications, advice, follow_up | TEXT | yes |  | the sections |
| follow_up_date | TEXT | yes |  |  |
| prepared_by | INTEGER | yes |  | → users |
| prepared_at | TEXT | no | datetime('now', 'localtime') |  |
| updated_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| verified_by | INTEGER | yes |  | → users |
| verified_at | TEXT | yes |  |  |
| reopen_reason | TEXT | yes |  | why a verified summary was reopened |

#### `insurance_preauths`

Prior insurer approval requests (`PA…`) built from OT estimates, IVF package estimates, IP accounts, encounters or
manually; tracks submission and insurer decision (`approval_no`, `approved_amount`, validity).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| preauth_no | TEXT | no |  | UNIQUE (`PA…`) |
| patient_id | INTEGER | no |  | → patients |
| insurance_id | INTEGER | no |  | → patient_insurance |
| ins_company, ins_policy_number, ins_plan, ins_membership_no | TEXT |  |  | policy snapshot |
| source_type | TEXT | no | 'Manual' | CHECK OT / IVF / Admission / Encounter / Manual |
| ot_request_id, ivf_cycle_id, admission_id, encounter_id | INTEGER | yes |  | source links |
| diagnosis, clinical_summary, items_json | TEXT |  |  | clinical info & estimate lines JSON |
| requested_amount | REAL | no | 0 |  |
| status | TEXT | no | 'Draft' | CHECK Draft / Submitted / Info requested / Approved / Partly approved / Rejected / Cancelled |
| payer_ref, submitted_at, submitted_by | | yes |  | submission tracking |
| approval_no, approved_amount, valid_from, valid_to, decision_note, decision_at, decision_by | | yes |  | insurer decision |
| cancel_reason, cancelled_at, cancelled_by | | yes |  | cancellation |
| nphies_status | TEXT | yes |  | latest NPHIES outcome |
| nphies_msg_id | INTEGER | yes |  | → nphies_messages |
| created_at, created_by, updated_at, updated_by | | | | audit columns |

- Indexes: ix_insurance_preauths_patient_id (patient_id); ix_insurance_preauths_status (status); ix_insurance_preauths_ot_request_id (ot_request_id); ix_insurance_preauths_ivf_cycle_id (ivf_cycle_id)

#### `insurance_claims`

Claims (`CLM…`) submitted to insurers grouping one or more Insurance bills of a patient and policy, optionally linked
to an approved pre-authorisation.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| claim_no | TEXT | no |  | UNIQUE (`CLM…`) |
| patient_id | INTEGER | no |  | → patients |
| insurance_id | INTEGER | no |  | → patient_insurance |
| ins_company, ins_policy_number, ins_plan, ins_membership_no | TEXT |  |  | policy snapshot |
| preauth_id | INTEGER | yes |  | → insurance_preauths |
| approval_no, diagnosis_codes, clinical_notes | TEXT | yes |  |  |
| total_bill_net, total_claimed, total_approved, total_disallowed, total_paid | REAL | no | 0 | rolled-up totals |
| status | TEXT | no | 'Draft' | CHECK Draft / Submitted / Partly settled / Settled / Denied / Cancelled |
| submission_ref, submitted_on, submitted_at, submitted_by | | yes |  | submission |
| settled_at, settled_by, denial_reason, denied_at, denied_by, cancel_reason, cancelled_at, cancelled_by | | yes |  | lifecycle |
| nphies_status | TEXT | yes |  | latest NPHIES adjudication state |
| nphies_msg_id | INTEGER | yes |  | → nphies_messages |
| resubmitted_from_id | INTEGER | yes |  | → insurance_claims (denied original) |
| created_at, created_by | | | | creation |

- Indexes: ix_insurance_claims_patient_id (patient_id); ix_insurance_claims_status (status); ix_insurance_claims_ins_company (ins_company, status)

#### `insurance_claim_bills`

Bills included in a claim and per-bill reconciliation totals.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| claim_id | INTEGER | no |  | → insurance_claims |
| bill_id | INTEGER | no |  | → bills |
| bill_no, bill_type | TEXT | no |  | snapshot |
| bill_net, patient_paid, claimed_amount, approved_amount, disallowed_amount, paid_amount, written_off_amount | REAL | no | 0 | reconciliation amounts |
| denial_reason | TEXT | yes |  |  |
| denial_code | TEXT | yes |  | CHI denial code |

- Indexes: UNIQUE (claim_id, bill_id); ix_insurance_claim_bills_bill_id (bill_id)

#### `insurance_remittances`

Insurer remittance / settlement batches posted against a claim.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| claim_id | INTEGER | no |  | → insurance_claims |
| remittance_no, received_on, mode | TEXT | no |  | remittance reference, date and payment mode |
| total_paid, total_disallowed | REAL | no | 0 |  |
| notes | TEXT | yes |  |  |
| is_final | INTEGER | no | 0 |  |
| recorded_at, recorded_by | | | | audit columns |

- Indexes: ix_insurance_remittances_claim_id (claim_id)

#### `insurance_remittance_lines`

Per-bill breakdown of each remittance; links each settled amount to the `payments` row created on the bill.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| remittance_id | INTEGER | no |  | → insurance_remittances |
| claim_bill_id | INTEGER | no |  | → insurance_claim_bills |
| bill_id | INTEGER | no |  | → bills |
| payment_id | INTEGER | yes |  | → payments |
| paid_amount | REAL | no | 0 |  |
| disallowed_amount | REAL | no | 0 |  |
| denial_reason | TEXT | yes |  |  |

Indexes: `(remittance_id)`.

#### `nphies_settings`

Facility NPHIES / CHI configuration (single row `id = 1`).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK (`CHECK (id = 1)`) |
| enabled | INTEGER | no | 0 |  |
| mode | TEXT | no | 'Mock' | CHECK Mock / Sandbox / Production |
| provider_name, provider_id, chi_id, endpoint_url | TEXT | yes |  | facility NPHIES licence and endpoint |
| timeout_sec | INTEGER | no | 20 | HTTP timeout seconds |
| updated_at, updated_by | | yes |  | → users |

#### `nphies_payers`

Maps insurance company names (`ins_company`) to NPHIES payer IDs and VAT numbers.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| company | TEXT | no |  | unique |
| payer_id | TEXT | no |  | NPHIES payer organisation identifier |
| payer_name, vat_number | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_at, created_by | | | | creation |

#### `nphies_messages`

Outbound and inbound NPHIES FHIR message log with CHI validation outcome and payloads.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| message_no | TEXT | no |  | unique (`NPH…`) |
| bundle_id | TEXT | no |  | unique (UUID) |
| msg_type | TEXT | no |  | CHECK Eligibility / Preauth / Claim / Communication / Reconciliation / Poll |
| direction | TEXT | no | 'Outbound' | CHECK Outbound / Inbound |
| patient_id | INTEGER | yes |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| preauth_id | INTEGER | yes |  | → insurance_preauths |
| claim_id | INTEGER | yes |  | → insurance_claims |
| payer_id | TEXT | yes |  |  |
| status | TEXT | no | 'Validated' | CHECK Draft / Validated / Sent / Acknowledged / Error |
| http_status | INTEGER | yes |  |  |
| outcome_code, outcome_text | TEXT | yes |  | validation / CHI outcome |
| request_json | TEXT | no |  | outbound FHIR Bundle JSON |
| response_json | TEXT | yes |  | transport response JSON |
| created_at, created_by, sent_at | | | | audit columns |

- Indexes: ix_nphies_messages_patient_id (patient_id); ix_nphies_messages_preauth_id (preauth_id); ix_nphies_messages_claim_id (claim_id); ix_nphies_messages_created_at (created_at)

#### `insurance_eligibilities`

NPHIES patient insurance eligibility checks (`ELG…`) linked to patients, policies, optional encounters and NPHIES messages.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| eligibility_no | TEXT | no |  | unique (`ELG…`) |
| patient_id | INTEGER | no |  | → patients |
| insurance_id | INTEGER | no |  | → patient_insurance |
| encounter_id | INTEGER | yes |  | → encounters |
| ins_company, ins_policy_number | TEXT | no |  | policy snapshot |
| purpose | TEXT | no | 'benefits' | CHECK benefits / discovery / validation |
| status | TEXT | no | 'Pending' | CHECK Pending / Eligible / Ineligible / Error |
| inforce | INTEGER | yes |  | 1 active / 0 inactive |
| response_ref, benefit_summary | TEXT | yes |  | CHI outcome summary |
| message_id | INTEGER | yes |  | → nphies_messages |
| checked_at, checked_by | | | | audit columns |

- Indexes: ix_insurance_eligibilities_patient_id (patient_id); ix_insurance_eligibilities_encounter_id (encounter_id)

#### `mar_scan_logs`

Append-only closed-loop MAR barcode scan & Five-Rights warning log (records every wristband/medicine scan, blocked attempt, and overridden warning).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| admission_id | INTEGER | no |  | → admissions |
| patient_id | INTEGER | no |  | → patients (`merge.MOVE`) |
| medication_id | INTEGER | yes |  | → medications |
| med_administration_id | INTEGER | yes |  | → med_administrations |
| scan_stage | TEXT | no |  | CHECK Wristband / Medicine / Record |
| wristband_code, medicine_code | TEXT | yes |  | scanned barcode / GTIN values |
| matched_item_id | INTEGER | yes |  | → drug_items |
| outcome | TEXT | no |  | CHECK Verified / Warning / Blocked / Overridden |
| warnings, override_reason | TEXT | yes |  | five-rights warnings and nurse override |
| scanned_by | INTEGER | yes |  | → users |
| scanned_at | TEXT | no | datetime('now', 'localtime') |  |

- Indexes: idx_mar_scan_logs_adm (admission_id, scanned_at); idx_mar_scan_logs_pat (patient_id); ix_mar_scan_logs_med_administration_id (med_administration_id)

#### `ews_alerts`

Early warning alerts (phase 53a): one per vitals set whose NEWS2 calls for a doctor's response (Low-medium, Medium,
High) or whose sepsis screen is positive. Read through `vitals.deleted = 0` (a removed set hides its alert).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| vitals_id | INTEGER | no |  | → vitals, UNIQUE |
| patient_id | INTEGER | no |  | → patients (`merge.MOVE`) |
| encounter_id | INTEGER | yes |  | → encounters |
| doctor_id | INTEGER | yes |  | → doctors (the visit's doctor when raised) |
| score | INTEGER | yes |  | NEWS2 total |
| risk | TEXT | no |  | Low / Low-medium / Medium / High |
| sepsis | INTEGER | no | 0 | sepsis screen positive |
| summary | TEXT | no |  | e.g. "NEWS2 7 (High) – SpO₂ scoring 3; sepsis screen positive (…)" |
| status | TEXT | no | 'Open' | CHECK Open / Acknowledged / Superseded |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| acknowledged_by | INTEGER | yes |  | → users |
| acknowledged_at, action_taken | TEXT | yes |  | the doctor's acknowledgement |
| superseded_by | INTEGER | yes |  | → ews_alerts (a newer alerting set of the same visit) |

- Indexes: idx_ews_alerts_status (status, doctor_id); idx_ews_alerts_encounter (encounter_id); idx_ews_alerts_patient (patient_id)

#### `incidents`

Incident / near-miss / unsafe-condition reports (phase 54a). An anonymous report has `reported_by` NULL and its
`audit_log` row has no user and no address.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| incident_no | TEXT | no |  | UNIQUE, INC<year><seq> |
| kind | TEXT | no |  | CHECK Incident / Near miss / Unsafe condition |
| category | TEXT | no |  | dropdown list `incident_category` |
| occurred_at | TEXT | no |  |  |
| department_id | INTEGER | yes |  | → departments |
| location | TEXT | yes |  |  |
| patient_id | INTEGER | yes |  | → patients (`merge.MOVE`) |
| encounter_id | INTEGER | yes |  | → encounters (the patient's open visit when reported) |
| harm | TEXT | no |  | CHECK No harm / Mild / Moderate / Severe / Death |
| description | TEXT | no |  |  |
| immediate_action, people_involved | TEXT | yes |  |  |
| anonymous | INTEGER | no | 0 |  |
| reported_by | INTEGER | yes |  | → users (NULL when anonymous) |
| reported_at | TEXT | no | datetime('now', 'localtime') |  |
| status | TEXT | no | 'Reported' | CHECK Reported / Under investigation / Closed / Rejected |
| sentinel | INTEGER | no | 0 | severe harm / death, or set by the investigator |
| rca_due | TEXT | yes |  | sentinel: report date + 45 days |
| investigator_id | INTEGER | yes |  | → users |
| investigation_at | TEXT | yes |  |  |
| contributing_factors, root_cause | TEXT | yes |  | analysis |
| closure_summary, lessons, reject_reason | TEXT | yes |  |  |
| closed_by | INTEGER | yes |  | → users |
| closed_at | TEXT | yes |  |  |

- Indexes: idx_incidents_status (status, reported_at); idx_incidents_patient (patient_id); idx_incidents_reporter (reported_by)

#### `incident_actions`

Corrective / preventive actions of an incident.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| incident_id | INTEGER | no |  | → incidents |
| kind | TEXT | no |  | CHECK Corrective / Preventive |
| action, owner | TEXT | no |  |  |
| due_date | TEXT | no |  | overdue while Open past it |
| status | TEXT | no | 'Open' | CHECK Open / Done / Cancelled |
| note | TEXT | yes |  | what was done / why cancelled |
| done_by | INTEGER | yes |  | → users |
| done_at | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

- Indexes: idx_incident_actions_incident (incident_id)

#### `patient_isolations`

Isolation precautions (phase 54b). One active (ended_at NULL) per patient and kind: `uq_patient_isolations_active`.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients (`merge.MOVE`) |
| kind | TEXT | no |  | CHECK Contact / Droplet / Airborne / Contact + Droplet / Protective |
| reason | TEXT | no |  | organism or reason |
| started_at | TEXT | no | datetime('now', 'localtime') |  |
| started_by | INTEGER | yes |  | → users |
| ended_at, end_reason | TEXT | yes |  |  |
| ended_by | INTEGER | yes |  | → users |

- Indexes: idx_patient_isolations_patient (patient_id, ended_at); uq_patient_isolations_active (patient_id, kind) WHERE ended_at IS NULL

#### `hai_cases`

Hospital-acquired infections (phase 54b), each tied to the admission covering the onset (or the 30 days after it).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients (`merge.MOVE`) |
| admission_id | INTEGER | no |  | → admissions |
| kind | TEXT | no |  | CLABSI, CAUTI, VAP, SSI, C. difficile, MRSA bacteraemia, Other |
| organism, device, notes | TEXT | yes |  |  |
| onset_date | TEXT | no |  | hospital day ≤ 2: present on admission (flagged) |
| ward | TEXT | yes |  | station · ward at onset (copied) |
| status | TEXT | no | 'Suspected' | CHECK Suspected / Confirmed / Ruled out |
| status_note | TEXT | yes |  | basis of the decision |
| reported_by, confirmed_by | INTEGER | yes |  | → users |
| reported_at | TEXT | no | datetime('now', 'localtime') |  |
| confirmed_at | TEXT | yes |  |  |

- Indexes: idx_hai_cases_onset (onset_date, status); idx_hai_cases_patient (patient_id)

#### `privacy_notices`

The patient privacy notice (phase 56a), versioned; one `active` = the version given to patients now.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| version | INTEGER | no |  | UNIQUE |
| title, body | TEXT | no |  | English |
| body_ar | TEXT | yes |  | Arabic |
| active | INTEGER | no | 0 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

#### `privacy_purposes`

What patient data is used for (phase 56a). `optional` = 1 when the legal basis is Consent (the patient may decline / withdraw).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| code | TEXT | no |  | UNIQUE (care, insurance, reporting, reminders, research, marketing, p<n>) |
| name | TEXT | no |  |  |
| name_ar | TEXT | yes |  |  |
| legal_basis | TEXT | no |  | Healthcare provision / Legal obligation / Contract / Consent |
| optional, sort, active | INTEGER | no | 0, 0, 1 |  |

#### `patient_privacy_consents`

A patient's record of the notice, one row per purpose (phase 56a); the rows in force have `superseded_at` NULL.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients (`merge.MOVE`) |
| notice_id | INTEGER | no |  | → privacy_notices |
| notice_version | INTEGER | no |  | copied |
| purpose_id | INTEGER | no |  | → privacy_purposes |
| purpose_name | TEXT | no |  | copied |
| decision | TEXT | no |  | CHECK Informed / Given / Declined |
| method | TEXT | no |  | Signed form / Verbal / Electronic |
| given_by | TEXT | no | 'Patient' | Patient / Guardian |
| guardian_name | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| withdrawn_at, withdraw_reason | TEXT | yes |  | optional Given consents only |
| withdrawn_by | INTEGER | yes |  | → users |
| superseded_at | TEXT | yes |  | a later record replaced it |

- Indexes: idx_patient_privacy_consents_patient (patient_id, purpose_id)

#### `retention_rules`

The data retention schedule (phase 56b); one row per rule the job knows. Seeded off with placeholder periods.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| key | TEXT | no |  | PK: patients, nphies_messages, login_attempts, downtime_files |
| period | INTEGER | no |  |  |
| unit | TEXT | no |  | CHECK years / days |
| active | INTEGER | no | 0 |  |
| basis | TEXT | yes |  | regulation or policy (required to switch on) |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |

#### `retention_runs`

Each run of the retention job (phase 56b).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| run_at | TEXT | no | datetime('now', 'localtime') |  |
| run_by | INTEGER | yes |  | → users (NULL from the CLI) |
| mode | TEXT | no |  | Dry run / Applied |
| source | TEXT | no | 'Screen' | Screen / CLI |
| results | TEXT | yes |  | JSON {rule: {due, kept}} |

#### `dr_bundles`

Each recovery bundle made on this (main) server (phase 57a, `dr.py`); the bundles themselves are folders.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| name | TEXT | yes |  | hms-dr-YYYYMMDD-HHMMSS (NULL when it failed) |
| ok | INTEGER | no | 1 |  |
| error | TEXT | yes |  | why it failed |
| size_bytes | INTEGER | yes |  |  |
| code_commit | TEXT | yes |  | git commit of the code in the bundle |
| source | TEXT | no | 'Screen' | Screen / CLI |
| created_by | INTEGER | yes |  | → users (NULL from the CLI) |

#### `dr_copies`

Each attempt to copy a recovery bundle to an off-site target (phase 57b, `offsite.py`).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| bundle | TEXT | no |  | hms-dr-YYYYMMDD-HHMMSS (index with target) |
| target | TEXT | no |  | `folder:<path>` / `s3:<bucket>/<prefix>` |
| ok | INTEGER | no |  |  |
| error | TEXT | yes |  |  |
| bytes | INTEGER | yes |  |  |
| copied_at | TEXT | no | datetime('now', 'localtime') |  |

#### `scheduled_jobs`

One row per background job (phase 57b, `jobs.JOBS`; seeded).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| key | TEXT | no |  | PK (dr_bundle, downtime_export) |
| active | INTEGER | no | 1 |  |
| every_minutes | INTEGER | no |  | 5 – 10080 |
| next_run_at | TEXT | no |  |  |
| last_run_at, last_ok, last_message | | yes |  | last run |
| lease_until | TEXT | yes |  | a worker holds the job until then |
| lease_by | TEXT | yes |  | host:pid or screen:user |

#### `job_runs`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| job_key | TEXT | no |  | index |
| started_at, finished_at | TEXT | no / yes |  |  |
| ok | INTEGER | no |  |  |
| message | TEXT | yes |  | result or error |
| source | TEXT | no | 'Worker' | Worker / Screen |
| worker | TEXT | yes |  |  |

#### `hl7_messages`

HL7 v2 outbox (phase 57c, `hl7.py`): one row per message per channel.

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| channel | TEXT | no |  | `HMS_HL7_CHANNELS` name (index with status) |
| event | TEXT | no |  | A01 A02 A03 A04 A11 A28 A31 O01 |
| msg_type | TEXT | no |  | ADT^A01 … ORM^O01 |
| control_id | TEXT | no |  | MSH-10, unique |
| patient_id | INTEGER | yes |  | → patients (index; `merge.MOVE`) |
| encounter_id | INTEGER | yes |  | → encounters |
| admission_id | INTEGER | yes |  | → admissions |
| payload | TEXT | no |  | the message (cleared when the patient is anonymised) |
| status | TEXT | no | 'Pending' | Pending / Sent / Error / Failed / Skipped |
| attempts | INTEGER | no | 0 |  |
| next_attempt_at | TEXT | yes |  | backoff after an error |
| ack_code | TEXT | yes |  | MSA-1 |
| last_error | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| sent_at | TEXT | yes |  |  |

#### `job_worker`

Heartbeat of the background worker (one row, id = 1).

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| last_seen | TEXT | no |  |  |
| worker | TEXT | yes |  |  |

### Compliance & licences

#### `code_catalogue`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| system | TEXT | no |  |  |
| code | TEXT | no |  |  |
| display | TEXT | no |  |  |
| active | INTEGER | no | 1 |  |

#### `compliance_settings`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| require_doctor_licence | INTEGER | no | 0 |  |
| licence_warn_days | INTEGER | no | 60 |  |
| diagnosis_code_system | TEXT | no | 'ICD-10' |  |
| idle_minutes | INTEGER | no | 30 |  |
| mfa_policy | TEXT | no | 'Off' |  |
| audit_key_fp | TEXT | yes |  |  |
| require_cssd_licence | INTEGER | no | 0 |  |

#### `patient_merges`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| keep_id | INTEGER | no |  | → patients |
| dup_id | INTEGER | no |  | → patients |
| keep_mrn | TEXT | no |  |  |
| dup_mrn | TEXT | no |  |  |
| reason | TEXT | no |  |  |
| moved | TEXT | no |  |  |
| merged_at | TEXT | no | datetime('now', 'localtime') |  |
| merged_by | INTEGER | yes |  | → users |

#### `practitioner_licences`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| user_id | INTEGER | no |  | → users |
| authority | TEXT | no | 'SCFHS' |  |
| licence_no | TEXT | no |  |  |
| classification | TEXT | yes |  |  |
| specialty | TEXT | yes |  |  |
| valid_from | TEXT | yes |  |  |
| valid_to | TEXT | yes |  |  |
| verified_by | INTEGER | yes |  | → users |
| verified_at | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |

Indexes: `(user_id)`.

#### `price_list_packages`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| list_id | INTEGER | no |  | → price_lists |
| package_item_id | INTEGER | no |  | → ivf_package_items |
| price | REAL | no |  |  |

#### `price_list_surgery_packages`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| list_id | INTEGER | no |  | → price_lists |
| service_id | INTEGER | no |  | → services |
| price | REAL | no |  |  |

### Dental & periodontology

#### `dental_diagnoses`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| icd_code | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

#### `dental_entries`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | no |  | → encounters |
| kind | TEXT | no |  |  |
| teeth | TEXT | no |  |  |
| scope | TEXT | no |  |  |
| surfaces | TEXT | yes |  |  |
| diagnosis_id | INTEGER | yes |  | → dental_diagnoses |
| diagnosis_name | TEXT | yes |  |  |
| treatment_id | INTEGER | yes |  | → dental_treatments |
| treatment_name | TEXT | yes |  |  |
| per_tooth | INTEGER | yes |  |  |
| lab_work | INTEGER | no | 0 |  |
| marks_missing | INTEGER | no | 0 |  |
| diagnosis_entry_id | INTEGER | yes |  | → dental_entries |
| qty | INTEGER | yes |  |  |
| estimate | REAL | yes |  |  |
| status | TEXT | no |  |  |
| notes | TEXT | yes |  |  |
| done_at | TEXT | yes |  |  |
| done_by | INTEGER | yes |  | → users |
| done_encounter_id | INTEGER | yes |  | → encounters |
| service_order_id | INTEGER | yes |  | → service_orders |
| closed_reason | TEXT | yes |  |  |
| closed_by | INTEGER | yes |  | → users |
| closed_at | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Indexes: `(patient_id)`.

#### `dental_images`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| kind | TEXT | no |  |  |
| teeth | TEXT | yes |  |  |
| taken_on | TEXT | no |  |  |
| notes | TEXT | yes |  |  |
| file | TEXT | no |  |  |
| original_name | TEXT | yes |  |  |
| uploaded_by | INTEGER | yes |  | → users |
| uploaded_at | TEXT | no | datetime('now', 'localtime') |  |
| deleted | INTEGER | no | 0 |  |
| deleted_at | TEXT | yes |  |  |
| deleted_by | INTEGER | yes |  | → users |

Indexes: `(deleted)`; `(patient_id)`.

#### `dental_lab_assignments`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| order_id | INTEGER | no |  | → dental_lab_orders |
| technician_id | INTEGER | no |  | → users |
| task | TEXT | no |  |  |
| note | TEXT | yes |  |  |
| status | TEXT | no | 'Assigned' |  |
| assigned_at | TEXT | no | datetime('now', 'localtime') |  |
| assigned_by | INTEGER | yes |  | → users |
| done_at | TEXT | yes |  |  |
| done_note | TEXT | yes |  |  |

Indexes: `(technician_id, status)`; `(order_id)`.

#### `dental_lab_events`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| order_id | INTEGER | no |  | → dental_lab_orders |
| event | TEXT | no |  |  |
| note | TEXT | yes |  |  |
| at | TEXT | no | datetime('now', 'localtime') |  |
| by_user | INTEGER | yes |  | → users |

Indexes: `(order_id)`.

#### `dental_lab_orders`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| order_no | TEXT | no |  | unique |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| doctor_id | INTEGER | no |  | → doctors |
| entry_id | INTEGER | yes |  | → dental_entries |
| work_type | TEXT | no |  |  |
| teeth | TEXT | yes |  |  |
| material | TEXT | yes |  |  |
| shade | TEXT | yes |  |  |
| impression | TEXT | no |  |  |
| items_sent | TEXT | no |  |  |
| instructions | TEXT | yes |  |  |
| priority | TEXT | no | 'Routine' |  |
| due_date | TEXT | yes |  |  |
| status | TEXT | no | 'Ordered' |  |
| received_at | TEXT | yes |  |  |
| received_by | INTEGER | yes |  | → users |
| items_received | TEXT | yes |  |  |
| receipt_note | TEXT | yes |  |  |
| acknowledged_at | TEXT | yes |  |  |
| acknowledged_by | INTEGER | yes |  | → users |
| promised_date | TEXT | yes |  |  |
| returned_reason | TEXT | yes |  |  |
| remakes | INTEGER | no | 0 |  |
| dispatched_at | TEXT | yes |  |  |
| dispatched_by | INTEGER | yes |  | → users |
| dispatch_note | TEXT | yes |  |  |
| fitted_at | TEXT | yes |  |  |
| fitted_by | INTEGER | yes |  | → users |
| fit_note | TEXT | yes |  |  |
| cancel_reason | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| lab_type | TEXT | no | 'In-house' |  |
| vendor_id | INTEGER | yes |  | → vendors |
| units | INTEGER | yes |  |  |
| expected_cost | REAL | yes |  |  |
| actual_cost | REAL | yes |  |  |
| cost_note | TEXT | yes |  |  |
| sent_out_at | TEXT | yes |  |  |
| sent_out_by | INTEGER | yes |  | → users |
| sent_out_note | TEXT | yes |  |  |
| received_back_at | TEXT | yes |  |  |
| received_back_by | INTEGER | yes |  | → users |

Indexes: `(status)`; `(patient_id)`.

#### `dental_lab_rates`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| vendor_id | INTEGER | yes |  | → vendors |
| work_type | TEXT | no |  |  |
| material | TEXT | yes |  |  |
| rate | REAL | no |  |  |
| per_unit | INTEGER | no | 1 |  |
| active | INTEGER | no | 1 |  |

Indexes: `UNIQUE (<expr>, work_type, <expr>)`.

#### `dental_lab_tryins`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| order_id | INTEGER | no |  | → dental_lab_orders |
| round | INTEGER | no |  |  |
| stage | TEXT | no |  |  |
| note | TEXT | yes |  |  |
| sent_at | TEXT | no | datetime('now', 'localtime') |  |
| sent_by | INTEGER | yes |  | → users |
| result | TEXT | yes |  |  |
| doctor_note | TEXT | yes |  |  |
| result_at | TEXT | yes |  |  |
| result_by | INTEGER | yes |  | → users |

#### `dental_treatments`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| service_id | INTEGER | yes |  | → services |
| per_tooth | INTEGER | no | 1 |  |
| lab_work | INTEGER | no | 0 |  |
| marks_missing | INTEGER | no | 0 |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |

#### `perio_exams`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| notes | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Indexes: `(patient_id)`.

#### `perio_teeth`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| exam_id | INTEGER | no |  | → perio_exams |
| tooth | INTEGER | no |  |  |
| pd1 | INTEGER | yes |  |  |
| pd2 | INTEGER | yes |  |  |
| pd3 | INTEGER | yes |  |  |
| pd4 | INTEGER | yes |  |  |
| pd5 | INTEGER | yes |  |  |
| pd6 | INTEGER | yes |  |  |
| gm1 | INTEGER | yes |  |  |
| gm2 | INTEGER | yes |  |  |
| gm3 | INTEGER | yes |  |  |
| gm4 | INTEGER | yes |  |  |
| gm5 | INTEGER | yes |  |  |
| gm6 | INTEGER | yes |  |  |
| bop | TEXT | yes |  |  |
| plaque | TEXT | yes |  |  |
| mobility | INTEGER | yes |  |  |
| furcation | INTEGER | yes |  |  |

Indexes: `(exam_id)`.

### Emergency

#### `er_code_blue`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| encounter_id | INTEGER | no |  | → encounters |
| location | TEXT | yes |  |  |
| called_at | TEXT | no | datetime('now', 'localtime') |  |
| ended_at | TEXT | yes |  |  |
| outcome | TEXT | yes |  |  |
| team_leader | TEXT | yes |  |  |
| team | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| created_by | INTEGER | yes |  | → users |
| ended_by | INTEGER | yes |  | → users |

Indexes: `(encounter_id)`.

### E-Invoicing (ZATCA)

#### `einvoice_settings`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| enabled | INTEGER | no | 0 |  |
| seller_name | TEXT | yes |  |  |
| seller_name_ar | TEXT | yes |  |  |
| vat_number | TEXT | yes |  |  |
| cr_number | TEXT | yes |  |  |
| building_no | TEXT | yes |  |  |
| street | TEXT | yes |  |  |
| district | TEXT | yes |  |  |
| city | TEXT | yes |  |  |
| postal_code | TEXT | yes |  |  |
| additional_no | TEXT | yes |  |  |
| vat_rate | REAL | no | 15 |  |

#### `einvoices`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| bill_id | INTEGER | no |  | → bills |
| doc_type | TEXT | no |  |  |
| kind | TEXT | no |  |  |
| number | TEXT | no |  | unique |
| uuid | TEXT | no |  | unique |
| icv | INTEGER | no |  | unique |
| pih | TEXT | no |  |  |
| hash | TEXT | no |  |  |
| xml | TEXT | no |  |  |
| qr | TEXT | no |  |  |
| totals | TEXT | no |  |  |
| buyer | TEXT | no |  |  |
| reason | TEXT | yes |  |  |
| ref_einvoice_id | INTEGER | yes |  | → einvoices |
| issued_at | TEXT | no |  |  |
| issued_by | INTEGER | yes |  | → users |

Indexes: `(bill_id)`.

### IVF management

#### `ivf_charges`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| cycle_id | INTEGER | no |  | → ivf_cycles |
| package_item_id | INTEGER | no |  | → ivf_package_items |
| embryo_id | INTEGER | yes |  | → ivf_embryos |
| bill_id | INTEGER | no |  | → bills |
| bill_item_id | INTEGER | no |  | → bill_items |
| stage | TEXT | no |  |  |
| amount | REAL | no |  |  |
| posted_at | TEXT | no | datetime('now', 'localtime') |  |
| posted_by | INTEGER | yes |  | → users |

Indexes: `(bill_id)`; `UNIQUE (cycle_id, package_item_id, <expr>)`.

#### `ivf_consent_templates`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| kind | TEXT | no |  | unique |
| title | TEXT | no |  |  |
| body | TEXT | no |  |  |
| version | INTEGER | no | 1 |  |
| required | INTEGER | no | 1 |  |
| active | INTEGER | no | 1 |  |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |
| valid_days | INTEGER | yes |  |  |
| body_ar | TEXT | yes |  |  |

#### `ivf_consents`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| kind | TEXT | no |  |  |
| cycle_id | INTEGER | yes |  | → ivf_cycles |
| couple_id | INTEGER | yes |  | → ivf_couples |
| donor_id | INTEGER | yes |  | → ivf_donors |
| title | TEXT | no |  |  |
| version | INTEGER | no |  |  |
| body | TEXT | no |  |  |
| embryos_max | INTEGER | yes |  |  |
| storage_years | INTEGER | yes |  |  |
| status | TEXT | no | 'Pending' |  |
| signed_on | TEXT | yes |  |  |
| signed_female | INTEGER | no | 0 |  |
| signed_male | INTEGER | no | 0 |  |
| signed_donor | INTEGER | no | 0 |  |
| witness | TEXT | yes |  |  |
| doctor_id | INTEGER | yes |  | → doctors |
| file | TEXT | yes |  |  |
| original_name | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |
| recorded_at | TEXT | yes |  |  |
| withdrawn_at | TEXT | yes |  |  |
| withdrawn_by | INTEGER | yes |  | → users |
| withdraw_reason | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| valid_until | TEXT | yes |  |  |
| body_ar | TEXT | yes |  |  |

Indexes: `(donor_id)`; `(cycle_id)`.

#### `ivf_donor_samples`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donor_id | INTEGER | no |  | → ivf_donors |
| label | TEXT | no |  | unique |
| collected_on | TEXT | no |  |  |
| tank | TEXT | yes |  |  |
| canister | TEXT | yes |  |  |
| position | TEXT | yes |  |  |
| count_m | REAL | yes |  |  |
| motility | REAL | yes |  |  |
| status | TEXT | no | 'Frozen' |  |
| used_cycle_id | INTEGER | yes |  | → ivf_cycles |
| used_at | TEXT | yes |  |  |
| discard_reason | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| updated_by | INTEGER | yes |  | → users |
| quarantine_until | TEXT | yes |  |  |
| released_at | TEXT | yes |  |  |
| released_by | INTEGER | yes |  | → users |
| release_note | TEXT | yes |  |  |

Indexes: `(donor_id)`.

#### `ivf_donor_tests`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donor_id | INTEGER | no |  | → ivf_donors |
| test | TEXT | no |  |  |
| tested_on | TEXT | no |  |  |
| abnormal | INTEGER | no | 0 |  |
| result | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |

Indexes: `(donor_id)`.

#### `ivf_donors`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donor_code | TEXT | no |  | unique |
| donor_type | TEXT | no |  |  |
| full_name | TEXT | no |  |  |
| phone | TEXT | yes |  |  |
| id_number | TEXT | yes |  |  |
| date_of_birth | TEXT | no |  |  |
| blood_group | TEXT | yes |  |  |
| height_cm | REAL | yes |  |  |
| weight_kg | REAL | yes |  |  |
| complexion | TEXT | yes |  |  |
| eye_colour | TEXT | yes |  |  |
| hair_colour | TEXT | yes |  |  |
| ethnicity | TEXT | yes |  |  |
| education | TEXT | yes |  |  |
| occupation | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| use_limit | INTEGER | no | 1 |  |
| status | TEXT | no | 'Screening' |  |
| status_reason | TEXT | yes |  |  |
| screening_valid_until | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |

#### `ivf_inseminations`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| cycle_id | INTEGER | no |  | → ivf_cycles |
| inseminated_at | TEXT | no |  |  |
| ivf_count | INTEGER | no | 0 |  |
| icsi_count | INTEGER | no | 0 |  |
| sperm_sample_id | INTEGER | yes |  | → ivf_sperm_samples |
| embryologist_id | INTEGER | yes |  | → users |
| witness_id | INTEGER | yes |  | → users |
| notes | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

Indexes: `(cycle_id)`.

#### `ivf_package_items`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| package_id | INTEGER | no |  | → ivf_packages |
| stage | TEXT | no |  |  |
| description | TEXT | no |  |  |
| amount | REAL | no | 0 |  |
| per_embryo | INTEGER | no | 0 |  |

Indexes: `(package_id)`.

#### `ivf_packages`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| cycle_type | TEXT | no |  |  |
| notes | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

#### `ivf_room_bookings`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| cycle_id | INTEGER | no |  | → ivf_cycles |
| room | TEXT | no |  |  |
| kind | TEXT | no |  |  |
| start_at | TEXT | no |  |  |
| end_at | TEXT | no |  |  |
| status | TEXT | no | 'Booked' |  |
| notes | TEXT | yes |  |  |
| cancel_reason | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Indexes: `(room, start_at)`; `(cycle_id)`.

#### `ivf_sperm_samples`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| cycle_id | INTEGER | no |  | → ivf_cycles |
| sample_no | TEXT | no |  | unique |
| source | TEXT | no |  |  |
| donor_sample_id | INTEGER | yes |  | → ivf_donor_samples |
| collected_at | TEXT | no |  |  |
| abstinence_days | INTEGER | yes |  |  |
| volume_ml | REAL | yes |  |  |
| conc_m | REAL | yes |  |  |
| motility_pre | REAL | yes |  |  |
| morphology_pct | REAL | yes |  |  |
| prep_method | TEXT | yes |  |  |
| conc_post | REAL | yes |  |  |
| motility_post | REAL | yes |  |  |
| notes | TEXT | yes |  |  |
| status | TEXT | no | 'Prepared' |  |
| embryologist_id | INTEGER | yes |  | → users |
| witness_id | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

Indexes: `(cycle_id)`.

### Operation theatre (OT)

#### `ot_anaesthesia_types`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  |  |
| basis | TEXT | no |  |  |
| value | REAL | no | 0 |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| consent_needed | INTEGER | no | 1 |  |

#### `ot_case_procedures`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| case_id | INTEGER | no |  | → ot_cases |
| service_id | INTEGER | no |  | → services |
| code | TEXT | no |  |  |
| name | TEXT | no |  |  |
| side | TEXT | no | 'N/A' |  |

Indexes: `(case_id)`.

#### `ot_case_vitals`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| case_id | INTEGER | no |  | → ot_cases |
| phase | TEXT | no |  |  |
| at | TEXT | no |  |  |
| bp | TEXT | yes |  |  |
| pulse | INTEGER | yes |  |  |
| spo2 | INTEGER | yes |  |  |
| etco2 | INTEGER | yes |  |  |
| pain | INTEGER | yes |  |  |
| aldrete | INTEGER | yes |  |  |
| note | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |

Indexes: `(case_id)`.

#### `ot_cases`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → ot_requests, unique |
| sign_in | TEXT | yes |  |  |
| sign_in_by | INTEGER | yes |  | → users |
| in_room_at | TEXT | yes |  |  |
| time_out | TEXT | yes |  |  |
| time_out_by | INTEGER | yes |  | → users |
| incision_at | TEXT | yes |  |  |
| anaesthesia_type_id | INTEGER | yes |  | → ot_anaesthesia_types |
| airway | TEXT | yes |  |  |
| airway_detail | TEXT | yes |  |  |
| agents | TEXT | yes |  |  |
| anaesthesia_start | TEXT | yes |  |  |
| anaesthesia_end | TEXT | yes |  |  |
| crystalloid_ml | INTEGER | yes |  |  |
| colloid_ml | INTEGER | yes |  |  |
| blood_units_given | INTEGER | yes |  |  |
| blood_loss_ml | INTEGER | yes |  |  |
| urine_ml | INTEGER | yes |  |  |
| anaesthesia_note | TEXT | yes |  |  |
| anaesthesia_by | INTEGER | yes |  | → users |
| findings | TEXT | yes |  |  |
| details | TEXT | yes |  |  |
| complications | TEXT | yes |  |  |
| implants | TEXT | yes |  |  |
| specimens | TEXT | yes |  |  |
| drains | TEXT | yes |  |  |
| surgery_end_at | TEXT | yes |  |  |
| op_note_by | INTEGER | yes |  | → users |
| op_note_at | TEXT | yes |  |  |
| sign_out | TEXT | yes |  |  |
| sign_out_by | INTEGER | yes |  | → users |
| out_of_room_at | TEXT | yes |  |  |
| recovery_in_at | TEXT | yes |  |  |
| recovery_out_at | TEXT | yes |  |  |
| destination | TEXT | yes |  |  |
| recovery_note | TEXT | yes |  |  |
| recovery_by | INTEGER | yes |  | → users |

#### `ot_charge_items`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → ot_requests |
| bill_item_id | INTEGER | no |  | → bill_items |
| item_id | INTEGER | no |  | → drug_items |
| store_id | INTEGER | no |  | → inv_stores |
| qty | INTEGER | no |  |  |
| note | TEXT | yes |  |  |
| issued_at | TEXT | no | datetime('now', 'localtime') |  |
| issued_by | INTEGER | yes |  | → users |

Indexes: `(request_id)`.

#### `ot_charges`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → ot_requests, unique |
| bill_id | INTEGER | no |  | → bills |
| total | REAL | no |  |  |
| computed_total | REAL | no |  |  |
| lines | TEXT | no |  |  |
| snapshot | TEXT | no |  |  |
| adjust_reason | TEXT | yes |  |  |
| posted_at | TEXT | no | datetime('now', 'localtime') |  |
| posted_by | INTEGER | yes |  | → users |

#### `ot_consent_templates`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| kind | TEXT | no |  | unique |
| title | TEXT | no |  |  |
| body | TEXT | no |  |  |
| version | INTEGER | no | 1 |  |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |
| body_ar | TEXT | yes |  |  |

#### `ot_consents`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → ot_requests |
| kind | TEXT | no |  |  |
| title | TEXT | no |  |  |
| version | INTEGER | no | 1 |  |
| body | TEXT | no |  |  |
| status | TEXT | no | 'Pending' |  |
| signer_name | TEXT | yes |  |  |
| signer_relation | TEXT | yes |  |  |
| witness | TEXT | yes |  |  |
| doctor_id | INTEGER | yes |  | → doctors |
| signed_on | TEXT | yes |  |  |
| recorded_by | INTEGER | yes |  | → users |
| recorded_at | TEXT | yes |  |  |
| withdraw_reason | TEXT | yes |  |  |
| withdrawn_by | INTEGER | yes |  | → users |
| withdrawn_at | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| body_ar | TEXT | yes |  |  |

Indexes: `(request_id)`.

#### `ot_implant_uses`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → ot_requests |
| ot_case_id | INTEGER | yes |  | → ot_cases |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| item_id | INTEGER | yes |  | → drug_items |
| description | TEXT | no |  |  |
| gtin | TEXT | yes |  |  |
| lot | TEXT | yes |  |  |
| serial | TEXT | yes |  |  |
| expiry | TEXT | yes |  |  |
| sfda_code | TEXT | yes |  |  |
| qty | INTEGER | no | 1 |  |
| site | TEXT | yes |  |  |
| udi_raw | TEXT | yes |  |  |
| loaner_id | INTEGER | yes |  | → cssd_loaners |
| charge_item_id | INTEGER | yes |  | → ot_charge_items |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| recorded_by | INTEGER | yes |  | → users |
| removed_at | TEXT | yes |  |  |
| removed_by | INTEGER | yes |  | → users |
| removed_reason | TEXT | yes |  |  |

Indexes: `(request_id)`, `(patient_id)`, `(gtin)`.

#### `ot_pac`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → ot_requests |
| anaesthetist_id | INTEGER | no |  | → doctors |
| decision | TEXT | no |  |  |
| decision_reason | TEXT | yes |  |  |
| asa | INTEGER | no |  |  |
| asa_emergency | INTEGER | no | 0 |  |
| comorbidities | TEXT | yes |  |  |
| history | TEXT | yes |  |  |
| current_meds | TEXT | yes |  |  |
| mallampati | TEXT | yes |  |  |
| mouth_opening | TEXT | yes |  |  |
| neck_movement | TEXT | yes |  |  |
| dentition | TEXT | yes |  |  |
| vitals | TEXT | yes |  |  |
| investigations | TEXT | yes |  |  |
| anaesthesia_type_id | INTEGER | yes |  | → ot_anaesthesia_types |
| npo | TEXT | yes |  |  |
| premedication | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Indexes: `(request_id)`.

#### `ot_preop`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → ot_requests, unique |
| id_band | INTEGER | no | 0 |  |
| site_marked | INTEGER | no | 0 |  |
| npo | INTEGER | no | 0 |  |
| jewellery | INTEGER | no | 0 |  |
| investigations | INTEGER | no | 0 |  |
| premedication | INTEGER | no | 0 |  |
| bladder | INTEGER | no | 0 |  |
| gown | INTEGER | no | 0 |  |
| vitals | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| checked_by | INTEGER | yes |  | → users |
| checked_at | TEXT | yes |  |  |
| sent_at | TEXT | yes |  |  |
| sent_by | INTEGER | yes |  | → users |

#### `ot_request_procedures`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → ot_requests |
| service_id | INTEGER | no |  | → services |
| code | TEXT | no |  |  |
| name | TEXT | no |  |  |
| side | TEXT | no | 'N/A' |  |
| is_primary | INTEGER | no | 0 |  |

Indexes: `(request_id)`.

#### `ot_requests`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_no | TEXT | no |  | unique |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| surgeon_id | INTEGER | no |  | → doctors |
| assistant_id | INTEGER | yes |  | → doctors |
| urgency | TEXT | no | 'Elective' |  |
| planned_date | TEXT | no |  |  |
| planned_minutes | INTEGER | no |  |  |
| diagnosis | TEXT | no |  |  |
| anaesthesia_type_id | INTEGER | yes |  | → ot_anaesthesia_types |
| theatre_id | INTEGER | yes |  | → ot_theatres |
| room_category_id | INTEGER | yes |  | → ip_bed_categories |
| blood_units | INTEGER | yes |  |  |
| implants_note | TEXT | yes |  |  |
| equipment_note | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| status | TEXT | no | 'Requested' |  |
| cancel_reason | TEXT | yes |  |  |
| estimate_total | REAL | yes |  |  |
| estimate_json | TEXT | yes |  |  |
| estimated_at | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| asa | INTEGER | yes |  |  |
| scheduled_start | TEXT | yes |  |  |
| scheduled_end | TEXT | yes |  |  |
| anaesthetist_id | INTEGER | yes |  | → doctors |
| scrub_nurse | TEXT | yes |  |  |
| team_note | TEXT | yes |  |  |
| schedule_override | TEXT | yes |  |  |
| scheduled_by | INTEGER | yes |  | → users |
| scheduled_at | TEXT | yes |  |  |
| postpone_reason | TEXT | yes |  |  |

Indexes: `(status, planned_date)`; `(patient_id)`.

#### `ot_tariff`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| assistant_pct | REAL | no | 20 |  |
| multi_second_pct | REAL | no | 50 |  |
| multi_other_pct | REAL | no | 25 |  |
| bilateral_pct | REAL | no | 150 |  |
| emergency_pct | REAL | no | 25 |  |
| asa_high_pct | REAL | no | 20 |  |
| recovery_rate | REAL | no | 0 |  |
| room_applies | TEXT | yes |  |  |
| emergency_applies | TEXT | yes |  |  |
| updated_at | TEXT | yes |  |  |

#### `ot_theatres`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| theatre_type | TEXT | no | 'Major' |  |
| first_hour_rate | REAL | no | 0 |  |
| extra_30_rate | REAL | no | 0 |  |
| active | INTEGER | no | 1 |  |

### Blood bank

#### `bb_bag_types`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | unique |
| bag_system | TEXT | no |  |  |
| item_id | INTEGER | no |  | → drug_items |
| isbt_product_id | INTEGER | no |  | → bb_isbt_products |
| volume_ml | INTEGER | no | 450 |  |
| anticoagulant | TEXT | yes |  |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

#### `bb_bedside_logs`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| issue_id | INTEGER | no |  | → bb_issues |
| user_id | INTEGER | yes |  | → users |
| scanned_mrn | TEXT | yes |  |  |
| scanned_unit | TEXT | yes |  |  |
| result | TEXT | no |  |  |
| at | TEXT | no | datetime('now', 'localtime') |  |

Indexes: `(issue_id)`.

#### `bb_collections`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donation_id | INTEGER | no |  | → bb_donations, unique |
| donor_id | INTEGER | no |  | → bb_donors |
| din | TEXT | no |  | unique |
| bag_type_id | INTEGER | no |  | → bb_bag_types |
| store_id | INTEGER | no |  | → inv_stores |
| bag_batch_id | INTEGER | yes |  | → stock_batches |
| bag_batch_no | TEXT | yes |  |  |
| started_at | TEXT | no |  |  |
| ended_at | TEXT | no |  |  |
| volume_ml | INTEGER | no |  |  |
| outcome | TEXT | no |  |  |
| reaction | TEXT | no | 'None' |  |
| reaction_note | TEXT | yes |  |  |
| note | TEXT | yes |  |  |
| collected_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| abo_group | TEXT | yes |  |  |
| rh_d | TEXT | yes |  |  |
| grouping_note | TEXT | yes |  |  |
| grouped_at | TEXT | yes |  |  |
| grouped_by | INTEGER | yes |  | → users |
| lab_received_at | TEXT | yes |  |  |
| lab_received_by | INTEGER | yes |  | → users |
| grouping_status | TEXT | yes |  |  |
| grouping_authorised_by | INTEGER | yes |  | → users |
| grouping_authorised_at | TEXT | yes |  |  |

Indexes: `(donor_id)`.

#### `bb_crossmatches`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → bb_requests |
| sample_id | INTEGER | no |  | → bb_patient_samples |
| unit_id | INTEGER | no |  | → bb_units |
| method | TEXT | yes |  |  |
| result | TEXT | yes |  |  |
| status | TEXT | no | 'Pending' |  |
| selected_by | INTEGER | yes |  | → users |
| selected_at | TEXT | no | datetime('now', 'localtime') |  |
| entered_by | INTEGER | yes |  | → users |
| entered_at | TEXT | yes |  |  |
| authorised_by | INTEGER | yes |  | → users |
| authorised_at | TEXT | yes |  |  |
| note | TEXT | yes |  |  |

Indexes: `(request_id)`, `(unit_id)`.

#### `bb_donation_tests`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donation_id | INTEGER | no |  | → bb_donations |
| collection_id | INTEGER | no |  | → bb_collections |
| test_id | INTEGER | no |  | → bb_tti_tests |
| test_code | TEXT | no |  |  |
| test_name | TEXT | no |  |  |
| result | TEXT | no |  |  |
| attempt | INTEGER | no | 1 |  |
| entered_at | TEXT | no | datetime('now', 'localtime') |  |
| entered_by | INTEGER | yes |  | → users |
| decision | TEXT | yes |  |  |
| decision_note | TEXT | yes |  |  |
| decided_at | TEXT | yes |  |  |
| decided_by | INTEGER | yes |  | → users |
| status | TEXT | no | 'Authorised' |  |
| authorised_by | INTEGER | yes |  | → users |
| authorised_at | TEXT | yes |  |  |

Unique: `(collection_id, test_id, attempt)`.

Indexes: `(donation_id)`.

#### `bb_donations`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donation_no | TEXT | no |  | unique |
| donor_id | INTEGER | no |  | → bb_donors |
| isbt_product_id | INTEGER | no |  | → bb_isbt_products |
| bag_type_id | INTEGER | yes |  | → bb_bag_types |
| status | TEXT | no | 'Registered' |  |
| deferral_type | TEXT | yes |  |  |
| deferral_until | TEXT | yes |  |  |
| deferral_reason | TEXT | yes |  |  |
| cancel_reason | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Indexes: `(donor_id, status)`.

#### `bb_donor_blocks`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donor_id | INTEGER | no |  | → bb_donors |
| donation_id | INTEGER | yes |  | → bb_donations |
| block_type | TEXT | no |  |  |
| reason | TEXT | no |  |  |
| blocked_until | TEXT | yes |  |  |
| source | TEXT | no | 'Manual' |  |
| active | INTEGER | no | 1 |  |
| blocked_at | TEXT | no | datetime('now', 'localtime') |  |
| blocked_by | INTEGER | yes |  | → users |
| unblocked_at | TEXT | yes |  |  |
| unblocked_by | INTEGER | yes |  | → users |
| unblock_reason | TEXT | yes |  |  |

Indexes: `(donor_id, active)`.

#### `bb_donors`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donor_no | TEXT | no |  | unique |
| patient_id | INTEGER | yes |  | → patients |
| id_type | TEXT | no |  |  |
| id_number | TEXT | no |  |  |
| full_name | TEXT | no |  |  |
| full_name_ar | TEXT | yes |  |  |
| gender | TEXT | no |  |  |
| date_of_birth | TEXT | no |  |  |
| phone | TEXT | no |  |  |
| email | TEXT | yes |  |  |
| nationality | TEXT | yes |  |  |
| blood_group | TEXT | yes |  |  |
| donor_type | TEXT | no | 'Voluntary' |  |
| address | TEXT | yes |  |  |
| notes | TEXT | yes |  |  |
| status | TEXT | no | 'Eligible' |  |
| block_reason | TEXT | yes |  |  |
| blocked_until | TEXT | yes |  |  |
| blocked_at | TEXT | yes |  |  |
| blocked_by | INTEGER | yes |  | → users |
| last_donation_at | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |

Indexes: `(patient_id)`; `UNIQUE (id_type, id_number)`.

#### `bb_isbt_products`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| product_code | TEXT | no |  | unique |
| name | TEXT | no |  |  |
| name_ar | TEXT | yes |  |  |
| category | TEXT | no |  |  |
| is_whole_blood | INTEGER | no | 0 |  |
| shelf_life_days | INTEGER | no | 35 |  |
| shelf_life_hours | INTEGER | no | 0 |  |
| temp_min | REAL | yes |  |  |
| temp_max | REAL | yes |  |  |
| default_volume_ml | INTEGER | yes |  |  |
| service_id | INTEGER | yes |  | → services |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| separation_hours | INTEGER | yes |  |  |

#### `bb_issues`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| issue_no | TEXT | no |  | unique |
| request_id | INTEGER | no |  | → bb_requests |
| unit_id | INTEGER | no |  | → bb_units |
| crossmatch_id | INTEGER | yes |  | → bb_crossmatches |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| emergency | INTEGER | no | 0 |  |
| emergency_reason | TEXT | yes |  |  |
| untested_ack | INTEGER | no | 0 |  |
| received_by_name | TEXT | no |  |  |
| issued_at | TEXT | no | datetime('now', 'localtime') |  |
| issued_by | INTEGER | yes |  | → users |
| order_id | INTEGER | yes |  | → service_orders |
| charge_note | TEXT | yes |  |  |
| status | TEXT | no | 'Issued' |  |
| returned_at | TEXT | yes |  |  |
| returned_by | INTEGER | yes |  | → users |
| return_reason | TEXT | yes |  |  |
| returned_to_stock | INTEGER | yes |  |  |
| checked_at | TEXT | yes |  |  |
| checked_by | INTEGER | yes |  | → users |
| second_checker_id | INTEGER | yes |  | → users |
| started_at | TEXT | yes |  |  |
| started_by | INTEGER | yes |  | → users |
| ended_at | TEXT | yes |  |  |
| ended_by | INTEGER | yes |  | → users |
| volume_ml | INTEGER | yes |  |  |
| over_time | INTEGER | no | 0 |  |

Indexes: `(request_id)`, `(patient_id)`, `(status, issued_at)`.

#### `bb_manual_releases`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| collection_id | INTEGER | no |  | → bb_collections |
| reason | TEXT | no |  |  |
| status | TEXT | no | 'Pending' |  |
| requested_by | INTEGER | no |  | → users |
| requested_at | TEXT | no |  |  |
| verified_by | INTEGER | yes |  | → users |
| verified_at | TEXT | yes |  |  |
| verify_note | TEXT | yes |  |  |

Indexes: `(collection_id)`.

#### `bb_patient_samples`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| sample_no | TEXT | no |  | unique |
| patient_id | INTEGER | no |  | → patients |
| request_id | INTEGER | no |  | → bb_requests |
| taken_at | TEXT | no |  |  |
| taken_by_name | TEXT | no |  |  |
| received_at | TEXT | no | datetime('now', 'localtime') |  |
| received_by | INTEGER | yes |  | → users |
| abo_group | TEXT | yes |  |  |
| rh_d | TEXT | yes |  |  |
| antibody_screen | TEXT | yes |  |  |
| status | TEXT | no | 'Received' |  |
| entered_by | INTEGER | yes |  | → users |
| entered_at | TEXT | yes |  |  |
| authorised_by | INTEGER | yes |  | → users |
| authorised_at | TEXT | yes |  |  |
| note | TEXT | yes |  |  |

Indexes: `(patient_id)`, `(request_id)`.

#### `bb_physical_exams`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donation_id | INTEGER | no |  | → bb_donations, unique |
| donor_id | INTEGER | no |  | → bb_donors |
| bp_systolic | INTEGER | no |  |  |
| bp_diastolic | INTEGER | no |  |  |
| pulse | INTEGER | no |  |  |
| temperature | REAL | no |  |  |
| weight_kg | REAL | no |  |  |
| hemoglobin | REAL | no |  |  |
| hematocrit | REAL | yes |  |  |
| arm_inspection | TEXT | no | 'Clear' |  |
| notes | TEXT | yes |  |  |
| result | TEXT | no |  |  |
| deferral_type | TEXT | yes |  |  |
| deferral_days | INTEGER | yes |  |  |
| deferral_reason | TEXT | yes |  |  |
| examined_at | TEXT | no | datetime('now', 'localtime') |  |
| examined_by | INTEGER | yes |  | → users |

#### `bb_questionnaire_answers`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| questionnaire_id | INTEGER | no |  | → bb_questionnaires |
| question_id | INTEGER | no |  | → bb_questions |
| question_text | TEXT | no |  |  |
| answer | TEXT | yes |  |  |
| triggered_deferral | TEXT | no | 'None' |  |
| deferral_days | INTEGER | yes |  |  |
| deferral_reason | TEXT | yes |  |  |

Indexes: `(questionnaire_id)`.

#### `bb_questionnaire_links`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donation_id | INTEGER | no |  | → bb_donations |
| token | TEXT | no |  | unique |
| expires_at | TEXT | no |  |  |
| used_at | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Indexes: `(donation_id)`.

#### `bb_questionnaires`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| donation_id | INTEGER | no |  | → bb_donations, unique |
| donor_id | INTEGER | no |  | → bb_donors |
| isbt_product_id | INTEGER | no |  | → bb_isbt_products |
| mode | TEXT | no |  |  |
| pdpl_consent | INTEGER | no | 0 |  |
| flagged_block_type | TEXT | no | 'None' |  |
| flagged_days | INTEGER | yes |  |  |
| flagged_reasons | TEXT | yes |  |  |
| submitted_at | TEXT | no | datetime('now', 'localtime') |  |
| submitted_by | INTEGER | yes |  | → users |
| status | TEXT | no | 'Pending verification' |  |
| verified_at | TEXT | yes |  |  |
| verified_by | INTEGER | yes |  | → users |
| verification_note | TEXT | yes |  |  |

#### `bb_questions`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| isbt_product_id | INTEGER | no |  | → bb_isbt_products |
| parent_question_id | INTEGER | yes |  | → bb_questions |
| trigger_answer | TEXT | yes |  |  |
| question_text | TEXT | no |  |  |
| question_text_ar | TEXT | yes |  |  |
| answer_type | TEXT | no | 'Yes/No' |  |
| choices | TEXT | yes |  |  |
| deferral_answer | TEXT | yes |  |  |
| deferral_type | TEXT | no | 'None' |  |
| deferral_days | INTEGER | yes |  |  |
| deferral_reason | TEXT | yes |  |  |
| required | INTEGER | no | 1 |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Indexes: `(isbt_product_id, sort_order)`.

#### `bb_reactions`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| issue_id | INTEGER | no |  | → bb_issues |
| patient_id | INTEGER | no |  | → patients |
| reaction_type | TEXT | no |  |  |
| severity | TEXT | no |  |  |
| symptoms | TEXT | no |  |  |
| actions | TEXT | yes |  |  |
| reported_at | TEXT | no | datetime('now', 'localtime') |  |
| reported_by | INTEGER | yes |  | → users |
| status | TEXT | no | 'Open' |  |
| investigation | TEXT | yes |  |  |
| outcome | TEXT | yes |  |  |
| closed_at | TEXT | yes |  |  |
| closed_by | INTEGER | yes |  | → users |

Indexes: `(issue_id)`, `(patient_id)`.

#### `bb_request_items`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_id | INTEGER | no |  | → bb_requests |
| category | TEXT | no |  |  |
| units | INTEGER | no |  |  |

Indexes: `(request_id)`.

#### `bb_requests`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| request_no | TEXT | no |  | unique |
| patient_id | INTEGER | no |  | → patients |
| encounter_id | INTEGER | yes |  | → encounters |
| ot_request_id | INTEGER | yes |  | → ot_requests |
| doctor_id | INTEGER | yes |  | → doctors |
| priority | TEXT | no | 'Routine' |  |
| indication | TEXT | no |  |  |
| hb | REAL | yes |  |  |
| required_by | TEXT | yes |  |  |
| consent_confirmed | INTEGER | no | 0 |  |
| status | TEXT | no | 'Open' |  |
| cancel_reason | TEXT | yes |  |  |
| closed_at | TEXT | yes |  |  |
| closed_by | INTEGER | yes |  | → users |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

Indexes: `(patient_id)`, `(status, created_at)`.

#### `bb_settings`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| facility_code | TEXT | no | 'W0000' |  |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |
| result_source | TEXT | no | 'Laboratory' |  |
| sample_valid_hours | INTEGER | no | 72 |  |
| two_sample_rule | INTEGER | no | 1 |  |
| completion_hours | INTEGER | no | 4 |  |
| return_minutes | INTEGER | no | 30 |  |

#### `bb_transfusion_vitals`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| issue_id | INTEGER | no |  | → bb_issues |
| stage | TEXT | no |  |  |
| temperature | REAL | yes |  |  |
| pulse | INTEGER | yes |  |  |
| bp_systolic | INTEGER | yes |  |  |
| bp_diastolic | INTEGER | yes |  |  |
| resp_rate | INTEGER | yes |  |  |
| spo2 | INTEGER | yes |  |  |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| recorded_by | INTEGER | yes |  | → users |

Indexes: `(issue_id)`.

#### `bb_tti_tests`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| code | TEXT | no |  | unique |
| name | TEXT | no |  |  |
| name_ar | TEXT | yes |  |  |
| method | TEXT | yes |  |  |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |

#### `bb_units`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| unit_no | TEXT | no |  | unique |
| din | TEXT | no |  |  |
| collection_id | INTEGER | no |  | → bb_collections |
| donation_id | INTEGER | no |  | → bb_donations |
| parent_unit_id | INTEGER | yes |  | → bb_units |
| isbt_product_id | INTEGER | no |  | → bb_isbt_products |
| product_code | TEXT | no |  |  |
| product_name | TEXT | no |  |  |
| volume_ml | INTEGER | yes |  |  |
| abo_group | TEXT | yes |  |  |
| rh_d | TEXT | yes |  |  |
| collected_at | TEXT | no |  |  |
| expires_at | TEXT | no |  |  |
| status | TEXT | no | 'Quarantine' |  |
| released_at | TEXT | yes |  |  |
| released_by | INTEGER | yes |  | → users |
| discarded_at | TEXT | yes |  |  |
| discarded_by | INTEGER | yes |  | → users |
| discard_reason | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| untested | INTEGER | no | 0 |  |
| manual_release_id | INTEGER | yes |  | → bb_manual_releases |
| recall_at | TEXT | yes |  |  |
| recall_reason | TEXT | yes |  |  |

Indexes: `(collection_id)`, `(status, isbt_product_id)`.

### Obstetrics (antenatal care)

#### `ob_pregnancies`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients |
| status | TEXT | no | 'Active' | CHECK ('Active', 'Closed') |
| lmp_date | TEXT | yes |  | ISO date |
| edd_date | TEXT | yes |  | ISO date; derived from LMP + 280 days when left blank |
| gravida | INTEGER | yes |  |  |
| para | INTEGER | yes |  |  |
| abortus | INTEGER | yes |  |  |
| living | INTEGER | yes |  |  |
| notes | TEXT | yes |  |  |
| closed_reason | TEXT | yes |  |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |
| created_by | INTEGER | yes |  | → users |
| closed_at | TEXT | yes |  |  |
| closed_by | INTEGER | yes |  | → users |

Indexes: `(patient_id)`, `(status)`. At most one Active episode per patient (enforced in `obstetrics.py`).

#### `ob_anc_visits`

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pregnancy_id | INTEGER | no |  | → ob_pregnancies |
| visit_date | TEXT | no |  | ISO date |
| gest_weeks | INTEGER | yes |  | derived from LMP when omitted |
| gest_days | INTEGER | yes |  | derived from LMP when omitted |
| weight_kg | REAL | yes |  |  |
| bp_systolic | INTEGER | yes |  |  |
| bp_diastolic | INTEGER | yes |  |  |
| fundal_height_cm | REAL | yes |  |  |
| fetal_heart | TEXT | yes |  |  |
| complaints | TEXT | yes |  |  |
| plan | TEXT | yes |  |  |
| next_visit_date | TEXT | yes |  | ISO date |
| recorded_at | TEXT | no | datetime('now', 'localtime') |  |
| recorded_by | INTEGER | yes |  | → users |
| updated_at | TEXT | yes |  |  |
| updated_by | INTEGER | yes |  | → users |

Indexes: `(pregnancy_id)`, `(visit_date)`. Visits of a Closed episode cannot be added or edited.

#### `ob_risk_assessments` (M2)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pregnancy_id | INTEGER | no |  | → ob_pregnancies |
| factors | TEXT | no | '[]' | JSON list of `obstetrics.RISK_FACTORS` names |
| other | TEXT | yes |  | free-text factor (counts as Moderate) |
| note | TEXT | yes |  |  |
| assessed_at | TEXT | no | datetime('now', 'localtime') |  |
| assessed_by | INTEGER | yes |  | → users |

Index `(pregnancy_id)`. The latest row is the current assessment; earlier ones are history. Derived flags (maternal
age, para ≥ 5, BP ≥ 140 / 90 at the last visit, ≥ 41 weeks) are computed, never stored.

#### `ob_anc_tests` (M2)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| name | TEXT | no |  | UNIQUE |
| service_id | INTEGER | yes |  | → services (not Surgery); NULL = not mapped, can't be ordered |
| from_week / to_week | INTEGER | no | 0 / 42 | gestational window |
| sort_order | INTEGER | no | 0 |  |
| active | INTEGER | no | 1 |  |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

Seeded once (15 MOH / WHO tests, services unmapped) by `obstetrics.seed_tests`.

#### `ob_investigations` (M2)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pregnancy_id | INTEGER | no |  | → ob_pregnancies |
| test_id | INTEGER | no |  | → ob_anc_tests |
| service_order_id | INTEGER | no |  | → service_orders, UNIQUE |
| gest_weeks | INTEGER | yes |  | gestation when ordered |
| ordered_at | TEXT | no | datetime('now', 'localtime') |  |
| ordered_by | INTEGER | yes |  | → users |

Index `(pregnancy_id)`. Status and results come from the linked `service_orders` / authorised `diag_results`. Neither
M2 child table is in `merge.MOVE` (they follow the pregnancy).

#### `ob_labours` (M3-1)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pregnancy_id | INTEGER | no |  | → ob_pregnancies (one In labour at a time) |
| status | TEXT | no | 'In labour' | CHECK In labour / Delivered / Transferred / Cancelled |
| admission_id | INTEGER | yes |  | → admissions (mother's current admission at start) |
| encounter_id | INTEGER | yes |  | → encounters (open ER visit when not admitted) |
| onset_at / rom_at | TEXT | yes |  | local timestamps, not in the future |
| membranes | TEXT | no | 'Intact' | Intact / Ruptured |
| companion, notes | TEXT | yes |  |  |
| started_at / started_by | TEXT / INTEGER | no / yes | datetime('now', 'localtime') | → users |
| ended_at / ended_by / end_reason | TEXT / INTEGER / TEXT | yes |  | Transferred / Cancelled need a reason |

Indexes `(pregnancy_id)`, `(status)`. Not in `merge.MOVE` (follows the pregnancy).

#### `ob_partograph_entries` (M3-1)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| labour_id | INTEGER | no |  | → ob_labours |
| observed_at | TEXT | no |  | not before the previous entry, not in the future |
| dilatation_cm (0–10), descent_fifths (0–5), contractions_10min, contraction_seconds, fhr, pulse, bp_systolic, bp_diastolic | INTEGER | yes |  |  |
| temperature | REAL | yes |  | 30–45 °C |
| liquor, moulding, urine | TEXT | yes |  | `labour.LIQUOR` / `MOULDING` / `URINE` |
| oxytocin, medicine, note | TEXT | yes |  |  |
| recorded_at / recorded_by | TEXT / INTEGER | no / yes | datetime('now', 'localtime') | → users |

Index `(labour_id)`. WHO Labour Care Guide alerts (progress limits from 5 cm, second stage, FHR, contractions,
vital signs, liquor, moulding) are computed by `labour.progress` / `entry_alerts`, never stored.

#### `ob_deliveries` (M3-2)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| labour_id | INTEGER | no |  | → ob_labours, UNIQUE |
| delivered_at | TEXT | no |  | not in the future |
| mode | TEXT | no |  | `labour.MODES` (indication required for vacuum / forceps / caesarean) |
| presentation, indication, placenta, third_stage, perineum | TEXT | yes |  | `labour` lists |
| placenta_at | TEXT | yes |  | not before the delivery |
| blood_loss_ml | INTEGER | yes |  | PPH flag ≥ 500 vaginal / ≥ 1000 caesarean (computed) |
| complications, delivered_by, assisted_by, notes | TEXT | yes |  |  |
| recorded_at / recorded_by | TEXT / INTEGER | no / yes | datetime('now', 'localtime') | → users |

Recording it sets the labour Delivered and closes the pregnancy (`closed_reason = 'Delivered'`).

#### `ob_babies` (M3-2)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| delivery_id | INTEGER | no |  | → ob_deliveries |
| birth_order | INTEGER | no | 1 | twins / triplets |
| born_at | TEXT | no |  | defaults to the delivery time |
| sex | TEXT | no |  | `gender` list |
| weight_g, length_cm, head_cm | INTEGER / REAL | yes |  |  |
| apgar_json | TEXT | no | '{}' | {"1": [A, P, G, A, R], "5": …, "10": …} |
| apgar1 / apgar5 / apgar10 | INTEGER | yes |  | totals (5-min required for a live birth) |
| resuscitation | TEXT | yes |  | `labour.RESUSCITATION` |
| outcome | TEXT | no |  | Live birth / Stillbirth at delivery; Neonatal death recorded later |
| stillbirth_type | TEXT | yes |  | Fresh / Macerated |
| died_at, death_cause, death_recorded_by | TEXT / TEXT / INTEGER | yes |  | neonatal death within 28 days (early < 7 days, late 7–27, computed) |
| notes | TEXT | yes |  |  |
| baby_patient_id | INTEGER | yes |  | → patients (live births; in `merge.MOVE`) |
| created_at | TEXT | no | datetime('now', 'localtime') |  |

Indexes `(delivery_id)`, `(baby_patient_id)`.

#### M3-3 columns on `ob_pregnancies` (`EXTRA_COLUMNS`)

`outcome` (Complete / Incomplete / Missed miscarriage, Ectopic pregnancy, Molar pregnancy, Transferred care, Other by
hand; Delivered from a delivery; Termination (MTP) only from a performed MTP), `outcome_date`, `end_gest_weeks`,
`management` (Expectant / Medical / Surgical (evacuation) / Surgical (laparoscopy / laparotomy)).

#### `ob_mtp_requests` (M3-3)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| pregnancy_id | INTEGER | no |  | → ob_pregnancies (one Requested / Approved at a time) |
| status | TEXT | no | 'Requested' | CHECK Requested / Approved / Rejected / Performed / Cancelled |
| gest_days | INTEGER | no |  | at the request |
| indication | TEXT | no |  | `obstetrics.MTP_INDICATIONS` (limit 40 / 120 days / none – Art. 22) |
| clinical_summary | TEXT | no |  |  |
| requested_at / requested_by | TEXT / INTEGER | no / yes | datetime('now', 'localtime') | → users |
| committee | TEXT | yes |  | JSON [{"name", "specialty"}], 3 or more |
| decision_date, director, decision_note | TEXT | yes |  | director = hospital director / designee |
| decided_at / decided_by | TEXT / INTEGER | yes |  | `anc:approve`, not the requester |
| woman_consent_at, guardian_name, guardian_relation, guardian_consent_at, consent_by | TEXT … | yes |  | both needed before performing |
| method, performed_at, performed_by, performed_note | TEXT … | yes |  | Medical / Surgical |
| cancel_reason | TEXT | yes |  |  |

Index `(pregnancy_id)`. Not in `merge.MOVE` (follows the pregnancy).

#### `ob_postnatal_visits` (M4)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| delivery_id | INTEGER | no |  | → ob_deliveries |
| visit_at | TEXT | no |  | not before the delivery, not in the future |
| bp_systolic, bp_diastolic, pulse, epds (0–30) | INTEGER | yes |  |  |
| temperature | REAL | yes |  |  |
| uterus, lochia, wound, breastfeeding | TEXT | yes |  | `postnatal` lists |
| breast_problem, contraception, notes | TEXT | yes |  |  |
| next_visit_date | TEXT | yes |  | not in the past |
| recorded_at / recorded_by | TEXT / INTEGER | no / yes | datetime('now', 'localtime') | → users |

Index `(delivery_id)`. WHO contacts (24 h, day 3, days 7–14, 6 weeks) and danger signs are computed.

#### `ob_newborn_checks` (M4)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| baby_id | INTEGER | no |  | → ob_babies (live births not died) |
| check_at | TEXT | no |  | not before the delivery |
| weight_g | INTEGER | yes |  | loss > 10 % of birth weight flagged |
| temperature | REAL | yes |  |  |
| feeding, jaundice, cord | TEXT | yes |  | `postnatal` lists |
| metabolic_screen, hearing_screen, cchd_screen | TEXT | yes |  | Saudi newborn screening |
| bcg, hepb | INTEGER | no | 0 | birth vaccines given at this check |
| notes | TEXT | yes |  |  |
| recorded_at / recorded_by | TEXT / INTEGER | no / yes | datetime('now', 'localtime') | → users |

Index `(baby_id)`. Neither M4 table is in `merge.MOVE`.

#### `ob_rooming_in` (rooming-in cradle)

`id` PK, `baby_id` → ob_babies, `mother_admission_id` → admissions, `created_at` / `created_by`; UNIQUE (baby,
admission); index `(mother_admission_id)`. No bed, stay, encounter or bill: active while the mother's admission is
Admitted / Discharge advised, the baby is a live birth and has no current admission (`labour.CRADLE_SQL`).

#### `nb_referrals` (newborn referral)

`id` PK, `baby_id` → ob_babies, `patient_id` → patients (the baby; in `merge.MOVE`), `encounter_id` → encounters
(UNIQUE; the referral visit, Self pay, no consultation bill), `mother_insurance_id` / `baby_insurance_id` →
patient_insurance (the dependent copy on the baby), `cover_until` (birth + 30 days or the mother's policy end),
`ins_bill_id` → bills (the baby's insurance account, created at the first covered order), `created_at` / `created_by`.

#### `nicu_episodes` (N1)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| patient_id | INTEGER | no |  | → patients (the baby; in `merge.MOVE`) |
| admission_id | INTEGER | no |  | → admissions (the baby's current ADT admission at start) |
| baby_id | INTEGER | yes |  | → ob_babies (born here) |
| status | TEXT | no | 'Active' | CHECK Active / Discharged / Transferred / Died (one Active per baby) |
| reason | TEXT | no |  |  |
| birth_gest_weeks / birth_gest_days / birth_weight_g | INTEGER | yes |  | from the delivery or entered |
| started_at / started_by | TEXT / INTEGER | no / yes | datetime('now', 'localtime') | → users |
| ended_at / ended_by / end_note | TEXT / INTEGER / TEXT | yes |  | note required |

Indexes `(patient_id)`, `(status)`.

#### `nicu_obs` (N1)

| Column | Type | Null | Default | Key |
|---|---|---|---|---|
| id | INTEGER | no |  | PK |
| episode_id | INTEGER | no |  | → nicu_episodes |
| observed_at | TEXT | no |  | not in the future, not before the last entry |
| temperature, glucose, peep, pip, feed_ml, iv_ml_h, urine_ml | REAL | yes |  |  |
| heart_rate, resp_rate, spo2, mean_bp, fio2 (21–100), vent_rate, bilirubin | INTEGER | yes |  |  |
| resp_support, feed_type | TEXT | yes |  | `nicu.SUPPORT` / `FEEDS` |
| stool, note | TEXT | yes |  |  |
| phototherapy | INTEGER | no | 0 |  |
| recorded_at / recorded_by | TEXT / INTEGER | no / yes | datetime('now', 'localtime') | → users |

Index `(episode_id)`. Neonatal alerts (`nicu.obs_alerts`) are computed, never stored.

#### `nicu_growth` (N2)

`id` PK, `episode_id` → nicu_episodes, `measured_on` (not before birth, not in the future), `weight_g`, `length_cm`,
`head_cm`, `recorded_at` / `recorded_by`. Index `(episode_id)`. Corrected age, the weight chart and the day the birth
weight was regained are computed.

#### `nicu_screens` (N2)

`id` PK, `episode_id` → nicu_episodes, `kind` (ROP eye exam / Cranial ultrasound / Hearing), `done_on`, `result`
(Normal / Abnormal / Refer; finding required unless Normal), `finding`, `follow_up`, `recorded_at` / `recorded_by`.
Index `(episode_id)`. Due windows (`nicu.screening_due`) are computed from birth gestation / weight.

#### `icu_episodes` (I1)

`id` PK, `patient_id` → patients (in `merge.MOVE`), `admission_id` → admissions (the current ADT admission when
started), `source` (Emergency / Ward / Operation theatre / Other hospital), `reason`, `weight_kg` (urine-output rate),
`status` (Active / Transferred to ward / Discharged / Transferred to another hospital / Died; one Active per patient),
`started_at` / `started_by`, `ended_at` / `ended_by`, `end_note`. Index `(patient_id)`.

#### `icu_obs` (I1)

`id` PK, `episode_id` → icu_episodes, `observed_at` (in order, not in the future), vitals (`temperature`, `heart_rate`,
`resp_rate`, `sbp`, `dbp`, `map` – from BP when blank –, `spo2`), `gcs_e` / `gcs_v` / `gcs_m`, `rass`, `cpot`,
`resp_support`, `vent_mode`, `fio2`, `peep`, `tidal_ml`, `vent_rate`, `plateau`, ABG (`ph`, `pao2`, `paco2`, `hco3`,
`lactate`), `vasopressor` + `vaso_dose` (µg/kg/min), `glucose`, `intake_ml`, `urine_ml`, `note`, `recorded_at` /
`recorded_by`. Index `(episode_id)`. GCS total, P/F ratio and alerts (`icu.obs_alerts`) are computed, never stored.

#### `icu_devices` (I1)

`id` PK, `episode_id` → icu_episodes, `kind` (central line, arterial line, ETT, tracheostomy, urinary / dialysis
catheter, PICC, NG tube), `site`, `inserted_at`, `removed_at` (set for devices still in when the episode ends), `note`,
`recorded_by`, `removed_by`. Index `(episode_id)`. Device days (`icu.device_days`) are computed.

#### `icu_apache` (I2)

`id` PK, `episode_id` → icu_episodes (UNIQUE), worst first-24-h values `temperature`, `map`, `heart_rate`, `resp_rate`,
`fio2`, `pao2`, `paco2`, `ph`, `sodium`, `potassium`, `creatinine` (µmol/L), `acute_renal_failure`, `hematocrit`, `wbc`,
`gcs`, `age`, `chronic_health` (None / Elective postoperative / Non-operative or emergency postoperative),
`recorded_at` / `recorded_by`. The score (`icu.apache_score`) is computed.

#### `icu_sofa` (I2)

`id` PK, `episode_id` → icu_episodes, `day` (UNIQUE with the episode), `pf_ratio`, `ventilated`, `platelets`,
`bilirubin`, `map`, `dopamine` / `dobutamine` / `adrenaline` / `noradrenaline` (µg/kg/min), `gcs`, `creatinine`,
`urine_ml` (the day), `recorded_at` / `recorded_by`. Index `(episode_id)`. Score and change (`icu.sofa_score`) computed.

#### `pharm_interventions` (CP1)

`id` PK, `medication_id` → medications, `patient_id` → patients (in `merge.MOVE`), `kind` (Dose adjustment, Renal /
hepatic dose, Drug interaction, Allergy, Duplicate therapy, Route or frequency, Therapeutic substitution, Antimicrobial
stewardship, Missing information, Other), `recommendation`, `response` (Pending / Accepted / Declined), `response_note`,
`responded_at` / `responded_by`, `created_at` / `created_by`. Indexes `(medication_id)`, `(patient_id)`. Verification
state lives on `medications` (`verify_status` NULL = waiting, Verified, Clarification needed, Rejected; orders from before
CP1 were marked Verified at upgrade).

#### `pom_items` (CP2)

`id` PK, `admission_id` → admissions, `patient_id` → patients (in `merge.MOVE`), `drug`, `generic_id`, `strength`,
`form`, `dose`, `route`, `frequency`, `qty`, `expiry_date`, `condition` (Good / Damaged / Unlabelled / Expired),
`decision` (Continue / Hold / Stop – the admission reconciliation), `decision_note`, `recorded_at` / `recorded_by`,
`pharm_status` (NULL waiting, Verified, Rejected), `pharm_note`, `storage` (bag / locker), `verified_at` /
`verified_by`, `medication_id` (the IP medication with `medications.supply = 'Patient''s own'` created for a continued,
verified medicine), `disposition` (Returned to patient / Destroyed), `disposed_note` (receiver), `witness_id`,
`disposed_at` / `disposed_by`. Indexes `(admission_id)`, `(patient_id)`.

#### `cd_wastage` (CP3)

`id` PK, `item_id` → drug_items (a controlled medicine), `patient_id` → patients (optional; in `merge.MOVE`), `amount`
(text with the unit), `reason` (Part dose not used / Dose prepared, not given / Broken / spilled / Expired / Other),
`note`, `witness_id` (another user), `recorded_at` / `recorded_by`. Index `(patient_id)`. No stock move: the stock had
already left the store.

#### `cd_counts` (CP3)

`id` PK, `store_id` → inv_stores, `item_id` → drug_items, `shift` (Morning / Evening / Night), `counted`, `system_qty`
(stock on hand at the count), `note` (required when they differ), `counted_at` / `counted_by`, `witness_id`. The register
(`controlled.register`) is the `stock_moves` ledger of the store and item with a running balance.

#### `cmp_orders` (CP4)

`id` PK, `kind` (IV admixture / TPN), `patient_id` → patients (in `merge.MOVE`), `encounter_id` → encounters (IP),
`medication_id` (IV admixture: the IP IV medication), `status` (Requested → Verified → Prepared → Released / Cancelled),
IV: `drug_dose`, `diluent`, `final_volume_ml`, `rate_ml_h`; TPN per kg: `weight_kg`, `fluid_ml_kg`, `aa_g_kg`,
`dextrose_g_kg`, `lipid_g_kg`, `na_mmol_kg`, `k_mmol_kg`, `ca_mmol_kg`, `mg_mmol_kg`, `po4_mmol_kg`, `trace_elements`,
`vitamins`, `route` (Central / Peripheral); `infusion_hours`, `bud_hours`, `note`, `requested_at` / `requested_by`,
`verified_*` + `verify_note`, `prepared_*` + `prep_note` (ingredients and lots), `checked_*` (never the preparer),
`expires_at` (beyond-use), `cancel_reason`. Indexes `(patient_id)`, `(encounter_id)`. TPN figures (`compounding.tpn_figures`:
volume, kcal, GIR, osmolarity, Ca × PO4) are computed.

#### `pca_orders` / `pca_obs` (CP5)

`pca_orders`: `id` PK, `admission_id` → admissions, `patient_id` → patients (in `merge.MOVE`), `drug` (+ `drug_other`),
`unit` (mg / microgram), `concentration` (per mL), `bolus`, `lockout_min`, `basal_rate`, `limit_kind` (1-hour / 4-hour
limit), `limit_dose`, `loading_dose`, `note`, `status` (Active / Stopped; one Active per admission), `ordered_at` /
`ordered_by`, `stop_reason`, `stopped_at` / `stopped_by`. `pca_obs`: `id` PK, `pca_id` → pca_orders, `observed_at`,
`pain`, `sedation` (POSS S / 1–4), `resp_rate`, `spo2`, `attempts`, `delivered`, `amount_used`, `note`, `recorded_at` /
`recorded_by`. Alerts (`protocols.pca_alerts`) are computed.

#### `amr_reviews` (CP5)

`id` PK, `medication_id` → medications, `kind` (Approval / 72-hour review), `decision` (Approved / Declined; Continue /
De-escalate / IV to oral / Stop recommended), `note` (indication / recommendation), `created_at` / `created_by`. The
approval also sets `medications.amr_status`; a restricted antimicrobial (`drug_generics.restricted_amr`) is dispensed only
when Approved.

#### `adr_reports` (CP5)

`id` PK, `patient_id` → patients (in `merge.MOVE`), `suspect_drug`, `dose_route`, `reaction`, `onset_date`,
`seriousness`, `outcome`, `action_taken`, `causality` (WHO-UMC), `concomitant`, `sfda_reference`, `sent_at`,
`reported_at` / `reported_by`.

#### `path_cases` and children (HP)

`path_cases`: `id` PK, `case_no` (S + year + 6 digits surgical, C… cytology; UNIQUE), `kind` (Surgical / Cytology),
`order_id` → service_orders (UNIQUE; a billed service of sub-category Histopathology or Cytology), `patient_id` →
patients (in `merge.MOVE`), `ot_case_id` → ot_cases, `clinical_history`, `status` (Received → Grossed → Processing →
Slides ready → Reported), `received_*`, `gross_description`, `grossed_*`, `processing_at`, `slides_ready_at`,
`microscopic`, `diagnosis`, `synoptic` (key: value lines), `adequacy`, `category` (Bethesda), `signed_out_*`,
`result_id` → diag_results (written at sign-out: Authorised, one level). Index `(patient_id)`.
`path_specimens` (`case_id`, `part` A…, `site`, `description`, `container`, `fixative`, `fixation_start`),
`path_blocks` (`specimen_id`, `block_no` A1…, `description`, `location`), `path_slides` (`case_id`, `block_id` NULL for
cytology smears, `slide_no` A1-1 / S1, `kind`, `stain`, `status` Requested / Ready, `location`, requested / ready),
`path_frozen` (`case_id`, `specimen_id`, `received_at`, `diagnosis`, `reported_at` / `reported_by`, `called_to`),
`path_addenda` (`case_id`, `kind` Addendum / Amended report, `text`, `reason`, created), `path_loans` (`case_id`,
`item`, `lent_to`, `reason`, lent / returned). Each child indexed on its parent.

#### `micro_cases` and children (MB)

`micro_organisms` (`name` UNIQUE, `gram` Gram-positive / Gram-negative / Fungus / Other, `active`) and
`micro_antibiotics` (`name` UNIQUE, `drug_class`, `sort_order`, `active`) are seeded and editable.
`micro_cases`: `id` PK, `case_no` (MB + year + 6 digits, UNIQUE), `order_id` → service_orders (UNIQUE; billed service of
sub-category Microbiology), `patient_id` → patients (in `merge.MOVE`), `specimen`, `source`, `status` (Received →
Incubating → Preliminary → Final), `received_*`, `plated_at`, `gram_stain`, `no_growth_hours`, `comment`,
`preliminary_at`, `called_to` (clinician informed of a positive blood / CSF culture), `final_at` / `final_by`,
`result_id` → diag_results. `micro_isolates` (`case_id`, `organism_id`, `colony_count`, `significance`, `markers`
`|`-joined alert markers). `micro_ast` (`isolate_id`, `antibiotic_id`, `method`, `value`, `result` S / I / R,
`reported` – shown to clinicians; UNIQUE (isolate, antibiotic)). The antibiogram is computed (first final significant
isolate per patient per organism, CLSI M39).


#### Dietary & Nutrition (DIET, 21 Dec)

`diet_types` (code, name / Arabic, category Regular / Texture / Therapeutic / NPO / Fluid / Enteral, default kcal,
active; 14 seeded). `diet_orders` (admission, diet snapshot, consistency, fluid limit, kcal, restrictions, allergy note,
`exclusions` = allergen groups left out, `source` Doctor / Dietitian (protocol) / Nurse (doctor's order), `doctor_id`
responsible doctor, Active / Stopped). `diet_order_requests` (a nurse's order for a named doctor waiting for the
dietitian, or a dietitian's change of an existing diet waiting for the doctor; Pending → Accepted / Rejected /
Confirmed (EMR or phone with read-back) / Declined / Cancelled; the order it started). `nutrition_screens`
(NRS-2002: initial answers, `nrs_status` / `nrs_severity` 0–3, `age_point`, total `score`, at risk stored as
`risk_level` High; `next_due` weekly re-screen; dietitian assessment and plan). `diet_trays` (one per admission and
meal, allergens and exclusions copied, status, intake %). `meal_requests` (extra food for the patient – diet and
exclusions copied – or companion meals with name and chargeable flag; requested by a doctor or nurse; Requested →
Prepared → Delivered / Cancelled). `nutrition_consults` (outpatient referral → counselling: measurements, assessment,
diet advice, goals, follow-up). `admission_requests.diet_*` = the admission-orders diet started by ADT.

#### Biomedical, IT & Assets – asset register (BIT-1), 23 Dec

`assets` (AST…, class Medical equipment / IT hardware / Facility / Furniture & fittings, unique tag, name,
manufacturer / model / serial – unique together when all given –, department, location, custodian, purchase date,
cost, vendor, PO / GRN / supplier invoice, warranty end, status In store / Awaiting acceptance / In service / Out of
service / Under repair / Condemned / Disposed, capitalised + useful life, ownership Owned / Demo / Loan / Leased +
return date; medical: SFDA MDMA, UDI / GTIN, device type, risk scores function 1–5 / physical 1–5 / maintenance 1–3 →
`risk_level` High ≥ 9 / Medium 6–8 / Low, life support, back-up asset; IT: kind, hostname – unique –, IP, MAC, OS,
assigned user, data class Public / Restricted / Secret / Top Secret, holds patient data; last acceptance date /
result, last electrical safety, PM due date). `asset_acceptances` (inspection time, by, four checklist ticks,
electrical safety Pass / Fail / N/A, training done, result, note). `asset_moves` (from / to department and location,
reason, by, at).

#### Biomedical, IT & Assets – BIT-2 … BIT-7 (23 Dec, OpenCode draft rebuilt by Claude Code)

`asset_contracts` (CTR…, vendor, kind Warranty / AMC / CMC / Lease / Software support, start / end, annual cost, payment
terms, coverage, PM visits per year, response / resolution hours, uptime %, status Draft / Active / Terminated – Expired
is computed –, approved by / at, termination reason), `asset_contract_items` (contract × asset), `asset_vendor_visits`
(contract, asset, work order, date, engineer, note, report file). `asset_pm_plans` (asset, kind Preventive maintenance /
Calibration / Electrical safety / IT patching / IT backup check, interval days, checklist JSON of {text, criteria},
method, active, last done – due computed). `asset_work_orders` (WO…, asset, plan, kind Preventive / Calibration / Safety /
Corrective / Recall, status Open / In progress / Completed / Closed / Cancelled, engineer, due, started / completed,
result Pass / Fail, test equipment, certificate file, labour hours × rate, vendor cost, parts cost, downtime start / end,
failure note, root cause, note), `asset_wo_lines` (check, criteria, Pass / Fail / N/A, reading), `asset_wo_parts` (item
from `drug_items`, batch, qty, cost – issued with `inventory.issue_fefo`, kind *Asset repair*). `helpdesk_tickets` (HD…,
team Biomedical / IT, asset, category – lists `helpdesk_category_biomed` / `helpdesk_category_it` –, description,
location, contact phone, attachment, priority, status New / Assigned / In progress / On hold / Resolved / Closed /
Cancelled, hold reason, requester, engineer, patient – `merge.MOVE` –, patient-safety flag, incident, work order,
responded / resolved / closed / cancelled, resolution, root cause, NCMDR reference, paused seconds, last hold),
`helpdesk_comments` (internal flag), `helpdesk_sla` (priority → response / resolution hours, seeded).
`sw_licences` (LIC…, product, publisher, version, type, seats, start / expiry, cost, contract, owner, approved software,
key reference + last 4 only, active), `sw_licence_assignments` (user or asset, assigned / ended, true-up reason).
`asset_recalls` (RCL…, SFDA reference, date, manufacturer, model, serial range / list, hazard, action, Open / Closed,
SFDA reply Affected / Not affected), `asset_recall_actions` (recall × asset, action, note, who / when). `asset_disposals`
(reason, repair cost, replacement cost, age, failures in 12 months, status Requested → Approved (= condemned) / Rejected →
Disposed, committee decision by / at, method, value, date, data-wipe method / by / at / certificate file / number,
disposed by). `asset_depreciation_runs` (month, total, count, run by) + `asset_depreciation_lines` (run × asset, amount).
New columns: `assets.test_equipment`, `last_pm_at`, `last_calibration_at`, `last_calibration_result`, `residual_value`,
`disposed_at`; `inv_stores.is_biomed`, `is_it`. Ledger: `gl_post` sources `asset_depreciation`, `asset_disposal`
(rules `depreciation` 5400, `accum_depreciation` 1590, `fixed_assets` 1500, `asset_disposal` 5700 – new account).

#### Remote monitoring (TM-3) and home-care routing (HHC-4), 23 Dec

`tm_rpm_enrolments` (RPM…, patient, doctor, condition, start / end date, status Active / Paused / Ended, end reason /
note, consent by / method / at – required –, expected hours between readings, devices, session; `merge.MOVE`),
`tm_rpm_thresholds` (enrolment × parameter: low, high, critical low, critical high), `tm_rpm_alerts` (enrolment,
patient – `merge.MOVE` –, parameter, Warning / Critical, reason, first / latest value and reading, count, Open →
Acknowledged → Closed with action, note, follow-up appointment, outcome, who / when). `tm_monitor_readings.enrolment_id`.
Home care: `hc_visits.route_order`, `checked_out_at`, `missed_reason`, `no_home_meds`, `meds_reviewed_by / at`;
`hc_enrolments.zone` (list `hc_zone`), `distance_km`, `distance_reason`; `hc_bag_items` (visit-bag master, seeded),
`hc_visit_bag` (ticks at check-in: item copied, OK / Missing, note), `hc_med_reconciliation` (visit, enrolment,
medicine, dose, frequency, source, the doctor's decision Continue / Stop / Change / New with note, the prescription
`medication_id`, recorded / decided who / when).

#### Ambulance review fixes and ER handover (22 Dec)

`amb_requests.level_reason` (why a level below the RSTP suggestion is enough), `amb_trips.divert_to` (new destination
of a diversion – the trip carries on) and `charge_bill_id` (self-pay bill of a trip without a visit).
`er_ems_handovers` (ER visit, patient, service SRCA 997 / another hospital / private EMS, unit / case number, crew
member, arrived at, ATMIST: age / time, mechanism, injuries / findings, signs, treatment, received by / at;
`merge.MOVE`).

#### Dialysis (HD, 21 Dec)

`dialysis_chairs` (zone General / Hep B / Hep C / HIV isolation), `dialysis_patients` (enrolment, serology, dry
weight, prescription defaults), `dialysis_access` (fistula / graft / catheter, status), `dialysis_sessions`
(chair, shift, pre / post values, Kt/V, URR, status), `dialysis_obs` (intra-dialysis flowsheet), `dialysis_water_qc`
(RO water tests, Pass / Fail). Added 21 Dec: `dialysis_patients.hbv_status` / `last_hbsag` / `last_anti_hbs` /
`last_anti_hcv` / `last_alt` (guideline test schedule), `blood_flow_ml_min`, `dialysate`, `presc_doctor_id` /
`presc_signed_by` / `presc_signed_at` (signed prescription); `dialysis_chairs.unknown_status` (seeded UNK-01);
`dialysis_sessions.encounter_id` / `order_id` (charge HD01 on the visit), `pre_urea` / `post_urea`;
`dialysis_water_qc.warnings` (action levels); `dialysis_session_meds` (session, medication, drug / dose / route,
given at / by; one per medication and session).
Dialysis D1–D3 (21 Dec): `dialysis_orders` (DO…, the nephrologist's signed order from the EMR: patient, enrolment once
accepted, order visit, doctor, modality HD / HDF / Acute HD / SLED, setting OP / IP, sessions per week, weekdays, shift,
duration, blood / dialysate flow, dialyser, dialysate, anticoagulation, dry weight, validity; status Active → Superseded /
Stopped, `supersedes_id`), `dialysis_order_meds` (standing session medicines with schedule Every session / Once a week /
Every 2 weeks / Once a month), `dialysis_approvals` (insurer block approval: policy, number, sessions approved, validity,
amount per session; Active / Cancelled), `dialysis_kit_items` (modality × item × qty), `dialysis_session_items`
(consumables / medicines issued to a session: item, qty, bill and bill line, medication). New columns:
`dialysis_sessions.dorder_id` / `modality` / `approval_id` / `bill_id` (the session's Dialysis bill, DLB) /
`visit_created` / `arrived_at` / `arrived_by` / `change_note`, `dialysis_session_meds.order_med_id`,
`medications.dialysis_order_med_id`, `inv_stores.is_dialysis` (seeded *Dialysis Sub-Store*). `bills.bill_type` adds
*Dialysis*.

#### Ambulance & Fleet (AMB-1, 21 Dec; AMB-2, 22 Dec)

`amb_vehicles` (unique code, plate, type Ambulance / Support vehicle, make / model / year, base, capacity, service
level BLS / ALS / Critical care, status Available / On trip / Out of service / Decommissioned, registration /
insurance expiry, notes, active, who / when).
`amb_checklist_items` (shared shift lines: section Equipment / Medication / Safety / Documentation, text unique per
section, expected quantity, sort, active; 22 seeded starter lines). `amb_checks` (AMBC… number, vehicle, shift,
checked at, derived result Pass / Fail, action note when failed, signed by). `amb_check_lines` (snapshot of every
master line on the saved check: section and name, expected / found quantity, result OK / Missing / Damaged /
Expired / Not applicable, seal / lot / expiry / note). The master can be edited or deactivated without changing an
old check. This slice records what was seen; it does not move stock, dispatch a vehicle or create an encounter (all
post-check behaviour is a later slice). No `EXTRA_COLUMNS` / `EXTRA_INDEXES`: all four tables and five indexes
(`ix_amb_vehicles_status`, `ix_amb_checklist_items_active`, `ix_amb_checks_vehicle_at`, `ix_amb_checks_result`,
`ix_amb_check_lines_check_id`) are in `schema.sql`.

AMB-2 (22 Dec) adds `amb_requests` (AMR… number, source ER / ICU / NICU / IP transfer out, inpatient discharge,
inbound referral, intra-campus, event standby; urgency Life-saving < 24 h / Urgent / Routine; level needed BLS / ALS /
Critical care; status Requested / Dispatched / Completed / Cancelled / Diverted; optional patient, encounter,
admission, ICU / NICU episode links for prefill; from / to location, MRC / EHALA and 1937 references, receiving
physician and acceptance time, consent, unstable reason, needs oxygen / ventilator / incubator / isolation, note, who /
when) and `amb_trips` (AMT… number, request, vehicle, status Dispatched / At pick-up / Patient loaded / Arrived /
Handover done / Back in service / Cancelled / Diverted, one time stamp per step, cancel / divert reason and 1937
reference, crew note until AMB-3 links the roster, dispatched by, who / when). `amb_vehicles.service_level` is an
`EXTRA_COLUMNS` addition (default BLS) so existing rows stay valid; the dispatch rule refuses a vehicle whose level
does not cover the request. Indexes: `ix_amb_requests_status`, `ix_amb_requests_patient`, `ix_amb_trips_request`,
`ix_amb_trips_vehicle`, `ix_amb_trips_status`.

AMB-3 (22 Dec) adds `amb_staff` (one profile per employee: EMS role Driver / EMT / Paramedic / Nurse / Physician,
ICU / NICU nurse flags, driver licence number and expiry, active, notes, who / when), `amb_crew_shifts` (AMCR…
roster number, vehicle, shift date, shift Morning / Afternoon / Night, status Active / Cancelled, note, who / when;
a partial unique index `ux_amb_crew_shifts_slot` allows one Active roster per vehicle / date / shift),
`amb_crew_members` (roster, employee, staff profile, name snapshot, crew role, ICU / NICU flags at rostering,
override reason / by / at) and `amb_trip_crew` (the crew snapshot taken at dispatch: trip, roster, employee, name,
role, ICU / NICU flags). `amb_vehicles.has_incubator` is an `EXTRA_COLUMNS` addition (default 0) for neonatal
transfers. Competence is checked when rostering: SCFHS practising licence (`practitioner_licences`), BLS / ACLS /
PALS / NRP validity from `hr_training` titles, driver licence expiry; an expired item blocks the roster unless a
holder of the `override` privilege gives a reason (audited). Indexes: `ix_amb_staff_active`,
`ix_amb_crew_shifts_lookup`, `ix_amb_crew_members_shift_id`, `ix_amb_trip_crew_trip_id`.

AMB-4 (22 Dec) adds `amb_transfer_records` (AECR… record number, one per trip, status Started / In transit /
Completed, started / departed / arrived / handed-over / closed times, IFCT checklist JSON and completeness,
RSTP score and suggested level, oxygen flow / minutes / sufficiency, incubator temperature, ISBAR JSON, receiver
name / role and signature who / when, who / when), `amb_transfer_vitals` (en-route observations with the NEWS2
score and risk, incubator temperature, recorded by), `amb_transfer_medicines` (given at, medicine, dose, route,
given by, witness for controlled drugs, note) and `amb_transfer_events` (intervention / deterioration / note with
detail and who). Indexes: `ix_amb_transfer_records_trip`, `ix_amb_transfer_vitals_record`,
`ix_amb_transfer_medicines_record`, `ix_amb_transfer_events_record`.

AMB-5 (22 Dec) adds no table; five `EXTRA_COLUMNS` columns: `inv_stores.is_ambulance` (the vehicle sub-store flag),
`amb_vehicles.store_id` (the vehicle's sub-store), `amb_checklist_items.item_id` (a readiness line linked to an Item
Master item), `amb_transfer_medicines.item_id` (the stock item issued when the medicine was given) and
`amb_trips.charge_order_id` (the transport service order, so a trip is charged once). Transport services are seeded
in `services` under a new *Ambulance* category (AMB01 BLS / AMB02 ALS / AMB03 critical care). Bills of type
*Ambulance* (AMB numbers) hold outpatient transport charges; inpatient charges go on the IP account.

AMB-6 (22 Dec) adds `amb_maint_plans` (vehicle, title, interval in km and / or days, last service km / date,
active, who / when), `amb_work_orders` (AMWO… number, vehicle, optional plan, kind Preventive / Repair /
Inspection, title, odometer, vendor name, optional `supplier_invoices` link, cost, status Open / Completed /
Cancelled, work done, who / when), `amb_fuel_log` (vehicle, filled at, litres, cost, odometer, station, card /
receipt, who), `amb_accidents` (AMAC… number, vehicle, occurred at, Najm reference, location, description,
damage, injuries, driver, the Quality `incidents` link) and `amb_disinfections` (vehicle, optional trip, done at,
method, who, note). New columns: `amb_vehicles.odometer_km` / `mvpi_expiry` / `operating_permit_expiry` /
`needs_disinfection`, `amb_trips.start_km` / `end_km`. An open work order puts the vehicle *Out of service*; an
expired document, a due plan, an open work order or an uncleared disinfection blocks dispatch. Indexes:
`ix_amb_maint_plans_vehicle`, `ix_amb_work_orders_vehicle`, `ix_amb_fuel_log_vehicle`, `ix_amb_accidents_vehicle`,
`ix_amb_disinfections_vehicle`.

#### Home Healthcare and Telemedicine (HHC-1, TM-1, 22 Dec)

Two separate modules (user, 22 Dec). Home Healthcare: `hc_enrolments` (HHC… episode number, patient, optional
encounter, referral source, care level Skilled nursing / Physiotherapy / Palliative / Medical / Postpartum,
diagnosis, address / phone, signed consent and who signed, doctor, coordinator, status Active / On hold /
Discharged with closed time and reason, notes, who / when), `hc_care_plans` (enrolment, goal, visits per week,
optional `services` link and snapshot name, instructions, start / end, approved by / at, active – one active plan
per enrolment) and `hc_visits` (HCV… number, enrolment, kind Nurse / Doctor / Physiotherapist / Laboratory / Other,
scheduled time, assigned user, status Scheduled / In progress / Completed / Missed / Cancelled, check-in time,
note and GPS pin, completion time and check-out GPS pin, vital signs – BP, pulse, temperature, respiration, SpO₂,
oxygen, consciousness, weight – with the stored NEWS2 score and risk, visit note, next visit, the linked laboratory
sample with cold-box temperatures, who / when). `hc_deliveries` (HCD… number, enrolment, pharmacy bill, courier,
status Prepared / Out for delivery / Delivered / Failed / Cancelled, cold-chain and ID-verified flags,
collect-on-delivery, dispatch / delivery times, who received it, failure reason, who / when). Indexes:
`ix_hc_enrolments_patient`, `ix_hc_enrolments_status`, `ix_hc_care_plans_enrolment`, `ix_hc_visits_enrolment`,
`ix_hc_visits_day`, `ix_hc_deliveries_enrolment`, `ix_hc_deliveries_bill`.

Telemedicine: `tm_sessions` (TM… session number, patient, optional encounter, doctor, mode Video / Phone, scheduled
time, reason, consent recorded and by whom, meeting link, status Scheduled / In progress / Completed / Cancelled /
No show, started / ended time, consultation note, recommendation, follow-up, who / when). Indexes:
`ix_tm_sessions_patient`, `ix_tm_sessions_day`.

#### Laboratory quality control (LQC)

`lab_qc_materials` (parameter, level 1–3, lot, manufacturer, expiry, target mean, SD, active – a new lot of a level
retires the previous one), `lab_qc_runs` (parameter, run time, analyser, status Accepted / Warning / Rejected, Westgard
rules broken, corrective action, performed / reviewed by), `lab_qc_values` (run, lot, value, z), `lab_eqa` (scheme,
event, sample, parameter, result, target, SD or range, SDI, outcome Acceptable / Unacceptable, investigation),
`lab_qc_settings` (one row: QC validity hours, STAT / routine turnaround targets in minutes).

#### Separation (HR6)

`hr_separations` (kind Resignation / Termination by the employer / End of fixed-term contract / End of probation /
Retirement / Death, notice date, last working day, reason, short-notice note, full-award reason (Art. 87), status
Pending / Approved / Rejected / Settled – approvals kind `separation`: HR –, exit interview reasons / feedback / would
return). `hr_clearance` (separation + item UNIQUE, note, cleared by / at). `hr_settlements` (last wage, service years,
award and factor, unpaid salary days / amount, leave days / encashment, loans, other deductions, gross, net, status Draft /
Approved / Paid; ledger source `settlement`).

#### Performance and development (HR5)

`hr_appraisal_cycles` (name, year); `hr_appraisals` (cycle + user UNIQUE, manager, ratings JSON per competency 1–5,
average, overall label, goals, manager / employee comments, status Draft → Submitted → Acknowledged → Closed).
`hr_probation_reviews` (recommendation Confirm / Extend / End employment, comment, status Recommended → Decided /
Replaced); `hr_profiles.probation_confirmed`. `hr_training` (course, provider, date, hours, CME points, expiry,
certificate). `hr_disciplinary` (level, incident date, details, action, issued by, acknowledged at, employee comment).
`hr_letters` (kind Salary certificate / Employment letter / Experience letter, addressee, status Requested → Issued /
Rejected).

#### Payroll (HR4)

`hr_payroll_runs` (period `YYYY-MM` UNIQUE, status Draft / Pending / Approved / Paid / Rejected – approvals kind
`payroll`: HR → Finance –, employees, gross, net, employer GOSI, paid on / reference / by). `hr_payslips` (run + user
UNIQUE, department snapshot, salary parts for the days employed, days, unpaid days / deduction, sick deduction (Art. 117
tiers), overtime hours / amount (Art. 107), loan deduction, other earnings / deductions, GOSI employee / employer, gross,
deductions, net, IBAN and ID snapshot, note; rebuilt while Draft). `hr_loans` (amount, monthly instalment, balance,
first month, reason, status Pending / Approved / Disbursed / Settled / Rejected – kind `loan`: line manager → HR →
Finance). Ledger sources `payroll`, `payroll_paid`, `hr_loan` (account 1250 Employee loans and advances).

#### Recruitment (HR3)

`hr_requisitions` (REQ + year + 4 digits, position, department, headcount, hired, reason Replacement / Vacant post /
New post, replacing, justification, needed by, status Pending / Approved / Rejected / Filled / Closed – approvals kind
`requisition`: line manager → HR → Finance), `hr_candidates` (requisition, name, contact, nationality, `is_saudi`,
employee type, source, CV summary, stage Applied → Shortlisted → Interview → Offer → Hired / Rejected / Withdrawn,
`employee_id` once hired), `hr_interviews` (time, mode, panel = user ids, status), `hr_interview_scores` (interview +
interviewer UNIQUE, scores JSON per criterion 1–5, recommendation, comment), `hr_offers` (salary parts, start date,
probation days ≤ 180, contract type, justification, status Pending / Approved / Rejected / Accepted / Declined –
approvals kind `offer`: HR → Finance), `hr_onboarding` (candidate + item UNIQUE, reference, done by / at).

#### Workforce plan and budget (HR2)

`hr_positions` (department, title, grade, budgeted headcount `fte`, salary range, monthly cost, Saudi required, active);
`hr_profiles.position_id` (the post held). `hr_budgets` (department + year UNIQUE, yearly salary budget, status Draft /
Pending / Approved / Rejected – approvals engine kind `budget`, HR then Finance).

#### Human resources – staff file, approvals, leave (HR1)

`hr_profiles` (one per employee = `users` row: nationality, `is_saudi`, ID type / number / expiry – National ID 10
digits from 1, Iqama from 2 –, passport + expiry, birth date, gender, join date, probation end (≤ 180 days),
department, cost centre, line manager `manager_id`, contract type / end, GOSI number, `gosi_new_track` (first registered
on / after 3 July 2024), IBAN, bank, status Active / Suspended / Terminated). `hr_salaries` (basic, housing, transport,
other, effective from – latest in force applies). `hr_leave_types` (code PK, days a year, paid %, `annual`; seeded
Labour Law types), `hr_leaves` (type, dates, calendar days, status Pending / Approved / Rejected / Cancelled, decision),
`hr_leave_adjustments` (year, days, reason). `hr_approvals` – the approvals engine: one row per level (kind, record,
level, role Line manager / HR / Finance / Medical director, approver for the line manager, status Pending / Waiting /
Approved / Rejected / Cancelled, decided by / at, note).

#### Stock cost, bank reconciliation (GL3)

Automatic source `stock_day` (id = `YYYYMMDD`): the day's owned stock movements at cost excluding the purchase VAT
(`cost_rate` / (1 + the batch's GRN tax rate)); GRN, purchase returns and transfers left out; rules `cogs`,
`stock_adjust` (account 5110 added), `stock_opening`; consignment invoices debit `cogs`; petty cash top-ups credit
`petty_replenish` (bank). `gl_lines.reconciled_on` (statement date the line was matched); `gl_bank_recs` (account,
statement date / balance, cleared balance, difference, note).

#### Automatic ledger postings (GL2)

`gl_posting_rules` (rule key PK → account; seeded: revenue by line kind, discount, VAT output / input, receivable by
payer, cash account per payment mode, advances, bank, card transit / fees, petty cash, inventory, payables),
`gl_doc_state` (source + source_id PK, fingerprint of the document when last swept), `gl_exceptions` (documents left
unposted and why). Automatic journals are `gl_journals` with `source` / `source_id` (bill, payment, advance, deposit,
card_settlement, petty_fund, petty_claim, supplier_invoice, supplier_payment), posted at once; a change posts the
difference from what was posted for the document.

#### General ledger core (GL1)

`gl_accounts` (code UNIQUE, name, Arabic name, type Asset / Liability / Equity / Revenue / Expense, parent, postable –
headings 0 –, active; starter hospital chart seeded when empty), `gl_cost_centres` (code UNIQUE, name, department –
seeded from departments), `gl_periods` (period `YYYY-MM` PK, Open / Closed), `gl_journals` (JV + year + 6 digits,
entry date, narration, total, source / source_id for automatic postings (GL2), status Draft / Posted / Reversed /
Cancelled, reversed_by_id, created / posted by), `gl_lines` (journal, account, debit, credit, cost centre, memo).
Reports read Posted and Reversed journals (a reversal is its own posted journal).

#### Petty cash (FA5)

`petty_funds` (name, custodian, imprest, single-voucher limit, active), `petty_vouchers` (PCV + year + 5 digits, payee,
category, amount, VAT on the receipt, receipt reference, status Pending approval / Approved / Rejected / Replenished,
replenishment), `petty_replenishments` (PCR…, fund, amount, status Submitted / Paid / Returned, mode, reference, paid by),
`petty_counts` (expected, counted, difference, note). Cash in hand = imprest − approved / pending vouchers not replenished.

#### Card and bank reconciliation (FA4, Finance module)

`bank_accounts` (name, IBAN – Saudi SA + 22, active). `card_settlements` (day, terminal, batch, settled amount, fee,
system amount = the day's card payments + card advances, variance, status Matched / Variance, note).
`bank_deposits` (DEP + year + 5 digits, bank account, amount = cash counted − float of its shifts, deposited on, slip,
status Deposited / Credited, credited on, bank reference); `cashier_shifts.deposit_id`.

#### Corporate credit accounts (FA3)

`corporate_accounts` (code UNIQUE, name, VAT, CR, contact, credit limit, credit days, on hold, active);
`encounters.corporate_id` / `bills.corporate_id` (copied in `billing.recalc`). `corporate_statements` (CST + year + 5
digits, account, period, total, paid, due date, status Issued / Partly paid / Paid / Cancelled) +
`corporate_statement_bills` (bill, amount at issue); `corporate_receipts` (statement, amount, mode, reference) – each
allocated to the statement's bills as payments with `payer = 'Company'`.

#### Patient advances (FA2)

`patient_advances` (`adv_no` UNIQUE ADV + year + 6 digits, patient, amount – negative for a refund –, mode, reference,
note, status Done / Pending / Rejected, `shift_id`, print count, approved by / at). `advance_allocations` (patient, bill,
payment – mode *Advance* –, amount; negative when a cancelled bill returns it to the balance). Balance = Done advances −
allocations.

#### Receipts and discount authority (FA1)

`payments.receipt_no` (RCT + year + 6 digits for a payment, RFV… for a refund; set in `billing.recalc`),
`payments.print_count` (reprints marked COPY). `discount_authority` (`user_id` PK, `max_pct`, `max_amount`, set by / at).
`bills.discount_reason`; `compliance_settings.discount_authority_required`, `cash_refund_limit` (default 5000).

#### Line cancellation and cashier shifts (BC / CS)

`bill_line_cancellations` (bill, removed line's description / qty / rate / amount, order, medication, reason from the
`bill_cancel_reason` list + note, refund mode / amount, status Pending / Done / Rejected, requested / approved by,
reject reason). `cashier_shifts` (cashier, status Open / Submitted / Received / Returned, opening float, closed, cash
counted / expected, variance, note, totals collected / refunded, received by, finance note); `payments.shift_id`.
`payment_mode_changes` (payment, old / new mode, reason, by). `compliance_settings.refund_approval_limit` (default 500
when empty), `require_cashier_shift`.

#### Patient share (PS)

`payer_contract_shares` (`contract_id` + `care_type` UNIQUE: Primary care visit / Specialist visit (referred) /
Specialist visit (not referred) / Outpatient medicines / Inpatient; `pct`, `max_amount` per visit – CHI ceilings checked
on save). `bills.patient_share` / `share_care` (set by `contracts.apply_share` from `billing.recalc`), `payments.payer`
(Patient / Insurer – remittances), `encounters.share_category`.

#### Oncology (ONC)

`onc_episodes` (patient, `cancer_case_id` → path_cancer_cases, primary site, histology, ICD-O-3, stage basis, T / N / M,
stage group, ECOG, intent, MDT decision, status; `patient_id` in `merge.MOVE`), `onc_regimens` (code UNIQUE, cycle days,
cycles, emetogenic risk, ANC / platelets / CrCl / bilirubin criteria, active) + `onc_regimen_drugs` (role, generic,
dose, basis mg/m² / mg/kg / AUC / mg / units, route, days "1-14", frequency, infusion, diluent, `max_dose`,
`cumulative_limit` + basis, vesicant), `onc_plans` (episode × regimen, cycles planned, status), `onc_cycles` (cycle no,
encounter, height, weight, BSA, creatinine, CrCl, labs + time, dose %, reasons, consent, ordered / verified by,
pharmacist BSA, status Ordered / Verified / Given / Delayed / Cancelled), `onc_cycle_drugs` (calculated / final dose,
unit, capped, `medication_id`), `onc_admins` (line × day UNIQUE, given by, second verifier, reaction), `onc_education`,
`onc_adherence`, `onc_toxicities` (CTCAE term, grade), `onc_responses` (RECIST). `drug_generics.hazardous`.

#### Histopathology to Saudi / CAP practice (HP2)

`path_templates` (`code` UNIQUE, `name`, `active`; seeded GEN, BRE, COL, PRO, LUN, THY, END) + `path_template_fields`
(`label`, `requirement` Required / Conditional / Optional, `answers` "a|b|c" or free text, `sort_order`) – a Required
element empty blocks sign-out ("Cannot be determined" is an answer). `path_cases` gains `case_type` (Biopsy / Resection
/ Cytology), `template_id`, `malignant`, `unexpected`, `icdo_topography` (C00.0), `icdo_morphology` (8500/3),
`frozen_concordance`. `path_tat_targets` (`case_type` PK, `days` working days; Friday / Saturday not counted).
`path_reviews` (second pathologist: Agree / Disagree, note), `path_calls` (critical / unexpected findings, read-back),
`path_images` (Gross / Microscopy file + caption), `path_cancer_cases` (one per malignant signed-out case: topography,
morphology, diagnosis date, registry notification + reference, tumour board status / date / decision; `patient_id` in
`merge.MOVE`).

#### Microbiology over days, panels and cascade (MB2)

`micro_reports` (`case_id`, `version` – UNIQUE per case –, `kind` Interim / Preliminary / Final / Amended, `text`,
created): every report sent; the EMR result holds the latest text plus the list of earlier versions.
`micro_bottles` (`bottle_type` Aerobic / Anaerobic / Paediatric, `site`, `loaded_at`, `status` Incubating / Positive /
No growth, `flagged_at` → time to positivity, computed). `micro_readings` (`bottle_id` optional, `finding` No growth /
Growth seen / Positive flag / Subcultured, `note`, read). `micro_calls` (`called_to`, `result`, `read_back`, called).
`micro_incubation` (`specimen` PK, `hours`; blood 120, urine 48, CSF / stool 72; others 48). `micro_cases.amend_reason`
(while a final is reopened). `micro_organisms.group_name`, `micro_panels` (`group_name`, `antibiotic_id`, `tier`),
`micro_intrinsic` (`organism_id`, `antibiotic_id`), `micro_cascade` (`group_name`, `antibiotic_id` reported only if
`trigger_id` is R), `micro_antibiotics.generic_id` → drug_generics (bug–drug mismatch), `micro_ast.forced` (reported
despite a cascade rule).
#### `mort_deaths` and the mortuary (MO)

`mort_deaths`: `id` PK, `death_no` (DTH + year + 6 digits), `patient_id` → patients (UNIQUE; in `merge.MOVE`),
`died_at`, `place`, `source` (er / ip / neonatal / icu / nicu / status / manual) + `source_id`, `encounter_id`,
`admission_id`, `status` (Registered / Certified), Part I `cause_a…d` / `interval_a…d` / `icd_a…d` (codes checked
against `icd10_codes`), `contributing` (Part II), `underlying` (lowest line used: code, else text), `manner`,
`pregnancy`, `medico_legal`, `police_report`, `police_hold`, `hold_lifted_at` / `_ref` / `_by`, `autopsy` (Not required
/ Requested / Done), `autopsy_findings`, `certified_doctor_id` → doctors, `certified_at` / `_by`, `registered_*`.
`mort_corrections` (`death_id`, `previous`, `reason`, created). `mort_slots` (`code` UNIQUE, `location`, `active`;
seeded F1-1 … F1-4). `mort_bodies` (`death_id` UNIQUE, `tag_no` MT…, `slot_id` – partial UNIQUE index: one body In
mortuary per slot –, `status` In mortuary / Released, received / identified / belongings / preparation, release:
`release_to`, receiver name / relation / ID / phone, `destination`, released). The deaths waiting to be registered are
computed (`mortuary.PENDING_SQL`).

#### `mr_coding`, `mr_queries`, `mr_roi_requests` (MR)

`mr_coding`: `encounter_id` → encounters (UNIQUE), `patient_id` (in `merge.MOVE`), `principal` and `secondary`
(ICD-10 codes checked against `icd10_codes`; the clinician's `encounter_diagnoses` are not changed), `procedures`,
`note`, `status` Coded, `coded_by` / `coded_at`. `mr_queries`: `encounter_id`, `patient_id` (MOVE), `doctor_id` (the
visit's doctor), `question`, `status` Open → Answered → Closed, asked / answer / answered / closed. `mr_roi_requests`:
`request_no` ROI…, `patient_id` (MOVE), `requester_type`, `requester_name`, `requester_id_no`, `relation`, `purpose`,
`items` (`|`-joined), `authorisation_ref` (patient's signed authorisation or court / police order), `status` Received →
Approved / Rejected → Released, `due_date` (received + 30 days), decided / `decision_note`, `delivery`, `pages`,
released. Chart deficiencies are computed (`medrecords.DEFICIENCY_SQL`).

#### Rehabilitation (RH)

`rehab_referrals` (`referral_no` RH…, `patient_id` in `merge.MOVE`, `encounter_id`, `doctor_id`, `discipline`
Physiotherapy / Occupational therapy / Speech therapy, `reason`, `precautions`, `urgency`, `status` Referred → Active →
Discharged / Declined, `therapist_id` → users, `summary`, `home_programme`). `rehab_lines` (`service_id`, `units`,
`sessions`, `requested_sessions`, `order_id` → service_orders with qty = units × sessions – NULL while an insured OP
line waits –, `approval_status` NULL / Awaiting / Approved / Partly approved / Rejected, `approved_sessions`,
`approved_amount` (payer), `approval_no`, `cash_order_id` – the sessions not approved, self-pay). Billed / done /
pending are computed (`rehab.lines_of`). `rehab_assessments` (Initial / Discharge, `pain`, `barthel` JSON +
`barthel_total`, `fois`, `findings`, `plan`), `rehab_goals`, `rehab_rooms` (`capacity`), `rehab_appointments`
(`line_id` and / or `room_id`, `therapist_id`, `start_at`, `minutes`, `status`), `rehab_sessions` (`attendance`,
`minutes`, pain before / after) + `rehab_session_lines` (lines delivered).

#### Payer contracts and per-item approval (PC)

`payer_contracts` (`company`, `plan` NULL = every plan, `valid_from` / `valid_to`, `notes`, `active`; resolved by
`contracts.contract_for`: the plan's own, then the company's). `payer_contract_rules` (`contract_id`, `scope` Service /
Sub-category / Category / All medicines / Inpatient admission, `scope_id`, `min_amount`, `action` Approval required /
Not covered, `applies_op` / `applies_ip` / `applies_er`). `insurance_preauth_items` (`preauth_id`, `order_id` or
`medication_id`, `description`, `requested_qty` / `requested_amount`, `approved_qty` / `approved_amount`, `status`
Pending / Approved / Partly approved / Rejected). `service_orders.approval_status`: NULL (not held) / Required /
Requested / Approved / Rejected / Not covered / Notify (ER) / Notified / Cash; a partial approval splits the order (the
unapproved units become a Rejected order). `patient_insurance.eligibility_status` (Eligible / Ineligible / Not
verified / Error), `eligibility_note`, `eligibility_at` – added in `db.migrate` after `ensure_schema` (the table is
created there, not in `schema.sql`).

#### Organisation and facilities (E2, 25 Dec)

`org_groups` (`name`, `name_ar`) → `legal_entities` (`group_id`, names, `cr_number`, `vat_number`, `active`) → `facilities` (`legal_entity_id`, `code` 1–4 characters, `kind`, names,
`licence_no`, address, `city`, `phone`, `active`). `user_facilities` (`user_id`, `facility`): where a login may work; administrators work everywhere.

**Masters per location (stage SM).** `master_sites` (`table_name`, `row_id`, `facility`): the chosen locations of a master record; no row = all locations. `master_values`
(`table_name`, `row_id`, `field`, `facility`, `value`): one location's own amount – `services` / `price`, `doctors` / `fee:<encounter type id>`. `facility_sets` (`name`) and
`facility_set_members` (`set_id`, `facility`): named groups that tick several locations at once. `price_lists.based_on_id` and `payer_contracts.based_on_id`: the common record
a version was made from. Engine: `hms/site_masters.py`.
SM-2: `based_on_id` also on `form_templates`, `vital_templates`, `order_sets`. `master_texts` (`table_name`, `row_id`, `field`, `facility`, `value` JSON): a location's dose times
(`med_frequency_times`) or its usual route / dose / frequency / duration (`drug_doses`). `consent_versions` (`area` OT / IVF, `kind`, `title`, `body`, `body_ar`, `version`, `required`,
`valid_days`, `active`): a consent text worded for chosen locations; the common ones stay in `ot_consent_templates` / `ivf_consent_templates`.
`vital_template_answers` is shared like its questions (it carried `facility_id` by mistake until 26 Dec).

**Data types (what stays for a new client):** `hms/data_types.py` puts every table into one of six groups. Kept: *master* (lists, prices, templates), *setup* (structure, settings).
Cleared by `flask --app hms clear-client-data`: *patient*, *staff* (logins, employees, doctors, HR), *business* (stock, purchasing, finance, equipment), *system* (audit trail, sessions,
messages). A new table must be entered there (test `test_every_table_has_a_data_type`).
`patient_identifiers` (`patient_id`, `issuer`, `identifier`, `deleted`): numbers in earlier systems, searchable.

**Ownership:** `hms/facility_map.py` lists the tables the group shares, with the reason; **every other table carries `facility_id`** (SQLite: always 1; PostgreSQL: default
`here()`, the working facility). On PostgreSQL row-level security (`facility_read`, `facility_add`, `facility_change`, `facility_remove`, forced also for the tables' owner) shows and accepts only the
connection's facilities. `PER_FACILITY` names the keys that are unique per facility there. A new table is entered in the map or gets the column (test `test_every_table_has_an_owner`).

Added columns: `users.group_editor` (may change shared masters), `user_sessions.working_facility`, `audit_log.facility` (part of the hash only when set),
`patient_access_breaks.scope` (Restricted record / Other facilities). `number_series.key` is `visit_op` at the first facility and `visit_op@2` at another.

#### Front office gaps (FO-1 … FO-6, 23 Dec)

`doctor_sessions` (`doctor_id`, `weekday` 0 = Sunday … 6 = Saturday, `start_time` / `end_time`, `slot_minutes`,
`clinic_id`, `kind` Clinic / Telemedicine / Procedure, `valid_from` / `valid_to`, `active`; no overlap per doctor and
weekday – checked in `frontdesk.session_problem`; a doctor without active sessions keeps `doctors.work_start` /
`work_end`). `schedule_blocks` (`doctor_id` NULL = every doctor, `starts_at` / `ends_at`, `reason` Leave / Conference /
Emergency / Public holiday / Other, `note`, `active`); approved `hr_leaves` of the doctor's login (`users.doctor_id`)
block too – computed, not copied. `appointment_waitlist` (`patient_id` or `guest_name` / `guest_phone`, `doctor_id` or
`clinic_id`, `earliest_date` / `latest_date`, `time_pref`, `priority` Routine / Urgent + `urgent_reason`, `status`
Waiting / Offered / Booked / Expired / Removed, offered doctor / date / time / at, `appointment_id`, `removed_reason`).
`patient_family_links` (`patient_id`, `related_patient_id`, `relation` = what the related patient is to the patient,
`guarantor`; one row per pair, shown from both sides with `frontdesk.REVERSE`). `patient_access_breaks` (`patient_id`,
`user_id`, `reason`, `note`, `at`; a break-the-glass opening lasts 8 hours). `appointment_referrals` (`referral_no`
REF…, `patient_id`, `source` Internal / External, referring doctor / facility / name, `external_ref`, `to_doctor_id`,
`reason`, `valid_until`, `max_bookings`, `letter_file`, `status` Active / Cancelled). `no_show_overrides` (`patient_id`,
`reason`, by / at). `frontdesk_settings` (one row: `cancel_cutoff_hours` 4, `no_show_limit` 2, `no_show_window_days` 60,
`no_show_block_days` 30, `waitlist_hold_minutes` 30 – MOH Mawid). Added columns: `appointments.referral_id`,
`cancel_source` (Patient / Hospital), `late_cancel`, `cancelled_at`, `cancel_reason`; `patients.restricted` (VIP /
Confidential; old `vip = 1` → VIP at upgrade), `restricted_reason`. `merge.MOVE` covers the waitlist, both family
columns, access breaks, referrals and overrides (`frontdesk.after_merge` drops self-links and duplicate pairs).

#### Housekeeping & facilities (HK-1 … HK-4, 23 Dec)

`hk_areas` (name, kind, `risk` High / Moderate / Low, `cleans_per_day`, active), `hk_tasks` (area, `day`, `round`,
`kind` Routine / Re-clean, `status` Pending / Done / Missed, done by / at, `checklist_json`, `missed_reason`;
UNIQUE area + day + round), `hk_inspections` (task, inspector, `items_json`, `score`, `result` Pass / Fail,
`reclean_task_id`). `linen_items`, `linen_par` (area × item × qty), `linen_moves` (`kind` Purchase / Issue / Condemn,
area, item, qty, reason), `linen_batches` (LB…, area, `infectious`, `status` Received / Clean, `temp_c`, `minutes`) +
`linen_batch_lines` (soiled / clean / rejected qty). `waste_contractors` (name, MWAN `licence_no`, `licence_valid_to`),
`waste_bags` (WB…, area, `category`, `weight_kg`, `sealed_labelled`, collected by / at, `manifest_id`),
`waste_manifests` (WM…, transporter, vehicle, driver, handed by / at, `total_kg`, `status` Handed over / Closed,
treatment certificate file / number, `treated_kg`, `difference_note`). `fac_points` (Facility asset, `system`,
`parameter`, unit, `low` / `high`, `frequency`), `fac_readings` (value, `out_of_range`, `work_order_id`),
`fac_generator_tests` (run minutes, load %, transfer s, `result`, `work_order_id`). `fac_settings` (one row:
`waste_storage_hours` 24, `inspection_pass_pct` 85, `weight_tolerance_pct` 5). `helpdesk_tickets.team` adds Facilities
(table rebuilt by `_rebuild_for`).

#### Report builder and MOH return (R-1, R-2, 23 Dec)

`bi_reports` (name, `dataset`, `definition_json`, `owner_id`, `shared`). `moh_returns` (`period` YYYY-MM unique,
`status` Draft / Approved / Submitted, `figures_json` – frozen once approved, prepared / approved / submitted by / at,
`submission_ref`).

#### Patient portal (P-1 … P-6, 23 Dec)

`portal_accounts` (patient, `login_id`, `password_hash`, `status` Active / Locked / Closed, `identity_method`,
`nafath_ref`, `failed_count`, `locked_until`, privacy notice accepted, `last_login_at`), `portal_activation_codes`
(patient, `code_hash`, `expires_at`, `used_at`, created by), `portal_settings` (one row: `result_delay_hours` 24,
`hold_subcategories`, `allow_booking`, `identity_mode`). Portal payment requests are `payment_links` rows with
`created_by` NULL. `merge.MOVE` covers both patient columns.

#### ICU bundles, radiology safety, oncology RT / boards / survival (I3, RAD-1 … RAD-4, ONC2, 23 Dec)

`icu_bundle_checks` (episode, `day`, `bundle` VAP / CLABSI / CAUTI, `answers_json`, `compliant`, `note`; UNIQUE episode +
day + bundle), `icu_sedation_holds` (episode, `day`, `eligible`, `exclusion`, `rass_before` / `rass_after`, `outcome`,
`failure`, `sbt`; UNIQUE episode + day), `icu_device_readings` (episode, `device`, `observed_at`, `values_json`,
`status` Pending / Accepted / Rejected, `reject_reason`, `obs_id`). `rad_bookings` (order, machine `resource_id`,
`starts_at` / `ends_at`, `minutes`, `status` Booked / Cancelled, `cancel_reason`), `rad_downtime` (machine, start / end,
`reason`), `rad_screenings` (order UNIQUE, `pregnancy`, `lmp`, `contrast`, `contrast_reaction`, `egfr`, `metformin`,
`mri_implant`, `mri_conditional`, screened by, approved by / at, `justification`), `rad_drl` (service × measure → value),
`rad_doses` (order UNIQUE, patient, `modality`, `measure` DLP / DAP / Activity / AGD, `value`, `unit`, `ctdivol`,
`above_drl`, `justification`), `rad_findings` (order UNIQUE, `level` Critical / Urgent / Incidental, `text`, flagged by,
`called_to`, `call_method`, called by / at). `onc_rt_courses` (RT…, episode, intent, site, technique, `total_dose_gy`,
`fractions`, `dose_per_fraction`, `twice_daily`, `status` Referred / Simulated / Planned / Treating / Completed / Stopped,
consent / simulation / plan / approval / physics by + at, `stop_reason`), `onc_rt_fractions` (course, `number`,
`delivered_on`, `dose_gy`, `imaging`, `therapist1` / `therapist2`; UNIQUE course + number), `onc_boards` (TB…, date,
tumour group, `status` Scheduled / Held / Cancelled, `disciplines`, chair), `onc_board_cases` (board, episode,
question, `decision`, `recommendation`, `patient_informed`; UNIQUE board + episode), `onc_followups` (episode,
`seen_on`, `status`, `recurrence`, `recurrence_date`, `next_due`). `merge.MOVE` has `rad_doses.patient_id`.

#### Breach register, hand hygiene, accreditation, portal surveys and PROs (PB, HH, AC, P-7 … P-9, 23 Dec)

`privacy_breaches` (PB…, `discovered_at`, description, `categories`, `subjects_estimate`, `status` Reported / Assessed /
Closed, `likelihood` × `severity` → `risk`, `notifiable`, `contained`, SDAIA notified at / `sdaia_ref` / `late_reason`,
people notified at / method / count / message, `root_cause`, `actions`). `hh_audits` (area `hk_areas`, `observed_on`,
`minutes`, auditor) + `hh_observations` (`profession`, `moment` 1–5, `action` Hand rub / Hand wash / Missed, `gloves`).
`acc_standards` (`code` unique, `chapter`, `text`, `esr`, active), `acc_assessments` (name, started), `acc_scores`
(assessment × standard unique, `result` Met / Partially met / Not met / Not applicable, `note`, `owner_id`, `due_date`,
`evidence_file`, `closed_at`). `gov_settings` (one row: `hh_target_pct` 80). `patient_surveys` (encounter UNIQUE,
patient, `ratings_json` (5 × 1–5), `nps` 0–10, `comment`, `low_score`), `pro_requests` (patient, `instrument` PHQ-9 /
GAD-7 / PAIN, `due_on`, `status` Pending / Completed / Expired, `answers_json`, `score`, `severity`, `alert`, alert
acknowledged by / at / `alert_action`). `merge.MOVE` covers both patient columns.

### Attendance, ICU 2, dialysis follow-ups, finance follow-ups (23 Dec)
- `hr_shift_types` (code, start / end, `break_minutes`), `hr_rosters` (user × day UNIQUE, `shift_type_id` or `is_rest`,
  `override_reason` for a seventh working day), `hr_attendance` (user × day UNIQUE, clock in / out, `source` Self / Manual,
  late / early / worked / overtime minutes, `ot_status` Pending / Approved / Rejected + decision), `hr_holidays` (`day` PK),
  `hr_attendance_settings` (grace, minimum overtime, Ramadan dates). `hr_profiles.religion` (Muslim → Ramadan 6 h / 36 h).
- `icu_infusions` (episode, drug, strength amount / unit / volume, dose + unit, `rate_ml_h`, above-maximum reason, start /
  stop, `stop_reason` incl. *Dose changed*), `icu_stemi` (episode UNIQUE; door, ECG, balloon, needle times).
  `icu_episodes.unit` ICU / CCU / PICU; `icu_obs.rhythm`, `chest_pain`.
- `dialysis_patients.modality` HD / PD; `dialysis_pd_prescriptions` (CAPD / APD, exchanges, fill, dextrose, signed by a
  doctor; one active), `dialysis_pd_logs` (dp × day UNIQUE, exchanges, UF, weight, effluent, exit site, `source` Unit /
  Patient, `alert`, review by / at / action).
- `hr_eos_provisions` (period UNIQUE, opening / closing liability, awards paid, expense, Draft / Approved, preparer ≠
  approver) + `hr_eos_provision_lines` (per employee years, wage, liability); `gl_budgets` (period × account × cost centre
  – `cost_centre_key` generated – UNIQUE, amount).
- `upgrade_steps` (`step` PK, `done_at`): one-time upgrade steps already run – `grant_hr_attendance_kiosk` gave Rosters &
  Attendance to HR file editors / nurse managers (view, edit) and leave approvers (view, approve), and the kiosk to whoever
  creates encounters.
