# Ḥayāh — Hospital Management Information System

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

A web-based HMIS: front office, outpatients, emergency, inpatients (ADT, nursing, IP billing), operation theatre,
EMR, antenatal care (pregnancy episodes and ANC visits), laboratory / radiology / cardiology, pharmacy, blood bank (donor screening, collection, processing, testing, stock, blood requests, cross-match, issue and transfusion), CSSD (instrument sets, washing, packing, sterilization loads with indicators, sterile store, issue to locations and surgeries), purchase & inventory, IVF
management, ambulance & fleet readiness, insurance & claims, quality & safety, PDPL privacy, and reports & BI.
Python / Flask + SQLite. No external services; runs on one machine or a LAN server.

## Modules

After login the home page shows the modules the user may open; a top bar switches module
and the side menu shows that module's pages.

| Module | Menus |
|---|---|
| **Front Office** | Dashboard, Appointment, Doctor Schedules, Waitlist, Referrals, No-shows, Patient Registration (family links, VIP / confidential access), Patient Portal (activation codes; portal at `/portal/`), Merge Records, Encounter, Billing, Cashier Shift, Corporate Accounts, Lab Reports |
| **ADT** | Dashboard, Admission Requests, Inpatients, Transfer Requests, Bed Board, Daily Census |
| **IP Billing** | Final Billing |
| **Insurance & Claims** | Eligibility, Pre-authorisation, Claims, NPHIES Messages |
| **Quality & Safety** | Incidents, Infection Control, Patient Experience, Hand Hygiene Audits, Accreditation Self-assessment, Quality KPIs |
| **Privacy (PDPL)** | Privacy Consents, Privacy Notice, Data Retention |
| **Reports & BI** | Executive Summary, Occupancy & ALOS, ER Waiting Times, Revenue & Collections, IVF Outcomes |
| **Housekeeping** | Bed Cleaning |
| **Dietary & Nutrition** | Dietary & Nutrition |
| **Dialysis & Nephrology** | Dialysis |
| **Ambulance & Fleet** | Ambulance & Fleet |
| **Obstetrics** | ANC (Antenatal), Labour & Delivery, Postnatal Care |
| **Rehabilitation** | Rehabilitation |
| **Medical Records** | Medical Records |
| **Mortuary** | Deaths & Mortuary |
| **Finance** | Card & Bank Reconciliation, Petty Cash, Journal Vouchers, Trial Balance, Chart of Accounts |
| **Human Resources** | Staff File, Leave, Workforce & Budget, Payroll, Performance & Development, Separation, Recruitment |
| **Oncology** | Oncology (episodes, chemotherapy, radiotherapy courses, tumour boards, survival follow-up) |
| **Critical Care** | ICU |
| **Neonatal ICU** | NICU |
| **Emergency** | ER Board |
| **Operation Theatre** | Surgery Requests, Pre-anaesthesia Check, OT Schedule, Theatre Cases, OT Charges, OT Reports |
| **Nursing** | Vitals, Downtime View, Early Warning, Vital Templates, Nurses Notes, My Patients, Medication Chart (MAR), Blood Transfusion, Intake / Output, Verbal Orders, Patient Indent, Pre-op Checklist, Patient Assignment, Shift Handover |
| **EMR** | Patient List, Verbal Orders, Critical Results, Early Warning Alerts |
| **IVF Management** | Couples, Treatment Cycles, Embryology & Cryo, Donors, Consent Forms, Packages |
| **CSSD** | Sterile Processing, Set Requests |
| **Blood Bank** | Donors & Screening, Blood Collection, Processing & Testing, Blood Stock, Blood Requests |
| **Service Management** | Sample Collection, Sample Dispatch, Sample Acceptance, Sample Log, Rejection Statistics, Result Entry, Result Authorisation, Quality Control, Microbiology, Histopathology & Cytology, Donor Tests, Cross-match, Critical Results, Worklist & Reporting, Result Authorisation, Worklist & Reporting, Result Authorisation, IVF Lab Worklist, Lab Cases, My Lab Work |
| **Pharmacy** | Outpatient Panel, Inpatient Panel, Medication Verification, Controlled Drugs, IV & TPN Compounding |
| **Purchase & Inventory** | Purchase Requests, Quotations (RFQ), Purchase Orders, Goods Receipt (GRN), Purchase Returns, Supplier Invoices, Consignment, Supplier Payments, Stock, Stock Entry, Store Requests, Stock Transfers, Stock Adjustments, Vendor Master, Vendor Evaluation |
| **Master** | Settings, Department, Clinics (Specialty), Encounter Types, Dental Setup, Vitals, Vital Category, Vital Templates, Templates, Order Sets, Chief Complaints, ICD-10 Codes, Code Sets, E-invoicing (ZATCA), NPHIES, Generic Master, Recommended Dose, Item Master, Dose Times, Drug Interactions, Stores & Taxes, Bed Master, Service Master, Price Lists, Payer Contracts, OT Tariff, CSSD Setup, Blood Bank Setup, Diagnostics Setup, Deleted Records |
| **Personnel** | Doctors, Employees |
| **User Management** | Users, Audit Trail, Backup & Recovery, Scheduled Jobs, Interfaces (HL7) |

**Employees** are staff records with a type: *Doctor*, *Non MD* (social workers, dietitians,
respiratory therapists, physiotherapists, …), *Nurse* or *Normal User*.

**Doctors** are doctor profiles (clinic/specialty, department, qualification, fee, OPD hours,
slot length) that appointments are booked against. *Add doctor* picks a Doctor or Non MD
employee, or *+ New employee…* to enter the employee details on the same form; a profile from
before employees existed shows **Not linked** and can be linked to one.

**Users** (User Management) are HIS logins. Each login belongs to an employee (pick one, with
their details shown, or enter a new employee on the same form) and gets
privileges per side menu and action: *View, Create, Edit, Delete, Print*, plus *Cancel* and
*Consult* (complete appointments, write consultation notes) for appointments. A user sees a
module when they may view one of its menus, and buttons only for actions they hold. *Copy from*
copies another login's privileges. *Administrator* has every privilege; only administrators can
create or change administrators, and other user managers can only grant privileges they hold.
A doctor-linked login sees only their own appointments.

## Features

- **Incident reporting** – every user can *Report an incident* (user menu): an incident, near miss or unsafe
  condition with category, when and where, the patient (MRN) if any, harm and what happened – anonymously if they
  choose (no name and no computer address are stored with it; the time of the report still is). *My incident reports* shows the status of their named reports. **Quality & Safety →
  Incidents** is the quality team's list: investigate (investigator, confirmed harm; severe harm or death is a
  sentinel event with a root cause analysis due in 45 days), record contributing factors and root cause, follow up
  corrective / preventive actions, then close with the summary and lessons learned (or reject a duplicate). Print
  per report.
- **Infection control** – doctors (EMR chart), nurses (Nursing → Vitals page of the visit) and the infection control
  team (its list, by MRN) start *isolation precautions* (Contact, Droplet, Airborne, Contact + Droplet, Protective, with the organism or reason) and end them with a
  reason. An isolated patient is flagged on the chart, Nursing IP list, ADT bed board, ER board and Early Warning
  board, and the bed they leave gets a *terminal clean* in Housekeeping. **Quality & Safety → Infection Control**
  lists who is in isolation and where, and keeps the **HAI log** (hospital-acquired infections by type, organism,
  onset date and ward; onset before hospital day 3 is flagged as present on admission; Suspected → Confirmed /
  Ruled out).
- **Quality KPIs** – one page of accreditation indicators for any period, each with numerator, denominator and
  formula: incidents and near-miss share, sentinel events and RCA within 45 days, overdue actions, falls and
  medication incidents of inpatients and confirmed HAI per 1000 patient-days, isolation days, critical results and early warning
  alerts acknowledged in time, 30-day readmissions, ALOS, occupancy, ER door-to-triage. Printable.
- **Privacy (PDPL)** – a versioned privacy notice in English and Arabic with the purposes patient data is used for
  and their legal basis; the front desk records that the patient received it and their choices for optional uses
  (reminders, research, marketing), which can later be withdrawn; the patient record shows when the notice is
  missing or out of date; a bilingual form prints with the choices; a patient's own data can be exported as one file
  (audited). The starter notice text is a draft for the hospital's data protection officer.
- **Data retention** – a schedule of how long patient records, NPHIES message bodies, sign-in attempts and downtime
  snapshots are kept (every rule off until the hospital enters its periods and their basis); a dry run shows what is
  due and which patients are kept and why (hold for a legal case, open visit, unpaid bill, open claim, frozen
  embryos, isolation, open blood donation); applying anonymises inactive patients (identity cleared including linked
  blood donor PII, clinical record kept under the MRN), from the screen or a scheduled `flask --app hms retention-run --apply`.
- **Downtime View** – for every inpatient and ER patient: location, allergies, isolation, active medicines,
  diagnoses, last vitals and results of the last 72 hours, to print or download as one file that opens without the
  system; `flask --app hms downtime-export` writes it on a schedule.
- **Backup & Recovery** – recovery bundles (code, database, files, key) that a standby server pulls and verifies
  every hour, keeping several generations, so the HIS can run there from the last good backup if the main server
  fails or is hit by ransomware; a notice on every page after a restore (runbook under *Going to production*).
- **Scheduled Jobs** – a background worker makes the recovery bundle every hour and copies it to NAS / SAN folders
  and S3-compatible cloud storage (with retries and a red warning when a copy is behind), and writes the downtime
  sheet; intervals, on / off and *Run now* on the page.
- **Interfaces (HL7)** – registrations, visits, admissions, transfers, discharges and service orders go as HL7 v2
  messages to an integration engine (e.g. Mirth Connect) over MLLP, in order, with retries; failed messages can be
  sent again or skipped (channels set with `HMS_HL7_CHANNELS` on the server).
- **Arabic / right-to-left** – each user picks English or العربية (My account, the user menu, or the sign-in page);
  in Arabic the layout mirrors and the menus, sign-in, account, print headers, messages and the front office
  (patients, appointments, encounters, billing), nursing, MAR, intake / output, ER, pharmacy, the EMR,
  laboratory / radiology, dental, the operation theatre, IVF, blood bank (including the public e-Questionnaire), CSSD, the inpatient side, insurance, reports, quality, privacy and the setup screens are in
  Arabic, including every form validation message; only the IT pages (backup, jobs, interfaces, audit trail) stay
  English. Records the hospital keeps (master data such as ICD-10 descriptions, lab tests, services, dropdown values
  and seeded consent / privacy texts) show as entered until they are given Arabic (planned follow-up). Appointment and visit slips print in both languages.
  Text is saved as typed in either language; Arabic digits (٠١٢…) are saved as 0-9 so numbers and codes search alike. The invoice, discharge summary, prescription, OT and IVF consents and wristband print in
  both languages with the patient's Arabic name; consent forms take an Arabic text. The Arabic wording is a draft
  for the hospital to review (`flask --app hms i18n-missing` lists untranslated texts).
- **Blood Bank (Donor Screening)** – Master → *Blood Bank Setup* configures ISBT 128 products, conditional
  questionnaires (main + sub-questions with automatic temporary or permanent deferral rules) and empty blood bag types
  linked to Blood Bank sub-stores. *Blood Bank → Donors & Screening* registers donors (Saudi ID / Iqama validation,
  optional patient MRN link with shortcut & document pre-fill from the patient profile, 56-day interval and
  permanent/temporary deferral checks), generates expiring single-use public e-Questionnaire links (bilingual EN/AR
  with PDPL consent and no donor PII) or supports staff manual entry, verifies deferral flags (permanent flags cannot
  be passed or downgraded), supports cancelling open screening episodes with reason, and records physical examinations
  against MOH/CBAHI thresholds. *Blood Bank → Blood Collection* (58b-1) collects a donor whose exam passed today:
  the donation gets an ISBT 128 donation identification number (facility number from *Blood Bank Setup → Settings*,
  placeholder `W0000` until ICCBBA assigns one; ISO 7064 Mod 37-2 check character), one empty bag is taken from the
  Blood Bank sub-store first expiry first, start / end time, volume, outcome and donor reaction are recorded, the
  donor's 56-day interval starts, and the whole-blood unit waits in quarantine; bag labels show the DIN as a Code 128
  barcode. *Processing & Testing* (58b-2) separates whole blood into components, records the ABO / Rh group and the
  infection tests (list on *Blood Bank Setup → Infection Tests*). A reactive or indeterminate result keeps the blood
  in quarantine until staff choose **Block the donor** (all units of the donation discarded, donor blocked permanently
  or for a number of days) or **Repeat the test** (the result stays on record, a new result is entered). Blood is
  released by someone who entered none of its results; while results are missing, two different authorised people
  can release it manually (marked *untested*). *Blood Stock* shows units by product and group, expiring and expired
  units, discards with a reason, and unit labels. By default the blood group and infection tests are entered in
  *Service Management → Laboratory → Donor Tests* (receive the tube by donation number, enter, a second lab user
  authorises or returns for correction); only authorised results count in the Blood Bank. *Blood Bank Setup →
  Settings* can switch entry to the Blood Bank page instead. Each product can have a separation time limit (starter:
  plasma and platelets within 8 hours of collection); separating later is refused. *Blood requests* (58c-1): the
  doctor requests blood from the EMR chart or the surgery request (red cells prefilled from its blood units; consent
  confirmed); the blood bank receives the labelled sample, groups it with the antibody screen (or the Laboratory does,
  on *Cross-match*, authorised by a second user) – a group differing from the patient's earlier one is refused as a
  possible wrong-blood-in-tube; until two separately taken samples agree only group O red cells and AB plasma are
  offered; compatible units are reserved (each unit once) and cross-matched (IAT when the screen is positive); a
  sample older than 72 hours frees its reservations. *Issue* (58c-2): cross-matched units go to the ward with an
  issue slip and are charged to the visit (inpatients: IP account); Emergency requests may get group O red cells /
  AB plasma without cross-match (authorised staff, reason recorded); unused units come back within 30 minutes in the
  cool box (else discarded) and the charge is reversed. *Nursing → Blood Transfusion*: the bedside check scans the
  wristband and the bag label with a second nurse (a wrong patient or unit is blocked and logged), the transfusion
  runs with vital signs before, at 15 minutes and at the end, within 4 hours of issue; a reaction stops it and goes
  to the blood bank for investigation (severe ones also as an incident). A donor blocked after release recalls the
  units already issued.
- **CSSD** (phases 59a–59d) – *Master → CSSD Setup*: instrument sets with their instruments and counts (optionally
  linked to Item Master; every change of instruments kept as a new composition version), the surgery / procedure /
  dental services each set is used for, physical copies with barcodes, sterilizers / washers / sealers, packaging
  with shelf life, locations (OT theatres, OPD clinics, procedure rooms, wards, ER), inspection and packing
  checklists. *CSSD → Sterile Processing*: receive dirty sets under a receipt number → wash cycle → inspection of
  each instrument against the set's version (shortfalls and damage recorded, the pack labelled INCOMPLETE, a repair
  record opened) → pack after the packing checklist (second person checks the count; packaging taken from the CSSD
  sub-store) → sterilization load with physical parameters,
  chemical indicators, PCD and biological indicator (required for implants; implant loads wait for a negative BI)
  → released by someone other than the operator → sterile store (expiry from the packaging) → issued to a location
  or for a booked surgery / procedure (the pack carries the patient) → confirmed used on the OT case → back dirty. A
  positive BI recalls the load and lists the patients its packs were used on. *Machine QC*: a steam sterilizer takes
  no load until today's Bowie-Dick test is recorded as passed; leak, washer soil, ultrasonic foil and sealer tests
  weekly (due or failed shown as warnings). *Instrument repairs*: damaged or missing instruments followed until
  repaired, replaced, condemned or found. *Sterile store* (59c-1): released packs are put in a rack / shelf / bin by
  scanning the bin then the packs (bins in CSSD Setup → Storage bins), moved between bins, and the store lists any
  pack not yet in a bin; *Reservations* hold sterile packs for a scheduled surgery (the sets its procedures need, first
  expiry first and still valid at its start) – they can't be issued for anything else, are preselected when issuing
  for the case and lapse when the surgery is cancelled, completed or postponed. *Set Requests* (59c-2): a ward, clinic,
  procedure room or theatre asks for sets for its location; the CSSD approves or rejects (with a reason) and issues
  free packs first expiry first (packs reserved for a surgery are left alone); the destination confirms each pack it
  receives by scan. An unopened, intact pack that comes back unused returns to the sterile store with its expiry.
  *Loaner sets* (59c-3): a vendor's set for a surgery is counted on receipt by two people, goes through the full cycle
  before use (implant loads wait for the BI) and back to the vendor only after washing. *Implants* placed are
  scanned on the OT case from the package barcode (GS1 / UDI: product, lot, expiry, serial); the *Implant register*
  finds the patients for a lot or serial (SFDA recall). In Item Master the SFDA field of a device holds its MDNR
  registration. *Non-conformances* (59d-1): a wet pack, unchanged indicator, failed load, missing instrument … is
  recorded in the CSSD and opens a Quality incident for the investigation and corrective / preventive actions.
  *Recalls*: a positive biological indicator on a released load opens a recall listing the doctor of every patient
  whose pack was used and infection control to tell, the packs to get back and the sterilizer's other loads since its
  last negative indicator; it closes only when all are done. Personnel → Licences can require a valid practising
  licence for releasing loads and closing recalls. *CSSD dashboard* (59d-2): sets by stage and what needs attention;
  a report for any period (loads per sterilizer, indicator and Bowie-Dick failure rates, turnaround, packs per
  location, consumables; CSV); *par levels* – how many packs each location keeps, with a one-click request for the
  shortfall. Grant *Sterile Processing* by hand; *Set Requests* is given on upgrade to users of Patient Indent or the OT pre-op
  checklist.
- **Reports & BI** – Executive Summary KPIs, Bed Occupancy & ALOS (with 30-day readmissions and mortality), ER
  Waiting Times against triage targets, Revenue & Collections (by bill type, payer, department and payment mode cash
  flow), and IVF Outcomes (by cycle type and female age band); CSV export and A4 print on each report.
- **Logins with per-menu, per-action privileges** (User Management), administrator accounts,
  printable patient registration sheet and appointment slip
- **Insurance & Claims** – *Pre-authorisation* requests prior payer approval from OT surgery estimates, IVF
  cycle package estimates (using the payer's price list), inpatient accounts or visits (Draft → Submitted → Approved /
  Partly approved / Info requested / Rejected). *Claims* group unpaid Insurance bills (finalised IP accounts, OP
  invoices, IVF bills) with ICD-10 diagnoses and an approved pre-authorisation, track submission, print A4 claim
  statements, and reconcile insurer remittances directly into bill payments (with partial settlement, disallowances,
  write-offs and payer ageing `0–30`, `31–60`, `61–90`, `90+` days). **NPHIES foundation**: consultation fees
  (Encounter Types) and bed charges (Bed Categories) map to SBS codes, every bill line snapshots its SBS / SFDA code,
  Master → *NPHIES* maps insurers to NPHIES payer IDs, and pre-authorisations / claims generate and CHI-validate
  FHIR R4 bundles logged in *NPHIES Messages* (dispatched via `MockTransport` locally or CHI HTTP once onboarded).
  **NPHIES transactions**: verify policy eligibility (`CoverageEligibilityRequest`) from Patient, Encounter or Insurance →
  *Eligibility*, dispatch/poll/follow-up pre-authorisations (`ClaimResponse` & `Communication` with clinical notes/results),
  submit claims, sync insurer `PaymentReconciliation` settlements directly into bill payments, and correct & resubmit denied claims.
- **Operation Theatre** – the surgeon requests surgery from the EMR chart (procedures with side, team,
  urgency, planned date and duration, anaesthesia, theatre, expected room, blood / implants / equipment) and gets an
  estimate worked out by the *OT Tariff* (Master): surgeon fee per procedure (payer prices apply), several procedures
  and bilateral rules, assistant, anaesthesia by type, OT time, recovery, room-category and emergency extras, each line
  showing its arithmetic; printable for the patient. OT staff see the *Surgery Requests* list. The anaesthetist's
  *Pre-anaesthesia Check* records history, airway, ASA grade and the decision (fit, high risk, deferred, unfit) with
  the anaesthesia plan, fasting and premedication; surgery, anaesthesia and blood-transfusion consents are prepared,
  printed and recorded as signed. Each request shows what is still missing before it can be scheduled. The *OT
  Schedule* books ready operations into theatres (no clash of theatre, surgeon or IVF booking; emergencies with a
  reason) and shows each day's list; the ward nurse's *Pre-op Checklist* (Nursing) sends the patient to OT. In
  *Theatre Cases* each operation follows the WHO Surgical Safety Checklist (sign in, time out, sign out) with the
  anaesthesia record and vitals chart, the operation note (procedures actually done, findings, implants, specimens)
  and recovery (Aldrete score) until discharge to the ward, ICU or home. *OT Charges* works out the final charge
  from the operation record with the same tariff (procedures done, anaesthesia given, minutes in theatre, room),
  lets billing adjust a line with a reason and posts it to the IP account or a day-case bill, then issues implants
  and consumables from a store onto the same bill; *OT Reports* shows theatre and surgeon activity. Surgery is no
  longer ordered as a plain service.
- **Merge Records** – fold a duplicate patient record (e.g. an unknown ER patient later found to be registered) into
  the real one: all visits, bills, results, allergies, documents and IVF links move; the old MRN still finds the
  record; refused when the two can't be the same patient (gender, both admitted, …).
- **Patient identifiers and practitioner licences** – Saudi National ID, Iqama, Border Number and GCC ID document
  types: format and check-digit validation, and one patient per number (registration, edit and ER *Identify* refuse a
  number already on another record and point to Merge Records). Employees carry their practising licences (SCFHS);
  a lapsed licence stops new appointments, visits and admissions for that doctor; Personnel → Employees → *Licences*
  lists expired, missing and soon-expiring licences.
- **Booking before registration** – on *Book appointment* choose *Not registered yet* and enter
  name and mobile (gender and age optional); no MRN is issued and the appointment shows as
  *Unregistered*. If the mobile belongs to a registered patient the form suggests that patient.
  *Register & check in* opens registration pre-filled from the booking; saving issues the MRN,
  links the appointment and checks the patient in (or *Use this patient* links an existing
  record). A no-show never gets an MRN. *Patient Registration* also lists the scheduled
  appointments of patients not registered yet (today first, with a filter): *Register* opens the
  form pre-filled from that booking, and saving links the appointment to the new patient.
- **Soft delete everywhere** – nothing is removed from the database. Deleting a patient, removing
  an identification document or insurance row, or removing/replacing a patient photo sets the
  row's `deleted` column to `1` (with `deleted_at`, `deleted_by`; photo files stay on disk) and
  hides it in the application. **Master → Deleted Records** lists deleted records with who deleted
  them and when, and *Restore* brings them back (privileges: Deleted Records → View / Restore).
  Setting `deleted` back to `0` in the database does the same. A patient with upcoming appointments
  can't be deleted until they are cancelled. New deletable data goes through `hms/recycle.py`.
- **Patients** – registration with auto MRN (`MRN<year><seq>`), demographics, contact,
  emergency contact, blood group, allergies (shown as a warning banner); search by name/phone/MRN;
  duplicate-registration warning; full visit history.
- **Configurable registration** – ~90 fields across Personal details (photo, title, names in
  English + Arabic, DOB with age, nationality, religion, status…), Identification documents
  (multiple rows), Home/Business contact, Next of kin (with addresses, "same as patient"),
  Insurance policies (multiple rows) and Medical. Under **Settings → Registration fields** an
  admin sets each field Visible / Mandatory, renames its label and sets a default value;
  for document/insurance lists "mandatory" means at least one row. First name is always required.
  **Settings → Dropdown lists** edits the values of every dropdown.
  To add a brand-new field, append one line to `hms/fields.py`; its column is created on next start.
- **Doctors** – department, specialization, consultation fee, OPD hours and slot length.
- **Appointments** – slot-based booking from each doctor's hours, live free-slot picker,
  double-booking prevented in the database, status flow
  `Scheduled → Checked-in → Completed` (plus Cancelled / No-show / Restore), reschedule,
  day / doctor / status filters, "all upcoming" view.
- **Encounters (visits)** – every arrival gets an encounter numbered `OP<year><seq>` or
  `ER<year><seq>`. Checking in an appointment opens the encounter form (an unregistered booking
  is registered first); walk-ins without an appointment start from **Walk-in encounter** or a
  patient's profile. The form records doctor, New / Follow-up (suggested as Follow-up when the
  patient saw the same doctor in the last 14 days), payer (self pay, insurance from the patient's
  record, corporate), referral, chief complaint and an optional **Note to doctor** (e.g. patient is
  violent, needs a translator), which shows on the doctor's EMR patient list and chart. The doctor
  writes consultation notes in the EMR; closing it completes the appointment, cancelling it (reason required) puts the
  appointment back to Scheduled. Encounter slip prints from the encounter page.
- **Token and bill on every encounter** – the patient gets a token (queue number per doctor per
  day, printed on the slip) and a bill `INV<year><seq>` with the doctor's consultation fee.
  **Front Office → Billing** lists bills by day/status, records payments (cash, card, UPI, …; part
  payments allowed), applies a discount before payment and prints the bill. Cancelling a bill with
  money on it records the refund; an encounter with a paid bill can't be cancelled until the bill
  is. Changing the encounter's doctor moves the patient to that doctor's queue and re-prices an
  unpaid bill. **Token display screen** (`/encounters/token-display`) is a waiting-area page showing
  the token each doctor called last.
- **Outpatient flow after the doctor** – the nurse calls the token from the vitals page and records allergies (or
  "no known allergies") and the personal & social history; the doctor records a follow-up recommendation (when, advice)
  with the consultation. *Encounters* has a **Doctor completed** filter; on the visit, *After the doctor* offers bill
  services, print order details (for tests done outside), print prescription, book the follow-up (date pre-filled from
  the doctor's interval) and admit (when the doctor requested admission). The pharmacy prints the prescription too.
  Mobile numbers accept digits only.
- **Billing → New invoice** – services the doctor orders in the EMR wait at the front office as
  *unbilled*. The FO user picks the patient (the list shows everyone with services to bill), ticks
  the services the patient pays for now and saves: an invoice `INV<year><seq>` (type *Services*) is
  made per encounter at the ordered price. Cancelling the invoice puts its services back to be billed.
  Bills have a type (Consultation, Services, Pharmacy) shown and filterable in the bill list.
- **Pharmacy → Outpatient Panel** – the visits with prescribed medicines waiting (by day, or search by MRN /
  name). The pharmacist opens a visit, ticks the medicines given, chooses the brand from the Item
  Master (the doctor's brand preselected) and the quantity (suggested from dose × frequency ×
  duration for tablets and capsules) and saves: a pharmacy invoice `PHM<year><seq>` is made and the
  medicines become *Dispensed*. A medicine not given is marked *Not dispensed* with a reason (and can
  be put back). Payments, discount, cancel/refund and print work as in Billing; cancelling puts the
  medicines back to pending. Medicines are issued from the panel's store, first expiry first, at the
  batch's selling price (expired batches are never issued; a brand without enough stock can't be
  billed; the brand list shows the stock and price); cancelling the invoice puts the stock back into
  the same batches.
- **Pharmacy → Inpatient Panel** – search the patient (MRN, name, phone) and issue medicines and
  consumables from the inpatient pharmacy store on a pharmacy invoice (no encounter needed); the day's
  invoices of the store are listed. Same payments, cancel (stock returned) and print.
- **Pharmacy stores** – each panel dispenses from the stores linked to it in Master → Stores & Taxes
  (*Pharmacy panel*: Outpatient / Inpatient). A hospital with several OP or IP pharmacies links each
  one; the pharmacist chooses the store when opening the panel (kept for the session, *Change store*
  in the header); with one store it is chosen automatically.
- **Purchase & Inventory** – one Item Master for every item type (Medicine, Consumable, Surgical,
  Implant, Lab reagent, General; only medicines need a recommended dose) with unit, tax group,
  HSN code, reorder level and whether batch/expiry is tracked. **Stores & Taxes** (Master): any number
  of main stores and sub-stores; each sub-store is supplied by one main store, and a store can be
  linked to the Outpatient or Inpatient pharmacy panel (seeded: Pharmacy Main Store, General Main Store,
  and the Outpatient / Inpatient Pharmacy Stores as sub-stores of the Pharmacy Main Store); taxes as groups of components, so VAT 15% or
  GST 18% = CGST 9% + SGST 9% (seeded: Nil, GST 5/12/18/28%, IGST 18%, VAT 5/15%). Lines keep the
  rate and the component split they were saved with.
  - *Purchase Requests* Draft → Pending → Approved / Rejected → Ordered; *Quotations (RFQ)* to several
    vendors, quotation entry per vendor, comparison (net unit price, cheapest highlighted), vendor
    selection per item and one draft PO per chosen vendor; *Purchase Orders* (rate offered from the
    vendor's price agreement or last purchase) Draft → Pending → Approved → Partly received →
    Received, close short, cancel, print.
  - *Goods Receipt (GRN)* against an approved PO (never more than is due) or direct: batch, expiry,
    accepted / free / rejected quantity, rate, discount, tax, MRP; approval puts the stock into the
    store at landed cost (free goods lower the unit cost) and updates the PO.
  - *Purchase Returns* of a vendor's batches (approval takes the stock out); *Supplier Invoices*
    matched to the approved GRNs they bill (a difference over 1.00 needs an explanation), approved
    returns set off as debit notes, due date from the vendor's terms, approval; *Supplier Payments*
    (part payments, overdue highlighted, voucher print).
  - *Stock* levels per store (reorder alerts, expired stock), batches and movement ledger per item,
    expiry report, movements; *Stock Entry* – add stock by hand (opening stock, stock bought outside a
    PO): item, batch, expiry, quantity, cost, selling price and tax are all required, and the selling
    price and tax stay with the batch; *Store Requests* – a sub-store asks its main store for items,
    the main store issues all or part (each issue is a transfer; Pending → Partly issued → Issued, or
    rejected / closed with a reason, cancelled by the requester); *Stock Transfers* only from a main
    store to a sub-store (first expiry first, same batch / cost / selling price); *Stock Adjustments*
    (count differences, damage, expiry write-off).
  - *Vendor Master* with contracts (signed document, expiry warnings) and price agreements;
    *Vendor Evaluation* from the records (on-time %, rejected %, returns %) plus 1–5 ratings.
  - New privilege action *Approve*.
  - *Consignment* – a GRN with Ownership = Consignment gives vendor-owned batches (kept apart from owned stock, left out
    of the stock value); what was used (dispensed, adjusted) per vendor and period is invoiced once on a supplier
    invoice; unused stock goes back on a consignment purchase return.
- **Service Management (Laboratory, Radiology, Cardiology)** – a service ordered in the EMR reaches
  its section's worklist once the front office has billed it (the section is the service category's
  *Worklist*). Once work starts, its invoice and encounter can't be cancelled.
  *Laboratory*: Sample Collection (tick the tests: one sample `SMP<year><seq>` per sample type,
  labels print) → Sample Dispatch → Sample Acceptance (or rejection with a reason: the tests go back
  to collection) → Result Entry from the test's parameters (units, reference ranges, High / Low
  flags, previous value; tests without parameters take a text report) → Result Authorisation.
  Authorised results print at **Front Office → Lab Reports**.
  **Critical results** – a lab parameter can have critical (panic) limits, or critical choices for
  option results (e.g. blood culture *Growth*); typical limits come with the default tests (potassium
  < 2.8 or > 6.2, haemoglobin < 7, platelets < 20…). Result entry shows "‼ Critical" live and warns;
  the authoriser sees the critical count. Authorising such a result raises an alert: *Laboratory →
  Critical Results* records whom the lab informed, how, and whether the values were read back; the
  doctor of the visit sees a red badge in the header and a banner on the chart, and acknowledges in
  *EMR → Critical Results* (or on the banner) with the action taken. Doctors see only their own
  patients' alerts; every step keeps who and when. An alert not acknowledged within the escalation
  time (Diagnostics Setup → Workflow, Laboratory: 30 minutes by default) is **overdue**: supervisors
  (the *Supervise* action – given to level 2 / 3 result authorisers) see "⏰ N overdue" in the header
  and every doctor's overdue alerts, and record whom they escalated to (on-call doctor, head of
  department).
  **Sample rejection** – the reason is chosen from a list (Master → Settings → dropdown lists,
  *Lab sample rejection reason*: haemolysed, clotted, QNS, wrong tube…; *Other* needs a detail). A
  sample can also be rejected after acceptance, from Result Entry (*Problem with the sample?*) while
  no result of it is submitted: draft values are cleared and all its tests go back to collection.
  The doctor's Orders tab shows "Sample rejected – recollection pending" with the reason.
  Tests whose sample was rejected are listed first in Sample Collection, highlighted in red with a
  *Recollect* badge. **Sample Log** lists every sample (search, status, collection dates) with who
  collected, dispatched, accepted or rejected it and when, the rejection reason and the
  recollection; a sample's page shows the whole chain (rejected sample → recollected sample) with
  each test's progress (`lab_sample_tests` keeps the tests of every sample, `lab_samples.recollect_of`
  links a recollection to the rejected sample).
  *Radiology / Cardiology*: worklist tabs – acknowledge (accession number `ACC<year><seq>`, optional
  room), patient arrived, start in a room / machine, completed – then the report: typed in, or
  from the PACS (viewer link with the accession number, PACS report PDF and key images attached) →
  Result Authorisation → print of report and images.
  *Authorisation* is multilevel: 1–3 levels per section with their names, optionally each signed by
  a different user (Master → Diagnostics Setup → Workflow & PACS; privileges *Auth L1 / L2 / L3*).
  An authoriser can return a result for correction. Authorised results show in the EMR (Clinical
  reports tab, latest results on the Consultation tab, status on the Orders tab).
  **Master → Diagnostics Setup** holds the lab tests (sample type, parameters), rooms & resources
  and the workflow / PACS settings.
- **Nursing → Vitals** – after check-in the nurse sees *Vitals pending* patients (token,
  allergies, note to doctor) and records the vitals of the encounter's **vital category**. The
  category mapped to the encounter type (OP / ER) and department opens by default (*General* for OP,
  *Emergency* for ER) and the nurse can switch it. Triage level (1 resuscitation … 5 non-urgent) is
  recorded only with triage categories (Emergency). Temperature can be entered in °F, BMI is
  calculated from weight and height. Vitals can be repeated; the latest set is shown. Values outside
  the normal range are flagged (▲ ▼, critical ‼ in red, and the nurse is told to inform the doctor).
  Sets entered in error are soft-deleted. Nurse logins get this menu on upgrade.
- **Early warning (NEWS2)** – every adult set with respiration rate, SpO₂, air or oxygen, systolic BP, pulse,
  consciousness (ACVPU) and temperature gets a NEWS2 score when it is saved: *Low* (0–4), *Low-medium* (a single
  parameter scoring 3), *Medium* (5–6) or *High* (7+); incomplete sets and patients under 16 are not scored. A sepsis
  screen is positive at NEWS2 5+ with a temperature ≤ 36.0 or ≥ 38.1 °C or an infection diagnosis on the visit.
  Low-medium and above, or a positive screen, alerts the visit's doctor (header badge, chart banner, **EMR → Early
  Warning Alerts**), who acknowledges it with the action taken. **Nursing → Early Warning** ranks a ward's inpatients
  or the ER's open visits by risk, with points per parameter and when the next observations are due. The score is
  shown with every vitals set and on the ER board.
- **Master → Vitals** – the vital signs that can be recorded: name, short name for lists, unit, input
  type (number, dropdown, text), accepted range and normal / critical ranges (dropdowns: values to
  flag). Built-in vitals (BP, pulse, temperature, RR, SpO₂, blood sugar, pain, weight, height, fall
  risk) can be renamed, re-ranged or deactivated; new ones (e.g. head circumference, GCS) are added here.
  A **Mandatory** vital must be entered whenever it is on the nurse's form (marked ✱; saving without it
  is refused), whether opened from Nursing or from the EMR.
- **Master → Vital Category** – sets of vitals recorded together (e.g. General, Emergency,
  Pediatric), with *Triage* on or off, mapped to an encounter type and/or department; one is the
  default when nothing matches.
- **Master → Vital Templates** – scored questionnaires: any number of questions, each with answers
  that carry a score, and score ranges that turn the total into a result with a flag (normal, amber,
  critical). Fall risk, pain, triage or any other score is built this way; *Morse Fall Scale* is
  included as an example.
- **Nursing → Vital Templates** – the nurse picks a template for a patient in clinic, chooses one
  answer per question and sees the total and result as they go. Saved results show on the EMR
  patient list (latest per template) and chart (*At a glance* and the *Vitals* tab, with answers).
  Questions and answers are copied into the record, so editing a template later doesn't change it.
  Entries made in error are soft-deleted. Logins with Nursing → Vitals get the same on upgrade.
- **Master → Templates** – forms for *EMR Doctor Template*, *Nurses Notes*, *Discharge Summary*,
  *Procedure Note* and *Consent Form*. The Template Creation page sets the name, type, visit type
  (ALL / OP / ER), *Valid*, *Verification Required*, *Claim Submission Applicable*, *CopyNote Required*
  and optional gender / age limits, and lists the template's **main headings** (add, reorder, remove)
  with a live preview. Each heading opens the **designer**: click or drag *Header* and *Row* (layout)
  and the form elements *Input, Abbreviation* (short forms such as `c/o` expand to full text as you
  type), *Checkbox, Radio, Combo, Label, Date, DateTime, Time, Image* (e.g. a body diagram the user
  marks by drawing on it) and *RichText* into rows of up to four; each element has a caption, options
  and a Mandatory tick. A heading has its own gender / age limits and can be *Confidential*. Two
  examples (General OPD Consultation, Nursing Progress Note) are included.
- **Notes from templates** – doctors write notes on the EMR chart's *Notes* tab and nurses under
  **Nursing → Nurses Notes**; only templates matching the patient's gender, age and visit type are
  offered. The note keeps a copy of the headings it was written with. Templates with verification
  are saved as *Pending verification* until another user with the *Verify* privilege verifies them
  (then the note is locked); until then the author can correct it. *CopyNote* offers to copy the
  patient's previous note of the same template. Confidential headings are shown only to the author
  and users with the *Confidential* privilege. Notes print from the browser and are soft-deleted.
  On upgrade, Vitals users get Nurses Notes and EMR consult users get Verify and Confidential.
- **Master → Order Sets** – standard bundles a doctor orders in one step (e.g. *Community-acquired pneumonia*:
  CBC, ESR, paracetamol, amoxicillin + clavulanic acid): services from the Service Master and medicines from the drug
  masters, optionally a department and ICD-10 code prefixes that suggest the set. On the chart's Orders and
  Medications steps the doctor picks **Use an order set** (matching sets first), unticks what isn't wanted and
  orders the rest: services as one requisition at the visit's price list (inpatients: on the IP account), medicines
  to the pharmacy. Every line gets the usual checks; a medicine that raises an allergy or interaction alert is left
  out and named, for the doctor to prescribe with the reason. Sets are deactivated, never deleted.
- **Master → Chief Complaints** – the complaints the doctor picks at the top of the EMR entry
  (order, active). About 35 common complaints are included.
- **Master → ICD-10 Codes** – diagnosis codes, searchable by code or words. About 120 common
  outpatient codes are included; import the full list from a CSV / tab-separated file (code,
  description). Inactive codes are no longer offered; visits keep the code they were saved with.
  On upgrade, users with Master → Templates privileges get the same on both lists.
- **Master → Generic Master / Recommended Dose / Item Master** – drug masters in three levels:
  the generic (Paracetamol, with drug class); its recommended doses (Paracetamol 500 MG Tablet,
  650 MG Tablet, 1000 MG IV Infusion, …, each with default route, dose, frequency and duration);
  and the brands for each dose in the Item Master (Adol 500 Tablet, Dolo 500 Tablet, with
  manufacturer, pack, unit price and item barcode / GTIN for closed-loop MAR). Dosage forms are a dropdown list in Settings. About 11 sample
  generics with doses and brands are included. On upgrade, users with Master → Templates privileges
  get the three drug masters.
- **Master → Service Master** – *Categories* (Laboratory, Radiology, Cardiology, OP Procedures,
  Surgery included; add more), *Sub-categories* (Hematology, X-Ray, ECG, …) and *Services* (code,
  name, price, preparation instructions). **Department mapping**: a category or sub-category is
  mapped to the department that performs it (Laboratory, Radiology, Operation Theatre are added);
  a service can override it. About 40 sample services with indicative prices are included – set
  your own tariff. On upgrade, users with Master → Templates privileges get the Service Master.
- **EMR module** – the doctor's **Patient List** for the day, with tiles that act as tabs:
  *All*, *Appointment patients* (booked for the day), *Checked-in patients* (appointment patients
  whose encounter is created) and *Walk-in patients* (encounter without an appointment). Each row
  shows token, patient details, allergies, arrival and bill status, **Call token**, **Open EMR**
  and a quick view of active medications and clinical reports. The patient chart has
  *Consultation* – the EMR entry: chief complaints picked from the master (with duration) plus
  free-text details, notes, and ICD-10 diagnoses searched by code or words (one primary,
  provisional / final, remark; the doctor's frequent codes are offered first), latest vitals,
  save & close visit; diagnoses print on the prescription and show under Visits –
  *Orders* – order services from the Service Master (category chips, search by name or code),
  with quantity, priority (Routine / Urgent / STAT) and a clinical note; one placement is one
  requisition `ORD<year><seq>` printed grouped by department. Orders are billed at the front
  office (Billing → New invoice); the doctor can cancel an unbilled order (reason required), a billed
  one needs its invoice cancelled first; open orders are cancelled with the encounter –, *Notes* (template notes), *Vitals* (history), *Medications* (prescribe by searching a generic or brand, picking the recommended dose – its
  defaults are filled in – and optionally a brand; a medicine not in the master can be typed;
  stop, print prescription), *Clinical reports* (lab / radiology / … results, abnormal flag, PDF or image
  upload) and *Visits*. Doctors only see their own patients. Wrong medication or report entries
  are soft-deleted and can be restored from Deleted Records.
  A closed visit can still be changed on the day it was closed: *✎ Edit visit* on the chart reopens
  orders, prescriptions and notes until 23:59 that day (audited; *Done editing* ends it); after
  that the visit is read-only. Leaving the Orders tab with services in the basket that were not
  placed asks for confirmation, since unplaced services never reach billing.
- **Allergies** (EMR chart → *Allergies*) – record allergies generic-wise (a generic from the Generic
  Master) or drug-class-wise (matched against the generics' class, so "Penicillin" covers every
  penicillin, including combinations), or to a food or anything else. One allergen can have several
  reactions, each with its own severity (Mild → Life-threatening); the allergy's severity is the worst.
  Recording an allergen already on the list adds the new reactions to it; a reaction can be added or
  removed (entered in error, with a reason) later; the allergy is removed as *Resolved* or *Entered in
  error* with a reason. Active allergies show as
  a red banner on the EMR chart and the pharmacy screens (severe ones highlighted; the registration's
  free-text allergy note is shown too). Prescribing a medicine whose generic (or class) matches an
  allergy shows an alert and needs a reason; dispensing it in the Outpatient Panel or issuing it in the
  Inpatient Panel needs the pharmacist's reason as well (the doctor's reason is shown). In the Pharmacy
  module, patients with allergies carry an *⚠ Allergy* badge in both panels' lists, and *View details*
  opens a read-only page with every allergen, reaction and severity and the overrides. Every override
  is kept (`allergy_overrides`) and listed on the chart's Allergies tab. With no allergies, the doctor
  records **✔ No known allergies** (who and when are kept): the chart and pharmacy screens show
  "NKA" instead of a blank, and "Allergy status not recorded" until someone has asked; recording an
  allergy ends NKA.
- **Inpatients (IPD)** – *Master → IP Setup*: bed categories (charged **per day** or **per hour** with a
  minimum of hours, the rate, and whether self-pay patients pay a deposit at admission and how much), nursing
  stations, wards (each under a nursing station) and beds (several added at once, e.g. "M-07, M-08"); a starter
  set is filled in on first start. The doctor **requests admission** from an OP / ER chart (admitting doctor,
  bed category, priority, expected date, reason). **ADT → Admission Requests** lists them by priority with the
  free beds per category; *Admit* (or *Admit without request* for direct / emergency admissions) chooses the
  attending doctor, payer and a free bed, and takes the deposit. The admission is an IP encounter
  (IP2026000001): the EMR chart, orders, medicines, vitals and notes work on it. **ADT → Inpatients** shows the
  admission with its progress (admitted → discharge advised → final bill → billing clearance → discharged), bed
  history, transfer to another bed, change of doctor, discharge advice and discharge; an admission made in
  error can be cancelled before anything is charged. **Bed Board** shows every bed by ward (available,
  occupied, blocked for cleaning / maintenance). **EMR** and **Nursing** (Vitals, Nurses Notes) have separate
  *OP patients* / *IP patients* lists; nurses choose their nursing station once and see its patients.
- **IP billing** – a running IP account (IPB2026000001) opens at admission: services ordered for an inpatient are
  charged to it at once (so the lab and imaging start without a front-office bill) and deposits are payments on
  it. Bed charges: per-hour beds charge the started hours (at least the minimum); per-day beds charge calendar
  days – the admission day counts, the discharge day doesn't (unless the stay is within one day), and each day
  is charged at the bed occupied at the end of it. After discharge is advised, **IP Billing → Final Billing**
  prepares the final bill (bed charges posted, no more charges until it is reopened), a discount with a reason,
  payments and refunds, then **billing clearance** (insurance / corporate balances can go to the payer with a
  note). ADT discharges only a cleared patient; the bed is freed and the IP visit closed.
- **Encounter types and fees** – Master → *Encounter Types* (Normal, Emergency, Follow Up, Dental, Ophthalmology,
  IVF, …), each run as an OP or ER visit; on the doctor form each doctor ticks the types they see with a fee for each.
  The encounter form offers only the chosen doctor's types (follow-up type first when the patient saw the doctor in
  the last 14 days) and bills "Consultation (Dental) – Dr …" at that fee.
- **Price lists per payer** – Master → *Price Lists*: service and item prices per payer type or insurance company,
  with validity; the list in force prices orders, pharmacy issues and bills (copy a list with ± %). The *Surgery
  packages* tab sets a payer's flat price per operation: the OT estimate and the final charge use it for that single
  procedure instead of the itemised tariff (implants, medicines and the stay are still charged).
- **ADT extras** – Dashboard and *Daily Census* per nursing station; *Transfer Requests* from the doctor or nurse
  (permanent, hold or temporary transfers); admission slip and patient wristband (barcode) prints; *Housekeeping →
  Bed Cleaning* (a discharged or transferred bed is not offered until cleaning is done); discharge summary drafted
  from the chart and verified by the doctor before discharge.
- **Inpatient nursing** – *Patient Assignment* (patients of a station to staff nurses), *My Patients* (a nurse's shift
  notes and *Hand over* to the next nurse, who acknowledges), *Shift Handover* report; *Medication Chart (MAR)* with
  doses computed from the frequency (Master → *Dose Times*), Given / Held / Refused / Missed with an allergy re-check
  and closed-loop barcode verification (scan the patient wristband MRN and medicine barcode / GS1 GTIN for Five-Rights
  checks with warning and override logging);
  *Intake / Output* with shift and day totals and the balance since admission; *Verbal Orders* taken by the nurse
  (services and medicines take effect at once) and verified by the named doctor in EMR → Verbal Orders; *Patient
  Indent* issues consumables from the station's sub-store to the IP account and asks the main store for the same
  items back.
- **Laboratory extras** – barcode sample labels and scanning at dispatch / acceptance; *Sample Log* (each sample's
  history, recollections); *Rejection Statistics*; *Critical Results* (critical values alert the lab, which notifies,
  and the doctor acknowledges; overdue alerts escalate).
- **Dental chart** – EMR → 🦷: FDI tooth chart (permanent and primary), select one tooth, several, or full mouth /
  arch / quadrant; diagnosis and treatment per selection (with surfaces) from Master → *Dental Setup*; treatment plan
  with estimates and print; treatments done are ordered for billing (per tooth); extracted teeth show as missing.
  *Periodontal chart*: probing depth, gingival margin, bleeding and plaque at six sites per tooth, mobility and
  furcation; each exam summarised (mean PD / CAL, bleeding %, deep sites) and compared with the previous one.
- **Emergency** – *ER Board*: patients in the department by triage level and waiting time (late ones in red), bays,
  doctor and status, refreshed every minute; *Quick registration* opens an ER visit in one step, also for unknown or
  unconscious patients (identified later, keeping the MRN). Every visit ends with a *Disposition* (discharged,
  transferred out, LAMA, absconded, deceased) or is admitted by ADT from the doctor's admission request. ADT sees a
  notification for each ER admission (acknowledging it is for information); the patient keeps the ER bay until the
  ward nurse marks the arrival in the bed, and the services, medicines and items billed in the ER continue on the IP
  account (paid ER invoices stay as issued and count in the billing clearance). Nurses take *verbal orders* on an
  ER visit; visits carry *Trauma* and *MLC* (medico-legal, with the police intimation) flags; a *Code Blue* is logged
  from call to outcome and shown on the board while it runs.
- **Dental Lab** – the dentist sends a lab prescription (work, teeth, material, shade, impression / scan, items) from the
  chart; Service Management → *Dental Lab* receives it (or returns it), acknowledges with a promised date, assigns
  tasks to technicians (*My Lab Work*), sends try-ins (the dentist approves, asks to adjust or remake) and dispatches the
  finished work; the dentist records it fitted. A timeline tracks every case for both sides. A case can instead go to
  an external lab (Vendor Master): sent out, try-ins, received back with the lab's charge. A rate card gives each case
  its expected cost; *Lab costs* compares expected and actual per lab. The dental chart also keeps X-rays and photos.
- **IVF Management** – *Couples*: husband and wife registered separately (own MRN) and linked as a couple (CPL number);
  an encounter type marked *Couple visit* (IVF) opens an encounter for both partners, same doctor and token, billed
  once on the female partner. *Treatment Cycles* (IVF, ICSI, IVF + ICSI, FET, IUI): plan and protocol, monitoring
  scans (hormones, endometrium, follicle sizes), trigger, egg retrieval, transfer, pregnancy outcome, A4 summary.
  *Embryology & Cryo*: embryos graded Day 1 / 3 / 5 and ended as transferred, frozen (device, tank, canister,
  position), discarded or arrested; FET thaws the couple's frozen embryos; cryo storage list. *Packages*: a cycle's
  price by stage (start, retrieval, transfer, freezing, thaw), charged on the cycle's IVF bill (IVB) as each step is
  recorded, at the price list of the cycle's payer (price lists have an *IVF packages* tab). *Donors*: anonymous egg / sperm donors (DNR code), screening tests and eligibility, use limit, frozen
  sperm vials (180-day quarantine, released after a negative retest); cycles with donor eggs / sperm; expiry reminders
  (consents with a validity, embryo storage, donor screening, vials due for retest). Service Management → *IVF Lab*: worklist of egg collections due, sperm
  samples to prepare, eggs to inseminate and embryos in culture; lab sheet per cycle for sperm preparation, egg
  collection and transfer in a procedure room, and IVF / ICSI insemination, each with a witness (freezing and thawing
  too); procedure-room bookings with a day schedule and no double-booking. *Consent Forms*: versioned templates; consents prepared, printed,
  recorded as signed (witness, doctor, scan) or withdrawn; each step needs its signed consent.
- **Drug interactions and duplicate therapy** – Master → *Drug Interactions* lists pairs with a severity
  (Minor, Moderate, Major, Contraindicated), the effect and the advice. A side is a generic (also found
  inside combinations) or a drug class (matched as part of the generic's class, e.g. "NSAID"); a starter
  list of common interactions is filled in on first start (rules naming generics not in the Generic Master
  yet are marked and apply once the generic is added). Prescribing compares the medicine with the
  patient's active medications, including home medicines typed as free text (generics named in the
  text): Minor interactions are shown for information; Moderate and above, the same generic again
  (also inside a combination) and a second medicine of the same drug class need a reason. Reasons are
  kept (`prescribing_overrides`) and shown on the medicine in the chart and to the pharmacist.
- **Dashboard** – today's queue, patients in clinic (open encounters) and counts; doctors see
  their own.
- **Security basics** – hashed passwords, CSRF tokens on every form, session timeout (8 h),
  role checks on every route, audit log table of who created/changed what.

## Run it

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\flask --app hms init-db        # asks for the admin password (or set HMS_ADMIN_PASSWORD); never stored in a file
.venv\Scripts\flask --app hms seed-demo      # optional: fictional sample doctors/patients/appointments
.venv\Scripts\flask --app hms run --debug
```

Open http://127.0.0.1:5000, sign in as `admin`, then change the password under **My account**.
Next: add staff (**Personnel → Employees**), their doctor profiles (**Personnel → Doctors**), then their
logins and privileges (**User Management → Users**).

Tests: `.venv\Scripts\python -m pytest -q`

### New client: keep the masters, clear patient and user data

Stop the HIS, then run one command:

```powershell
.venv\Scripts\python -m flask --app hms clear-client-data
```

It shows what stays and what goes, asks for a new `admin` password and for `CLEAR <hospital name>`, makes a checked backup, clears a copy and puts that in place. If anything goes wrong
before that, nothing has changed.

| Kept | Cleared |
|---|---|
| Services, prices, insurer contracts, medicines, items, vendors, codes, templates, consents, order sets, dropdown lists | Patients, visits, results, bills, claims, documents, photos |
| Departments, clinics, wards, beds, stores, theatres, settings, number formats, chart of accounts | Logins, employees, doctors with their fees, HR, payroll |
| | Stock, purchasing, finance entries, bank accounts, equipment, vehicles, audit trail, messages |

- `--dry-run` only shows the table counts. `--keep-staff` keeps logins, doctors and HR: use it to remove the training patients before go-live.
- `--keep-admin` clears everything as above, but the login `admin` keeps its password: for starting again at the same hospital.
- `--to-file master.sqlite` writes a cleared database to a new file and changes nothing here: a template to install at other clients (as `instance/hms.sqlite`). On PostgreSQL this is the
  only way; put the file into a new, empty database with `pg-copy`.
- Numbers start again, the look of each number stays. The new client gets a key of its own (`instance/secret_key`).
- It refuses while the HIS or its worker was used in the last 5 minutes. Sign out, stop both, then run it; start both again afterwards.
- **Undo:** stop the HIS and put back `hms.sqlite`, `uploads` **and** `secret_key` from the backup folder together (delete `hms.sqlite-wal` and `-shm` first).
- **A template file** gives every client the same admin password: change it at each client on the first day.
- **Before handing over:** backups, `instance/logs`, downtime sheets, recovery bundles, `instance/pg_copy` and off-site copies still hold the old data: the command lists the folders; move them away.
  Facilities, NPHIES, e-invoicing, contracts, vendors and prices are still the old hospital's: check them.

## Going to production

### Security and ransomware checklist (from the 21 Dec security audit)

The application side was tested like an attacker would (every page and parameter with SQL / script injection, file
uploads, sessions, cross-site requests): see `handoff.md` section 66. What the hospital must still do:

- **Encrypt the disks** of the main and standby servers (BitLocker): the database and uploads are ordinary files.
- **Run the HIS under its own Windows account** with rights only to the HIS folder; nobody browses or edits files on
  that server. Keep Windows and the HIS updated; antivirus / EDR on; no Remote Desktop open to the internet.
- **Two-step sign-in for administrators** (User Management → security settings, `mfa_policy`) and for remote access.
- **Backups ransomware can't reach:** the standby server *pulls* bundles (the main server can't delete them); send
  off-site copies to S3 with Object Lock (`HMS_BACKUP_S3_LOCK_DAYS`) or keep a weekly offline copy; set
  `HMS_SECRET_KEY` in the environment so bundles don't carry the key. Test a restore every quarter (`dr-restore`).
- **HTTPS only** (`HMS_HTTPS=1`), and never run with `--debug` on a network address.
- **Per-tab sign-in:** a new or duplicated browser tab asks for the password again; closing the browser signs out.
  Switch off the browser's "Continue where you left off" on ward PCs (Chrome / Edge restore session cookies with it).


- Keep the secret key stable (`HMS_SECRET_KEY`, or the generated `instance/secret_key`): the audit trail's hash chain
  is keyed with it, and a new key makes *Verify chain* report every entry. Run `flask --app hms verify-audit` after
  each backup and keep the hash it prints.
- Set `HMS_SECRET_KEY` to a long random value and run behind a real WSGI server
  (`pip install waitress` → `waitress-serve --call hms:create_app`) with HTTPS in front. With HTTPS set
  `HMS_HTTPS=1`; behind a reverse proxy set `HMS_PROXY_COUNT=1` (number of proxies) so the sign-in lockout
  sees each browser's address instead of the proxy's. Don't set it when browsers connect directly.
- Form submissions from another site are refused (browser `Sec-Fetch-Site`, else `Origin` compared with the
  address the browser used). Over plain HTTP on the network browsers send only `Origin`, so a reverse proxy must
  pass the original Host header (nginx `proxy_set_header Host $host;`, IIS ARR "preserve host"); otherwise every
  form is refused. If the HIS is reached under another name, list it: `HMS_TRUSTED_ORIGINS=https://his.hospital.sa`
  (comma-separated). With `HMS_HTTPS=1` the session cookie is named `__Host-hms_session` (users sign in again once).
- Back up nightly and before every upgrade (safe while the app is running):

  ```powershell
  .venv\Scripts\flask --app hms backup-db --to E:\HMS-Backups --keep 14
  ```

  Each run writes `hms-YYYYMMDD-HHMMSS\` with `hms.sqlite`, `uploads\` and `manifest.txt` (integrity check
  result and rows per table), and keeps the newest 14 (`--keep 0` keeps all). Without `--to` it writes to
  `instance\backups\`, which is on the same disk: always copy backups to another machine or offline media,
  on an encrypted volume. Schedule it with Windows Task Scheduler (or cron on Linux).

  **Restore:** stop the service; move `instance\hms.sqlite` (and any `hms.sqlite-wal` / `hms.sqlite-shm`
  next to it) and `instance\uploads\` aside; copy the backup's `hms.sqlite` and `uploads\` into `instance\`;
  start the service and open a patient chart to check. Users sign in again if the secret key changed.
- **Disaster recovery (standby server).** A second server can take over with the last good backup if the main
  server fails or is hit by ransomware. Each *recovery bundle* holds the code (back end and front end, `hms\`), the
  database, uploaded files and the secret key, with a SHA-256 manifest. The data-loss window is the bundle interval
  (SQLite has no live replication).

  1. **Main server: the background worker.** Set `HMS_DR_DIR=D:\HMS-DR` (the bundle folder) and run the worker
     as a service (e.g. with NSSM) or from Task Scheduler at start-up:

     ```powershell
     .venv\Scripts\flask --app hms worker
     ```

     Every hour (User Management → *Scheduled Jobs*: interval, on / off, *Run now*, last results) it writes a
     bundle, copies it to the off-site targets below and writes the downtime sheet. Without a service,
     `flask --app hms worker --once` every 5 minutes from Task Scheduler does the same; `flask --app hms dr-bundle`
     makes one bundle by hand. The pages warn when the worker hasn't been seen for 5 minutes.

     **Off-site copies (NAS, SAN, cloud)**, set as environment variables on the server, never on a web page:
     - NAS / SAN: `HMS_BACKUP_FOLDERS=\\NAS01\hayah-dr;S:\hayah-dr` (`;` between folders; a SAN volume is a
       drive). Each copy is verified, then renamed into place. Turn on read-only snapshots on the NAS: this server
       can write there, so ransomware here could too.
     - S3-compatible object storage (AWS S3, MinIO, Wasabi or a provider's S3 API; which provider and region is
       the hospital's decision under its data-residency rules): `HMS_BACKUP_S3_ENDPOINT`, `HMS_BACKUP_S3_BUCKET`,
       `HMS_BACKUP_S3_REGION`, `HMS_BACKUP_S3_ACCESS_KEY`, `HMS_BACKUP_S3_SECRET_KEY` (optional `_PREFIX`,
       `_SSE`, `_LOCK_MODE` + `_LOCK_DAYS`, `_ADDRESSING`).
       - Use a key that may only **PutObject** (no delete, no list).
       - Turn on versioning and **Object Lock** on the bucket (e.g. `HMS_BACKUP_S3_LOCK_MODE=COMPLIANCE`,
         `HMS_BACKUP_S3_LOCK_DAYS=30`).
       - Let bucket lifecycle rules expire old bundles; the app never deletes cloud copies.
     - A copy that fails is logged, shown in red on *Backup & Recovery* (with the bundles still waiting) and tried
       again on the next run. A bundle not yet copied everywhere is never removed from `D:\HMS-DR`.
     - Bundles are not encrypted on the client: the cloud gets the database and the secret key, protected by
       TLS and the storage's own encryption (`AES256`). Client-side encryption waits for the `cryptography`
       decision.
     - **Restore from the cloud:** download one bundle folder with the provider's tool (`aws s3 cp --recursive
       s3://bucket/hayah/hms-dr-… D:\restore\hms-dr-…`, `mc cp`, `rclone`). Then run `flask --app hms dr-restore
       --bundle D:\restore\hms-dr-… --into D:\HMS-Live`, which verifies it before restoring. A NAS folder can
       also be the standby's `dr-pull --from`.

     Share `D:\HMS-DR` **read-only** with the standby's account. Give the main server no access to the standby.
     The folder keeps the newest 12 bundles (`--keep`); the standby holds the older generations. Each bundle is a
     full copy of the database and uploaded files: size the disk for 12 of them (a full disk stops the HIS too).
     User Management → *Backup & Recovery* shows the newest bundle and warns when it is older than twice
     `HMS_DR_INTERVAL_HOURS` (default 1).
  2. **Standby server, once, while the network is up:** install Python, copy the code (`git clone` or a bundle's
     `app\` folder) to e.g. `D:\HMS-Standby-App`, create `.venv` there and install everything the takeover needs:
     `pip install -r requirements.txt waitress`. During an incident there may be no internet, so nothing is
     downloaded at takeover. When a pull prints *requirements.txt changed*, update this environment the same way.
     If the main server uses `HMS_SECRET_KEY`, set the same value here.
  3. **Standby server, every hour** (Task Scheduler, a few minutes after the bundle):

     ```powershell
     .venv\Scripts\flask --app hms dr-pull --from \\HIS-MAIN\HMS-DR --store E:\HMS-Standby
     ```

     It copies only new bundles and never deletes anything at the source. Each bundle is verified before it is
     accepted: file hashes, no extra files, database integrity and rows, the audit trail with the bundled key, the
     key trusted on the first pull, and that the audit trail continues the previous bundle. A failed bundle goes to
     `rejected\` and the command exits with an error (alert on it). A sharp fall in patients / encounters / bills /
     admissions marks it *suspect*, and so does code that changed without a new git commit (malware editing the
     code on the main server would otherwise be bundled with valid hashes). When the newest good bundle is older
     than twice the interval, the pull reports *STALE* and fails: the main server stopped making bundles (crashed,
     disk full, encrypted). Alert on every failure (Task Scheduler's last result). The store keeps the newest 48
     good bundles plus one a day for 30 days (`--keep`, `--days`): size its disk for about 80 bundles.
     `flask --app hms dr-status --store E:\HMS-Standby` shows what is there.
  4. **Taking over:** disconnect the main server from the network first. Then on the standby:

     ```powershell
     .venv\Scripts\flask --app hms dr-restore --store E:\HMS-Standby --into D:\HMS-Live
     cd D:\HMS-Live
     D:\HMS-Standby-App\.venv\Scripts\waitress-serve --call hms:create_app
     ```

     It restores the newest good bundle; pass `--bundle hms-dr-…` for an older one, e.g. from before an infection.
     `D:\HMS-Live` holds the bundle's own code and an `instance\` folder; started from that folder, the prepared
     environment runs that code (no download). Point users (DNS name or address) at the standby.
     - Every page shows the time of the backup until an administrator dismisses the notice on *Backup &
       Recovery*. Re-enter what was recorded after that time from paper and the downtime sheets.
     - The restored server is now the main server. **Never start the old main server on its old database again:**
       rebuild it from a bundle of the new one. Run `dr-pull` with `--repin` once when the standby starts trusting
       a rebuilt main server.
     - Turn off the standby's scheduled `dr-pull` from the old main server, and schedule `dr-bundle` on the new
       live server (into a folder a new standby pulls from), so it is protected too.
     - Rehearse this on a spare machine at least twice a year; the drill is the only proof it works.

  Bundles are not encrypted (no encryption library yet). Keep both folders on encrypted volumes (BitLocker); they
  hold patient data and the secret key.
- **Moving to PostgreSQL** (for several hospitals or many users at once; the hosting must be decided first). Rehearse all of it with a copy before the real day.

  1. **Server:** PostgreSQL 17 or later, `max_locks_per_transaction = 256`, encrypted connections with a valid certificate. The database, owned by an ordinary user:

     ```sql
     CREATE DATABASE hms OWNER hms_app TEMPLATE template0 ENCODING 'UTF8' LOCALE_PROVIDER builtin BUILTIN_LOCALE 'C.UTF-8';
     ```

     On the HIS server `pip install "psycopg[binary]"`. Passwords belong in `pgpass.conf`, not in the address.
  2. **Look first:** `flask --app hms pg-copy --check` lists data that PostgreSQL would refuse. Correct it in the HIS.
  3. **Backup** with `backup-db`, then **stop the HIS** and copy. `HMS_POSTGRES_LIVE=yes` is the conscious step that allows a database whose name doesn't end in `_test`:

     ```powershell
     $env:HMS_POSTGRES_LIVE = "yes"
     $env:HMS_COPY_DATABASE_URL = "postgresql://hms_app@db.hospital.example/hms"
     .venv\Scripts\flask --app hms pg-copy
     ```

     Every value is compared; when anything differs nothing is kept. The SQLite file stays as it was.
  4. **Start on PostgreSQL:** set `HMS_DATABASE_URL` to the same address (and keep `HMS_POSTGRES_LIVE=yes`, the uploads folder and the secret key), remove
     `HMS_COPY_DATABASE_URL`, start, run `verify-audit` and compare the totals. Never start the HIS on the old SQLite file again.
  5. **Backups go on as before:** `backup-db`, `dr-bundle`, the standby's `dr-pull` and `dr-restore` write and check the same files (`hms.sqlite`) from PostgreSQL. A year of a
     busy hospital took 3.3 minutes on a PC: set the bundle interval accordingly. **Restore:** put the backup's `hms.sqlite` in `instance\`, run `pg-copy` into a new, empty
     database, then step 4. **Way back to SQLite:** use the same file without `HMS_DATABASE_URL`.
  6. **Less than an hour of loss needs a live copy** of the database, set up by the database administrator or the provider: streaming replication to a second server
     (`synchronous_standby_names` for no loss inside one city), archived WAL for recovery to a chosen minute, automatic switch-over (Patroni, or the managed service's). Give the
     HIS both servers: `postgresql://hms_app@db1.example,db2.example/hms`; it always uses the one that accepts saves. Before the standby takes over, make sure the old main server
     can't come back on its own. Drill on one PC: `postgresql-test/scripts/standby_drill.py`.
  7. **Several HIS processes** (one per processor core) behind the reverse proxy may share one database; they need the same secret key and the same uploads folder.
     Set `HMS_DATABASE_POOL` (default 8 per process) below the server's `max_connections`. Run only one `worker` service.
- **Several hospitals in one system** (stage E2; PostgreSQL only): set `HMS_MULTI_FACILITY=yes`, then User Management → *Facilities*. Before the second facility: confirm invoicing units and
  branches with ZATCA and the provider identity with CHI, choose the short codes (they start the new facility's document numbers), and decide who may change the shared masters.
  Tick for each login where it may work; its privileges are given at each facility. A new facility starts without privileges, beds, stores and e-invoicing settings. Backups hold all facilities; restore
  them with `pg-copy`, never as a SQLite HIS. The database user must not be a superuser or have `BYPASSRLS`: the HIS refuses to start with it.
- Patient data is sensitive health information: follow your local rules
  (e.g. India DPDP Act / ABDM, HIPAA, GDPR) for access, retention and hosting.

## Project layout

```
hms/
  __init__.py      app factory, CSRF, template helpers
  dbapi.py         the database adapter (the only file that imports sqlite3)
  db.py            connection per request, migrations, init-db / seed-demo / backup-db commands, audit log
  schema.sql       tables + indexes (unique slot index blocks double-booking)
  auth.py          login, logout, change password
  modules.py       modules, side menus, privileges and access checks
  dashboard.py     home page
  patients.py      registration, search, profile
  doctors.py       doctor profiles and OPD schedules
  appointments.py  booking, slots, status flow
  encounters.py    visits: check-in / walk-in, token, consultation notes, close, cancel, slip
  billing.py       consultation bills, New invoice for ordered services, payments, discount, refund, print
  orders.py        EMR service ordering, requisition print
  drugs.py         Generic Master, Recommended Dose, Item Master; prescribing picker
  pharmacy.py      Pharmacy → Outpatient / Inpatient Panels: store choice, dispensing, pharmacy invoices
  inventory.py     Purchase & Inventory engine: stores, taxes, stock batches, ledger, FEFO issue
  inv_master.py    Master → Stores & Taxes
  purchase.py      purchase requests, RFQ / quotation comparison, purchase orders; item picker API
  receiving.py     goods receipt (GRN) and purchase returns
  payables.py      supplier invoices and payments
  stock.py         stock levels, expiry, movements, transfers, adjustments
  vendors.py       vendor master, contracts, price agreements, evaluation
  diagnostics.py   Service Management engine: billed-order worklists, results, multilevel authorisation, files
  lab.py           Laboratory: collection, dispatch, acceptance, result entry, authorisation; FO Lab Reports
  imaging.py       Radiology and Cardiology worklists, reporting (manual / PACS), authorisation, print
  diag_master.py   Master → Diagnostics Setup: lab test parameters, rooms, workflow & PACS settings
  emr.py           EMR patient list, call token, chart: notes, medications, clinical reports
  allergies.py     Patient allergies and the allergy check on prescribing / dispensing
  ipd/             Inpatients: __init__ (bed charges, census, shared helpers), setup (Bed Master),
                   emr (admission requests, IP lists), adt_views (ADT), billing (IP billing)
  interactions.py  Master → Drug Interactions; interaction and duplicate therapy check on prescribing
  encounter_types.py Master → Encounter Types; doctor fees per type
  price_lists.py   Master → Price Lists: prices per payer, the price rule
  consignment.py   vendor-owned stock: use per vendor, invoicing
  critical.py      critical lab result alerts, acknowledgement, escalation
  lab_rejections.py Laboratory → Rejection Statistics
  barcode.py       Code 128 barcodes (SVG) for labels and wristbands
  dr.py            disaster recovery: recovery bundles, standby pull / verify / restore, Backup & Recovery page
  offsite.py       off-site copies of bundles: NAS / SAN folders, S3-compatible storage (SigV4)
  jobs.py          background job worker (`flask worker`), Scheduled Jobs page
  hl7.py           HL7 v2 outbox to the integration engine (ADT, ORM over MLLP), Interfaces (HL7) page
  nursing_shift.py Nursing: patient assignment, my patients, shift notes, handover
  mar.py           Nursing → Medication Chart (MAR), Master → Dose Times
  intake_output.py Nursing → Intake / Output
  verbal_orders.py verbal orders by nurses, verified by the doctor
  indents.py       Nursing → Patient Indent (station sub-store issues, replacement request)
  obstetrics.py    Obstetrics → Antenatal Care (pregnancy episodes, ANC visits, risk, test schedule / ordering, record print)
  ivf.py           IVF couples and couple visits
  ivf_cycles.py    IVF treatment cycles, embryology and cryo storage
  ivf_billing.py   IVF packages and cycle billing
  ivf_donors.py    IVF egg / sperm donors, screening, vials
  ivf_consents.py  IVF consent forms and signed consents
  dental.py        dental chart (odontogram), Master → Dental Setup
  dental_lab.py    dental lab orders and the Dental Lab workflow
  ivf_lab.py       Service Management → IVF Lab: sperm, egg collection, insemination, transfer (witnessed)
  errors.py        rule errors, JSON errors for scripts, error pages
  nursing.py       triage & vitals: worklist, recording by category, flags and display
  assessments.py   Nursing → Vital Templates: scored assessments, results
  vitals_master.py Master → Vitals, Vital Category and Vital Templates
  form_templates.py Master → Templates: template set-up, heading designer, limits, rich-text sanitiser
  clinical_notes.py notes written from templates (EMR Notes tab, Nursing → Nurses Notes), verify, copy
  employees.py     staff records (/employees)
  users.py         HIS logins and privileges (/users)
  master.py        departments and clinics
  recycle.py       soft delete and Master → Deleted Records (restore)
  settings.py      registration field rules and dropdown lists
  ot.py, ot_tariff.py, ot_pac.py, ot_schedule.py, ot_case.py, ot_billing.py  Operation Theatre workflow, tariff & billing
  insurance.py     pre-authorisation, claims, remittance reconciliation and payer ageing
  nphies.py, nphies_fhir.py  NPHIES setup, payer mapping, FHIR R4 bundle builders, validator and message log
  reports.py       Reports & BI (executive summary, occupancy, ER wait times, revenue, IVF outcomes)
  identity.py      Saudi ID / Iqama validation, practitioner licences
  security.py      HMAC-chained audit trail, record-view logging, idle timeout, TOTP MFA
  codesets.py      SBS / SFDA / LOINC code catalogues
  einvoice.py      ZATCA e-invoice XML, hash chain, QR TLV and credit notes
  ews.py           NEWS2 early warning scores, sepsis screen and escalation alerts
  order_sets.py    Master → Order Sets and EMR apply workflow
  incidents.py     incident reporting, RCA and corrective/preventive actions
  infection.py     isolation precautions, terminal clean and HAI log
  kpis.py          accreditation quality KPIs
  i18n.py          EN/AR translation layer, RTL helpers, Western digit normalisation
  privacy.py       PDPL privacy notice, patient consents and data export
  retention.py     PDPL data retention rules, dry-run and anonymisation
  downtime.py      Downtime View and standalone HTML snapshot export
  clinical_master.py Master → Chief Complaints and ICD-10 Codes (incl. CSV import)
  services.py      Service Master (categories, sub-categories, department mapping)
  merge.py         merge duplicate patient records into the kept MRN
  blood_bank/      Blood Bank: __init__ (thresholds, blocks, seed), masters (ISBT products, questionnaires, bags),
                   donors (registration, public/manual e-questionnaire, verification, blocking, physical exam),
                   collection (ISBT 128 DIN, bag use, units in quarantine, bag labels), processing (separation,
                   grouping, TTI results, reactive decision, release, manual release), units (blood stock),
                   lab_tests (Laboratory → Donor Tests: receive, enter, authorise), requests (blood requests,
                   patient samples, compatibility, reservation, cross-match), patient_lab (Laboratory → Cross-match),
                   issue (issue, emergency issue, slip, return, charging, reactions), transfusion (Nursing bedside)
  cssd/            CSSD: __init__ (constants, seeds, events), masters (sets, versions, machines, packaging,
                   locations, bins, checklists), process (receive, wash, inspect, pack, load, release, store,
                   put-away, reservations, issue, return unused), qc (Bowie-Dick gate, machine QC, repairs),
                   requests (department set requests, allocation, acknowledgement), loaners (vendor loaner sets,
                   OT implant register), quality (non-conformances, positive-BI recalls, notices), dashboard
                   (dashboard KPIs, MIS report/CSV, par levels)
  templates/, static/style.css, static/logo.png, static/logo-mark.png
tests/test_app.py
```

## What comes next

The plan is in `IMPLEMENTATION_PLAN.md` → *Future development plan* (and the full Saudi-aligned enterprise target catalogue is in `vision.md`). In short:

- **Saudi readiness:** ZATCA signing and Fatoora connection (49), live CHI sandbox tests for NPHIES (51), and Yaqeen, SCFHS, Wasfaty, SeHE and Sehhaty once agreements exist.
- **Decisions for the hospital:** VAT-inclusive or VAT-exclusive prices, ZATCA and CHI onboarding, licensed code lists, retention periods (56b), hosting in the Kingdom.
- **Built 20–21 Dec:** maternity and NICU, ICU, mortuary, oncology, rehabilitation, medical records, clinical pharmacy, histopathology and microbiology, payer contracts and patient share, the finance front end, the general ledger (GL1–GL4), HR & payroll (HR1–HR6), laboratory quality control, dietary & nutrition, dialysis (EMR order, recurring booking, session visit and sectioned Dialysis bill with insurer block approvals), Ambulance & Fleet AMB-1 (vehicle register, shift readiness checks and printable check sheets), and the security work (request hardening, the security audit fixes, per-tab sign-in) – see `vision.md` for the status of every module.
- **Built 23 Dec (Claude Code):** remote patient monitoring (enrolment with consent, per-patient limits, alert queue with follow-up booking, EMR panel, overdue badge) and home-care routing (route planner and sheet, check-out, visit bag, home medication reconciliation). **Biomedical, IT & Assets** (BIT-1 … BIT-7): asset register with acceptance and tags, warranty / AMC / CMC contracts, PM / calibration / electrical-safety work orders, a service desk where any staff member raises Biomedical or IT tickets (SLA, patient-safety quarantine), software licence register, SFDA recalls, condemnation and data-wiped disposal, depreciation, KPI reports.
- **Built 22 Dec (OpenCode):** ambulance & fleet AMB-2 to AMB-7, home healthcare (HHC-1 to HHC-3) and telemedicine (TM-1, TM-2), split ZATCA invoices with partial credit notes, payment links, the Fatoora payload log, the Nafath request record, SFDA RSD events, sign-in recovery codes, payer prices for consultations / beds, OT operation-note print and specimens, SNOMED / LOINC / DRG fields.
- **Modules still to build:** the rest of home care (routing, e-prescription) and telemedicine (TM-3), biomedical / assets, patient portal, SMS / WhatsApp reminders; LIS / PACS interfaces once a vendor is chosen.
