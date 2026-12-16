# Ḥayāh HMIS – what is built until now (16 Dec 2026)

Every module below is in the system and tested (301 automated tests, all passing). Each module lists its screens
(menus), then the main flows (how work moves through it). Arabic works on every screen except the IT pages.

---

## Module – Front Office
- Dashboard
- Patient Registration (MRN, duplicate check, Saudi ID / Iqama check, insurance, documents, photo)
- Appointment (registered or not-yet-registered patients, time slots, slip print)
- Merge Records (duplicate patients joined into one)
- Encounter (visit with token number, token display screen, visit slip)
- Billing (consultation bill, New invoice for ordered services, payments, discounts, cancel / refund, print)
- Lab Reports (print authorised results)

**Flows**
- Appointment → check-in → registration (new patient gets an MRN) → encounter with a token → consultation bill.
- Walk-in → registration → encounter.
- After the doctor: the *Doctor completed* filter → bill the services or print the order details (tests done
  outside) → print the prescription → book the follow-up (date from the doctor's advice) → admit (when the doctor
  requested it).

## Module – Nursing
- Vitals (by category, triage level, early-warning score NEWS2)
- Nurse intake on the vitals page: call the token, allergies / no known allergies, personal & social history
- Early Warning board and alerts
- Vital Templates (scored assessments, e.g. Morse fall scale)
- Nurses Notes (from templates)
- My Patients, Patient Assignment, Shift Handover (inpatient wards)
- Medication Chart (MAR) with barcode scanning (five rights)
- Intake / Output
- Blood Transfusion (bedside check, vitals, reactions)
- Verbal Orders
- Patient Indent (ward consumables)
- Pre-op Checklist
- Downtime View (printable patient sheets for system outages)

**Flows**
- Outpatient: call the token → vitals → allergies → personal history → the patient goes to the doctor.
- Inpatient: arrival in bed → admission orders executed → vitals / MAR / intake-output → shift notes → handover.

## Module – EMR (doctor)
- Patient List (worklist, call the token, "EMR completed")
- Patient chart: patient view, consultation (chief complaints, notes, templates, ICD-10 diagnoses, follow-up
  recommendation), orders, medications, notes, clinical reports, vitals, visits, allergies
- Order sets
- Drug interaction, duplicate therapy and allergy checks when prescribing
- Admission request (with admission orders)
- Surgery request (to the operation theatre), blood request (to the blood bank)
- Dental chart (odontogram, treatment plan, periodontal chart, dental lab prescription, dental images)
- Verbal Orders to verify, Critical Results, Early Warning Alerts
- Discharge summary (inpatients)

**Flows**
- Call the patient → reason for visit shown → chief complaints → notes → diagnosis → orders → medicines →
  follow-up or admission → complete the EMR (the front office sees it).

## Module – Emergency
- ER Board (triage order, waiting times, bays)
- Quick registration (unknown patients allowed), identify later
- Trauma / medico-legal flags, Code Blue log
- Disposition (discharged, transferred, LAMA, absconded, deceased)

**Flows**
- Quick registration → triage → doctor → disposition, or admission request → ER charges move to the inpatient account.

## Module – ADT (Admission, Discharge, Transfer)
- Dashboard
- Admission Requests (from EMR / ER)
- Inpatients (admit, admission slip, wristband, discharge)
- Transfer Requests and transfers (permanent, hold, temporary)
- Bed Board
- Daily Census

**Flows**
- Admission request → admit to a bed → arrival → stay and transfers → discharge advised → discharge summary verified
  → final bill → clearance → discharge → bed to housekeeping.

## Module – IP Billing
- Final Billing (running inpatient account, deposits, final bill, clearance)

## Module – Housekeeping
- Bed Cleaning (after discharge or transfer; terminal cleaning for isolation)

## Module – Operation Theatre
- Surgery Requests (with cost estimate)
- Pre-anaesthesia Check and consents
- OT Schedule (clash checks)
- Theatre Cases (WHO checklist, anaesthesia record, operation note, recovery, sterile packs used, implants)
- OT Charges (final charge, implants and consumables)
- OT Reports

**Flows**
- Surgery request → pre-anaesthesia check → consents → schedule → ward pre-op checklist → theatre case → recovery
  → charge.

## Module – Pharmacy
- Outpatient Panel (dispense, invoice, prescription print)
- Inpatient Panel (issue to the inpatient account, returns, prescription print)

## Module – Service Management
- Laboratory: Sample Collection, Dispatch, Acceptance, Sample Log, Rejection Statistics, Result Entry, Result
  Authorisation (1–3 levels), Critical Results, sample labels with barcodes
- Laboratory (blood bank): Donor Tests, Cross-match
- Radiology: Worklist & Reporting, Result Authorisation (PACS link)
- Cardiology: Worklist & Reporting, Result Authorisation
- IVF Lab Worklist
- Dental Lab: Lab Cases, My Lab Work

**Flows**
- Lab: billed order → collection → dispatch → acceptance (or rejection and recollection) → result entry →
  authorisation → chart (critical values alert the doctor).
- Radiology / cardiology: acknowledge → arrived → started → completed → report → authorisation.

## Module – IVF Management
- Couples
- Treatment Cycles (IVF, ICSI, FET, IUI)
- Embryology & Cryo storage
- Donors (screening, quarantine of vials)
- Consent Forms
- Packages (stage-wise billing)

**Flows**
- Couple → cycle → stimulation monitoring → egg retrieval → insemination → embryo culture → transfer / freezing
  → outcome; every lab step needs a witness.

## Module – Blood Bank
- Donors & Screening (e-questionnaire, physical exam, deferrals)
- Blood Collection (ISBT 128 donation number, bag labels)
- Processing & Testing (components, blood group, infection tests, release, manual release by two people)
- Blood Stock
- Blood Requests (patient samples, cross-match, issue, return)

**Flows**
- Donor → questionnaire → exam → collection → separation → testing → release → stock.
- Patient request → sample → cross-match → reserve → issue → bedside check → transfusion → reaction reporting.

## Module – CSSD (sterile supplies)
- Sterile Processing: receive dirty sets, wash, inspect, pack, sterilization loads with indicators, release,
  sterile store with bins, issue, use on the patient
- Reservations for scheduled surgeries
- Set Requests (from wards / clinics / theatres)
- Loaner sets from vendors, implant register
- Machine QC (daily Bowie-Dick test) and instrument repairs
- Non-conformances and load recalls
- CSSD dashboard, report, par levels

**Flows**
- Dirty → washed → inspected → packed → sterilized → released → put in a bin → issued → used → back dirty.
- Positive biological indicator → recall → notify doctors and infection control → packs back → close.

## Module – Purchase & Inventory
- Purchase: Purchase Requests, Quotations (RFQ), Purchase Orders, Goods Receipt (GRN), Purchase Returns
- Accounts payable: Supplier Invoices, Consignment, Supplier Payments
- Stock: Stock levels / expiry / movements, Stock Entry, Store Requests, Stock Transfers, Stock Adjustments
- Vendors: Vendor Master, Vendor Evaluation

**Flows**
- Purchase request → approval → quotations → purchase order → approval → goods receipt → stock → supplier invoice →
  payment.

## Module – Insurance & Claims
- Eligibility (NPHIES)
- Pre-authorisation
- Claims (submission, settlement, denial, correct & resubmit)
- NPHIES Messages
- Reconciliation and ageing

**Flows**
- Eligibility → pre-authorisation → services → claim → remittance → reconciliation.

## Module – Quality & Safety
- Incidents (anonymous reporting, investigation, corrective / preventive actions, sentinel events)
- Infection Control (isolation, hospital-acquired infections)
- Quality KPIs

## Module – Privacy (PDPL)
- Privacy Consents, Privacy Notice, Data Retention

## Module – Reports & BI
- Executive Summary, Occupancy & ALOS, ER Waiting Times, Revenue & Collections, IVF Outcomes

## Module – Master (setup)
- Settings (registration fields, dropdown lists), Department, Clinics, Encounter Types, Dental Setup
- Vitals, Vital Category, Vital Templates, Templates, Order Sets, Chief Complaints, ICD-10 Codes, Code Sets
- E-invoicing (ZATCA), NPHIES
- Pharmacy: Generic Master, Recommended Dose, Item Master; Dose Times, Drug Interactions
- Stores & Taxes, Bed Master, Service Master, Price Lists, OT Tariff
- CSSD Setup, Blood Bank Setup, Diagnostics Setup
- Deleted Records

## Module – Personnel
- Doctors (encounter types and fees), Employees (with practising licences)

## Module – User Management
- Users (per-menu privileges, two-step sign-in)
- Audit Trail
- Backup & Recovery (standby server)
- Scheduled Jobs (hourly backups, off-site copies)
- Interfaces (HL7)

---

## Not built yet (planned)
- Maternity & NICU, ICU, mortuary, oncology, rehabilitation, home care, dietary, HR / payroll, finance & accounting,
  patient portal, telemedicine, mobile apps.
- Waiting on outside parties: ZATCA e-invoicing completion, live NPHIES testing, national platforms (Yaqeen, SCFHS,
  Wasfaty, SeHE, Sehhaty), LIS / PACS interfaces.
