# Full Enterprise HIS – Complete Module Catalog (Saudi-Aligned)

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

A comprehensive blueprint of all clinical, ancillary, administrative, ERP, and governance modules for a full-scale Hospital Information System (HIS) in Saudi Arabia, aligned with **MOH**, **CBAHI (ESR)**, **NHIC**, **CHI / NPHIES (SBS V3.0)**, **ZATCA (Phase 2)**, **SFDA (RSD / DTTS)**, **SDAIA (PDPL)**, **NCA (ECC/CCC/DCC)**, **MHRSD (Mudad/WPS/Qiwa/GOSI)**, and **HIMSS EMRAM (Stages 6–7)**.

---

## Build status (23 Dec 2026)

Overall about **80 %** of this catalogue is built (average of the 36 modules' **Status** lines; each estimates the share
of the module's listed screens that exist). 452 tests (23 Dec). Later on 23 Dec: ICU bundles / sedation holds / monitor feed, radiology machine schedule / safety screening / dose / critical calls, oncology radiotherapy / tumour boards / survival, PDPL breach register, hand-hygiene and accreditation audits, claims denial analytics, portal surveys / PROs / discharge summaries. On 23 Dec: biomedical / IT assets (BIT-1 … BIT-7), front
office gaps (FO-1 … FO-6), housekeeping & facilities (HK-1 … HK-4), report builder and MOH return (R-1, R-2), patient
portal (P-1 … P-6).

| Section | Built |
|---|---|
| 1. Core Patient & Clinical Operations | ≈ 88% |
| 2. Critical Care & Specialty Clinical Modules | ≈ 69% |
| 3. Diagnostics, Pharmacy & Clinical Support | ≈ 83% |
| 4. Revenue Cycle, Supply Chain & Enterprise ERP | ≈ 60% |
| 5. Governance, Patient Engagement & Platform Core | ≈ 56% |

Built on 20–21 Dec: clinical pharmacy, histopathology, microbiology, mortuary, medical records, rehabilitation, oncology,
payer contracts and patient share, the finance front end (receipts, advances, corporate credit, reconciliation, petty
cash), the general ledger (GL1–GL4), HR & payroll (HR1–HR6), laboratory quality control, dietary & nutrition, dialysis
(with D1–D3), the AMB-1 ambulance fleet register / readiness checks, and fixes of five finance / HR defects. Not started:
Biomedical & Assets, Patient Portal. Waiting on outside parties: ZATCA Fatoora
onboarding, live CHI / NPHIES, national platforms (Yaqeen, Nafath, Wasfaty, SeHE, Raqeem, HESN, Qiwa / Mudad / GOSI),
LIS / PACS vendor interfaces.

---

## 1. Core Patient & Clinical Operations

### Module – Front Office & Patient Access

* **Status (23 Dec 2026):** ~95% built – FO-1 … FO-6 done (weekday sessions, leave / closure blocks, waitlist, family links, VIP / confidential access with break-the-glass, referral appointments, Mawid no-show block); can be built now: self check-in kiosk; needing outside parties: SMS / WhatsApp reminders (gateway), Yaqeen / Nafath (national agreements), ZATCA stamping (phase 49), online booking (Patient Portal).
* **Built (23 Dec 2026):** FO-1 … FO-6 (`IMPLEMENTATION_PLAN.md` → *FO*).
* **Screens:** Dashboard; Patient Registration (MRN, duplicate check, National ID / Iqama / Passport, insurance, photo, documents); Appointment Scheduling & Queue Management (token display, SMS/WhatsApp reminders); Merge Records; Encounter / Visit Registration; OP Billing & Cashier; Lab/Radiology Report Printing.
* **Flows:** Appointment / Walk-in → ID & eligibility check → Registration (MRN) → Encounter + Token → Consultation Bill → Post-doctor (*Doctor completed*) → Bill services / Print Rx / Book follow-up / Admit.
* **Saudi Alignment:** Two-identifier verification (**CBAHI ESR PC.26**); **Yaqeen** / **Nafath** identity verification; **ZATCA Phase 2** Simplified (B2C) vs. Standard (B2B) invoicing and Saudi vs. non-Saudi VAT rules.

### Module – Nursing & Ward Management

* **Status (20 Dec 2026):** ~85% built – gaps: PEWS, structured care plans, dedicated Braden / VTE screens (configurable templates today).
* **Screens:** Vitals & Early Warning Score (NEWS2 / PEWS); Nurse Intake (allergies, social/personal history); Scored Assessments (Morse fall, Braden pressure ulcer, VTE/DVT, pain); Nursing Care Plans & Notes; My Patients, Assignment & Shift Handover (SBAR); Medication Administration Record (MAR) with barcode scanning (BCMA); Intake / Output; Blood Transfusion bedside check; Verbal Orders; Ward Indents; Pre-op Checklist; Downtime View.
* **Flows:** OPD: Call token → vitals → allergies → history → doctor. IPD: Bed arrival → admission orders → vitals / MAR / I&O → care plan → SBAR shift handover.
* **Saudi Alignment:** **CBAHI ESR** (VTE screening, High-Alert independent double-check, LASA alerts); **HIMSS EMRAM Stage 6–7** closed-loop BCMA & blood administration.

### Module – EMR (Doctor Workbench)

* **Status (20 Dec 2026):** ~85% built – gaps: Sick leave & medical reports, renal / dose alerts, SeHE / Sehhaty.
* **Screens:** Worklist & Queue; Longitudinal Patient Chart (problems, allergies, vitals, visits, reports); Consultation (chief complaints, HPI, ROS, exam, specialty templates); CPOE & Order Sets; Clinical Decision Support (drug-drug, drug-allergy, duplicate therapy, renal/dose alerts); Admission / Surgery / Blood / Referral Requests; Verbal Order Verification; Critical Results; Discharge Summary; Sick Leave & Medical Reports.
* **Flows:** Call patient → review history/vitals → document notes → code diagnosis → place orders & Rx → follow-up or admission → complete EMR.
* **Saudi Alignment:** **ICD-10-AM** & **ACHI / SBS V3.0** (**NHIC / CHI**); **Sehhaty** / **SeHE** HIE indicators; **MOH** e-sick leave (SeHa platform); privilege-linked ordering (**CBAHI MS.7**).

### Module – Emergency (ER)

* **Status (20 Dec 2026):** ~90% built – gaps: MLC police notification (national platform).
* **Screens:** ER Tracking Board (triage acuity, wait times, bays); Quick / Unknown Patient Registration & Later Identification; 5-Level Triage (CTAS); Trauma & Medico-Legal (MLC) Flags; Code Blue / Resuscitation Log; Observation Bay; Disposition (discharge, admit, transfer, LAMA, absconded, deceased).
* **Flows:** Arrival → Quick Reg → CTAS Triage → Resuscitation / Doctor → Diagnostics / Meds → Disposition or Admission (ER charges roll into IP account).
* **Saudi Alignment:** **CHI SBS V3.0** emergency encounter coding; **MOH** trauma/MLC police notification; **CBAHI** triage & resuscitation documentation.

### Module – ADT (Admission, Discharge, Transfer) & Day Care

* **Status (20 Dec 2026):** ~90% built – gaps: Dedicated day-care / short-stay workflow.
* **Screens:** ADT Dashboard; Admission Requests; Bed Board (real-time status, isolation tags, gender/class rules); Inpatient Admission (wristband, admission slip, consent); Transfers (permanent, temporary, bed hold); Day Care / Short-Stay Unit; Discharge Clearance & Daily Census.
* **Flows:** Admission request → Bed allocation → Arrival → Transfers/Stay → Discharge advised → Summary verified → Final bill & clearance → Discharge → Bed to Housekeeping.
* **Saudi Alignment:** **CBAHI** isolation bed tagging & 2-identifier barcode wristbands; **HIMSS** real-time bed/census tracking.

---

## 2. Critical Care & Specialty Clinical Modules

### Module – Operation Theatre (OT) & Anaesthesia

* **Status (20 Dec 2026):** ~90% built – gaps: Equipment clash checks.
* **Screens:** Surgery Requests & Cost Estimates; Pre-Anaesthesia Checkup (PAC – ASA grade, airway, consents); OT Scheduling (room, surgeon, anaesthetist, equipment clash checks); Theatre Case Record (WHO Surgical Safety Checklist, site marking, Time-Out); **Anaesthesia Record** (intra-op vitals/gas/drug charting, ventilator parameters, fluids, Aldrete recovery score); Operation Notes; Implant & Sterile Pack Tracking; OT Charges & Reports.
* **Flows:** Surgery request → PAC & consents → Schedule → Ward pre-op checklist → Time-Out → Anaesthesia & Surgery → PACU Recovery → Transfer to ward/ICU → Charge capture.
* **Saudi Alignment:** **CBAHI ESR** (WHO checklist, site marking, anaesthesia credentialing); **SFDA** implant UDI/lot/serial traceability.

### Module – Critical Care (ICU / CCU / PICU)

* **Status (23 Dec 2026):** ~80% built – I3 added VAP / CLABSI / CAUTI daily bundles, sedation holds with the breathing trial, and a monitor feed (key-protected JSON from a monitor gateway, nurse-validated) – gaps: infusion calculator, CCU / PICU specifics, direct HL7 / device-vendor drivers.
* **Screens:** ICU Flowsheet (high-frequency vitals, haemodynamics, ventilator settings, arterial blood gases); Infusion & Titration Calculator; Scoring Systems (APACHE II, SOFA, GCS, RASS); Central Line / Foley / Ventilator Bundle Checklists (CLABSI, CAUTI, VAP); Medical Device Integration (monitors, vents, pumps).
* **Flows:** Admission/Transfer → Device hookup → Hourly flowsheet & titration → Daily ICU rounds & bundle compliance → Step-down transfer.
* **Saudi Alignment:** **CBAHI IPC** device-associated infection bundles; **HIMSS EMRAM** automated medical device data integration.

### Module – Maternity (OB-GYN) & NICU

* **Status (20 Dec 2026):** ~85% built – gaps: CTG link, expressed breast milk barcode tracking, MOH Raqeem birth notification.
* **Built (17–20 Dec):** ANC with risk assessment, test schedule and overdue visits; labour & partograph (WHO LCG), delivery, newborn MRN and band, birth notification, neonatal death; early pregnancy loss and MTP (Saudi Art. 22); postnatal contacts (WHO 2022); rooming-in cradle; newborn referral billed to the baby (mother's insurance for 30 days); NICU flowsheet, growth, ROP / cranial ultrasound / hearing screening and discharge summary.
* **Screens:** Antenatal Clinic (ANC) & High-Risk Pregnancy; Labour & Delivery (Partograph, CTG link, delivery summary, Apgar); Postnatal Care; Newborn Registration (auto-linked to mother MRN); **NICU** (incubator/vent flowsheet, growth charts, bilirubin/phototherapy, expressed breast milk – EBM barcode tracking).
* **Flows:** ANC → Labour admission → Partograph → Delivery → Newborn MRN & wristband → Postnatal / NICU → Birth notification & discharge.
* **Saudi Alignment:** **MOH Raqeem** electronic birth notification; **HIMSS EMRAM** closed-loop breast milk barcode verification; **CBAHI** maternal/newborn safety.

### Module – IVF & Fertility Management

* **Status (20 Dec 2026):** ~95% built.
* **Screens:** Couples Registry; Treatment Cycles (IVF, ICSI, FET, IUI); Follicular & Stimulation Monitoring; Egg Retrieval & Andrology; Embryology Lab & Cryo-Storage Tank Mapping; Consent Forms; Stage-Wise Packages.
* **Flows:** Couple → Cycle → Stimulation → Retrieval → Insemination/Culture → Transfer/Freezing → Outcome (mandatory dual-witness at every lab step).
* **Saudi Alignment:** **MOH** Saudi Fertilization & Embryology Law (married-couple ID verification, donor-workflow disable toggle for KSA, dual-witness audit).

### Module – Oncology & Chemotherapy

* **Status (21 Dec 2026):** ~55% built (ONC) – episodes and TNM staging, tumour board decision (HP2 cancer log), regimen library with BSA / AUC dosing, cycle orders with labs gate and cumulative limits, pharmacist independent double check, two-person bedside administration, oral chemotherapy education and adherence, CTCAE toxicity, RECIST response; gaps: day-care chair scheduling, radiation therapy, extravasation management record, survival tracking.
* **Screens:** Tumour Board & Cancer Staging (TNM); Regimen & Protocol Builder (BSA/AUC dose calculation); Chemotherapy Day-Care Scheduling; Compounding / IV Admixture Pharmacy Queue; Toxicity & Extravasation Tracking; Radiation Therapy Coordination.
* **Flows:** Staging → Tumour board → Protocol order → Pharmacist/Nurse double-verification → IV admixture → Day-care infusion → Toxicity follow-up.
* **Saudi Alignment:** **MOH** Saudi Cancer Registry reporting; **CBAHI** cytotoxic high-alert double-checks & safe handling.

### Module – Dialysis (Nephrology)

* **Status (21 Dec 2026):** ~90% built – nephrologist's dialysis order from the EMR with standing session medicines, recurring booking from the order's weekdays (moves, missed report), check-in opening a visit per session with insurer block approvals, Dialysis bill per session with sections (session, consumables kit, medicines, labs); haemodialysis enrolment, chairs with serology isolation and the unknown-status chair, guideline serology schedule, signed prescription, flowsheet with alerts, Kt/V / URR from urea, session charge, EPO / iron given, RO water QC with action levels; gaps: peritoneal / home dialysis, monthly lab dashboards, nephrology clinic follow-up.
* **Screens:** Haemodialysis Chair Scheduling; Pre/Intra/Post-Dialysis Flowsheet (dry weight, ultrafiltration, BP, access site); Dialyser & Consumable Tracking; Vascular Access History; Monthly Lab Trending (Kt/V).
* **Flows:** Schedule → Pre-dialysis weight/access check → Machine setup → Hourly intra-dialysis monitoring → Post-dialysis check & billing.
* **Saudi Alignment:** **CBAHI** infection control (serology isolation chairs for Hep B/C) & water quality QC logs.

### Module – Rehabilitation & Physiotherapy

* **Status (21 Dec 2026):** ~75% built (RH, 20 Dec) – referral lines × sessions, insurer-approved sessions, assessments (pain, Barthel, FOIS), goals, sessions, room / therapist appointments, discharge summary; gaps: home exercise programme print, outcome dashboards.
* **Screens:** Rehab Referral & Initial Evaluation; Goal-Oriented Treatment Plans; Session Scheduling & Attendance; Modality & Exercise Documentation (PT, OT, Speech); Functional Independence Measures (FIM).
* **Flows:** Referral → Assessment → Plan & NPHIES pre-auth → Multi-session treatment → Progress review → Discharge.
* **Saudi Alignment:** **CHI / NPHIES** session-based pre-authorisation & medical necessity tracking.

### Module – Dental

* **Status (20 Dec 2026):** ~95% built.
* **Screens:** Interactive Odontogram (adult/paediatric); Periodontal Charting; Multi-Visit Treatment Plans & Cost Estimates; Dental Lab Prescriptions & Case Tracking; Dental X-ray / Intraoral Image Viewer.
* **Flows:** Exam & odontogram → Treatment plan → Pre-auth → Procedure / Dental lab case → Fitting & billing.
* **Saudi Alignment:** **CHI / NPHIES** dental tooth-number & surface-level SBS V3.0 coding.

### Module – Home Healthcare & Telemedicine

* **Status (23 Dec 2026):** ~85% built (HHC-1–3 / TM-1–2 by OpenCode 22 Dec; TM-3 remote monitoring and HHC-4 routing, visit bag and home medication reconciliation by Claude Code 23 Dec) – Home Healthcare: enrolment with consent (guardian fields), care plan, visits with GPS check-in / out and NEWS2 escalation to On hold, clinician gender preference, home sample collection with cold-box temperatures, pharmacy home delivery (pre-payment / collect on delivery, cold chain, controlled-drug ID check, failed-delivery reversal), preauth guard; Telemedicine: sessions with consent, telemedicine appointments, meeting link released after payment, notes, print, remote monitoring readings. Gaps: routing (HHC-4), e-prescription from the visit, TM-3 follow-up queue, live video / SMS / WhatsApp / Nafath (need gateways or agreements).
* **Screens:** Home Care Enrolment & Care Plan; Mobile Nurse/Doctor Visit Routing & GPS Check-in; Remote Patient Monitoring (RPM); Video Teleconsultation; e-Prescription & Courier Pharmacy Dispatch.
* **Flows:** Referral/Booking → Video consult or Home visit → Vitals & notes → e-Rx / Lab collection → Follow-up.
* **Saudi Alignment:** **MOH** Telehealth regulations; **Wasfaty** e-prescribing; **SDAIA PDPL** remote consent & encrypted video.

---

## 3. Diagnostics, Pharmacy & Clinical Support

### Module – Laboratory (LIS)

* **Status (21 Dec 2026):** ~85% built – microbiology with antibiogram (MB / MB2), histopathology / cytology (HP / HP2), quality control with Westgard rules, EQA and turnaround (LQC, 21 Dec); gaps: analyzer interface, delta checks, external reference labs.
* **Screens:** Order Worklist; Sample Collection & Barcode Labels; Dispatch, Acceptance & Rejection Statistics; Analyzer Interface (bidirectional ASTM/HL7); Result Entry & Delta Checks; Multi-Level Authorisation (1–3 levels); Critical Value Escalation; Microbiology (cultures, antibiogram); Histopathology; External / Referral Lab Tracking.
* **Flows:** Billed order → Collection → Dispatch → Acceptance → Testing (analyzer) → Result entry → Authorisation → EMR chart (critical alert).
* **Saudi Alignment:** **LOINC** & **SBS V3.0** mapping (**NHIC / CHI**); **CBAHI** critical value read-back TAT; **MOH HESN** notifiable pathogen alerts.

### Module – Radiology (RIS) & PACS Integration

* **Status (20 Dec 2026):** ~60% built – gaps: DICOM worklist / viewer, dose log, peer review.
* **Screens:** Modality Worklist (MWL); Appointment & Prep Instructions; Technologist Tracking (arrived, started, completed, contrast/radiation dose); Radiologist Reporting (structured templates, voice dictation, PACS DICOM viewer launch); Peer Review & Authorisation.
* **Flows:** Order → Schedule → Arrival → Scan & dose log → PACS image → Report → Authorisation → EMR.
* **Saudi Alignment:** **CBAHI** radiation safety & contrast reaction logs; **NHIC** imaging coding & **SeHE** report sharing.

### Module – Cardiology & Non-Invasive Diagnostics

* **Status (20 Dec 2026):** ~70% built – gaps: Device waveform capture.
* **Screens:** ECG, Echo, TMT, Holter, Cath Lab Worklists; Device Waveform/PDF Attachment; Structured Reporting & Authorisation.
* **Flows:** Order → Acknowledge → Procedure → Report → Authorisation → EMR.

### Module – Pharmacy & Clinical Pharmacy

* **Status (21 Dec 2026):** ~90% built – pharmacist verification, patient's own medicines, controlled drugs register, IV admixture / TPN, PCA, stewardship, ADR reports (CP1–CP5); gaps: SFDA RSD / DTTS reporting, dose-rule engine.
* **Screens:** Outpatient Dispensing & e-Rx Queue; Inpatient Unit-Dose Dispensing & Ward Stock; IV Admixture / TPN Compounding; Clinical Pharmacist Intervention (order verification, antimicrobial stewardship, reconciliation); Narcotics & Controlled Drugs Register; Returns & Expiry Management.
* **Flows:** EMR order → Pharmacist clinical verification → Dispense / Compound → Barcode label → Patient / Ward MAR → Returns.
* **Saudi Alignment:** **SFDA RSD (DTTS)** 2D GS1 DataMatrix scanning & 24h API reporting; **MOH Wasfaty** & Raqeeb (controlled drugs); **CBAHI** LASA & High-Alert flags.

### Module – Blood Bank

* **Status (20 Dec 2026):** ~95% built – gaps: Cold-chain logs.
* **Screens:** Donor Registry, e-Questionnaire, Exam & Deferrals; Collection (ISBT 128); Component Separation; Infectious Disease & NAT Testing; Dual-Person Release; Inventory & Cold-Chain Logs; Cross-Match, Issue, Return & Haemovigilance Reactions.
* **Flows:** Donor → Screen → Collect → Process & NAT test → Release → Stock → Patient Cross-match → Issue → Bedside check → Transfusion.
* **Saudi Alignment:** **CBAHI ESR LB.51** mandatory NAT testing & haemovigilance; **HIMSS** closed-loop bedside scanning.

### Module – CSSD (Central Sterile Supply)

* **Status (20 Dec 2026):** 100% built.
* **Screens:** Dirty Receipt, Wash, Inspect, Pack; Sterilizer Loads (chemical/biological indicators, Bowie-Dick daily QC); Release & Sterile Store Bins; OT Reservations & Ward Issues; Vendor Loaner Sets; Instrument Repairs; Non-Conformances & Biological Indicator Recalls.
* **Flows:** Dirty → Wash → Pack → Sterilize → Release → Issue → Patient use → Return dirty (Recall loop on positive BI).
* **Saudi Alignment:** **CBAHI IPC** full load-to-patient traceability & recall escalation.

### Module – Dietary & Kitchen

* **Status (21 Dec 2026):** ~85% built – doctor / nurse / dietitian diet orders with confirmation rules, NRS-2002 screening with weekly re-screen, allergen-group exclusions, kitchen trays and production sheet, extra and companion meals, outpatient nutrition counselling; gaps: menu planning / recipes, billing of companion meals, food-service stock.
* **Screens:** Diet Orders (linked to EMR/allergies); Nutritional Screening & Dietitian Assessment; Meal Tray Cards (barcode/allergen warnings); Kitchen Production Sheet; Tray Delivery & Intake Tracking.
* **Flows:** Admission → Diet order → Dietitian review → Kitchen production → Bedside tray delivery → Intake chart.
* **Saudi Alignment:** **CBAHI** nutritional screening within 24h of admission & therapeutic diet safety.

### Module – Mortuary

* **Status (21 Dec 2026):** ~90% built (MO, 20 Dec) – deaths to register from all areas, WHO cause-of-death certificate, medico-legal hold, autopsy, fridge slots, body tags, release; gaps: Civil Affairs / Raqeem notification (national platform).
* **Screens:** Death Notification & Certification; Body Receipt & Fridge Slot Allocation; Autopsy / Medico-Legal Hold; Police / Family Release & Clearance.
* **Flows:** Death declared → Certification → Body transfer & fridge tag → Clearance → Release.
* **Saudi Alignment:** **MOH Raqeem** electronic death notification & **ICD-10-AM** cause-of-death coding.

### Module – Medical Records (HIM / MRD)

* **Status (21 Dec 2026):** ~75% built (MR, 20 Dec) – chart deficiencies by doctor, coding workbench with queries, release of information (PDPL 30 days), retention; gaps: paper chart tracking, record-copy fees.
* **Screens:** Chart Deficiency & Completion Tracking; Clinical Coding Workbench (ICD-10-AM / ACHI / DRG) & Coder-to-Doctor Queries; Release of Information (ROI) & Medico-Legal Requests; Archiving, Retention & Destruction.
* **Flows:** Discharge → Deficiency check → Clinical coding & query resolution → Final lock → ROI / Retention.
* **Saudi Alignment:** **CHI / NPHIES** coder-query audit trail; **SDAIA PDPL** & **MOH** record retention rules.

---

## 4. Revenue Cycle, Supply Chain & Enterprise ERP

### Module – OP & IP Billing

* **Status (21 Dec 2026):** ~90% built – patient share (PS), line cancellation and cashier shifts (BC / CS), receipts and discount authority (FA1), advances (FA2), corporate credit (FA3), card / bank reconciliation (FA4), ledger posting (GL2); gaps: ZATCA Fatoora stamping (phase 49), yearly out-of-pocket limits.
* **Screens:** Price Lists, Tariffs & Package Master; OP Invoicing; IP Running Account, Interim Bills, Deposits & Final Clearance; Co-pay / Deductible Splits; Discounts & Approval Workflows; Credit / Debit Notes & Refunds; Cashier Shift Reconciliation.
* **Flows:** Charge capture → Tariff/Package calculation → Payer/Patient split → Invoice generation → Payment / Clearance → GL Posting.
* **Saudi Alignment:** **ZATCA Phase 2 (Fatoora)** UBL 2.1 XML / PDF/A-3, cryptographic stamp, QR code, B2B Clearance, B2C 24h Reporting, and Credit/Debit Notes only (no silent edits).

### Module – Insurance & Claims (RCM)

* **Status (21 Dec 2026):** ~85% built – payer contracts, eligibility, per-item prior approval, patient share on claims (PC / PS); gaps: claim-scrubbing rules, batch submission, live CHI (built against the simulator).
* **Screens:** NPHIES Eligibility; Pre-Authorisation & Clinical Attachments; Claim Scrubbing (SBS V3.0 / ICD-10-AM rules); Batch Submission; Remittance (ERA) & Auto-Posting; Denial Management, Appeals & Resubmission; Ageing & Reconciliation.
* **Flows:** Eligibility → Pre-auth → Service & Coding → Scrubbing → Claim submission → Remittance → Denial appeal / Reconciliation.
* **Saudi Alignment:** **CHI / NPHIES** & **SBS V3.0** 4-layer audit control (clinical evidence, coding, chargemaster versioning, technical validation).

### Module – Purchase & Inventory (Materials Management)

* **Status (20 Dec 2026):** ~90% built – gaps: SFDA RSD scanning at goods receipt.
* **Screens:** Purchase Requisitions (PR); RFQ & Vendor Quotations; Purchase Orders (PO) & Multi-Level Approvals; Goods Receipt Note (GRN) & Quality Check; Consignment Stock; Inter-Store Indents & Transfers; Stock Adjustments, Physical Count & Expiry Alerts; Vendor Master & Evaluation.
* **Flows:** Indent/PR → Approval → RFQ → PO → GRN → Main Store → Sub-Store/Ward → Consumption → Supplier Invoice.
* **Saudi Alignment:** **SFDA RSD** GLN & 2D GS1 DataMatrix scanning at GRN, Transfer, and Return.

### Module – Finance & General Ledger (Accounting)

* **Status (21 Dec 2026):** ~80% built (21 Dec) – petty cash (FA5), chart of accounts, cost centres, periods, journal vouchers (GL1), automatic postings from billing / payments / stores / payroll (GL2), stock cost, bank reconciliation, close checklist (GL3), income statement, balance sheet, ZATCA VAT return boxes (GL4); gaps: fixed assets & depreciation, budgeting outside HR, cash-flow statement, zakat worksheet.
* **Screens:** Chart of Accounts & Cost Centers; Automated Sub-Ledger Posting (Billing, Pharmacy, Inventory, Payroll); Accounts Receivable (AR) & Accounts Payable (AP); Bank Reconciliation; Fixed Assets & Depreciation; Budgeting; Financial Statements (P&L, Balance Sheet, Cash Flow); VAT Return Filing.
* **Flows:** Operational transactions → Auto-journal entries → AP/AR settlement → Bank rec → Period close → Financial & VAT reports.
* **Saudi Alignment:** **ZATCA** VAT return reconciliation & **SOCPA / IFRS** Saudi accounting standards.

### Module – HR, Payroll & Clinical Credentialing

* **Status (21 Dec 2026):** ~85% built (21 Dec) – HR file, approvals engine, leave (HR1), positions and department budgets, Saudization (HR2), recruitment to onboarding (HR3), payroll with GOSI / WPS / loans (HR4), appraisals, probation, training / CME, discipline, letters (HR5), separation and end of service (HR6), licences; gaps: attendance / biometrics and rosters feeding payroll, Qiwa / Mudad / GOSI interfaces, monthly end-of-service provision.
* **Screens:** Employee Master (National ID, Iqama, Passport, Contract, Bank IBAN); **Clinical Credentialing** (SCFHS licence, BLS/ACLS, delineated privileges, expiry alerts); Attendance, Biometrics & Shift Rostering (ward/ER/OT); Leave & End-of-Service Benefits (EOSB); Payroll Processing, Allowances & Deductions; Recruitment & Performance Appraisals.
* **Flows:** Onboarding & Credentialing → Roster & Attendance → Monthly Payroll Run → Bank / WPS Transfer → Payslips & GL Posting.
* **Saudi Alignment:** **MHRSD** compliance—**Mudad / WPS** salary file upload (before the 10th of the month, 90% compliance threshold, SAMA-licensed bank transfers only), **Qiwa** contract-salary sync, **GOSI** social insurance calculations, **Muqeem** Iqama tracking, and **CBAHI ESR HR.5 / MS.7** SCFHS licence enforcement.

### Module – Biomedical & Asset Management

* **Status (23 Dec 2026):** ~85% built – see Built below.
* **Built (23 Dec 2026):** ~85% – BIT-1 … BIT-7 (register / acceptance / tags, AMC / CMC contracts, PM / calibration work orders, service desk for every user, software licences, SFDA recalls / condemnation / disposal / depreciation, KPIs). Not yet: network discovery, RFID, live SFDA NCMDR.
* **Plan (23 Dec 2026):** widened to *Biomedical, IT & Asset Management* – BIT-1 register / acceptance / tags, BIT-2 warranty / AMC / CMC, BIT-3 PM / calibration / electrical safety, BIT-4 service desk tickets to Biomedical and IT for every user, BIT-5 software licence register, BIT-6 SFDA recalls / condemnation / disposal / depreciation, BIT-7 KPIs (`IMPLEMENTATION_PLAN.md` → *BIT*; for OpenCode).
* **Screens:** Medical Equipment Registry (serial, warranty, AMC/CMC, UDI); Preventive Maintenance (PM) & Calibration Schedules; Breakdown Tickets & Repair Logs; Equipment Utilization & Condemnation.
* **Flows:** Asset receipt → Tagging → Scheduled PM/Calibration → Breakdown ticket → Repair/Vendor escalation → Closure.
* **Saudi Alignment:** **CBAHI FMS** biomedical PM/calibration compliance; **SFDA** medical device recall & safety alerts.

### Module – Housekeeping, Laundry & Facility Management (FMS)

* **Status (23 Dec 2026):** ~85% built – bed cleaning; HK-1 cleaning schedules (risk-based rounds, checklist, inspection by another person, re-clean); HK-2 linen par levels, issues, soiled batches with thermal disinfection; HK-3 healthcare waste by colour category, 24-hour storage limit, MWAN-licensed transporter manifests closed with the treatment certificate; HK-4 facility rounds (HVAC / medical gas / power readings opening work orders), monthly generator load tests, Facilities team on the service desk. Gaps: pest control, laundry costing, BMS / sensor feeds.
* **Screens:** Bed Turnaround & Terminal Isolation Cleaning; Laundry & Linen Inventory (dirty collection, wash, sterile/clean issue); Facility Maintenance Work Orders (HVAC, medical gases, power); Hazardous / Biomedical Waste Tracking.
* **Flows:** Discharge/Ticket → Task assignment → Execution & sign-off → Bed/Asset ready.
* **Saudi Alignment:** **CBAHI FMS & IPC** (isolation terminal cleaning, medical gas/fire safety logs, MOH biomedical waste manifest).

### Module – Ambulance & Fleet Management

* **Status (22 Dec 2026):** ~85% built (AMB-1 to AMB-7, by OpenCode, 21–22 Dec) – fleet register and readiness checks, transport requests and dispatch board, crew rostering with competence checks, transfer record (ePCR) and handover, vehicle stock and transport charges, maintenance / fuel / compliance, KPIs; gaps: GPS / AVL, EHALA / SRCA / Najm integrations, air ambulance.
* **Screens:** Ambulance Equipment & Medication Checklists (built); Fleet Register, Readiness Check History (built); Dispatch & Emergency Requests; Trip Logs, Paramedic Handover & Billing; Vehicle Maintenance.
* **Flows:** Request → Dispatch → Pick-up & en-route vitals → ER handover → Trip billing.
* **Plan (22 Dec 2026):** AMB-2 requests & dispatch board · AMB-3 crew, shifts & competence (SCFHS, BLS/ACLS) · AMB-4 transfer record & handover (MOH IFCT, RSTP, CBAHI PT) · AMB-5 charges & vehicle stock · AMB-6 maintenance, fuel, Istimara / insurance / Fahas, Najm accidents, disinfection · AMB-7 KPIs – see `IMPLEMENTATION_PLAN.md` → *AMB – Full Ambulance & Fleet module*.

---

## 5. Governance, Patient Engagement & Platform Core

### Module – Quality, Patient Safety & Infection Control

* **Status (21 Dec 2026):** ~75% built – incidents, HAI, isolation, KPIs, antibiogram (MB), ADR reports (CP5), lab QC (LQC); gaps: hand hygiene audits, accreditation checklists.
* **Screens:** Occurrence Variance Reporting (OVR – anonymous, medication errors, near misses); Root Cause Analysis (RCA) & CAPA; Sentinel Events; Infection Control Surveillance (HAI, isolation, hand hygiene, antibiogram); Accreditation Checklists & Quality KPIs.
* **Flows:** Incident reported → Triage & Investigation → RCA & CAPA → Closure & Trend analysis.
* **Saudi Alignment:** **CBAHI ESR** (OVR/RCA, sentinel events, IPC); **MOH HESN** & **SFDA Saudi Vigilance** (ADR reporting); **HIMSS Stage 7** outcomes governance.

### Module – Privacy & Data Governance (PDPL)

* **Status (20 Dec 2026):** ~75% built – gaps: 72-hour breach notification register.
* **Screens:** Privacy Notices & Granular Consents; Data Subject Access Requests (DSAR); Data Retention & Disposal Rules; **72-Hour Breach Notification** Register & Assessment.
* **Flows:** Consent capture → Access/DSAR request → Verification & fulfilment; Breach detected → Risk assessment → 72h **SDAIA DGP** & patient notification.
* **Saudi Alignment:** Full **SDAIA PDPL** compliance for sensitive health data.

### Module – Patient Portal & Mobile Apps

* **Status (23 Dec 2026):** ~65% built (P-1 … P-9: discharge summaries, satisfaction surveys with NPS, PHQ-9 / GAD-7 / pain questionnaires with self-harm alerts; P-1 … P-6) – web portal for phones (installable, bilingual): activation by a front-desk code after an ID check, lockout and idle timeout, appointments booked / cancelled through the front-office rules, results after a release delay with sensitive sections held, current medicines, bills with payment requests, proxy access for own children under 18, privacy notice at activation, audited views. Waiting on agreements: Nafath sign-in, payment gateway (mada / Apple Pay / STC Pay capture), SMS. Gaps: PROs / satisfaction surveys, discharge summaries, native doctor / nurse apps.
* **Screens:** Appointment Booking & Telehealth; Lab/Radiology Results & Discharge Summaries; Medication Lists & Refills; Online Bill Payment; Patient Education & Patient-Reported Outcomes (PROs) / Satisfaction Surveys; Doctor & Nurse Mobile Apps.
* **Flows:** Nafath/OTP login → View records / Book / Pay / Submit PROs → Sync with EMR.
* **Saudi Alignment:** **HIMSS EMRAM Stage 6–7** patient engagement & PROs; **Sehhaty** ecosystem alignment; **Nafath** authentication.

### Module – Reports, MIS & Business Intelligence (BI)

* **Status (23 Dec 2026):** ~75% built – executive dashboards plus R-1 report builder (six datasets, group / measure or list, filters, saved and shared reports, CSV / print, patient identifiers behind a privilege) and R-2 monthly MOH statistical return (beds, occupancy, ALOS, turnover, gross / net death rate, OP / ER, operations, deliveries, tests; approved by a second person, frozen, submission reference). Gaps: NPHIES denial analytics, 12-month trended clinical analytics.
* **Screens:** Executive Dashboards (Occupancy, ALOS, ARPOB, Revenue, Collections); Clinical Outcomes & Safety KPIs; ER & OPD Wait Times; NPHIES Denial Analytics; Inventory & Expiry Reports; Custom Report Builder.
* **Saudi Alignment:** **MOH** monthly statistical returns; **HIMSS Stage 7** 12-month trended clinical & operational analytics.

### Module – Master Setup, User Management, Security & Interoperability

* **Status (21 Dec 2026):** ~85% built – security audit and hardening (21 Dec: script-call tokens, cross-site refusal, rate limits, server-side sessions, per-tab sign-in, sign-out on browser close, upload content checks, CSV and SSRF protection); gaps: SNOMED CT, full FHIR API, SIEM export.
* **Screens:** Facility, Department, Clinic & Bed Masters; Clinical Code Sets (ICD-10-AM, ACHI, SBS V3.0, LOINC, SNOMED CT, SDC, GTIN/GLN); Bilingual EN/AR RTL UI & Patient Documents; Role-Based Access Control (RBAC) & MFA; Immutable Audit Trail & SIEM Export; Backup, Standby & Disaster Recovery; Integration Engine (**HL7 v2, FHIR R4, DICOM, REST APIs**).
* **Saudi Alignment:** **NCA (ECC / CCC / DCC)** KSA data residency, encryption at rest/in transit, SIEM, MFA, and DR; **NHIC / SeHE** & **NPHIES** FHIR interoperability.