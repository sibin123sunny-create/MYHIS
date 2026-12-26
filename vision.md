# Ḥayāh – Enterprise HIS Vision (Multi-Facility, Saudi-Aligned)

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

## Vision

**One patient, one record, one hospital group.** Ḥayāh runs every hospital, clinic and shared service of a Saudi
healthcare group on a single system. A patient registered at one facility is known at all of them, clinicians see the whole
history, and each facility keeps its own beds, stock, licences and accounts.

The benchmark is the breadth of Epic and Oracle Health (Cerner), built around Saudi rules from the start: **MOH**, **CBAHI**,
**NHIC**, **CHI / NPHIES**, **ZATCA**, **SFDA**, **SDAIA (PDPL)**, **NCA**, **MHRSD** and **HIMSS EMRAM**.

This document says where the product is going. How each part is built belongs in `IMPLEMENTATION_PLAN.md`.

| Part | Content |
|---|---|
| [1](#1-direction) | Direction: the operating model and its consequences |
| [2](#2-where-we-are-23-dec-2026) | Where we are and how progress is measured |
| [3](#3-enterprise-foundation) | Enterprise foundation: what makes it multi-facility |
| [4](#4-enterprise-capabilities) | Capabilities that span all modules |
| [5](#5-service-targets) | Service targets |
| [6](#6-roadmap) | Roadmap with exit criteria |
| [7](#7-module-catalogue) | Module catalogue: 36 modules |
| [8](#8-saudi-requirements-to-confirm) | Saudi requirements to confirm |

---

## 1. Direction

**Decision (23 Dec 2026): one shared system with many facilities.** All facilities of one hospital group use the same
application and the same database, and every facility-owned record carries its facility.

- **Assumption:** the facilities belong to one group. Selling to unrelated hospitals (multi-tenant) is a different product: each
  customer would have its own separate installation.
- **Not chosen:** one installation per hospital joined by an exchange hub. It keeps sites independent, but gives record
  exchange instead of one chart.

| Consequence | What the vision requires |
|---|---|
| Many sites write at the same time | PostgreSQL replaces SQLite |
| Sites depend on the network | Two independent links per site, and downtime access at each facility |
| Staff could see every site's patients | Access limited by facility, with a reason and audit for cross-facility access |
| Sites differ | Group standard first, with approved local overrides |

This replaced two earlier positions, now updated to match: `ARCHITECTURE.md` §14.3 (was one installation per hospital first) and
phase 57d in `IMPLEMENTATION_PLAN.md` (PostgreSQL was deferred).

**Principles**

1. A clinical fact is recorded once and is visible wherever the patient is treated.
2. Every facility-owned record names its facility; every shared record names its owner.
3. Safety checks are rule-based and explainable. AI only drafts, and a clinician signs.
4. Care continues when a link, a site or a national platform is down.
5. The system stays one application with clear modules. Components are added only for a measured need.
6. New departmental modules wait until the enterprise foundation is in place.

---

## 2. Where we are (23 Dec 2026)

Ḥayāh covers most departments of **one** hospital. Since 25 Dec 2026 the foundation for several facilities is built and tested on PostgreSQL (stage E2): facilities and legal
entities, privileges and numbers per facility, one patient record for the group, and own NPHIES, e-invoice and blood bank identities. It is switched off until the group has hosting and has
agreed the rules. Single sign-on is still missing, and no module counts as multi-site ready before its screens were tried at two sites (E3).

The former single figure (86 %) counted listed screens only. It says nothing about live connections, multi-site use or
proof in daily work, so four measures replace it:

| Measure | Meaning | Today |
|---|---|---|
| **Screens built** | Share of the module's listed screens that exist | ≈ 86 % (average of 36 modules) |
| **Live-integrated** | Outside connections working in production | Not started for national platforms; NPHIES runs against a simulator |
| **Multi-site ready** | Facility-aware data, access, numbering and reports | 0 of 36 modules |
| **Proven in use** | Accepted by users and measured in a live hospital | Not assessed |

| Catalogue section | Modules | Screens built | Multi-site ready |
|---|---|---|---|
| 7.1 Core Patient & Clinical Operations | 5 | ≈ 89% | 0 of 5 |
| 7.2 Critical Care & Specialty Clinical Modules | 9 | ≈ 87% | 0 of 9 |
| 7.3 Diagnostics, Pharmacy & Clinical Support | 9 | ≈ 86% | 0 of 9 |
| 7.4 Revenue Cycle, Supply Chain & Enterprise ERP | 8 | ≈ 87% | 0 of 8 |
| 7.5 Governance, Patient Engagement & Platform Core | 5 | ≈ 83% | 0 of 5 |

The percentages are estimates by the project, not an audit.

---

## 3. Enterprise foundation

This layer comes before any new departmental module.

### 3.1 Organisation structure

**Group → legal entity → facility → building / department / clinic / store.** A facility is a hospital, medical centre,
laboratory, pharmacy, warehouse or home-care base. Each has its own licences, identifiers, address, calendar, working hours,
logo and print headers. A legal entity owns the VAT number and the accounting books.

### 3.2 Who owns which data

| Ownership | Examples | Rule |
|---|---|---|
| **Shared by the group** | Patient identity, allergies, problems, code sets, formulary, employees, vendors | One record, changed under group governance |
| **Owned by a facility** | Encounters, admissions, beds, orders, bills, stock, shifts, incidents, equipment | Always carries the facility; visible elsewhere by rule |
| **Group default, local override** | Prices, order sets, templates, alert limits, schedules, settings | The local value wins only where the group allows it |

### 3.3 Enterprise patient index

- One enterprise identity per person, with existing facility MRNs kept as linked identifiers.
- Matching on National ID / Iqama, name in Arabic and English, date of birth and mobile number.
- Possible duplicates go to a review queue; merges are controlled, logged and reversible.
- Newborn, unknown and restricted patients follow the same rules at every facility.

### 3.4 Access across facilities

- Roles are granted **per facility**; a person can hold different roles at different sites.
- The care team sees the full chart. Others give a reason (break-the-glass), and the access is audited.
- Clinical privileges are per practitioner **and** facility, and checked when ordering or operating.
- Group roles (quality, finance, coding, privacy) see only the data their work needs.

### 3.5 Patient flow between facilities

- Command centre: beds, ER load, theatres, ICU capacity, transfers and ambulances in one view.
- Scheduling and waitlists across facilities, with referral from clinic to hospital and back.
- A transfer is one journey: request, acceptance, transport, arrival, and a chart that is already there.

### 3.6 Shared services

Hub laboratory, central radiology reading, central pharmacy and compounding, central CSSD, central kitchen and laundry,
central warehouse, contact centre, coding and claims office. Each hub has a worklist by source facility, transport tracking,
turnaround targets and an internal charge.

### 3.7 Group finance

Books per legal entity, facility and cost-centre reporting, inter-company entries with eliminations, consolidated statements,
group contracts with payers and suppliers, and service-line profitability.

### 3.8 Master data governance

Owner, approval, version and effective date for every shared master, with a test before release, a record of local overrides
and a yearly review.

---

## 4. Enterprise capabilities

These span all modules. The Epic and Oracle Health names show comparable product areas, not a claim of equal function.

| Capability | Epic / Oracle Health | Today | Target |
|---|---|---|---|
| **Clinician inbox** | In Basket / Message Center | Separate badges and pages | One inbox: results, co-signs, verbal orders, referrals, queries; delegation and escalation |
| **Decision support** | BestPractice Advisories / Discern | Allergy, interaction, NEWS2 and other rules in code | Configurable rules, renal and dose-range checks, override tracking and removal of noisy alerts |
| **Care pathways** | Care plans / PowerPlans | Order sets and note templates | Structured care plans, pathways by diagnosis, variance tracking |
| **Population health** | Healthy Planet / HealtheIntent | None | Registries (diabetes, hypertension, CKD, cancer, pregnancy), risk levels, care gaps, recall, care managers |
| **Interoperability** | Interconnect, FHIR, SMART apps / Oracle FHIR APIs | Outbound HL7 v2, NPHIES FHIR client | FHIR R4 API, inbound HL7 from analysers, DICOM worklist, SMART apps, message monitoring |
| **Device integration** | Device integration / CareAware | Keyed ICU monitor feed | Monitors, ventilators, pumps, ECG and anaesthesia machines, validated by staff |
| **Analytics** | Caboodle, Cogito / HealtheEDW | Dashboards and report builder | Warehouse separate from live care, group and site benchmarks, 12-month trends |
| **Revenue cycle** | Resolute / Oracle revenue cycle | Contracts, claims, denials | Rule-based claim scrubbing, DRG grouping, batch submission, central office, underpayment detection |
| **Patient engagement** | MyChart / patient portal | Bilingual web portal | One account for the group, messaging, online payment, pre-visit forms |
| **Staff mobility** | Haiku, Rover / mobile apps | Mobile pages for nurses and doctors | Secure apps with barcode scanning and alerts |
| **AI assistance** | Ambient notes, summaries | None | Draft notes, chart summaries and coding suggestions; off by default, clinician signs, hosted under Saudi data rules, audited |
| **Research** | Research modules | None | Consent-based cohorts and de-identified extracts with ethics approval |
| **Implementation tools** | Foundation System | Setup screens | Standard facility template, data migration tools, training environment, go-live checklist |

---

## 5. Service targets

Proposed targets, to be agreed with the group and tested before the first multi-site go-live.

| Area | Target |
|---|---|
| Availability | 99.95 % a month for clinical functions, excluding agreed maintenance |
| Data loss (RPO) | 1 minute or less |
| Recovery (RTO) | 15 minutes or less, with a second data centre in the Kingdom |
| Response | 95 % of common screens within 2 seconds at peak load |
| Capacity | Load-tested at twice the measured peak of concurrent users |
| Downtime | Read-only patient summary at every ward, no more than 15 minutes old; paper downtime forms; controlled back-entry after recovery; tested every quarter |
| Releases | Tested on a copy first, reversible, with no planned interruption of clinical care |
| Security | Single sign-on, two-step sign-in, central security monitoring, yearly penetration test |
| Encryption | In transit and at rest, with managed keys |
| Languages | Arabic and English on every staff and patient screen |
| Audit | Every change, and every view of a patient record, traceable to a person, facility and reason |

---

## 6. Roadmap

A stage starts when the exit criteria of the stage before it are met. Durations are set in the plan.

| Stage | Scope | Exit criteria |
|---|---|---|
| **E0 – Decide** | Legal entities, facilities, hosting, data ownership, first two sites | Signed operating model; Part 8 questions sent to the regulators |
| **E1 – Platform** | PostgreSQL, automatic switch-over, second data centre, encryption with managed keys, central security monitoring, load test | Full test suite passes on PostgreSQL; migrated data reconciles; recovery targets met in a drill |
| **E2 – Foundation** | Organisation structure, patient index, facility access, single sign-on, number series and settings per facility, downtime access per facility | No user can read or change another facility's data outside the rules, proven by tests; downtime drill passed |
| **E3 – Core pilot** | Front office, EMR, nursing, ER, ADT, pharmacy, laboratory, radiology and billing at two facilities; data migration, duplicate-patient clean-up, training, go-live checklist | Service targets met; migrated data reconciled; one patient treated at both sites with one chart; transfer completed; each site bills under its own identity (through live ZATCA / NPHIES, or an agreed interim process) |
| **E4 – Shared services** | Inbound analyser HL7, DICOM worklist and viewer, hubs, command centre, central scheduling, group purchasing, group finance | Consolidated month-end close; hub turnaround measured |
| **E5 – Remaining modules** | Facility support in the other modules; close the gaps listed in the catalogue | 36 of 36 modules multi-site ready |
| **E6 – Intelligence** | Inbox, rules engine, pathways, warehouse, population health, FHIR apps, AI drafts | Measured benefit for each capability |

**In parallel from E0**, because outside parties control the timing: ZATCA Fatoora (phase 49), live CHI / NPHIES, Nafath and
Yaqeen, Wasfaty, SFDA RSD, SeHE, Raqeem, HESN, Qiwa / Mudad / GOSI, and laboratory / PACS vendors.

**Why the order matters:** the database move grows with every module. The plan counted about 2,200 database calls on 15 December;
a rough count on 23 December found about 5,270.

**Patient-safety gaps don't wait for E5.** Renal and dose-range alerts, PEWS, structured Braden / VTE screens and laboratory
delta checks may be built at any stage.

---

## 7. Module catalogue

Each module lists what is built, what is missing, what depends on others and what multi-facility use requires. *Screens* and
*Flows* describe the full target.

## 7.1 Core Patient & Clinical Operations

### Module – Front Office & Patient Access

* **Status (23 Dec 2026):** screens ~97% · multi-site: not started
* **Built:** registration, appointments and queue, encounters, billing desk, weekday sessions, leave blocks, waitlist, family links, restricted records with break-the-glass, referral appointments, no-show rules, self check-in kiosk.
* **Still to build:** none of the listed screens; online booking is in the patient portal.
* **Waiting on outside parties:** SMS / WhatsApp gateway, Yaqeen, Nafath, ZATCA stamping.
* **Multi-facility target:** one patient search across facilities; book at any facility from any desk; central contact centre; facility on every visit, token and queue.
* **Screens:** Dashboard; Patient Registration (MRN, duplicate check, National ID / Iqama / Passport, insurance, photo, documents); Appointment Scheduling & Queue Management (token display, SMS/WhatsApp reminders); Merge Records; Encounter / Visit Registration; OP Billing & Cashier; Lab/Radiology Report Printing.
* **Flows:** Appointment / Walk-in → ID & eligibility check → Registration (MRN) → Encounter + Token → Consultation Bill → Post-doctor (*Doctor completed*) → Bill services / Print Rx / Book follow-up / Admit.
* **Saudi Alignment:** Two-identifier verification (**CBAHI ESR PC.26**); **Yaqeen** / **Nafath** identity verification; **ZATCA Phase 2** Simplified (B2C) vs. Standard (B2B) invoicing and Saudi vs. non-Saudi VAT rules.

### Module – Nursing & Ward Management

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** vitals with NEWS2, scored templates, MAR with barcode check, intake / output, assignment, shift handover, verbal orders, indents, transfusion check, downtime sheet.
* **Still to build:** PEWS, structured care plans, dedicated Braden and VTE screens (templates today).
* **Multi-facility target:** float nurses with time-limited access to another facility; group assessment templates; handover that travels with a transferred patient.
* **Screens:** Vitals & Early Warning Score (NEWS2 / PEWS); Nurse Intake (allergies, social/personal history); Scored Assessments (Morse fall, Braden pressure ulcer, VTE/DVT, pain); Nursing Care Plans & Notes; My Patients, Assignment & Shift Handover (SBAR); Medication Administration Record (MAR) with barcode scanning (BCMA); Intake / Output; Blood Transfusion bedside check; Verbal Orders; Ward Indents; Pre-op Checklist; Downtime View.
* **Flows:** OPD: Call token → vitals → allergies → history → doctor. IPD: Bed arrival → admission orders → vitals / MAR / I&O → care plan → SBAR shift handover.
* **Saudi Alignment:** **CBAHI ESR** (VTE screening, High-Alert independent double-check, LASA alerts); **HIMSS EMRAM Stage 6–7** closed-loop BCMA & blood administration.

### Module – EMR (Doctor Workbench)

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** longitudinal chart, consultation, orders and order sets, allergy / interaction / duplicate checks, critical results, discharge summary, referrals.
* **Still to build:** sick leave and medical reports, renal and dose-range alerts, single task inbox.
* **Waiting on outside parties:** SeHE, Sehhaty, MOH e-sick leave.
* **Multi-facility target:** one chart showing care from every facility with its source; group order sets with local additions; e-consults between sites.
* **Screens:** Worklist & Queue; Longitudinal Patient Chart (problems, allergies, vitals, visits, reports); Consultation (chief complaints, HPI, ROS, exam, specialty templates); CPOE & Order Sets; Clinical Decision Support (drug-drug, drug-allergy, duplicate therapy, renal/dose alerts); Admission / Surgery / Blood / Referral Requests; Verbal Order Verification; Critical Results; Discharge Summary; Sick Leave & Medical Reports.
* **Flows:** Call patient → review history/vitals → document notes → code diagnosis → place orders & Rx → follow-up or admission → complete EMR.
* **Saudi Alignment:** **ICD-10-AM** & **ACHI / SBS V3.0** (**NHIC / CHI**); **Sehhaty** / **SeHE** HIE indicators; **MOH** e-sick leave (SeHa platform); privilege-linked ordering (**CBAHI MS.7**).

### Module – Emergency (ER)

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** tracking board, quick and unknown registration, triage, bays, trauma / MLC flags, Code Blue log, disposition, ambulance handover.
* **Still to build:** MLC police notification.
* **Waiting on outside parties:** national notification platform.
* **Multi-facility target:** live ER load and capacity of every facility; transfer to another facility with acceptance and shared chart.
* **Screens:** ER Tracking Board (triage acuity, wait times, bays); Quick / Unknown Patient Registration & Later Identification; 5-Level Triage (CTAS); Trauma & Medico-Legal (MLC) Flags; Code Blue / Resuscitation Log; Observation Bay; Disposition (discharge, admit, transfer, LAMA, absconded, deceased).
* **Flows:** Arrival → Quick Reg → CTAS Triage → Resuscitation / Doctor → Diagnostics / Meds → Disposition or Admission (ER charges roll into IP account).
* **Saudi Alignment:** **CHI SBS V3.0** emergency encounter coding; **MOH** trauma/MLC police notification; **CBAHI** triage & resuscitation documentation.

### Module – ADT (Admission, Discharge, Transfer) & Day Care

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** requests, bed board, admission, transfers and holds, census, clearance, wristband, day-care admission type.
* **Still to build:** dedicated day-care / short-stay workflow.
* **Multi-facility target:** group bed board; transfer between facilities as one linked journey (discharge there, admission here); group census.
* **Screens:** ADT Dashboard; Admission Requests; Bed Board (real-time status, isolation tags, gender/class rules); Inpatient Admission (wristband, admission slip, consent); Transfers (permanent, temporary, bed hold); Day Care / Short-Stay Unit; Discharge Clearance & Daily Census.
* **Flows:** Admission request → Bed allocation → Arrival → Transfers/Stay → Discharge advised → Summary verified → Final bill & clearance → Discharge → Bed to Housekeeping.
* **Saudi Alignment:** **CBAHI** isolation bed tagging & 2-identifier barcode wristbands; **HIMSS** real-time bed/census tracking.

## 7.2 Critical Care & Specialty Clinical Modules

### Module – Operation Theatre (OT) & Anaesthesia

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** requests and estimates, PAC, consents, scheduling with theatre / surgeon clashes, WHO checklist, anaesthesia record, implants, charges, reports.
* **Still to build:** equipment clash checks.
* **Multi-facility target:** surgeon clashes checked across facilities; group theatre utilisation; preference cards per surgeon and site.
* **Screens:** Surgery Requests & Cost Estimates; Pre-Anaesthesia Checkup (PAC – ASA grade, airway, consents); OT Scheduling (room, surgeon, anaesthetist, equipment clash checks); Theatre Case Record (WHO Surgical Safety Checklist, site marking, Time-Out); **Anaesthesia Record** (intra-op vitals/gas/drug charting, ventilator parameters, fluids, Aldrete recovery score); Operation Notes; Implant & Sterile Pack Tracking; OT Charges & Reports.
* **Flows:** Surgery request → PAC & consents → Schedule → Ward pre-op checklist → Time-Out → Anaesthesia & Surgery → PACU Recovery → Transfer to ward/ICU → Charge capture.
* **Saudi Alignment:** **CBAHI ESR** (WHO checklist, site marking, anaesthesia credentialing); **SFDA** implant UDI/lot/serial traceability.

### Module – Critical Care (ICU / CCU / PICU)

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** flowsheet, APACHE II, SOFA, bundles, sedation holds, infusion rate register, CCU and PICU charting, keyed monitor feed.
* **Still to build:** direct HL7 / vendor device drivers, automatic pump data.
* **Waiting on outside parties:** monitor, ventilator and pump vendors.
* **Multi-facility target:** tele-ICU view of all units; group ICU bed finder; benchmarked bundle compliance.
* **Screens:** ICU Flowsheet (high-frequency vitals, haemodynamics, ventilator settings, arterial blood gases); Infusion & Titration Calculator; Scoring Systems (APACHE II, SOFA, GCS, RASS); Central Line / Foley / Ventilator Bundle Checklists (CLABSI, CAUTI, VAP); Medical Device Integration (monitors, vents, pumps).
* **Flows:** Admission/Transfer → Device hookup → Hourly flowsheet & titration → Daily ICU rounds & bundle compliance → Step-down transfer.
* **Saudi Alignment:** **CBAHI IPC** device-associated infection bundles; **HIMSS EMRAM** automated medical device data integration.

### Module – Maternity (OB-GYN) & NICU

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** antenatal care and risk, partograph, delivery, newborn record, pregnancy loss and MTP, postnatal care, rooming-in, newborn referral, NICU flowsheet, growth and screening.
* **Still to build:** CTG link, expressed breast milk barcode tracking.
* **Waiting on outside parties:** MOH Raqeem birth notification.
* **Multi-facility target:** high-risk referral to the group's tertiary unit; in-utero and neonatal transfer; mother–baby link kept across facilities.
* **Screens:** Antenatal Clinic (ANC) & High-Risk Pregnancy; Labour & Delivery (Partograph, CTG link, delivery summary, Apgar); Postnatal Care; Newborn Registration (auto-linked to mother MRN); **NICU** (incubator/vent flowsheet, growth charts, bilirubin/phototherapy, expressed breast milk – EBM barcode tracking).
* **Flows:** ANC → Labour admission → Partograph → Delivery → Newborn MRN & wristband → Postnatal / NICU → Birth notification & discharge.
* **Saudi Alignment:** **MOH Raqeem** electronic birth notification; **HIMSS EMRAM** closed-loop breast milk barcode verification; **CBAHI** maternal/newborn safety.

### Module – IVF & Fertility Management

* **Status (23 Dec 2026):** screens ~95% · multi-site: not started
* **Built:** couples, cycles, monitoring, embryology, cryo storage, consents, packages, witnessing, quarantine.
* **Still to build:** remaining gap not itemised; review against the screens below.
* **Multi-facility target:** monitoring at a satellite clinic with laboratory work at the hub; storage location includes the facility.
* **Screens:** Couples Registry; Treatment Cycles (IVF, ICSI, FET, IUI); Follicular & Stimulation Monitoring; Egg Retrieval & Andrology; Embryology Lab & Cryo-Storage Tank Mapping; Consent Forms; Stage-Wise Packages.
* **Flows:** Couple → Cycle → Stimulation → Retrieval → Insemination/Culture → Transfer/Freezing → Outcome (mandatory dual-witness at every lab step).
* **Saudi Alignment:** **MOH** Saudi Fertilization & Embryology Law (married-couple ID verification, donor-workflow disable toggle for KSA, dual-witness audit).

### Module – Oncology & Chemotherapy

* **Status (23 Dec 2026):** screens ~75% · multi-site: not started
* **Built:** staging, regimen library, cycle ordering, double verification, bedside administration, toxicity, RECIST, radiotherapy, tumour boards, survival follow-up.
* **Still to build:** chemotherapy chair scheduling, extravasation management record.
* **Waiting on outside parties:** Saudi Cancer Registry submission.
* **Multi-facility target:** group tumour board with members from several sites; shared regimens; infusion at a local site on the hub's plan.
* **Screens:** Tumour Board & Cancer Staging (TNM); Regimen & Protocol Builder (BSA/AUC dose calculation); Chemotherapy Day-Care Scheduling; Compounding / IV Admixture Pharmacy Queue; Toxicity & Extravasation Tracking; Radiation Therapy Coordination.
* **Flows:** Staging → Tumour board → Protocol order → Pharmacist/Nurse double-verification → IV admixture → Day-care infusion → Toxicity follow-up.
* **Saudi Alignment:** **MOH** Saudi Cancer Registry reporting; **CBAHI** cytotoxic high-alert double-checks & safe handling.

### Module – Dialysis (Nephrology)

* **Status (23 Dec 2026):** screens ~95% · multi-site: not started
* **Built:** orders, chairs with serology isolation, flowsheet, Kt/V, session billing and approvals, water quality, monthly KDIGO dashboard, peritoneal dialysis diary.
* **Still to build:** nephrology clinic follow-up.
* **Multi-facility target:** a guest session at another facility using the same prescription and serology; group chair capacity.
* **Screens:** Haemodialysis Chair Scheduling; Pre/Intra/Post-Dialysis Flowsheet (dry weight, ultrafiltration, BP, access site); Dialyser & Consumable Tracking; Vascular Access History; Monthly Lab Trending (Kt/V).
* **Flows:** Schedule → Pre-dialysis weight/access check → Machine setup → Hourly intra-dialysis monitoring → Post-dialysis check & billing.
* **Saudi Alignment:** **CBAHI** infection control (serology isolation chairs for Hep B/C) & water quality QC logs.

### Module – Rehabilitation & Physiotherapy

* **Status (23 Dec 2026):** screens ~75% · multi-site: not started
* **Built:** referrals, approved sessions, assessments, goals, sessions, appointments, discharge summary.
* **Still to build:** home exercise programme print, outcome dashboards.
* **Multi-facility target:** continue a plan and its approved sessions at another facility.
* **Screens:** Rehab Referral & Initial Evaluation; Goal-Oriented Treatment Plans; Session Scheduling & Attendance; Modality & Exercise Documentation (PT, OT, Speech); Functional Independence Measures (FIM).
* **Flows:** Referral → Assessment → Plan & NPHIES pre-auth → Multi-session treatment → Progress review → Discharge.
* **Saudi Alignment:** **CHI / NPHIES** session-based pre-authorisation & medical necessity tracking.

### Module – Dental

* **Status (23 Dec 2026):** screens ~95% · multi-site: not started
* **Built:** odontogram, periodontal chart, treatment plans, dental laboratory, images.
* **Still to build:** remaining gap not itemised; review against the screens below.
* **Multi-facility target:** one group dental laboratory serving several clinics.
* **Screens:** Interactive Odontogram (adult/paediatric); Periodontal Charting; Multi-Visit Treatment Plans & Cost Estimates; Dental Lab Prescriptions & Case Tracking; Dental X-ray / Intraoral Image Viewer.
* **Flows:** Exam & odontogram → Treatment plan → Pre-auth → Procedure / Dental lab case → Fitting & billing.
* **Saudi Alignment:** **CHI / NPHIES** dental tooth-number & surface-level SBS V3.0 coding.

### Module – Home Healthcare & Telemedicine

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** enrolment, care plan, visits with GPS check-in, route planner, visit bag, home sample collection, home pharmacy delivery, medication reconciliation; tele-sessions, remote monitoring with alert queue.
* **Still to build:** live video, courier integration.
* **Waiting on outside parties:** video, SMS / WhatsApp, Nafath, Wasfaty.
* **Multi-facility target:** one group team with service areas by facility; tele-clinics staffed from any site.
* **Screens:** Home Care Enrolment & Care Plan; Mobile Nurse/Doctor Visit Routing & GPS Check-in; Remote Patient Monitoring (RPM); Video Teleconsultation; e-Prescription & Courier Pharmacy Dispatch.
* **Flows:** Referral/Booking → Video consult or Home visit → Vitals & notes → e-Rx / Lab collection → Follow-up.
* **Saudi Alignment:** **MOH** Telehealth regulations; **Wasfaty** e-prescribing; **SDAIA PDPL** remote consent & encrypted video.

## 7.3 Diagnostics, Pharmacy & Clinical Support

### Module – Laboratory (LIS)

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** collection to authorisation, critical values, microbiology with antibiogram, histopathology, quality control, turnaround.
* **Still to build:** analyser interface, delta checks, external reference laboratories.
* **Waiting on outside parties:** analyser vendors, MOH HESN.
* **Multi-facility target:** hub-and-spoke testing: collect at a spoke, track the courier, result at the hub; test methods and ranges per laboratory; performing laboratory on each report.
* **Screens:** Order Worklist; Sample Collection & Barcode Labels; Dispatch, Acceptance & Rejection Statistics; Analyzer Interface (bidirectional ASTM/HL7); Result Entry & Delta Checks; Multi-Level Authorisation (1–3 levels); Critical Value Escalation; Microbiology (cultures, antibiogram); Histopathology; External / Referral Lab Tracking.
* **Flows:** Billed order → Collection → Dispatch → Acceptance → Testing (analyzer) → Result entry → Authorisation → EMR chart (critical alert).
* **Saudi Alignment:** **LOINC** & **SBS V3.0** mapping (**NHIC / CHI**); **CBAHI** critical value read-back TAT; **MOH HESN** notifiable pathogen alerts.

### Module – Radiology (RIS) & PACS Integration

* **Status (23 Dec 2026):** screens ~80% · multi-site: not started
* **Built:** worklist, machine schedule, safety screening, dose log, reporting, actionable-finding calls, PACS link.
* **Still to build:** DICOM modality worklist and viewer, peer review.
* **Waiting on outside parties:** PACS vendor.
* **Multi-facility target:** group reading worklist by sub-specialty and licence; earlier images visible from any facility.
* **Screens:** Modality Worklist (MWL); Appointment & Prep Instructions; Technologist Tracking (arrived, started, completed, contrast/radiation dose); Radiologist Reporting (structured templates, voice dictation, PACS DICOM viewer launch); Peer Review & Authorisation.
* **Flows:** Order → Schedule → Arrival → Scan & dose log → PACS image → Report → Authorisation → EMR.
* **Saudi Alignment:** **CBAHI** radiation safety & contrast reaction logs; **NHIC** imaging coding & **SeHE** report sharing.

### Module – Cardiology & Non-Invasive Diagnostics

* **Status (23 Dec 2026):** screens ~70% · multi-site: not started
* **Built:** worklists, reporting and authorisation, attachments.
* **Still to build:** device waveform capture.
* **Waiting on outside parties:** device vendors.
* **Multi-facility target:** ECG and echo reported centrally; heart-attack alert to the facility with a cath laboratory.
* **Screens:** ECG, Echo, TMT, Holter, Cath Lab Worklists; Device Waveform/PDF Attachment; Structured Reporting & Authorisation.
* **Flows:** Order → Acknowledge → Procedure → Report → Authorisation → EMR.

### Module – Pharmacy & Clinical Pharmacy

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** outpatient and inpatient panels, pharmacist verification, own medicines, controlled drugs, IV admixture / TPN, PCA, stewardship, ADR; RSD events recorded locally.
* **Still to build:** dose-rule engine, live SFDA RSD reporting.
* **Waiting on outside parties:** SFDA RSD, Wasfaty.
* **Multi-facility target:** group formulary with local restrictions; central fill and compounding; stock look-up at other facilities; controlled-drug register per licence.
* **Screens:** Outpatient Dispensing & e-Rx Queue; Inpatient Unit-Dose Dispensing & Ward Stock; IV Admixture / TPN Compounding; Clinical Pharmacist Intervention (order verification, antimicrobial stewardship, reconciliation); Narcotics & Controlled Drugs Register; Returns & Expiry Management.
* **Flows:** EMR order → Pharmacist clinical verification → Dispense / Compound → Barcode label → Patient / Ward MAR → Returns.
* **Saudi Alignment:** **SFDA RSD (DTTS)** 2D GS1 DataMatrix scanning & 24h API reporting; **MOH Wasfaty** & Raqeeb (controlled drugs); **CBAHI** LASA & High-Alert flags.

### Module – Blood Bank

* **Status (23 Dec 2026):** screens ~95% · multi-site: not started
* **Built:** donors, collection, processing, testing, release, stock, cross-match, issue, bedside check, reactions, recall.
* **Still to build:** cold-chain logs.
* **Multi-facility target:** group stock view and unit transfer between facilities with cold-chain proof; donor deferral shared by all.
* **Screens:** Donor Registry, e-Questionnaire, Exam & Deferrals; Collection (ISBT 128); Component Separation; Infectious Disease & NAT Testing; Dual-Person Release; Inventory & Cold-Chain Logs; Cross-Match, Issue, Return & Haemovigilance Reactions.
* **Flows:** Donor → Screen → Collect → Process & NAT test → Release → Stock → Patient Cross-match → Issue → Bedside check → Transfusion.
* **Saudi Alignment:** **CBAHI ESR LB.51** mandatory NAT testing & haemovigilance; **HIMSS** closed-loop bedside scanning.

### Module – CSSD (Central Sterile Supply)

* **Status (23 Dec 2026):** screens ~100% · multi-site: not started
* **Built:** full cycle, quality tests, storage bins, reservations, requests, loaner sets, implants, recall, dashboard.
* **Still to build:** none of the listed screens.
* **Multi-facility target:** one central unit serving several facilities; set tracking in transit; recall across sites.
* **Screens:** Dirty Receipt, Wash, Inspect, Pack; Sterilizer Loads (chemical/biological indicators, Bowie-Dick daily QC); Release & Sterile Store Bins; OT Reservations & Ward Issues; Vendor Loaner Sets; Instrument Repairs; Non-Conformances & Biological Indicator Recalls.
* **Flows:** Dirty → Wash → Pack → Sterilize → Release → Issue → Patient use → Return dirty (Recall loop on positive BI).
* **Saudi Alignment:** **CBAHI IPC** full load-to-patient traceability & recall escalation.

### Module – Dietary & Kitchen

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** diet orders, NRS-2002 screening, allergen exclusions, trays, production sheet, extra and companion meals, counselling.
* **Still to build:** menu planning and recipes, billing of companion meals, food stock.
* **Multi-facility target:** central kitchen producing for several facilities.
* **Screens:** Diet Orders (linked to EMR/allergies); Nutritional Screening & Dietitian Assessment; Meal Tray Cards (barcode/allergen warnings); Kitchen Production Sheet; Tray Delivery & Intake Tracking.
* **Flows:** Admission → Diet order → Dietitian review → Kitchen production → Bedside tray delivery → Intake chart.
* **Saudi Alignment:** **CBAHI** nutritional screening within 24h of admission & therapeutic diet safety.

### Module – Mortuary

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** death register, cause-of-death certificate, medico-legal hold, autopsy, slots, release.
* **Still to build:** electronic death notification.
* **Waiting on outside parties:** Civil Affairs / MOH Raqeem.
* **Multi-facility target:** slot capacity across facilities; transfer of the body with custody record.
* **Screens:** Death Notification & Certification; Body Receipt & Fridge Slot Allocation; Autopsy / Medico-Legal Hold; Police / Family Release & Clearance.
* **Flows:** Death declared → Certification → Body transfer & fridge tag → Clearance → Release.
* **Saudi Alignment:** **MOH Raqeem** electronic death notification & **ICD-10-AM** cause-of-death coding.

### Module – Medical Records (HIM / MRD)

* **Status (23 Dec 2026):** screens ~75% · multi-site: not started
* **Built:** deficiencies, coding with queries, release of information, retention.
* **Still to build:** paper chart tracking, record-copy fees.
* **Multi-facility target:** central coding team with a group worklist; one release of information covering all facilities.
* **Screens:** Chart Deficiency & Completion Tracking; Clinical Coding Workbench (ICD-10-AM / ACHI / DRG) & Coder-to-Doctor Queries; Release of Information (ROI) & Medico-Legal Requests; Archiving, Retention & Destruction.
* **Flows:** Discharge → Deficiency check → Clinical coding & query resolution → Final lock → ROI / Retention.
* **Saudi Alignment:** **CHI / NPHIES** coder-query audit trail; **SDAIA PDPL** & **MOH** record retention rules.

## 7.4 Revenue Cycle, Supply Chain & Enterprise ERP

### Module – OP & IP Billing

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** price lists, invoices, running account, patient share, cancellations, cashier shifts, receipts, advances, corporate credit, reconciliation.
* **Still to build:** yearly out-of-pocket limits.
* **Waiting on outside parties:** ZATCA Fatoora stamping and API (phase 49).
* **Multi-facility target:** seller identity, number series and prices per facility or legal entity; pay a bill at any facility; group patient balance.
* **Screens:** Price Lists, Tariffs & Package Master; OP Invoicing; IP Running Account, Interim Bills, Deposits & Final Clearance; Co-pay / Deductible Splits; Discounts & Approval Workflows; Credit / Debit Notes & Refunds; Cashier Shift Reconciliation.
* **Flows:** Charge capture → Tariff/Package calculation → Payer/Patient split → Invoice generation → Payment / Clearance → GL Posting.
* **Saudi Alignment:** **ZATCA Phase 2 (Fatoora)** UBL 2.1 XML / PDF/A-3, cryptographic stamp, QR code, B2B Clearance, B2C 24h Reporting, and Credit/Debit Notes only (no silent edits).

### Module – Insurance & Claims (RCM)

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** eligibility, pre-authorisation, contracts, patient share, claims, remittance, denial analytics, DRG code entry on claims.
* **Still to build:** claim-scrubbing rules, batch submission, DRG grouper.
* **Waiting on outside parties:** CHI / NPHIES onboarding (simulator today), licensed grouper.
* **Multi-facility target:** central claims office working by facility and payer; NPHIES identity per facility; group contracts with facility terms.
* **Screens:** NPHIES Eligibility; Pre-Authorisation & Clinical Attachments; Claim Scrubbing (SBS V3.0 / ICD-10-AM rules); Batch Submission; Remittance (ERA) & Auto-Posting; Denial Management, Appeals & Resubmission; Ageing & Reconciliation.
* **Flows:** Eligibility → Pre-auth → Service & Coding → Scrubbing → Claim submission → Remittance → Denial appeal / Reconciliation.
* **Saudi Alignment:** **CHI / NPHIES** & **SBS V3.0** 4-layer audit control (clinical evidence, coding, chargemaster versioning, technical validation).

### Module – Purchase & Inventory (Materials Management)

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** requisition to payment, stores, transfers, consignment, expiry, vendor evaluation.
* **Still to build:** SFDA RSD scanning at goods receipt.
* **Waiting on outside parties:** SFDA RSD.
* **Multi-facility target:** group contracts and central purchasing; central warehouse; transfers between facilities, priced when legal entities differ.
* **Screens:** Purchase Requisitions (PR); RFQ & Vendor Quotations; Purchase Orders (PO) & Multi-Level Approvals; Goods Receipt Note (GRN) & Quality Check; Consignment Stock; Inter-Store Indents & Transfers; Stock Adjustments, Physical Count & Expiry Alerts; Vendor Master & Evaluation.
* **Flows:** Indent/PR → Approval → RFQ → PO → GRN → Main Store → Sub-Store/Ward → Consumption → Supplier Invoice.
* **Saudi Alignment:** **SFDA RSD** GLN & 2D GS1 DataMatrix scanning at GRN, Transfer, and Return.

### Module – Finance & General Ledger (Accounting)

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** chart of accounts, automatic postings, bank reconciliation, close checklist, income statement, balance sheet, VAT return, asset depreciation, end-of-service provision, budget vs actual.
* **Still to build:** cash-flow statement, zakat worksheet.
* **Waiting on outside parties:** ZATCA.
* **Multi-facility target:** books per legal entity; inter-company entries and eliminations; consolidated statements; facility as a reporting dimension.
* **Screens:** Chart of Accounts & Cost Centers; Automated Sub-Ledger Posting (Billing, Pharmacy, Inventory, Payroll); Accounts Receivable (AR) & Accounts Payable (AP); Bank Reconciliation; Fixed Assets & Depreciation; Budgeting; Financial Statements (P&L, Balance Sheet, Cash Flow); VAT Return Filing.
* **Flows:** Operational transactions → Auto-journal entries → AP/AR settlement → Bank rec → Period close → Financial & VAT reports.
* **Saudi Alignment:** **ZATCA** VAT return reconciliation & **SOCPA / IFRS** Saudi accounting standards.

### Module – HR, Payroll & Clinical Credentialing

* **Status (23 Dec 2026):** screens ~92% · multi-site: not started
* **Built:** HR file, approvals, leave, budget, recruitment, payroll, rosters and attendance, performance, separation, licences.
* **Still to build:** biometric devices.
* **Waiting on outside parties:** Qiwa, Mudad, GOSI, Muqeem, SCFHS.
* **Multi-facility target:** one employee with several facility assignments; clinical privileges granted per facility; labour cost split by facility.
* **Screens:** Employee Master (National ID, Iqama, Passport, Contract, Bank IBAN); **Clinical Credentialing** (SCFHS licence, BLS/ACLS, delineated privileges, expiry alerts); Attendance, Biometrics & Shift Rostering (ward/ER/OT); Leave & End-of-Service Benefits (EOSB); Payroll Processing, Allowances & Deductions; Recruitment & Performance Appraisals.
* **Flows:** Onboarding & Credentialing → Roster & Attendance → Monthly Payroll Run → Bank / WPS Transfer → Payslips & GL Posting.
* **Saudi Alignment:** **MHRSD** compliance—**Mudad / WPS** salary file upload (before the 10th of the month, 90% compliance threshold, SAMA-licensed bank transfers only), **Qiwa** contract-salary sync, **GOSI** social insurance calculations, **Muqeem** Iqama tracking, and **CBAHI ESR HR.5 / MS.7** SCFHS licence enforcement.

### Module – Biomedical & Asset Management

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** register, acceptance, contracts, maintenance and calibration, service desk, licences, recalls, disposal, KPIs.
* **Still to build:** network discovery, RFID.
* **Waiting on outside parties:** live SFDA NCMDR.
* **Multi-facility target:** equipment moves and loans between facilities; group recall matching and contracts.
* **Screens:** Medical Equipment Registry (serial, warranty, AMC/CMC, UDI); Preventive Maintenance (PM) & Calibration Schedules; Breakdown Tickets & Repair Logs; Equipment Utilization & Condemnation.
* **Flows:** Asset receipt → Tagging → Scheduled PM/Calibration → Breakdown ticket → Repair/Vendor escalation → Closure.
* **Saudi Alignment:** **CBAHI FMS** biomedical PM/calibration compliance; **SFDA** medical device recall & safety alerts.

### Module – Housekeeping, Laundry & Facility Management (FMS)

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** bed cleaning, cleaning rounds, linen, waste manifests, facility rounds, generator tests.
* **Still to build:** pest control, laundry costing, building-system feeds.
* **Waiting on outside parties:** building management system vendor.
* **Multi-facility target:** central laundry; safety and utility readiness per facility on one page.
* **Screens:** Bed Turnaround & Terminal Isolation Cleaning; Laundry & Linen Inventory (dirty collection, wash, sterile/clean issue); Facility Maintenance Work Orders (HVAC, medical gases, power); Hazardous / Biomedical Waste Tracking.
* **Flows:** Discharge/Ticket → Task assignment → Execution & sign-off → Bed/Asset ready.
* **Saudi Alignment:** **CBAHI FMS & IPC** (isolation terminal cleaning, medical gas/fire safety logs, MOH biomedical waste manifest).

### Module – Ambulance & Fleet Management

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** fleet, readiness, requests, dispatch, crew competence, care record, stock and charges, maintenance, KPIs.
* **Still to build:** GPS / vehicle location, air ambulance.
* **Waiting on outside parties:** EHALA, SRCA, Najm.
* **Multi-facility target:** one dispatch desk for the group; nearest suitable vehicle from any base.
* **Screens:** Ambulance Equipment & Medication Checklists (built); Fleet Register, Readiness Check History (built); Dispatch & Emergency Requests; Trip Logs, Paramedic Handover & Billing; Vehicle Maintenance.
* **Flows:** Request → Dispatch → Pick-up & en-route vitals → ER handover → Trip billing.

## 7.5 Governance, Patient Engagement & Platform Core

### Module – Quality, Patient Safety & Infection Control

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** incidents and RCA, infection control, KPIs, antibiogram, ADR, hand-hygiene audits, accreditation self-assessment.
* **Still to build:** contact tracing.
* **Waiting on outside parties:** MOH HESN, SFDA Saudi Vigilance.
* **Multi-facility target:** accreditation evidence per facility; group benchmarking; lessons shared across sites; outbreak view across facilities.
* **Screens:** Occurrence Variance Reporting (OVR – anonymous, medication errors, near misses); Root Cause Analysis (RCA) & CAPA; Sentinel Events; Infection Control Surveillance (HAI, isolation, hand hygiene, antibiogram); Accreditation Checklists & Quality KPIs.
* **Flows:** Incident reported → Triage & Investigation → RCA & CAPA → Closure & Trend analysis.
* **Saudi Alignment:** **CBAHI ESR** (OVR/RCA, sentinel events, IPC); **MOH HESN** & **SFDA Saudi Vigilance** (ADR reporting); **HIMSS Stage 7** outcomes governance.

### Module – Privacy & Data Governance (PDPL)

* **Status (23 Dec 2026):** screens ~90% · multi-site: not started
* **Built:** notices, consents, access requests, retention, 72-hour breach register.
* **Still to build:** automated monitoring of unusual access.
* **Multi-facility target:** each legal entity's role as data controller; cross-facility access rules and reasons; group privacy office.
* **Screens:** Privacy Notices & Granular Consents; Data Subject Access Requests (DSAR); Data Retention & Disposal Rules; **72-Hour Breach Notification** Register & Assessment.
* **Flows:** Consent capture → Access/DSAR request → Verification & fulfilment; Breach detected → Risk assessment → 72h **SDAIA DGP** & patient notification.
* **Saudi Alignment:** Full **SDAIA PDPL** compliance for sensitive health data.

### Module – Patient Portal & Mobile Apps

* **Status (23 Dec 2026):** screens ~75% · multi-site: not started
* **Built:** activation, appointments, results, medicines, bills, proxy access, discharge summaries, surveys, health questionnaires, peritoneal dialysis diary; staff mobile pages.
* **Still to build:** native doctor and nurse apps, secure messaging.
* **Waiting on outside parties:** Nafath, payment gateway, SMS.
* **Multi-facility target:** one account for all facilities; choose the facility when booking; one list of bills.
* **Screens:** Appointment Booking & Telehealth; Lab/Radiology Results & Discharge Summaries; Medication Lists & Refills; Online Bill Payment; Patient Education & Patient-Reported Outcomes (PROs) / Satisfaction Surveys; Doctor & Nurse Mobile Apps.
* **Flows:** Nafath/OTP login → View records / Book / Pay / Submit PROs → Sync with EMR.
* **Saudi Alignment:** **HIMSS EMRAM Stage 6–7** patient engagement & PROs; **Sehhaty** ecosystem alignment; **Nafath** authentication.

### Module – Reports, MIS & Business Intelligence (BI)

* **Status (23 Dec 2026):** screens ~80% · multi-site: not started
* **Built:** executive dashboards, report builder, MOH monthly return, denial analytics.
* **Still to build:** 12-month trended clinical analytics, data warehouse.
* **Waiting on outside parties:** MOH submission channel.
* **Multi-facility target:** facility filter on every report; group roll-up; site comparison; statutory return per facility.
* **Screens:** Executive Dashboards (Occupancy, ALOS, ARPOB, Revenue, Collections); Clinical Outcomes & Safety KPIs; ER & OPD Wait Times; NPHIES Denial Analytics; Inventory & Expiry Reports; Custom Report Builder.
* **Saudi Alignment:** **MOH** monthly statistical returns; **HIMSS Stage 7** 12-month trended clinical & operational analytics.

### Module – Master Setup, User Management, Security & Interoperability

* **Status (23 Dec 2026):** screens ~85% · multi-site: not started
* **Built:** users and privileges, two-step sign-in, audit trail, code sets, SNOMED code on diagnoses, Arabic, recovery bundles, outbound HL7 v2, NPHIES FHIR client.
* **Still to build:** SNOMED CT terminology service, general FHIR API, inbound HL7, SIEM export, single sign-on.
* **Waiting on outside parties:** PACS / LIS vendors, NHIC / SeHE.
* **Multi-facility target:** facility as a master; roles granted per facility; group masters with local override and approval.
* **Screens:** Facility, Department, Clinic & Bed Masters; Clinical Code Sets (ICD-10-AM, ACHI, SBS V3.0, LOINC, SNOMED CT, SDC, GTIN/GLN); Bilingual EN/AR RTL UI & Patient Documents; Role-Based Access Control (RBAC) & MFA; Immutable Audit Trail & SIEM Export; Backup, Standby & Disaster Recovery; Integration Engine (**HL7 v2, FHIR R4, DICOM, REST APIs**).
* **Saudi Alignment:** **NCA (ECC / CCC / DCC)** KSA data residency, encryption at rest/in transit, SIEM, MFA, and DR; **NHIC / SeHE** & **NPHIES** FHIR interoperability.

---

## 8. Saudi requirements to confirm

National rules change. Confirm each item with the authority before building or going live, and record the answer with its
date in `IMPLEMENTATION_PLAN.md`.

| Topic | Question | Ask |
|---|---|---|
| E-invoicing | How are branches, VAT groups and devices registered for several facilities? | ZATCA |
| NPHIES | Which licence and identifiers does each facility use? How does a central claims office submit? | CHI |
| SBS V3.0 | Official effective date and transition rules (only an unofficial source was found) | CHI |
| AR-DRG | Is it used for payment, for which payers, and from when? Which version and grouper licence? | CHI |
| SeHE | Connection requirements and deadlines for private and public facilities | NHIC |
| Health clusters | Requirements for systems serving Health Holding clusters | Health Holding |
| PDPL | Who is the controller when several legal entities share one record? Which consent or notice is needed? | SDAIA, legal adviser |
| Hosting | Cloud and data-residency class for a shared health record | NCA, hosting provider |
| Licences | Practitioner working at several facilities; central pharmacy and hub laboratory licences | MOH, SCFHS, SFDA |
| Accreditation | Per-facility and group survey rules | CBAHI, HIMSS |

**Context:** Public hospitals are moving from the Ministry to regional health clusters under Health Holding: more than 130,000
staff in 10 clusters were included in the first two transfer phases
([MOH](https://www.moh.gov.sa/en/ministry/mediacenter/news/pages/news-2026-06-25-001.aspx)). All four Fakeeh Care
Group hospitals are validated at HIMSS EMRAM Stage 7
([HIMSS](https://www.himss.org/news-center/fakeeh-care-group-achieves-himss-emram-stage-7-validation-across-all-four-hospitals/)),
which makes multi-hospital Stage 7 a realistic benchmark for a private group.

---

## 9. Keeping this document current

- Update a module's status line when its screens, live connections or multi-site support change.
- Raise *multi-site* only when data, access, numbering, prints and reports are facility-aware and tested with two facilities.
- Never list a finished item under *Still to build*.
- Record decisions in `IMPLEMENTATION_PLAN.md`; keep only the direction here.
