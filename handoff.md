# handoff.md — Session handoff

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

*Ḥayāh. Covers the whole project, 03 → 21 Dec 2026: plan phases 0–59d, front-office outpatient flow, M1–M4 maternity, NICU, dietary, dialysis, AMB-1, vision catalogue.*
*Sources: `CLAUDE.md`, `Daily Development/Daily Update.md`, `IMPLEMENTATION_PLAN.md`, `README.md`, `API.md`,
`DATABASE.md`, the git history.*

| If you need… | Read |
|---|---|
| Conventions and what exists | `CLAUDE.md` |
| Every phase in detail | `IMPLEMENTATION_PLAN.md` |
| Every route | `API.md` |
| Every table | `DATABASE.md` |
| Features for users | `README.md` |
| UI rules | `DESIGN.md` |
| Structure, security, deployment | `ARCHITECTURE.md` |
| Rules for coding agents | `AGENTS.md` |
| Test strategy | `TESTING.md` |
| The conversation itself | `Daily Development/Daily Update.md` |
| Saudi-aligned enterprise HIS target module catalogue | `vision.md` |

---

## 01 · The goal

Build a full **hospital management information system (HMIS)** for a private hospital. The 34-module target
roadmap is at the bottom of `CLAUDE.md`: PAS, OPD / IPD / ER, nursing, pharmacy, LIS, RIS, OT, dental, IVF,
oncology, maternity, ICU, mortuary, CSSD, blood bank, RCM, insurance, finance, supply chain, HR, quality,
coding, telemedicine, portal, BI, integrations (HL7 / FHIR / DICOM) and compliance.

- **Stack:** Python / Flask + SQLite, Jinja templates, plain JavaScript and pytest; no other dependencies. It runs
  on one machine or a LAN server.
- **Repository:** private GitHub repo **MYHIS**, branch `main`. `instance/` (database, uploads, logs) is never
  committed.
- **How work is done:** the user asks for features in chat, often with real hospital workflow in mind ("check how
  existing hospitals do it"). Each one is built as a phase:
  1. Implement.
  2. Write tests.
  3. Check it in the browser on a throwaway database.
  4. Update the docs.
  5. Run the full suite.
  6. Commit and push.
- **Standing instruction (09 Dec):** *"continue the development (next phases), auto commit everything to GitHub
  (after each phase)"*.
- **Other user rules:**
  - Never put the admin password in chat or files.
  - Update the daily log together with the other documents at each phase / push (user, 15 Dec).
  - Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## 02 · Current state

- **24 Dec, newest (sections 95–105):** all on `main`, 510 tests, `main` is the only branch. Attendance, ICU 2, kiosk, finance and staff
  mobile (95); vision for a multi-facility group (96); database adapter on SQLite, 57d-1a (97); date calculations for PostgreSQL,
  57d-3a (98); text searches for PostgreSQL, 57d-3b (99); `COLLATE`, 57d-3c (100); the last 49 statements, 57d-3d (101); PostgreSQL test server and the list of what it refuses (102); those statements corrected, 57d-3e (103); PostgreSQL schema, 57d-2 (104); PostgreSQL connection, 57d-1b (105). The entries below are older.
- **23 Dec (sections 91–94):** FO-1 … FO-6, housekeeping & facilities, report builder / MOH return, patient portal
  (pushed `c4ead80`); then section 94's clinical / governance gaps – uncommitted, 452 tests, 523 tables.

- `origin/main` is the only branch, last code commit `f66c83b` (four defect fixes, section 74; before it `0695224`
  revenue-report fix, `e25143e` AMB-1 by OpenCode, `d0d931e` Dialysis D1–D3). Nothing uncommitted.
- **Built 20–21 Dec** (sections 24–64): maternity (M2–M4), NICU, rooming-in and newborn referral, adult ICU, clinical
  pharmacy (CP1–CP5), histopathology (HP, HP2), microbiology (MB, MB2), mortuary, medical records, rehabilitation, payer
  contracts / eligibility / prior approval, oncology, patient share, line cancellation and cashier shifts, the finance
  front end (FA1–FA5), the general ledger (GL1–GL4), HR & payroll (HR1–HR6), laboratory quality control (LQC), dietary & nutrition (68, 70), dialysis (69, 71, D1–D3 in 72), and
  security: request hardening (65), the security audit fixes (66), per-tab sign-in and sign-out on browser close (67).
- **Way of working:** the user's standing instruction of 21 Dec 00:40 is to keep building automatically, choosing
  Saudi-market options (recorded in `IMPLEMENTATION_PLAN.md`); in practice the user names the next module (last: "lab
  quality control", then the security work). Before building, check what exists and research Saudi practice online.
- **452 tests** (`.venv/Scripts/python -m pytest -q`, about 55 minutes, all in `tests/test_app.py`). Last full suite:
  section 74 (376 passed, 40 min, temporary files on D: – C: was full; see the gotcha in CLAUDE.md). Tests that build their own app must set `test_client_class = HisClient`.
- **Run:** `.venv/Scripts/python -m flask --app hms run --port 5001 --debug` (dev database
  `instance/hms.sqlite`); Claude's browser pane runs `.claude/launch.json` "hms" on port 5000.
- **Backup:** `flask --app hms backup-db [--to <folder>] [--keep 14]`. **Standby server:** `dr-bundle` (main, hourly),
  `dr-pull --from <share>` / `dr-status` / `dr-restore --into <folder>` (standby); runbook in `README.md`.
  **Worker:** `flask --app hms worker` (hourly bundle + NAS / SAN / S3 copies, downtime sheet, ledger postings `gl_post`).

### Built, by day

| Day | What was built (commits) |
|---|---|
| **03 Dec** | Initial app: patients with configurable registration (~90 fields, MRN, duplicate check, insurance, documents), appointments. Front Office, Master and Personnel modules. User Management with per-menu, per-action privileges. Employees as the basis for doctors and logins. Soft delete plus Deleted Records. Booking before registration. Encounters (check-in / walk-in, OP / ER numbers). Token and bill per encounter. Billing. EMR module. Front office → doctor note. |
| **04 Dec** | Nursing triage and vitals. Vitals / Vital Category masters (mandatory option). Vital Templates (scored assessments, e.g. Morse Fall Scale). Master → Templates form builder and template notes (Nurses Notes, EMR notes). |
| **07 Dec** | Chief Complaint and ICD-10 masters in the EMR entry. Service Master and EMR service orders billed at the front office. Generic → Recommended Dose → Item drug masters and prescribing. Pharmacy OP Panel. Service Management: Laboratory, Radiology, Cardiology worklists (collection → dispatch → acceptance → results → 1–3 authorisation levels; PACS link). Purchase & Inventory (PR → RFQ → PO → GRN → supplier invoice → payment, stock ledger, store requests, transfers, adjustments, vendor contracts / evaluation). OP / IP pharmacy panels with store choice. `CLAUDE.md` and the daily log. |
| **08 Dec** | Allergies (several reactions, NKA, alerts on prescribing / dispensing). Editing a closed visit until 23:59. Lab Sample Log and recollection. Critical lab results (notify → acknowledge → escalate). Drug interaction and duplicate-therapy checks. **IPD phase 1** (admissions, beds, ADT, IP account / IP billing, discharge clearance). EMR Patient view and icon rail. Chief-complaint dropdown. Template notes inside the consultation. EMR entry steps (consultation → orders → medicines → completed). IPD phase 2 (daily round notes, IP medicine orders). Admission orders. Nurse "arrived in bed". Bed Master hierarchy (building → floor → station → unit / room → bed). ADT dashboard, daily census, admission slip and wristband (barcode). |
| **09 Dec** | Documentation set: `DESIGN.md`, `ARCHITECTURE.md`, `DATABASE.md`, `API.md`, `AGENTS.md`, `TESTING.md`, `IMPLEMENTATION_PLAN.md`. Security hardening (CSP, headers, sign-in lockout, password rules, safe redirects, default-deny routes). Then plan phases: **0** backup, indexes, error conventions, local time · **1** `hms/ipd/` package · **2** housekeeping (bed cleaning, later its own module) · **3** transfer requests (permanent / hold / temporary) · **4** IP ward nursing (assignment, shift notes, handover) · **5** MAR · **6** discharge summary · **7** lab barcode labels · **8** rejection statistics · **9** price lists per payer · **11** strict CSP, no inline JS · **10** consignment stock · **14** intake / output · **15** verbal orders (nurse orders, doctor verifies) · **16** patient indents (station sub-store, automatic replacement request). |
| **10 Dec** | **17** encounter types with a fee per doctor · **18** IVF couples and couple visits · **19** IVF treatment cycles, embryology, cryo storage · README and daily-log catch-up · **20** IVF billing packages · **21** IVF donors (screening, vials) · **22** IVF consent forms gating each step · **23** dental chart (FDI odontogram) · **24** Dental Lab workflow · **25** IVF Lab in Service Management (witnessed steps) · `handoff.md`, `GEMINI.md` · **26** witness on embryo freezing / thawing, procedure-room booking · **27** donor-sperm quarantine and retest, IVF expiry reminders · **28** IVF package prices per payer · **29** periodontal chart · **30** dental images, external dental labs, lab costs · **31** ER board, quick registration (unknown patients), bays · **32** ER disposition, ER → admission · **33** ER → IP: ADT notification, bed move, ER charges on the IP account · **34** ER verbal orders, trauma / MLC flags, Code Blue log · **35** ward / room gender check in ADT (shared rooms set to Any: same gender preferred, not required) · **36** merging patient records · **37–41** Operation Theatre: OT tariff and surgery request with estimate, pre-anaesthesia check-up and consents, theatre scheduling and ward pre-op checklist, WHO checklist / anaesthesia record / operation note / recovery, final charge from the operation record, implants and reports. |
| **11 Dec** | Fail-closed route access (`test_every_route_is_classified_for_access`) · **42** Insurance & Claims: pre-authorisation from OT and IVF estimates (`insurance_preauths`), claim submission (`insurance_claims`, `insurance_claim_bills`), remittance reconciliation into `payments` (`insurance_remittances`), disallowance write-offs and payer ageing (`0–30`, `31–60`, `61–90`, `90+`) · **43** Reports & BI: Executive Summary, Bed Occupancy & ALOS (30-day readmissions, mortality), ER Waiting Times vs triage targets, Revenue & Collections and IVF Outcomes (with CSV export and print). |
| **14 Dec** | Rebranded the product to **Ḥayāh** (removed `HMS` suffix across templates, backup manifests and docs), updated `static/logo.png` and `static/logo-mark.png`, and changed the login page subtitle to *Ḥayāh Hospital Information System*. Full workflow check (all pages crawled after every test, browser walk-through); fixed the admission deposit not following the chosen bed. **44** surgery packages per payer (price list tab, flat package in the OT estimate and final charge). Saudi requirements gap analysis (NPHIES, EMRAM, national platforms, CBAHI, PDPL / NCA / ZATCA, Arabic) → **45** patient identifiers (Saudi ID / Iqama check digit, unique matching) and practitioner licences (expiry blocks bookings, visits, admissions) · **46** NCA ECC: tamper-evident audit trail with record-view logging, idle timeout, two-step sign-in (TOTP) · **47** national code sets (SBS, SFDA, LOINC lists and codes on the masters; ICD-10-AM as the diagnosis system) · **48** ZATCA e-invoices, generation side (XML, counter / hash chain, QR data, credit notes, VAT split; signing and Fatoora need onboarding). Future development plan written (`IMPLEMENTATION_PLAN.md`: decisions, phases 49–57, platforms, follow-ups, modules). **50** NPHIES foundation (`nphies.py`, `nphies_fhir.py`): SBS codes on Encounter Types & Bed Categories, `bill_items` SBS/SFDA snapshots, Master → NPHIES setup + payer mapping (`nphies_payers`), FHIR R4 Bundle builders + CHI validator, `nphies_messages` log (`merge.MOVE` updated), and `MockTransport` / `HttpTransport` pluggable dispatch. **51** NPHIES transactions (`insurance_eligibilities`, `elig` blueprint, `ins_eligibility` menu): inline Patient/Encounter/Insurance eligibility checks, Pre-auth send / poll / `Communication` with clinical note & result attachments, Claim dispatch, `PaymentReconciliation` remittance sync into `payments`, and Denied claim Correct & Resubmit (`resubmitted_from_id`, `denial_code`). **52** Closed-loop barcode MAR (`mar.scan_check`, `static/mar_scan.js`, `drug_items.barcode`, `mar_scan_logs`): wristband MRN + item barcode / GS1 GTIN Five-Rights verification, wrong-patient blocking, override reasons, and logged scan/warning audit trail. **53a** Early warning (`ews.py`): NEWS2 scored when vitals are saved (new ACVPU and air / oxygen vitals), escalation alerts for the doctor (header, chart banner, EMR → Early Warning Alerts, acknowledge with action), sepsis screen, Nursing → Early Warning board (ward / ER). **53b** Order sets (`order_sets.py`): Master → Order Sets (services + medicines, suggested by ICD prefix / department); *Use an order set* on the EMR Orders / Medications steps applies the ticked lines through the normal ordering and prescribing checks (alerting medicines left out). **54a** Incident reporting (`incidents.py`): any user reports (user menu; anonymous = no name, audit row without user / address); Quality & Safety → Incidents: investigation, sentinel events with RCA due in 45 days, corrective / preventive actions, closure with lessons. **54b** Infection control (`infection.py`): isolation precautions from the chart shown on every patient list and bed board, terminal clean of the bed, HAI log; Quality KPIs (`kpis.py`) for accreditation evidence. **55** Arabic / RTL (`i18n.py`, own translation layer, no library): per-user language (account, user menu, sign-in page), mirrored layout (logical CSS properties), shell / menus / sign-in / account in Arabic, bilingual patient prints (invoice, discharge summary, prescription, OT / IVF consents with an Arabic consent text, wristband) with the Arabic patient name; Arabic catalogue `hms/translations/ar.json` is a draft for the hospital to review. **56a** Privacy (PDPL) (`privacy.py`): versioned privacy notice in English / Arabic with purposes and legal basis, the patient's record of it (informed / consent given / declined per optional use, withdrawal), banner on the patient record, bilingual form, patient data export (JSON, audited). **56b** Data retention (`retention.py`: schedule off by default, dry run, anonymise inactive patients with holds and blocks, `flask retention-run`) and Downtime View (`downtime.py`: inpatients / ER with allergies, medicines, diagnoses, vitals, results; print, snapshot file, `flask downtime-export`). |
| **15 Dec** | **57a** Disaster recovery (`dr.py`): recovery bundles (code, database, uploads, key, SHA-256 manifest) on the main server; the standby pulls and verifies them (hashes, no planted files, integrity, audit chain with the bundled key, pinned key, chain continuity, suspect on sharp falls), keeps generations, restores the newest good one into a runnable folder; restore banner on every page until dismissed; User Management → Backup & Recovery. **57b** Background job worker (`jobs.py`, `flask worker`, Scheduled Jobs page) running the hourly bundle and downtime sheet; off-site copies (`offsite.py`) to NAS / SAN folders and S3-compatible cloud storage (stdlib SigV4, Object Lock, retries, never prunes uncopied bundles). **57c** HL7 v2 hand-off (`hl7.py`): ADT A28 / A31 / A04 / A01 / A02 / A03 / A11 and ORM^O01 into an outbox, sent by the worker over MLLP with ACKs, in order, with retries; User Management → Interfaces (HL7). 57d PostgreSQL: deferred (the DR setup meets the need; inventory kept). **55b-1/2** Arabic for messages and the front office: flash / RuleError / JSON error texts translated when shown (pattern entries with {0}, {1} … read from the code), script texts via `hmsT()`, front-office page bodies (patients, appointments, encounters, billing, dashboard) and their statuses / field labels in Arabic. Arabic digits typed by users are saved and searched as 0-9. **55b-3** ward and front line in Arabic (nursing, MAR, I/O, ER, EWS, pharmacy, indents, verbal orders, downtime); appointment / visit slips and the token screen bilingual. **55b-4a** EMR and diagnostics in Arabic (EMR chart and worklist, notes, order sets, critical results, laboratory, radiology / cardiology). **55b-4b** dental and operation theatre in Arabic (dental chart, perio, dental lab; OT request to charge, tariff). **55b-4c** IVF in Arabic (couples, cycles, embryology, cryo storage, IVF lab, donors, packages, consents). **55b-5a** inpatients in Arabic (ADT, IP chart, IP billing, Bed Master, housekeeping); admission slip and IP bill bilingual. **55b-5b** insurance, Reports & BI, incidents, infection control, KPIs, privacy and retention in Arabic. **55b-5c** setup screens and inventory in Arabic; whole-app check that no dropdown submits Arabic. 55b complete (IT pages stay English). **58a Blood Bank** (`blood_bank/` package): Master → *Blood Bank Setup* (`bbmaster`, ISBT 128 products, conditional questionnaires & sub-questions with auto-deferral rules, empty blood bag types linked to `inv_stores.is_blood_bank = 1` sub-stores); *Blood Bank → Donors & Screening* (`bbdonor`, `bb_donors` with Saudi ID/Iqama check, 56-day interval & permanent/temporary blocks, public single-use 24h token `bbeq.fill` e-Questionnaire with no PII & strict `Yes/No`/`Choice` validation, manual questionnaire, verification enforcing permanent flag lock, MOH/CBAHI physical exam thresholds); Arabic translations and migration tested (`b7d1d2f`). UI check & 58a→58b bridges (`04f724c`): donation status badges (`inventory.STATUS_CLASS`), `bbdonor.cancel_donation` closing active e-Questionnaire links, patient profile shortcut pre-filling `patient_documents`, and PDPL retention blocking / PII anonymisation for linked `bb_donors`. **58b Blood Bank** (`collection.py`, `processing.py`, `units.py`, `lab_tests.py`): ISBT 128 DIN collection + bag stock + labels; component separation with time limits; Laboratory → Donor Tests (second-user authorise); reactive decision (block donor / repeat test); two-person normal and manual release; Blood Stock. **58c Blood Bank** (`requests.py`, `patient_lab.py`, `issue.py`, `transfusion.py`): requests from EMR / OT, sample receipt, group + antibody screen, wrong-blood-in-tube + two-sample rules, compatibility, reservation, cross-match (Laboratory → Cross-match), issue + emergency issue + return + charging, Nursing → Blood Transfusion bedside two-person scan check, vitals, reactions and recall. **59a–59b-1 CSSD** (`cssd/`): sets, versions, receipts, wash, per-instrument inspection, packing checklist, sterilization loads with CI / PCD / BI, release, sterile store, issue to locations / surgeries / procedure orders, OT use confirmation, positive BI recall. |
| **16 Dec** | **59b-2 CSSD**: daily Bowie-Dick gate on steam sterilizers, weekly machine QC log, instrument repair log (`qc.py`). **Arabic sweep**: 351+ validation messages (`errors` / `problems` / `warnings` / `issues`, problem-check helpers) + nested messages + whole-app page sweep (+101 texts). **59c-1..59c-3 CSSD**: storage bins (`cssd_bins`), put-away / move by scan, surgery reservations; department set requests (`cssd_requests`, `cssd_allocation`) & unused-pack returns; vendor loaner sets (`cssd_loaners`) & OT implant UDI register (`ot_implant_uses`, `cssdloan.implants`). **59d-1..59d-2 CSSD**: non-conformances → Quality incidents, recall workflow with notices & suspect loads, optional SCFHS licence check, CSSD dashboard KPIs, MIS report / CSV, location par levels with shortfall requests. **Reason for visit**: `encounters.chief_complaint` labelled *Reason for visit* and shown only to the doctor. **Front-office outpatient flow**: nurse token call, nurse allergy / NKA & structured personal/social history (`nursing_intake`), doctor structured follow-up (`encounters.follow_up*`), front-office *Doctor completed* queue with conditional *After the doctor* actions (bill services, order print, Rx print, follow-up booking on interval date, admit link), pharmacy Rx print, digits-only mobile validation. |
| **17 Dec** | **`vision.md`** (Saudi-aligned full enterprise HIS module catalogue replacing `until_now.md`) on branch `docs/module-catalogue`, plus 13-document audit and sync. **M1 Obstetrics / ANC OPD** (user approved): pregnancy episodes, ANC visits and the antenatal print (section 22), with all 13 documents synced. |
| **20 Dec** | **M2** maternity risk and antenatal tests · **M3** labour, partograph, delivery, birth registration, neonatal death, early pregnancy loss and MTP · **M4** postnatal care · **N1 / N2** NICU · rooming-in cradle and newborn band · newborn referral billing · **I1 / I2** adult ICU with APACHE II / SOFA · clinical pharmacy **CP1–CP5** · histopathology **HP / HP2** · microbiology **MB / MB2** · mortuary · medical records · rehabilitation · payer contracts, eligibility, prior approval · `vision.md` status column. |
| **21 Dec** | Oncology · patient share (CHI) · line cancellation and cashier shifts · **FA1–FA5** receipts, discount authority, advances, corporate credit, card / bank reconciliation, petty cash · **GL1–GL4** chart of accounts, journals, automatic postings, stock cost, bank reconciliation, statements, VAT return · **HR1–HR6** HR file, approvals engine, leave, workforce budget, recruitment, payroll (GOSI / WPS), performance, separation · **LQC** lab quality control (Westgard, EQA, turnaround) · **DIET** dietary & nutrition · **HD** dialysis (serology, Kt/V, water; D1–D3 EMR order, recurring booking, session visit, sectioned Dialysis bill) · **AMB-1** ambulance fleet register and shift readiness checks. |

### Modules in the app today

Front Office · **Emergency** · **Quality & Safety** · **Privacy (PDPL)** · **Operation Theatre** · ADT · IP Billing · **Insurance & Claims** · Housekeeping · Nursing · EMR · **Obstetrics (Antenatal Care)** · **IVF Management** · **CSSD** · Service Management (Laboratory,
Radiology, Cardiology, **IVF Lab**, **Dental Lab**) · Pharmacy · **Blood Bank** · Purchase & Inventory · Master · Personnel · **Reports & BI** ·
User Management. The full menu list is in the `README.md` modules table.

### Not built yet

- **Plan phases 12–13:** integration foundation, then real LIS / PACS interfaces (HL7, DICOM). Only when an
  integration is confirmed.
- **The full plan** is in `IMPLEMENTATION_PLAN.md` → *Future development plan*: pending decisions, planned phases
  49–57, national platforms, follow-ups (Track B), roadmap modules (Track C), recommended order.
- **Saudi readiness still open:** ZATCA stamp and Fatoora connection (49), live CHI sandbox tests for NPHIES (51),
  the hospital's real retention periods (56b rules are off); Yaqeen, SCFHS, Wasfaty, SeHE,
  Sehhaty / SEHA, MOH reporting after agreements.
- **Roadmap gaps** (see `vision.md` for the full Saudi-aligned enterprise catalogue): maternity / NICU (M1 ANC OPD built; delivery, partograph, birth registration, postpartum and NICU remain), ICU, mortuary, oncology, dialysis, rehabilitation, dietary, home care, HR / payroll, finance / GL, patient portal, telemedicine, SMS / WhatsApp reminders.
- **Known follow-ups from built phases:** dental lab charges to Payables and an X-ray viewer; price lists for
  consultation fees and bed charges; undoing a merge on screen; OT op-note print, histopathology orders, packages with
  stay days / several procedures / per room; MFA QR and recovery codes; off-site audit hash; LOINC panels, SNOMED CT,
  AR-DRG; a duplicate-patient list; insurer master with VAT numbers; NEWS2 SpO₂ Scale 2, a paediatric score (PEWS),
  maternity score (MEOWS), re-scoring when a diagnosis is added later; Arabic follow-ups (dropdown-list values, other
  prints such as lab / imaging reports and estimates, Hijri dates, Arabic plural forms); order sets with
  per-line choices (e.g. one of two antibiotics), nursing orders and specialty folders; device-days and device-associated
  infection rates (CLABSI per 1000 line-days), alert organisms from lab results, KPI targets and trends.
- **Access:** these menus are granted by hand; only admin has them today:
  - `cssd_process` (CSSD → Sterile Processing; `cssd_setup` and `cssd_requests` were granted on upgrade)
  - `bb_donors`, `bb_collection`, `bb_processing`, `bb_stock`, `bb_requests`, `lab_donor_tests`, `lab_crossmatch` (Blood Bank & Lab blood bank; `bb_master` and `nursing_transfusion` were granted on upgrade)
  - `ivf_cycles`, `ivf_embryology`, `ivf_packages`, `ivf_donors`, `ivf_consent_forms`
  - `dlab_orders`, `dlab_work`, `ivflab`
  - `nursing_assign`, `patient_merge`
  - `ot_requests`, `ot_pac`, `ot_schedule`, `ot_preop`, `ot_case`, `ot_billing`, `ot_reports` (OT Tariff `ot_tariff` was granted on upgrade to Service Master users)
  - `bi_overview`, `bi_occupancy`, `bi_er`, `bi_revenue`, `bi_ivf` (Reports & BI)
  - `audit_trail` (User Management → Audit Trail: log, chain check, idle timeout and two-step policy)
  - `incidents` (Quality & Safety → Incidents: for the quality / risk manager; reporting itself is open to everyone)
  - `infection_control`, `quality_kpis` (Quality & Safety: infection control team, quality manager; isolation itself is started by doctors and nurses from the chart)
  - `einvoicing` (Master → E-invoicing (ZATCA): seller details, on / off)
  - `dr_backup` (User Management → Backup & Recovery: create bundles, dismiss the restore notice), `jobs`
    (Scheduled Jobs) and `hl7` (Interfaces (HL7)).
  - `privacy_notice`, `privacy_retention` and `privacy_consents:export` (Privacy (PDPL): the notice text for the data protection officer; exporting a patient's data; the retention schedule). View / record / print of `privacy_consents` was granted on upgrade to whoever registers patients; `downtime` (view / print) to Vitals and EMR users.
  - (Order sets: `order_sets` was granted on upgrade to Templates (`form_templates`) users.)
  - (Early warning: `nursing_ews` was granted on upgrade to Vitals users, `emr_ews` view / acknowledge to EMR view / consult users.)
  - (The Emergency menu `er_board`, `adt_requests:acknowledge`, and Insurance & Claims `ins_preauth` / `ins_claims` were granted on upgrade.)

## 03 · Files involved

```
hms/
  __init__.py   app factory, CSRF, Jinja globals, blueprint registration
  db.py         get_db, migrate() (EXTRA_COLUMNS, EXTRA_INDEXES, had_<table> upgrade grants), seeds, audit, backup
  schema.sql    all tables (CREATE TABLE IF NOT EXISTS)
  modules.py    MODULES: menus, actions, blueprint/endpoint mapping; can() / require() / @requires; default deny
  errors.py     RuleError, @json_endpoint, error pages
  auth.py · users.py · employees.py · doctors.py · settings.py · fields.py (registration fields, dropdown lists)
  patients.py · appointments.py · encounters.py · encounter_types.py · billing.py · price_lists.py · dashboard.py
  emr.py · orders.py · clinical_notes.py · form_templates.py · clinical_master.py · allergies.py · interactions.py
  nursing.py · nursing_shift.py · assessments.py · vitals_master.py · mar.py · intake_output.py · verbal_orders.py · indents.py
  ipd/ (__init__ helpers, setup = Bed Master, emr, adt_views, billing, housekeeping, transfers, summary)
  diagnostics.py · lab.py · lab_rejections.py · imaging.py · diag_master.py · critical.py · services.py · barcode.py
  drugs.py · pharmacy.py · inventory.py · inv_master.py · purchase.py · receiving.py · payables.py · stock.py · vendors.py · consignment.py
  ivf.py · ivf_cycles.py · ivf_billing.py · ivf_donors.py · ivf_consents.py · ivf_lab.py
  dental.py · dental_lab.py · recycle.py · master.py
  er.py (Emergency: board, quick registration, disposition, ER → IP, flags, Code Blue) · merge.py (merging records)
  ot.py · ot_tariff.py · ot_pac.py · ot_schedule.py · ot_case.py · ot_billing.py (Operation Theatre)
  insurance.py (Insurance & Claims: pre-authorisation, claim submission and reconciliation) · nphies.py · nphies_fhir.py (NPHIES settings, payers, FHIR builders, message log) · reports.py (Reports & BI)
  identity.py (Saudi ID / Iqama, licences) · security.py (HMAC audit chain, view log, MFA, idle timeout) · codesets.py (SBS / SFDA / LOINC) · einvoice.py (ZATCA)
  ews.py (NEWS2, sepsis, alerts) · order_sets.py · incidents.py · infection.py · kpis.py
  i18n.py (EN/AR RTL, translations/ar.json) · privacy.py · retention.py · downtime.py · dr.py · offsite.py · jobs.py · hl7.py
  blood_bank/ (__init__, masters, donors, collection, processing, units, lab_tests, requests, patient_lab, issue, transfusion)
  cssd/ (__init__, masters, process, qc, requests, loaners, quality, dashboard)
  templates/ (one folder per area, incl. blood_bank/, cssd/) · static/ (style.css, logo.png, logo-mark.png, common.js, pages.js, api.js, emr_entry.js, emr_flow.js, orders.js, prescribe.js, notes.js, form_designer.js, registration.js, inv_lines.js, lab_scan.js, mar_scan.js, bb_questionnaire.js)
tests/test_app.py     every test (452 tests)
docs                  CLAUDE.md, README.md, API.md, DATABASE.md, DESIGN.md, ARCHITECTURE.md, AGENTS.md, TESTING.md,
                      IMPLEMENTATION_PLAN.md, handoff.md, GEMINI.md, vision.md, Daily Development/Daily Update.md
instance/             dev database, uploads, logs (never committed)
```

## 04 · What changed: the rules the code now follows

**Access and security**
- One blueprint per area, and every menu is in `MODULES`.
- Every route needs a signed-in user, and a menu's pages need its *view* privilege. Other actions are checked with
  `@requires(menu, action)`.
- New menus are granted to existing users in `migrate()` behind a `had_<table>` check, unless they are specialist
  roles granted by hand.

**Database**
- New tables go in `schema.sql`, new columns in `EXTRA_COLUMNS`, and child-row indexes in `EXTRA_INDEXES`.
- Seed functions fill only empty tables.
- Times are stored with `datetime('now', 'localtime')`.
- Records entered in error are soft-deleted (`recycle.py`); masters use an *Active* flag instead.
- Clinical and billing rows copy names, codes and prices at the time they are saved, so later master changes
  never rewrite history.

**Pages and scripts**
- Every POST form carries `_csrf`, and write actions call `audit()`.
- No inline JavaScript (CSP `script-src 'self'`): behaviours live in `static/common.js` (`data-` attributes) and
  page scripts in `static/pages.js`. Server data reaches scripts through `<script type="application/json">`.
- Business rules refuse with `raise RuleError("why and what to do", back=url)`: the change is rolled back, the
  message flashed, and the user sent back. Script endpoints use `@json_endpoint`.

**Billing**
- `price_lists.resolve()` is the single price rule for services and items.
- Consultation fees come from the doctor's fee for the encounter type.
- Inpatients post to the running IP account; IVF cycles post to an IVF bill (IVB numbers).

**Visits and clinical workflows**
- **Encounter types:** OP / ER / IP drive the visit number and behaviour. A couple-visit type opens one encounter
  for each partner. A closed visit can be edited until 23:59 of its closing day.
- **IVF:**
  - Cycle states: Planned → Stimulation → Culture → Transferred → Completed.
  - Every embryo must end as transferred, frozen, discarded or arrested before the cycle can complete.
  - Each step needs its signed consent first. Donors are anonymous to recipients (DNR code only).
  - IVF Lab steps need a witness who is not the person doing them.
- **Dental:**
  - Teeth use FDI numbering and are stored in ascending order with a scope (full mouth, arch, quadrant).
  - A treatment marked done becomes a service order; per-tooth treatments bill quantity = number of teeth.
  - A lab case can't be dispatched before every technician task is done and the last try-in was approved.

## 05 · What failed + why (dead ends: ruled out)

**Bugs found and fixed**
- **Appointment form lost the selected patient (08 Dec).**
  - Cause: the search box and the *Change* button were inside one `<label>`. A click on a search result also
    "clicked" Change and cleared the patient, while a CSS rule kept the box looking selected.
  - Fix: no buttons inside labels. The walk-in form had the same pattern and was fixed too.
- **Orders silently lost (08 Dec).** A doctor listed services but closed the visit without *Place order*.
  - Fix: warn before leaving an unplaced order list, and allow editing a closed visit until 23:59 (later a full
    EMR step flow).
- **Saving notes erased the chief complaint (03 Dec).**
  - Fix: update only the fields that were sent.
- **Abbreviation expansion didn't fire on `keydown` (04 Dec).**
  - Fix: switched to the `input` event.
- **IP bed-charge and intake / output tests failed just after midnight.**
  - Fix: test dates moved further into the past. Tests must not depend on the time of day.
- **Test-helper name clash broke 42 tests (10 Dec).** A new `make_user` / `make_login` silently replaced helpers
  of the same name earlier in `tests/test_app.py`.
  - Fix: renamed to `lab_login`. Grep before naming a helper.
- **Template errors:**
  - Jinja has no `int` (use `x|int`).
  - Jinja has no `extract` filter.
  - A dict key named `items` clashes with `.items()`.
  - Rule: follow redirects in tests, so template errors on the landing page surface.
- **Apostrophes in rule messages are HTML-escaped,** so tests comparing them fail. Write messages that tests
  check without apostrophes ("cannot", not "can't").

**Tooling dead ends**
- **Git on Windows:** the first commit sometimes fails with no error, or `git add` errors because of the ignored
  `instance/` folder. Running the commit again works. Line-ending (LF → CRLF) warnings are harmless.
- **Bash heredocs collapse backslash-newline,** which breaks patches. Write patch scripts to the scratchpad and
  run them with `.venv/Scripts/python`. Plain `python` isn't on PATH.
- **Browser pane:**
  - Print pages (`data-autoprint`) open a print dialog that hangs the hidden pane. Don't open print URLs there;
    test print output in pytest. If it hangs, open a new tab.
  - The demo server runs without debug, so it caches templates. Restart it after template changes and reload with
    a cache-busting query string.
- **The dev server stops when its background shell is cleaned up** (exit code 4). This is not an app error; just
  start it again.
- **Workflow research:** web searches gave only overviews for IVF and dental lab workflows. The modules follow
  standard practice (as described in each module's docstring), not a particular vendor.
- **Ruled out:**
  - Moving to PostgreSQL or adding dependencies now (SQLite with WAL is enough for now; see `ARCHITECTURE.md`).
  - Integration plumbing (phase 12) before a real LIS / PACS integration is confirmed.

## 06 · Next step

> **Newest (25 Dec, section 111):** the foundation for several facilities (E2) is built. Next needs the user: hosting, the questions to ZATCA and CHI, the identity provider; then E3 (pilot with two sites).

> **Newest (25 Dec, section 109):** 57d-4b, 57d-4c and 57d-5 are built; 57d-6 (backup and recovery on PostgreSQL, section 110) too; next the rules and the build of multiple facilities (user: "Do 1 to 6 automatically").

> **Newest (24 Dec, section 105):** 57d-1b is built; when the user agrees, 57d-4 (many writers at once, connection pool, indexes for sorted lists).
> Its 27 rules are written (25 Dec, `IMPLEMENTATION_PLAN.md` → *Phase 57d-4*). Rule 11 is fixed by the number series (section 106); 57d-4a is built (section 107); next is 57d-4b.
> Before that (section 101): when the user agrees, the three 57d-3 items the adapter can't see: loose `GROUP BY` (first list them all),
> NULL order in `ORDER BY`, numbers used as conditions. 57d-1b needs a PostgreSQL test
> server and `psycopg` (user / IT); hosting and the module freeze are still open. The entries below are older.

> **Newest (23 Dec, section 94):** ICU bundles / sedation holds / monitor feed, radiology machine schedule / safety
> screening / dose / actionable-finding calls, oncology radiotherapy / tumour boards / survival, PDPL breach register,
> hand-hygiene and accreditation audits, claims denial analytics, masked names on printed lists, portal discharge
> summaries / surveys / PROs – **not committed**, full suite not run (452 tests). Next: the user decides on commit / push
> and a full run.

> **Latest handover: section 74 (the five defects OpenCode left open), then 73 (AMB-1: fleet register and readiness checks), then 72 (Dialysis D1–D3: EMR order, booking, session visit and sectioned bill), then 71 (HD fixes), then 70 (dietary fixes), then 69 (HD Dialysis & Nephrology), then 68 (DIET Dietary & Nutrition – `b153507`), then 67 (per-tab sign-in, sign-out on browser close), then 66 (security audit: uploads, sessions, CSV, SSRF), then 65 (security hardening of requests), then 64 (LQC laboratory quality control), then 63 (HR6 separation; HR group full suite), then 62 (HR5 performance and development), then 61 (HR4 payroll), then 60 (HR3 recruitment), then 59 (HR2 workforce plan and budget), then 58 (HR1 staff file, approvals engine, leave), then 57 (GL4 statements, VAT return; ledger group full suite), then 56 (GL3 stock cost, bank reconciliation, close checklist), then 55 (GL2 automatic postings), then 54 (GL1 ledger core), then 53 (FA5 petty cash; FA group full suite), then 52 (FA4 card / bank reconciliation), then 51 (FA3 corporate credit), then 50 (FA2 patient advances), then 49 (FA1 receipts, discount authority), then 48 (line cancellation, cashier shifts), then 47 (patient share), then 46 (Oncology), then 45 (HP2 histopathology to Saudi / CAP practice), then 44 (MB2 microbiology over days, panels, cascade, stewardship link), then 43 (payer contracts, eligibility, prior approval), then 42 (rehabilitation), then 41 (medical records), then 40 (mortuary), then 39 (microbiology & antibiogram), then 38 (histopathology & cytology), then 37 (CP5 – clinical pharmacy complete), then 36 (CP4 IV / TPN compounding), then 35 (CP3 controlled drugs), then 34 (CP2 patient's own medicines), then 33 (clinical pharmacy CP1), 32 (ICU I1 + I2), then 31 (newborn referral and billing), then 30 (rooming-in cradle, newborn band), then 29 (N2 NICU growth / screening / summary), then 28 (N1 NICU), then 27 (M4 Postnatal care), then 26 (M3-3 early pregnancy loss & MTP), then 25 (M3 Labour & delivery), then 24 (M2 Maternity), then 23 (Front Office order, unregistered bookings), then 22 (M1 Obstetrics / ANC OPD), then 21 (front-office outpatient flow). Start there; the list below is the older plan.

0. **Paused (user, 21 Dec evening: "we can stop for today"):** don't start new modules automatically; wait for the
   user's next instruction (session closed by the user, 21 Dec night).
   **Current state (21 Dec 2026):** everything (sections up to 74) is on `origin/main`, 376 tests, full suite passed;
   `vision.md` ≈ 72 % built. Front Office gaps that can be built now (listed for the user, not started): doctor
   schedules by weekday with leave / holidays blocking bookings, waitlist, family linking, VIP access control, referral
   appointments, kiosk check-in, no-show report / rules.
   **Ambulance & Fleet (22 Dec):** full module planned (AMB-2 dispatch … AMB-7 KPIs) in `IMPLEMENTATION_PLAN.md` →
   *AMB – Full Ambulance & Fleet module*; not started – build only when the user asks. Next roadmap modules
   (`vision.md` gaps): home healthcare & telemedicine, patient portal, biomedical assets; ambulance slices after AMB-1
   (dispatch / trip log, en-route care / handover / billing, maintenance / reports); dialysis follow-ups
   (monthly lab dashboard, peritoneal / home dialysis); follow-ups: attendance / rosters → payroll, end-of-service provision, fixed assets, lab analyser interface,
   Arabic for master data.
1. **Tell the user:** grant the hand-granted menus (listed under 02) in User Management. Only admin has them today.
2. **Open decisions (asked on 14 Dec, not yet answered):** are prices VAT-inclusive (phase 48's assumption)? May we add
   `segno` (QR image) and later `cryptography` (ZATCA signing)? The tax adviser should confirm the zero-rating rules;
   ZATCA and CHI onboarding and the licensed code lists are the hospital's to start.
3. **Next phase:** follow `IMPLEMENTATION_PLAN.md` → *Future development plan* → *Recommended order*:
   - **Phase 56 is built** (56a notice, consents, export; 56b retention, downtime). The hospital must set the
     retention periods and switch the rules on, and schedule `flask --app hms downtime-export` hourly.
   - **Phase 57a is built** (standby server). The hospital must provide the standby machine, share the bundle
     folder read-only, schedule `dr-bundle` and `dr-pull` hourly, keep both on encrypted volumes, and rehearse a
     restore.
   - **Phase 57b is built** (worker, off-site copies). The hospital must run `flask worker` as a service, set
     `HMS_DR_DIR`, `HMS_BACKUP_FOLDERS` and / or `HMS_BACKUP_S3_*`, and lock the storage down (PutObject-only key,
     Object Lock, NAS snapshots).
   - **Phase 57c is built** (HL7 v2 to an integration engine). The hospital sets `HMS_HL7_CHANNELS` once the engine
     (e.g. Mirth) is installed.
   - **57d PostgreSQL** is deferred (the DR setup is enough for now): taken up when scale, automatic switch-over or
     hosting policy needs it; it needs `psycopg`, a PostgreSQL test server and the hosting decision; inventory in
     `IMPLEMENTATION_PLAN.md`.
   - **55b is built** (messages / scripts, front office, ward and front line, EMR / diagnostics, dental / OT, IVF,
     inpatients, insurance / reports / quality / privacy, setup screens, plus Blood Bank 58a; IT pages stay English).
     Remaining follow-ups: dropdown-list values, Hijri dates, Arabic plurals, bilingual lab / imaging report prints.
     Rules for new Arabic work: wrap literals in `tr()` / `hmsT()`, give translated `<option>` tags `value="English"`,
     add new modules to `i18n.MESSAGE_MODULES` and statuses to `i18n.variable_texts()`, run `flask --app hms i18n-missing`
     (must be empty). **For the hospital to decide:** confirm the four-part Saudi name labels (Middle name = اسم الأب,
     Last name = اسم الجد) and review the draft Arabic catalogue.
   - **49** (ZATCA stamp & Fatoora) and live CHI sandbox runs for **51** once ZATCA / CHI onboarding completes.
4. **Starting a phase:**
   1. Read `CLAUDE.md` and the closest existing feature; check the plan entry and write the phase up in full in
      `IMPLEMENTATION_PLAN.md` (replace the *Planned* row).
   2. Build it and its tests (unique helper names; grep first).
   3. Check the pages on the throwaway demo (never `instance/hms.sqlite`).
   4. Update `API.md` (a test requires every route), `DATABASE.md`, `CLAUDE.md`, `README.md`, `IMPLEMENTATION_PLAN.md`,
      this file (02, 06) and the test count in `GEMINI.md`.
   5. Run the full suite, then commit and push (the user asked for a push after each phase).
5. **At each phase / push:** add the day's summary to the daily log; at the end of the day refresh this file's
   sections 02 and 06.

---

## 07 · Session Handover — 2026-12-14 (Antigravity → Claude Code)

### Session Metadata
- **Date / time:** `2026-12-14 15:35 +05:30`
- **Outgoing agent:** Antigravity (Gemini)
- **Incoming agent:** Claude Code
- **Active git branch:** `main` (pushed to `origin/main`)
- **Last pushed feature commit:** `1927489` (`Add closed-loop barcode MAR and five-rights checks (phase 52)`)
- **Earlier commits in this session (`14 Dec`):** `51e43a0` (Phase 51 NPHIES transactions), `24a88d0` (Phase 50 NPHIES foundation)

### Session History & Objective
Completed the Saudi readiness NPHIES track (Phases 50–51, `MockTransport` simulation ready for CHI sandbox onboarding) and implemented **Phase 52 — Closed-loop medication administration (EMRAM 5 barcode MAR)**: Item Master barcodes/GTINs with GS1 DataMatrix parsing, patient wristband MRN verification, medicine barcode checks, full Five-Rights validation, interactive MAR scanner UI, and persistent warning/override logging.

### What Changed (Phase 52 commit `1927489` + handover sync)
- **`hms/schema.sql`:** Added `barcode` to `drug_items`; added `patient_scanned`, `patient_scan_code`, `med_scanned`, `med_scan_code`, `scanned_item_id`, `five_rights`, `barcode_warnings`, `override_reason` to `med_administrations`; created `mar_scan_logs` (`idx_mar_scan_logs_adm`, `idx_mar_scan_logs_pat`).
- **`hms/db.py`:** Added the 9 new columns above to `EXTRA_COLUMNS`, `("mar_scan_logs", "med_administration_id")` to `EXTRA_INDEXES`, and `CREATE UNIQUE INDEX IF NOT EXISTS uq_drug_items_barcode ON drug_items(barcode COLLATE NOCASE) WHERE barcode IS NOT NULL` inside `migrate()` after `EXTRA_COLUMNS`.
- **`hms/merge.py` (line 45):** Added `("mar_scan_logs", "patient_id", "MAR barcode scans")` to `MOVE`.
- **`hms/drugs.py` (lines 13–68, 289–366):** Added `BARCODE_RE`, `_gs1_expiry()`, and shared `parse_barcode()` (handles plain barcodes, EAN-13 ↔ GTIN-14 leading-0 normalization, and GS1 `(01)` GTIN / `(17)` expiry / `(10)` batch/lot extraction); added barcode validation/uniqueness enforcement on `drugs.items()` and `i.barcode LIKE ?` search filter.
- **`hms/mar.py` (lines 12–41, 125–430+):** Added `dispensed_items_map()`, `find_item_by_barcode()`, `_med_matches_item()`, `five_rights_check()` (Patient, Drug, Dose, Route, Time + expired GS1 pack detection), `_log_scan()`, `scan_logs_for()`, `POST /nursing/mar/<int:aid>/scan-check` (`@requires("nursing_mar", "create")`, `@json_endpoint`), hard wristband blocking + `override_reason` gating in `record(aid)`, and audit actions `mar_scan_block`, `mar_scan_warn`, `mar_override`.
- **`hms/static/mar_scan.js` (new):** Client script for `#mar-wb-input` and `#mar-med-input`, `X-CSRF-Token` POST to `mar.scan_check`, live Five-Rights badge updates, auto-opening matched dose `<details>`, filling hidden scan inputs, and revealing `[data-mar-override-wrap]` when warnings trigger.
- **`hms/static/style.css`:** Added `.badge.mar-given` and `.mar-scanner` / `.mar-scan-*` / `.mar-five-rights` / `.mar-verified` / `.mar-scan-alert-*` rules using theme tokens.
- **`hms/templates/master/drug_items.html`, `hms/templates/mar/patient.html`, `hms/templates/mar/_dose.html`, `hms/templates/mar/print.html`:** Added Barcode/GTIN input & display on Item Master, closed-loop scanner panel + Five-Rights bar + Barcode Scan & Warning Log table on MAR patient page, hidden scan inputs & override input on dose form, and verified/warning notes on MAR cells/printouts.
- **`tests/test_app.py` (lines 4378–4402, 9778–9966):** Updated `test_json_helpers_answer_errors_with_json` for POST `mar.scan_check` (`+ 2` count + 401/403/404 JSON checks); added `test_item_master_barcode_and_gs1_parsing`, `test_closed_loop_mar_barcode_and_five_rights`, and `test_closed_loop_mar_migration_old_db`.
- **Docs synced:** `API.md`, `DATABASE.md`, `IMPLEMENTATION_PLAN.md`, `README.md`, `ARCHITECTURE.md`, `CLAUDE.md`, `GEMINI.md`, `handoff.md`.

### Errors Encountered & Root Cause Analysis
1. **Error:** `AssertionError: assert 11 == (9 + 1)` in `test_json_helpers_answer_errors_with_json` (`tests/test_app.py:4380`).
   - **Why it happened:** `@json_endpoint` on `mar.scan_check` brought marked views to 11, while `JSON_HELPERS` only counts the 9 GET helpers (+ `emr.note_form`).
   - **How it was fixed:** Updated `assert len(marked) == len(JSON_HELPERS) + 2` in `tests/test_app.py:4380` and added explicit POST `401`/`403`/`404` JSON checks for `/nursing/mar/.../scan-check` (`tests/test_app.py:4385–4402`). Full suite re-ran and passed (`233 passed in 609.25s`).
2. **Error:** `TypeError: admit_for_test() got an unexpected keyword argument 'bed'`, `IndexError: No item with that key` (`a2["mrn"]`), `400 BAD REQUEST`, and `AttributeError` on `token(client, "/patients")` / `token(client, "/login")` in `test_closed_loop_mar_barcode_and_five_rights` (`tests/test_app.py:9809–9951`).
   - **Why it happened:** `admit_for_test` uses `appt=1/2` rather than `bed=`; `admissions` rows don't carry `patients.mrn`; `relogin()` rotates session CSRF tokens; `/patients` is GET search without `_csrf`; `/logout` requires POST with `_csrf`.
   - **How it was fixed:** Switched to `appt=1`/`appt=2`, queried `patients.mrn`, pulled `_csrf` from `/patients/new`, and POSTed `/logout` with `_csrf` before calling `token(client, "/login")`.
3. **Error:** `sqlite3.IntegrityError: CHECK constraint failed` (`encounters.status`, `bills.status`) and `sqlite3.OperationalError: table admissions has no column named admission_no` / `no such column: status` (`ip_beds`) in scratch demo prep script.
   - **Why it happened:** Ad-hoc SQL in throwaway scratch script used incorrect column/status literals instead of `schema.sql` (`Open`, `Unpaid`, `bed_stays`).
   - **How it was fixed:** Checked `schema.sql` and updated the throwaway scratch script (`scratch/prep_demo.py`); zero impact on repo files.
4. **Error:** `fatal: Unable to create 'D:/My HIS/.git/index.lock': Permission denied` on `git add`/`commit` and `Could not resolve host: github.com` on `git push` inside the Antigravity Windows sandbox.
   - **Why it happened:** Windows sandbox blocks `.git` lock creation and outbound network DNS.
   - **How it was fixed:** Re-ran git write/push commands outside the sandbox (`BypassSandbox: true`).

### Current System State
- **Tests:** `.venv/Scripts/python -m pytest -q` → **233 passed, 0 failed** (`0:10:09`). Verified UI in live Chromium browser against throwaway scratch DB on port `5009` (`1280x800` and `860x900` responsive check, 0 console errors), then stopped the demo server.
- **Working features:** Phases 0–48 and 50–52 are complete on `main`.
- **Blocked / external onboarding:** Phase 49 (ZATCA stamp / Fatoora API) awaits VAT-inclusive vs exclusive decision, `segno`/`cryptography` approval, and ZATCA CSID; Phase 51 live CHI endpoint testing awaits CHI NPHIES onboarding & PKI certs (`MockTransport` passes locally).
- **Running services / added env vars / dependencies:** None. No new packages or environment variables added.

### Key Decisions & Constraints
- Kept non-barcode manual dose recording functional in `mar.record` (`patient_scan_code` and `med_scan_code` optional when scanning wasn't used) so urgent/legacy workflows and Phase 10 MAR tests stay intact; whenever scan codes are sent, strict five-rights checks run, wrong-patient wristbands are hard-blocked unconditionally, and drug/dose/route/time/expiry warnings require `override_reason` + log to `mar_scan_logs` and `audit_log`.
- Indexes on `EXTRA_COLUMNS` (like `uq_drug_items_barcode`) live in `db.migrate()` after `EXTRA_COLUMNS`, never inside `schema.sql`.
- Continue obeying `AGENTS.md` / `CLAUDE.md` rules: never commit `instance/` or `.env`, never invent external packages, keep `script-src 'self'` (no inline JS), classify every route in `hms/modules.py` + `API.md`, register `patient_id` tables in `merge.MOVE`, and only use `MockTransport` for offline NPHIES tests.

### Future Plan & Immediate Next Steps
1. **First action for Claude Code:** Read `handoff.md`, `CLAUDE.md`, `AGENTS.md`, and `IMPLEMENTATION_PLAN.md` (*Future development plan*), verify clean workspace with `git status` and `git log -1 --oneline`, and review `hms/vitals_master.py`, `hms/nursing.py`, and `hms/orders.py`.
2. *(Update: the NEWS2 / alerts / sepsis part was built as phase 53a by Claude Code on 14 Dec; PEWS was left out; order sets were built as 53b – see 06.)* **Next build target — Phase 53 (Clinical decision support, EMRAM 5–6):** Compute NEWS2 (adult) and PEWS (paediatric) early warning scores automatically when vitals are saved (`vitals` / `vital_values`), add ward deterioration alerts / dashboard board + sepsis screen, and implement CPOE order sets (named diagnosis/specialty bundles of `services` + `medications`). Follow the phase workflow: implement → tests in `tests/test_app.py` → throwaway demo browser check → update `API.md`, `DATABASE.md`, `CLAUDE.md`, `README.md`, `IMPLEMENTATION_PLAN.md`, `handoff.md`, `GEMINI.md` → full pytest → commit & push.
3. **Subsequent targets:** **Phase 54** (Quality & safety / CBAHI: incident reporting, infection-control isolation flags & HAI log, quality KPIs), then **Phase 55** (Arabic / RTL), or **Phase 49** / **Phase 51 live CHI run** as soon as ZATCA / CHI credentials arrive.

---

## 08 · Session Handover — 2026-12-15 (Claude Code → next agent)

### Session Metadata
- **Date / time:** `2026-12-15 14:05 +05:30`
- **Outgoing agent:** Claude Code (Opus 5.5)
- **Active git branch:** `main` (tracks `origin/main`)
- **Last pushed commit:** `45f60f8` (`Phase 55b-5b: Arabic for insurance, reports, quality and privacy`)
- **Commits this session (oldest → newest):** `48b0f07` 57a disaster recovery · `0b5cc6f` 57b job worker + off-site
  backups · `826f65e` 57c HL7 v2 + 57d plan · `4b5d764` 55b-1/2 messages, scripts, front office; 57d deferred ·
  `6677a50` Arabic digits → 0-9 · `7faa066` 55b-3 ward / front line · `0c3d3f9` 55b-4a EMR + diagnostics ·
  `35195b2` 55b-4b dental + OT · `fc18cb3` 55b-4c IVF · `502eb2d` 55b-5a inpatients · `45f60f8` 55b-5b insurance /
  reports / quality / privacy.
- **Last feature commit:** `3502b24` (`Phase 55b-5c: Arabic for the setup screens and inventory; whole-app option check`),
  pushed; a docs-only handover commit (`ARCHITECTURE.md`, this file) follows it.

### Session History & Objective
1. Phase 57 (platform): the user asked for a backup server to run the HIS after a crash / ransomware (57a), then
   hourly backups to cloud / SAN / NAS (57b) and the rest of 57 (57c HL7 v2 hand-off; 57d PostgreSQL inventory only).
2. The user asked whether the current setup is enough: answered yes for backup / recovery; 57d PostgreSQL recorded as
   **deferred** (taken up only for scale, automatic switch-over or hosting policy).
3. Phase 55b (Arabic for every page) in slices, each committed and pushed after a full test run: 55b-1 messages and
   scripts, 55b-2 front office, Arabic digits, 55b-3 ward / front line + bilingual patient slips, 55b-4a/b/c clinical
   modules, 55b-5a inpatients + bilingual admission slip and IP bill, 55b-5b insurance / reports / quality / privacy,
   55b-5c setup screens + inventory (built, full suite was running at handover).
4. The user's process decisions this session: keep running the **full** suite before each push (do not switch to
   module-only runs); skip a re-run only when the code / tests fingerprint is unchanged (see *Key Decisions*).

### What Changed
- **New modules (57):**
  - `hms/dr.py` — recovery bundles (`make_bundle`, `verify_bundle`, `pull`, `prune`, `restore`, `log_restore`),
    blueprint `dr` /admin/recovery, CLI `dr-bundle`, `dr-copy`, `dr-pull`, `dr-status`, `dr-restore`.
  - `hms/offsite.py` — NAS / SAN folder copies and S3-compatible upload with stdlib SigV4 (`sigv4_headers`),
    `copy_pending`, `dr_copies`.
  - `hms/jobs.py` — job worker (`flask --app hms worker [--once]`), `scheduled_jobs` + lease, `job_runs`,
    `job_worker`; jobs `dr_bundle`, `downtime_export`, `hl7_send`; page /admin/jobs.
  - `hms/hl7.py` — HL7 v2 outbox (`emit`, `send_pending` over MLLP), page /admin/hl7; hooks in `patients.py`, `er.py`,
    `encounters.create_encounter`, `ipd/adt_views.py`, `orders.place_services`.
  - Schema: `dr_bundles`, `dr_copies`, `scheduled_jobs`, `job_runs`, `job_worker`, `hl7_messages` (`hms/schema.sql`).
- **`hms/i18n.py` (55b), the core of the Arabic work:**
  - `lang()` returns English outside a request (CLI / worker never fails).
  - `message(text)` / Jinja `msg()`: messages stay English in code and are translated when shown (flash in
    `base.html`, `login.html`, `mfa.html`; `error.html`; `errors.json_error`). Pattern keys: f-string values become
    `{0}`, `{1}` (regex `(?P<vN>.*?)`, empty values allowed); a value that is itself a catalogue text is translated.
  - `translate()` with no kwargs now also uses `message()` (pattern entries), so `tr(title)` matches code-built
    titles such as `f"Edit {no}"`.
  - `python_messages()` (ast over `MESSAGE_MODULES`; packages via `__init__.py`; a missing module raises),
    `js_texts()` / `js_catalogue()` (`hmsT('…')` in `static/*.js`, dictionary `#hmsI18n` in `base.html`),
    `screen_texts()` (texts passed to `render_template("inv/…")` in `SCREEN_MODULES`), value lists in
    `variable_texts()`, `clinical_texts()`, `surgical_texts()`, `ivf_texts()`, `inpatient_texts()`,
    `management_texts()`, `setup_texts()`.
  - `request_class()` (`HayahRequest`): Arabic-Indic / Eastern Arabic-Indic digits and `٫` → 0-9 / `.` in every form,
    query and JSON value; keys containing `password` left as typed.
- **`hms/static/common.js`:** `window.hmsT`; busy labels recognise translated Save / Delete / Sign in.
  `hms/static/api.js`, `emr_entry.js`, `form_designer.js`, `mar_scan.js`, `orders.js`, `pages.js`, `prescribe.js`,
  `registration.js`: user-facing literals wrapped in `hmsT()`.
- **`hms/errors.py`:** `json_error` translates its message.
- **Templates:** every module except the IT pages (`dr/`, `jobs/`, `hl7/`, `admin/audit.html`) wrapped in `tr()`;
  statuses / types / gender via `tr(x.status)`; option lists with `value="English"` + `tr(label)`.
  Patient prints made bilingual (`{% set patient_print = true %}` + `bi()`): `appointments/print.html`,
  `encounters/print.html`, `encounters/token_display.html`, `ip/slip_print.html`, `ip/account_print.html`
  (`ip/_account_lines.html` uses `L = bi if bilingual else tr`).
- **`hms/translations/ar.json`:** grew from ~340 to ~5,835 entries (draft Arabic for the hospital to review).
- **`tests/test_app.py`:** new tests `test_dr_*`, `test_sigv4_matches_the_aws_published_example`,
  `test_offsite_copies_to_nas_folder_and_s3_with_retry`, `test_job_worker_runs_due_jobs_once_with_lease_and_retry`,
  `test_hl7_events_outbox_mllp_ack_order_and_retry`, `test_messages_and_script_texts_follow_the_users_language`,
  `test_arabic_digits_typed_by_users_are_saved_and_searched_as_western_digits`,
  `test_ward_pages_in_arabic_keep_english_values_and_slips_are_bilingual`, `test_emr_and_diagnostics_pages_in_arabic`,
  `test_dental_and_operation_theatre_pages_in_arabic`, `test_ivf_pages_in_arabic`,
  `test_inpatient_pages_in_arabic_and_bilingual_admission_prints`,
  `test_insurance_reports_quality_privacy_pages_in_arabic`,
  `test_setup_screens_in_arabic_and_no_page_submits_arabic_values` (walks every no-argument page, 193 pages);
  helper `arabic_pages_keep_english_values(app, client, blueprints, minimum)`; helpers `S3Stub`, `MLLPStub`.
- **Docs:** `API.md`, `DATABASE.md`, `CLAUDE.md`, `README.md` (DR runbook), `IMPLEMENTATION_PLAN.md` (57a–d, 55b
  sections), `GEMINI.md` (test count, Arabic and testing rules), `ARCHITECTURE.md` (section 9 external services,
  section 11 settings, new section 11a language / recovery / jobs), `AGENTS.md` (Arabic UI rule, full-suite rule),
  `TESTING.md` (run time, language / operations / stub layers, rules, gaps), `DESIGN.md` (language and direction,
  bilingual patient prints), `Daily Development/Daily Update.md` (restored after it was found deleted from disk; summaries
  for 11–15 Dec added; the user decided to keep it and update it with the other documents), this file.

### Errors Encountered & Root Cause Analysis
1. **Error:** `assert '1 patient to bill' in …` (`test_emr_service_orders_billed_at_front_office`, `tests/test_app.py`
   ~line 2030). **Why:** wrapping changed `{{ unbilled }} patient{{ 's' … }}` into `tr("%(n)s patient(s) to bill")`, so
   English output changed. **Fix:** `billing/index.html` uses `tr("1 patient to bill") if unbilled == 1 else
   tr("%(n)s patients to bill", n=unbilled)`. Rule: keep English output identical; singular / plural as two keys.
2. **Error:** `assert '2 patients assigned to you' in …` (`test_staff_nurses_get_assigned_patients_write_shift_notes_and_hand_over`).
   **Why / fix:** same as 1, in `nursing/my_patients.html`, `nursing/handover*.html`, `er/board.html`; fixed with
   singular / plural keys. This test was outside the module `-k` filter; only the full run caught it (reason the user
   kept the full suite).
3. **Error:** `assert '<option selected>Emergency</option>' in chart` (`test_er_disposition_and_admission`,
   `tests/test_app.py:7231`). **Why:** options now carry `value="English"`. **Fix:** expectation changed to
   `'<option value="Emergency" selected>Emergency</option>'`.
4. **Error (Arabic only, no test failed):** default not pre-selected in `emr/chart.html:118`, `order_sets/pick.html:33`,
   `ivf/cycle.html:310`; hidden field posted Arabic in `ivf/lab_sheet.html:86`. **Why:** the scratch expression
   wrapper turned `x == (v or 'Days')` / `value="{{ 'Donor' if … }}"` into `tr(...)`. **Fix:** reverted those literals
   to English; added greps (see 06) and the whole-app option test.
5. **Error:** broken templates `{{ 'io-pos' if tot.balance > {{ tr("0 else …") }} < 0 }}` in `io/patient.html`,
   `io/station.html`. **Why:** the scratch wrapper's tag regex `<[^>]*>` ended at a `>` inside a Jinja expression.
   **Fix:** repaired by sed; wrapper regex changed to allow `{{…}}` / `{%…%}` inside tags; grep `{{[^}]*{{ tr(` after
   every wrap.
6. **Error:** `ip/admission.html:113` had `{{ 'disabled title="{{ tr(...) }}"'|safe … }}` (nested). **Fix:**
   `{{ ('disabled title="' ~ tr('…')|e ~ '"')|safe if … }}`.
7. **Error:** JSON dictionary assertion failed (`'"Saving…": "جارٍ الحفظ…"' in page`). **Why:** Flask `tojson` escapes
   non-ASCII (`ج…`). **Fix:** test parses the `#hmsI18n` JSON (`_json.loads`).
8. **Error:** message pattern `Invoice{0} {1} created for {2} service{3}.` didn't match the singular. **Why:**
   placeholder regex `(.+?)` needs ≥1 char; the plural suffix is empty. **Fix:** `(.*?)` in `_pattern_list`.
9. **Error:** `ipd` messages silently not scanned. **Why:** `python_messages` built `hms/ipd.py`, which doesn't exist
   (package). **Fix:** fall back to `ipd/__init__.py`; raise `FileNotFoundError` for a missing module.
10. **57 errors (earlier this session):** `sqlite3.Row` vs tuple comparison (fixed with `tuple(...)`); job test expected
    3 runs, 4 were due at +61 min (expectation fixed); HL7 PV1 test operator precedence (parentheses); long NAS path
    overflowed a table (`.dr-target` wrap class).
11. **Tooling:** browser pane couldn't use a session cookie set by JS once an HttpOnly cookie existed on the host —
    worked around by rendering pages with the Flask test client to static HTML served by `python -m http.server 5004`
    from the scratchpad. A stray `cat > file` without input hung a shell (use the Write tool / Python scripts).

### Current System State
- **Committed and pushed:** everything up to `45f60f8` (all 272 tests passed at that commit).
- **55b-5c committed and pushed after the full suite passed (`273 passed in 934.13s`):** `hms/i18n.py` (`screen_texts`, `setup_texts`, `translate` → `message`, `SCREEN_MODULES`),
  templates under `master/`, `inv/`, `settings/`, `users/`, `employees/`, `doctors/`, `recycle/`,
  `hms/translations/ar.json`, `tests/test_app.py` (new whole-app test), docs (`CLAUDE.md`, `GEMINI.md`,
  `IMPLEMENTATION_PLAN.md`, `README.md`, `handoff.md`). Its targeted tests passed (`i18n or arabic`: 10 passed;
  the new test passed, 193 pages). No uncommitted changes and no failing tests were left.
- **Running services:** none left by this session (demo servers on 5002 / 5004 stopped).
- **New env vars (all optional, documented in README / API.md):** `HMS_DR_DIR`, `HMS_DR_INTERVAL_HOURS`,
  `HMS_BACKUP_FOLDERS`, `HMS_BACKUP_S3_BUCKET` / `_ENDPOINT` / `_REGION` / `_ACCESS_KEY` / `_SECRET_KEY` / `_PREFIX` /
  `_LOCK_DAYS`, `HMS_HL7_CHANNELS`, `HMS_HL7_FACILITY`. Test config keys: `DR_DIR`, `DR_STORE`, `DR_MARKER`,
  `BACKUP_FOLDERS` (fixture `[]`), `BACKUP_S3`, `HL7_CHANNELS` (fixture `[]`). No `.env.example` exists.
- **Dependencies:** none added (stdlib SigV4 and MLLP).

### Key Decisions & Constraints
- **57d PostgreSQL deferred** (user agreed): the DR bundles + hourly off-site copies meet the need.
- **Messages are translated when shown, not when raised** (rejected: wrapping 1,150 `flash(tr(...))` call sites).
- **Data stays English:** dropdowns submit English values (`value="English"`, label `tr()`); a test walks every page.
- **Free text saved as typed**; Arabic digits converted to 0-9 (passwords excepted). Old rows not rewritten.
- **IT pages stay English** (Backup & Recovery, Scheduled Jobs, Interfaces, Audit Trail).
- **Patient handouts are bilingual and fixed** (`patient_print` + `bi()`): invoice, discharge summary, prescription,
  consents, wristband, appointment slip, visit / token slip, token screen, admission slip, IP bill. Lab / imaging
  report prints are **not** bilingual yet.
- **Keep English output byte-identical** when wrapping (tests compare English text); plurals as two keys.
- **Testing rule (user):** run the full suite (~14–17 min) before every push; skip only if the fingerprint of
  `hms/`, `tests/`, `requirements.txt` is unchanged since the last passing run (scratch tool `testgate.py check` /
  `record` in the Claude scratchpad; not committed — recreate if needed: SHA-256 of those files, docs excluded).
- **Open for the hospital:** Arabic name-part labels (Middle name = اسم الأب, Last name = اسم الجد) — confirm or change;
  review of the whole Arabic catalogue (fragment translations on report pages especially).

### Future Plan & Immediate Next Steps
1. **First:** `git status` (expect clean) and `git log -1 --oneline` (55b-5c). Phase 55b is complete; no re-run is
   needed unless code changed (all 273 tests passed at that commit).
2. **Second:** ask the user to choose the next build. Recommended: **Blood bank** (Track C; links to OT blood
   requests / consents, ER, IP transfusions, billing), then CSSD. Alternatives listed in `IMPLEMENTATION_PLAN.md` →
   Track B / Track C, and 55b follow-ups (translate dropdown-list values, bilingual lab / imaging reports, Hijri dates
   with an Umm al-Qura table).
3. **Third:** remind the user of hospital actions: run `flask --app hms worker` as a service, set the backup env vars,
   lock storage (PutObject-only key, Object Lock, NAS snapshots), grant the hand-granted menus (`dr_backup`, `jobs`,
   `hl7` and the others listed in `CLAUDE.md`), and the open decisions (VAT-inclusive pricing, `segno` /
   `cryptography`, ZATCA / CHI onboarding).

---

## 09 · Session Handover — 2026-12-15 evening (Claude Code → next agent)

> Read this section first. It supersedes the *Next* lines of sections 06–08 where they differ.

### Session Metadata
- **Date / time:** 15 Dec 2026, about 13:00 → 22:00 (local).
- **Outgoing agent:** Claude Code (Opus 5.5). The previous agent this morning was Antigravity (58a, `b7d1d2f`, `04f724c`).
- **Branch:** `main` (tracks `origin/main`, private GitHub repo).
- **Last pushed commit:** `31402c5` *Phase 58b-3: Laboratory Donor Tests worklist and separation time limits*.
- **58c-1** (blood requests → cross-match) passed the full suite (**284 passed in 978 s**) and is committed in the
  commit right after `31402c5` (*Phase 58c-1: blood requests, patient sample, compatibility, cross-match and
  reservation*; `git log -1`). Nothing is left uncommitted.

### Session History & Objective
1. Read all project docs → recommended Blood Bank 58b. Wrote the *Phase 58b* plan entry (`IMPLEMENTATION_PLAN.md`).
2. **58b-1** collection (`3a8b5c5`): ISBT 128 DIN (ISO 7064 Mod 37-2 check verified against the published example
   `G123498654321` → `H`), bag issued FEFO from the Blood Bank store, unit in quarantine, 56-day interval, labels.
3. **58b-2** processing (`5ecb88e`): separation, ABO / Rh, TTI results per attempt; user rule: reactive → *Block the
   donor* or *Repeat the test*; user rule: quarantine ends only when every test is non-reactive or by a **two-person
   manual release**; blood stock; fixed 11 actions missing from `modules.ACTIONS`.
4. **58b-3** (`31402c5`): user asked for a per-product separation time limit (8 h FFP / platelets) and for donor tests
   entered in Service Management → Laboratory → **Donor Tests** (results fetched read-only into the Blood Bank).
5. **58c-1** (uncommitted): blood requests from the EMR / surgery request, patient sample (group, Rh, antibody screen),
   wrong-blood-in-tube check, two-sample rule, compatibility matrix, guarded reservation, cross-match; user chose that
   patient grouping / cross-match follow the same *Results entered in* setting (Laboratory → **Cross-match** worklist).
6. User instruction (verbatim): *"Continue building the next phases (even after token reset) automatically Select
   recommended suggestions from online if any clarifications needed Based on Saudi market (MOH, CBAHI, NHIC, CHI,
   ZATCA, SFDA, SDAIA, NCA, HIMSS (EMRAM) ect...)"* – and: write this handover for every section (phase / part).

### What Changed
Committed (58b-1 … 58b-3):
- `hms/blood_bank/__init__.py` – constants (outcomes, reactions, unit statuses, ABO / Rh, TTI results, bag counts,
  discard reasons, result sources), `iso7064_check`, `next_din`, `din_display`, `unit_expiry`, `create_unit`,
  `now_str`, `donor_group_text`, `seed_tti`, `result_source`, `separation_deadline`.
- `hms/blood_bank/collection.py` (new) – `bbcollect`: worklist, `collection_problem`, collect, view, labels.
- `hms/blood_bank/processing.py` (new) – `bbproc`: `tti_state` (only `status = 'Authorised'` rows count; `pending`,
  `to_enter`, `next_attempt`), `group_problem`, `release_problems`, `manual_problems`, separate (limit checked after
  the count / volume checks), grouping, results, decision (block / repeat), release, manual request / verify.
- `hms/blood_bank/units.py` (new) – `bbstock`: stock grid, tabs, unit page, discard, unit label.
- `hms/blood_bank/lab_tests.py` (new) – `bblab`: Donor Tests receive / enter / authorise / return.
- `hms/blood_bank/masters.py` – settings page (FIN, *Results entered in*), Infection Tests master, product
  `separation_hours`.
- `hms/schema.sql` – `bb_settings`, `bb_collections`, `bb_units`, `bb_tti_tests`, `bb_donation_tests`,
  `bb_manual_releases`; `hms/db.py` `EXTRA_COLUMNS` (`bb_units.untested`, `manual_release_id`,
  `bb_isbt_products.separation_hours`, `bb_settings.result_source`, `bb_donation_tests.status / authorised_*`,
  `bb_collections.lab_received_* / grouping_status / grouping_authorised_*`), `migrate()` (`seed_tti`,
  `had_sep_limit` → 8 h starter limits, `had_bb_lab` → old groupings Authorised, `bb_settings` row).
- `hms/modules.py` – menus `bb_collection`, `bb_processing`, `bb_stock`, `lab_donor_tests`; `ACTIONS` + help for
  investigate, close, isolate, hai, record, export, run, resend, release, override, discard, authorise.
- `hms/inventory.py` `STATUS_CLASS` (unit statuses), `hms/i18n.py` (`MESSAGE_MODULES`, `variable_texts`),
  `hms/translations/ar.json` (+≈330 entries), `hms/static/style.css` (`.bb-check`, `.bb-decision-row`, `.bb-late`).
- Templates `hms/templates/blood_bank/`: `collection_list`, `collect_form`, `collection_view`, `labels`,
  `master_settings`, `master_tests`, `processing_list`, `processing_view`, `stock`, `unit_view`, `lab_list`,
  `lab_entry`; `donation.html` (Collect link), master tabs.
- `tests/test_app.py` – `test_blood_bank_58b_collection_din_bag_use_labels_and_interval`,
  `test_blood_bank_58b_processing_reactive_decision_release_manual_and_stock`,
  `test_blood_bank_58b_lab_donor_tests_and_separation_limit`, `test_every_menu_action_has_a_privilege_column`;
  helpers `bb58_passed_donation`, `bb58_collected`, `din_text_in`, `get_din`.
Uncommitted (58c-1):
- `hms/blood_bank/requests.py` (new) – `bbreq` + `bbreqdoc`: request form, shared view / label / cancel, receive /
  reject sample, sample result (Blood Bank mode), select units (guarded reservation), cross-match, release unit,
  `history_conflict`, `request_state`, `candidates`, `for_patient`.
- `hms/blood_bank/patient_lab.py` (new) – `bbxlab`: Laboratory → Cross-match enter / authorise / return.
- `hms/blood_bank/__init__.py` – `compatible`, `bb_setting`, `patient_group`, `selection_group`, `unit_allowed`,
  `release_expired_reservations`, request / sample / cross-match constants.
- `hms/schema.sql` – `bb_requests`, `bb_request_items`, `bb_patient_samples`, `bb_crossmatches`; `hms/db.py`
  `EXTRA_COLUMNS` `bb_settings.sample_valid_hours` (72), `two_sample_rule` (1), `completion_hours` (4),
  `return_minutes` (30).
- `hms/modules.py` (menus `bb_requests`, `lab_crossmatch`; `bbreqdoc` on `emr_patients`; SHARED `bbreqdoc.view /
  label / cancel`; action `issue`), `hms/__init__.py` (blueprints, Jinja `blood_requests_for`), `hms/merge.py`
  (`bb_requests`, `bb_patient_samples`), `hms/retention.py` (last activity + "Open blood request" block),
  `hms/ot_schedule.py` (`blood_ready` in pre-op facts), `hms/inventory.py` (`Completed` class), `hms/i18n.py`,
  `ar.json`.
- Templates: `blood_bank/request_form`, `request_view`, `request_label`, `requests_list`, `xlab_list`, `xlab_entry`,
  `_chart_panel`; `emr/chart.html` (panel include), `ot/request.html` (*Request blood*), `ot/preop.html` (units ready).
- Tests: `test_blood_bank_58c_compatibility_rules`,
  `test_blood_bank_58c_requests_sample_two_sample_rule_crossmatch_and_reservation`; helper `bb58c_stock` (inserts
  Available units directly).
- Docs: `API.md` (678 routes), `DATABASE.md` (213 tables), `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, `TESTING.md`,
  `README.md`, `ARCHITECTURE.md`, `IMPLEMENTATION_PLAN.md` (58b done, 58c entry), this file, daily log.

### Errors Encountered & Root Cause Analysis
1. *Error:* `sqlite3.ProgrammingError: Incorrect number of bindings supplied. The current statement uses 16, and there
   are 15 supplied.` (`hms/blood_bank/__init__.py`, `create_unit`). *Why:* the INSERT listed `created_by` but the
   tuple lacked it. *Fix:* appended `user_id` to the parameters.
2. *Error:* full run for 58b-1: `FAILED tests/test_app.py::test_i18n_catalogue_covers_templates_menus_and_helpers` –
   `AssertionError: assert ['A test is r...release', ...] == []`. *Why:* 58b-2 templates with new `tr()` texts were
   written into `hms/templates/` **while the suite ran**; the coverage test scans the disk. *Fix:* moved those files
   to the scratchpad, re-ran that test (pass), committed 58b-1 alone, moved them back. **Rule:** during a full run,
   only create Python files not yet imported or registered; templates and existing files wait.
3. *Error:* `TypeError: 'builtin_function_or_method' object is not iterable` at `processing_view.html`
   `{% for i in state.items %}`. *Why:* Jinja resolves `.items` on a dict to `dict.items`. *Fix:* key renamed to
   `rows` (`state.rows`; use `x['items']` for dict keys named like methods – also in `requests_list.html`).
4. *Error:* `KeyError: 'items'` at `hms/blood_bank/processing.py:131`. *Why:* a missed `st["items"]` after the rename.
   *Fix:* `st["rows"]`.
5. *Error:* `assert "can't be released manually" in …` failed. *Why:* flashed text is HTML-escaped (`'` → `&#39;`).
   *Fix:* assert on text without the apostrophe, or on `&#39;`.
6. *Error:* `AssertionError: routes missing from API.md` (each part). *Why:* new routes. *Fix:* rows added in `API.md`
   (the test parses `| METHOD | \`path\` | \`endpoint\` |`).
7. *Error:* 58b-3: `assert "at most 3 components" in …` failed. *Why:* the new separation limit was checked before
   the component count, and the test collection was at 00:00 (FFP over 8 h old). *Fix:* limits checked after count /
   volume; `bb58_collected` collects at the current time.
8. *Error:* `assert c2["din"] == f"W1234{yy}000001"` – got `'W000026000002'`. *Why:* the settings POST in the 58b-1
   test sends no `result_source`, which was refused. *Fix:* `masters.settings` keeps the current value when absent.
9. *Error:* 58c-1 test `assert 'value="1"' not in page` failed. *Why:* matched a checkbox `value="1"`. *Fix:* assert
   `name="unit_id" value="…"`.
10. *Error:* browser check showed old templates. *Why:* the demo server (`scratchpad/demo58.py`, port 5003, no debug)
    caches templates. *Fix:* restart the demo. Setting the session cookie from JS fails (HttpOnly) – sign in by typing.
11. *Error:* User Management couldn't grant investigate / close / isolate / hai / record / export / run / resend.
    *Why:* the privilege grid only shows `modules.ACTIONS`. *Fix:* added + test `test_every_menu_action_has_a_privilege_column`.
12. **UNRESOLVED:** about 410 validation messages collected as `errors.append("…")` across the app have no Arabic and
    the coverage test doesn't see them (`i18n.python_messages` reads only `flash` / `RuleError` / `abort` /
    `json_error`). Blood bank ones are translated. Follow-up: extend `python_messages` to `errors.append` and translate.

### Current System State
- **Working:** everything through 58c-1 on `origin/main` (284 tests pass, about 16 minutes); `i18n-missing` = 0.
- **Services:** none running (the throwaway demo `scratchpad/demo58.py`, port 5003, was stopped; never use the dev DB).
- **No new dependencies or environment variables.** Settings live in `bb_settings` (FIN placeholder `W0000`,
  `result_source` Laboratory, sample 72 h, two-sample rule on, completion 4 h, return 30 min).
- **Menus granted by hand:** `bb_collection`, `bb_processing`, `bb_stock`, `bb_requests`, `lab_donor_tests`,
  `lab_crossmatch` (plus the earlier list in `CLAUDE.md`).

### Key Decisions & Constraints
- `bb_donations` statuses are **not** extended (CHECK list → table rebuild); later states live in `bb_units`,
  `bb_collections`, `bb_requests`. `bb_units.status` already allows Reserved / Issued / Transfused / Returned.
- Donors are not patients: donor and patient blood bank tests have their own Laboratory worklists (`bblab`, `bbxlab`)
  instead of the patient lab engine (orders / bills / samples with NOT NULL `patient_id`). Rejected: registering
  donors as patients; relaxing lab tables.
- Results: `bb_settings.result_source` – Laboratory (enter + a different user authorises; Blood Bank shows them
  read-only) or Blood Bank (entered = authorised). Only authorised results count anywhere.
- Patient group only from authorised blood bank samples, never `patients.blood_group`; wrong-blood-in-tube refusal;
  two-sample rule on by default (BSH / AABB practice; hospital may switch it off).
- Reservation is a guarded `UPDATE … WHERE status = 'Available'` (rowcount 1) – keep it for issue too.
- Manual release never with a reactive / indeterminate result; release / authorisation always by a second person.
- Saudi defaults (user: choose recommended options without asking): MOH TTI panel seeded; ISBT 128 labels; CBAHI
  two-person checks; record every choice in `IMPLEMENTATION_PLAN.md`.
- Testing rule: full suite before every push; never write new templates / modify files during a full run.

### Future Plan & Immediate Next Steps
1. `git status` and `git log -1 --oneline`: expect a clean tree at the 58c-1 commit (after `31402c5`).
2. Build **58c-2** per `IMPLEMENTATION_PLAN.md` *Phase 58c*: `bb_issues` (issue slip; charge on issue via the
   product's `service_id` → `orders.place_services(repeat=True)` + `ipd.post_orders`; on a timely return
   `ipd.unpost_order` / cancel the OP order; never block an emergency issue on billing), emergency issue (O red cells /
   AB plasma, `override`), Nursing menu *Blood Transfusion* (wristband MRN + DIN + product scan, second nurse, wrong
   patient blocked and logged like `mar.scan_check`), vitals (pre / 15 min / post), completion within
   `completion_hours`, reactions (`bb_reactions`, investigation), returns within `return_minutes`; fix 58b paths
   (block-after-release → discard Reserved, recall flag on Issued / Transfused; stock discard / expired cover Reserved).
3. Then CSSD, maternity / NICU, ICU, mortuary … in the plan's *Recommended order*, choosing Saudi-recommended options.
4. After every part: tests, `i18n-missing` = 0, demo check, docs (incl. a dated section here), full suite, push.

---

## 10 · Session Handover — 2026-12-15/16 night (Claude Code → next agent): phase 58c-2

### Session Metadata
- **Date / time:** 15–16 Dec 2026, after section 09 (continued automatically per the user's standing instruction).
- **Outgoing agent:** Claude Code (Opus 5.5). **Branch:** `main`.
- **Commits:** `f0c2e48` (58c-1) was the last before this part; **58c-2** is committed right after it
  (*Phase 58c-2: blood issue, bedside check, transfusion, reactions, returns*; check `git log -3 --oneline`).

### Session History & Objective
Finish the Blood Bank: issue reserved blood to the ward, the bedside two-person check, transfusion monitoring,
reactions, returns, charging, and close the 58b gap where a donor blocked after release left issued units untouched.

### What Changed
- `hms/blood_bank/issue.py` (new, blueprint `bbissue` `/blood-bank/issue`, on menu `bb_requests`): `charge` /
  `uncharge`, `emergency_allowed` / `emergency_units`, routes issue, emergency, slip, return_unit, complete, reactions,
  reaction (close with investigation).
- `hms/blood_bank/transfusion.py` (new, blueprint `bbtx` `/nursing/transfusion`, menu `nursing_transfusion` in the
  Nursing module): index, view, check (scan wristband + bag + product + second nurse; logs), start, vitals, end,
  reaction (+ `report_incident` → sentinel incident for Severe / Life-threatening).
- `hms/blood_bank/__init__.py`: `ISSUE_STATUSES`, `VITAL_STAGES`, `REACTION_TYPES`, `REACTION_SEVERITIES`.
- `hms/blood_bank/requests.py`: `page_context` adds issues, issuable cross-matches, emergency units, return minutes.
- `hms/blood_bank/processing.py` `decision()`: Block also discards Reserved units (cross-match cancelled) and sets
  `bb_units.recall_at` / `recall_reason` on Issued / Transfused units (flash asks to inform the doctors).
- `hms/blood_bank/units.py`: discard accepts Reserved (cancels its cross-match); Expired tab / counts include Reserved.
- `hms/schema.sql`: `bb_issues`, `bb_transfusion_vitals`, `bb_reactions`, `bb_bedside_logs`; `hms/db.py`:
  `EXTRA_COLUMNS` `bb_units.recall_at`, `recall_reason`; `had_bb_issues` grant of `nursing_transfusion` (view, edit) to
  `nursing_mar` holders.
- `hms/modules.py` (menu `nursing_transfusion`; `bb_requests` blueprints + `bbissue`), `hms/__init__.py`,
  `hms/merge.py` (`bb_issues`, `bb_reactions`), `hms/retention.py` (open reaction blocks), `hms/i18n.py`, `ar.json`.
- Templates (new): `blood_bank/issue_slip.html`, `reactions.html`, `reaction.html`, `tx_list.html`, `tx_view.html`;
  changed: `request_view.html` (issue / emergency / issued table / return / complete), `requests_list.html`
  (reactions link), `processing_view.html` (grouping time guard), `stock.html`, `unit_view.html` (recall, Reserved).
- `tests/test_app.py`: `test_blood_bank_58c_issue_bedside_check_transfusion_reaction_return_recall`; helpers
  `bb58c_ready_request`, `bb58c_reserve`.
- Docs: `API.md` (692 routes), `DATABASE.md` (217 tables), `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, `TESTING.md`,
  `README.md`, `ARCHITECTURE.md`, `IMPLEMENTATION_PLAN.md` (58c done; next CSSD phase 59), daily log, this section.

### Errors Encountered & Root Cause Analysis
1. *Error:* `TypeError: 'NoneType' object is not subscriptable` at `processing_view.html:65` (`c.grouped_at[11:16]`).
   *Why:* a grouping without a time (test stock helper; possible for migrated rows). *Fix:* the line is shown only
   `{% if c.grouped_at %}`.
2. *Error:* `assert 'without cross-match' in …` failed after the emergency issue. *Why:* the route redirects to the
   issue slip (no flash shown there). *Fix:* the test asserts the slip's `EMERGENCY – NOT CROSS-MATCHED`.
3. Design check: `incidents` has no create helper (reports are inserted in the route) → `transfusion.report_incident`
   inserts the row itself (category *Blood / transfusion*, harm Severe, sentinel, `rca_due` = today + `RCA_DAYS`).
4. **UNRESOLVED (carried):** ≈ 410 `errors.append` validation messages app-wide without Arabic (see section 09).

### Current System State
- Blood Bank 58a–58c complete; tests for this part pass with the related ones (merge, retention, routes, menus,
  i18n); `i18n-missing` = 0; full suite run before the push (see the commit). No servers running; no new
  dependencies or env vars. New settings used: `bb_settings.completion_hours` (4), `return_minutes` (30).
- Grant by hand: `bb_requests` (issue / override for senior staff); `nursing_transfusion` is granted on upgrade to
  MAR nurses.

### Key Decisions & Constraints
- Charge on **issue** (Saudi hospitals bill blood on issue); reversed on a timely or late return (wasted blood is not
  charged to the patient); a billing refusal never blocks an issue (`charge_note` *Not charged: …*).
- Emergency release follows BSH / AABB practice (O RhD-negative unless known positive / male / ≥ 50; AB plasma).
- Bedside check = CBAHI / JCI two-person independent check: scans + a second active user; failures logged and the
  log committed before refusing. Start within 4 h of issue; return within 30 min in the cool box.
- Severe reactions also become sentinel incidents (CBAHI / MOH haemovigilance reporting).
- Rejected: storing a separate transfusion table (one `bb_issues` row carries issue + bedside + transfusion state).

### Future Plan & Immediate Next Steps
1. `git status` / `git log -3 --oneline`: clean tree at the 58c-2 commit.
2. **Phase 59 – CSSD** (central sterile supply), the next module in `IMPLEMENTATION_PLAN.md` → *Recommended order*:
   write the plan entry first (instrument sets / trays, decontamination → cleaning → packing → sterilisation cycles
   with physical / chemical / biological indicators and load release, OT / ward distribution and returns, batch
   traceability to patients via the OT case, recall of a failed load; Saudi MOH / CBAHI infection-control rules,
   AAMI ST79 / ISO 17665 for steam), choose recommended defaults without asking, build in parts with a full suite
   and a dated handover section after each.
3. Then maternity / NICU, ICU, mortuary … in the plan's order; keep the 55b follow-ups and the `errors.append` Arabic
   gap on the list.

---

## 11 · Session Handover — 2026-12-16 (Claude Code → next agent): phase 59a CSSD

### Session Metadata
- **Date:** 16 Dec 2026. **Outgoing agent:** Claude Code (Opus 5.5). **Branch:** `main`.
- **Commits:** `42c58ce` (58c-2) before this part; **59a** is committed right after it (*Phase 59a: CSSD …*;
  check `git log -3 --oneline`).

### Session History & Objective
Start CSSD (phase 59, next in the plan after the Blood Bank). During the build the user asked for: (1) CSSD items
linked to a CSSD sub-store; (2) sets sent to the OR against a surgery or procedure, sets mapped to surgery services,
sets sent to other locations (OPDs, procedure rooms …) and "other possibilities"; (3) their own 8-phase CSSD plan
folded into the existing plan with the Saudi references, without changing it. All three are in this part (the plan
mapping is in `IMPLEMENTATION_PLAN.md` → Phase 59 → *CSSD roadmap*).

### What Changed
- New package `hms/cssd/`: `__init__.py` (constants, `EVENTS`, `log`, `set_copy`, `add_copies`, `pack_expiry`,
  `take_stock`, `cssd_stores`, `seed_store`, `seed_locations`, `seed`), `masters.py` (`cssdmaster`: sets with item
  links and service mapping, machines with BI item, packaging with store item, locations), `process.py` (`cssd`:
  index tabs, receive, wash, pack, new_load, load, load_result, release, early_release, bi, `case_target`, issue
  GET/POST, use, reprocess_expired, copy, label).
- `hms/schema.sql`: `cssd_packaging`, `cssd_sets`, `cssd_set_items`, `cssd_locations`, `cssd_service_sets`,
  `cssd_machines`, `cssd_copies`, `cssd_washes`, `cssd_loads`, `cssd_packs`, `cssd_events`.
  `hms/db.py`: `EXTRA_COLUMNS` `inv_stores.is_cssd`; `migrate()` runs `cssd.seed` (CSSD Sub-Store, 5 items,
  packaging, 5 machines, 4 sets × 2 copies, locations) and grants `cssd_setup` to `services` holders (`had_cssd`).
- `hms/inventory.py` `ITEM_TYPES` + *Instrument*, *CSSD consumable*; `hms/inv_master.py` + template: CSSD flag.
- `hms/ot_case.py` (`cssd_packs`, route `otcase.cssd_use`), `templates/ot/case.html` (packs box),
  `hms/ot_schedule.py` (`sets_needed` / `sets_issued`), `templates/ot/preop.html`.
- `hms/modules.py` (module *CSSD*, menus `cssd_process`, `cssd_setup`; action texts), `hms/__init__.py`,
  `hms/merge.py`, `hms/i18n.py`, `ar.json` (+191).
- Templates `templates/cssd/`: `_setup_tabs`, `master_sets`, `master_machines`, `master_packaging`,
  `master_locations`, `index`, `load`, `copy`, `issue`, `pack_label`.
- Tests: `test_cssd_59a_cycle_store_link_load_monitoring_release_issue_use_recall`,
  `test_cssd_59a_sets_mapped_to_surgery_issued_for_the_case_and_confirmed_in_theatre`; helper `get_db_copy`.
- Docs: `API.md` (717 routes), `DATABASE.md` (228 tables), `IMPLEMENTATION_PLAN.md`, `CLAUDE.md`, `GEMINI.md`,
  `AGENTS.md`, `TESTING.md`, `README.md`, `ARCHITECTURE.md`, daily log, this section.

### Errors Encountered & Root Cause Analysis
1. *Error:* `AssertionError: assert 'Failed' == 'Recalled'` (test, load `lid2`). *Why:* the load-result POST reused a
   `_csrf` token from before `relogin()` (tokens rotate at sign-in), so the result was silently refused ("Record the
   load checks first."). *Fix:* the test passes the fresh token (`{**res, "_csrf": t}`); release posts now assert the
   flash.
2. *Bug (advisor review):* `pack()` looked up the wash with a join of `cssd_washes` and `cssd_events` that had no
   link – it took the newest wash of any set. *Fix:* `wash()` stores `cssd_copies.last_wash_id` on Pass; `pack()`
   reads it; the test checks the pack's own cycle (`W-103`).
3. *Design fixes from the same review:* history events stored as English sentences → fixed keys (`cssd.EVENTS`,
   shown with `tr()`), details in `note`; a pack both ticked and scanned rolled back the issue → codes de-duplicated;
   `use()` guessed the latest encounter of the MRN (wrong for inpatients) → no guess; packs issued for a case carry
   the case's encounter.
4. **UNRESOLVED (carried):** ≈ 410 `errors.append` validation messages without Arabic (section 09).

### Current System State
- CSSD 59a working (both tests, related 49 tests, `i18n-missing` 0, 14 pages checked on a throwaway demo on port
  5004 – stopped). Full suite run before the push (see the commit). No new dependencies or env vars.
- Grant by hand: `cssd_process` (give `release` / `override` to CSSD supervisors only). `cssd_setup` comes with Service
  Master rights. Mark the real CSSD sub-store (or use the seeded one) and stock its packaging / BI items via a store
  request.

### Key Decisions & Constraints
- Item Master is the instrument / consumable master (no parallel item list); the CSSD sub-store is an ordinary
  `inv_stores` sub-store with `is_cssd = 1`.
- Two-person rules: count check at packing (second user), release by neither operator nor checker; early release
  of implants only with `override` and a reason (MOH GDIPC, CBAHI CSS).
- Pack labels carry no patient data (PDPL); patient links live on `cssd_packs` only.
- The user's 8-phase plan is the checklist for 59b–59d; set versioning, inspection / packing checklists, Bowie-Dick
  gate, racks / bins, department requests, non-conformance / CAPA and the dashboard are **planned, not built**.

### Future Plan & Immediate Next Steps
1. `git status` / `git log -3 --oneline`: clean tree at the 59a commit.
2. **59b** (`IMPLEMENTATION_PLAN.md` → Phase 59 → CSSD roadmap, rows P1–P4): instrument master (Item Master items of
   type Instrument, SFDA / GTIN), set version control, receipt numbers, per-instrument inspection with discrepancy and
   repair log, packing queue with a mandatory checklist, daily Bowie-Dick / leak test gating the first steam load,
   machine QC log. Build in parts with a full suite and a dated handover section after each.
3. Then 59c (racks / bins, reservations, department requests, loaner sets) and 59d (non-conformance / CAPA, recall
   workflow, dashboard, MIS), then maternity / NICU and the other roadmap modules.

---

## 12 · Session Handover — 2026-12-16 (Claude Code → next agent): phase 59b-1 CSSD

### Session Metadata
- **Date:** 16 Dec 2026. **Outgoing agent:** Claude Code (Opus 5.5). **Branch:** `main`. **Before:** `6dea6b7` (59a);
  59b-1 committed right after (check `git log -3 --oneline`).

### Session History & Objective
Continue automatically with CSSD 59b (user's 8-phase plan, P1–P3 rows): set version control, receiving with
receipt numbers, per-instrument inspection against the composition version, mandatory packing checklist, plus the
59a gap (issue for an OP procedure order had no screen or test).

### What Changed
- `hms/schema.sql`: `cssd_set_versions`, `cssd_receipts`, `cssd_receipt_lines`, `cssd_inspections`,
  `cssd_inspection_lines`, `cssd_checklist_items`; `hms/db.py` `EXTRA_COLUMNS` on `cssd_packs`: `inspection_id`,
  `version_id`, `checklist_json`, `receipt_id`.
- `hms/cssd/__init__.py`: `CHECK_STAGES`, `INSPECTION_RESULTS`, `SEED_CHECKLIST`, `current_version`, `set_items`,
  `save_version`, `checklist`, `next_receipt_no`; `seed()` seeds checklists and version 1 for every set (old `seed` →
  `_seed`); event key *Inspected*.
- `hms/cssd/process.py`: `receive` (receipt + lines, location, de-duplicated, refuses when nothing new), `inspect`
  (new route), `pack` (needs the inspection of the current wash + every packing check; count from the inspection),
  `index` (inspection state per washed copy), `issue` (recent procedure orders).
- `hms/cssd/masters.py`: `save_version` on set save (`version_note`), version history, `checklists` route.
- Templates: new `cssd/inspect.html`, `cssd/master_checklists.html`; changed `index.html`, `issue.html`,
  `master_sets.html`, `_setup_tabs.html`, `pack_label.html` (INCOMPLETE).
- `hms/modules.py` (Checklists child), `hms/i18n.py` (stages, results, seeded checklist texts), `ar.json` (+37).
- Tests: `test_cssd_59b1_versions_receipts_inspection_checklist_and_procedure_order`; helpers `cssd_inspect`,
  `cssd_checks`; the two 59a tests now inspect before packing.
- Docs: `API.md` (719 routes), `DATABASE.md` (234 tables), plan, `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, `TESTING.md`,
  daily log, this section.

### Errors Encountered & Root Cause Analysis
1. *Error:* `NameError: name 'json' is not defined` in the new test. *Why:* `tests/test_app.py` doesn't import `json`
   at module level. *Fix:* `__import__("json").loads(...)` in that assertion.
2. Design: copy statuses have a CHECK list (no *Inspected* state possible without a table rebuild) → inspection state
   is derived from `cssd_inspections.wash_id = cssd_copies.last_wash_id`, no new status.
3. **UNRESOLVED (carried):** ≈ 410 `errors.append` validation messages without Arabic.

### Current System State
- 59b-1 tests and the 59a tests pass; `i18n-missing` 0; full suite before the push. Checklist items the hospital adds
  are data (shown in the language typed). No new dependencies.

### Key Decisions & Constraints
- A discrepancy doesn't block packing (sets are often released incomplete with documentation) but is printed on the
  label and kept with the pack; damage feeds the repair log in 59b-2.
- Versions are never edited or deleted; a save without an instrument change keeps the version.

### Future Plan & Immediate Next Steps
1. `git log -3 --oneline`: clean tree at the 59b-1 commit.
2. **59b-2:** daily Bowie-Dick / leak test per steam sterilizer gating the first load of the day (MOH GDIPC), machine
   QC log (washer soil test, ultrasonic foil test, sealer seal check), instrument repair / replacement log from
   inspection damage, SFDA / GTIN on instrument items.
3. Then 59c (racks / bins, reservations, department requests, loaner sets) and 59d (non-conformance / CAPA, recall
   workflow, dashboard, MIS).

---

## 13 · Session Handover — 2026-12-16 (Claude Code → next agent): phase 59b-2 CSSD

### Session Metadata
- **Date:** 16 Dec 2026. **Outgoing agent:** Claude Code (Opus 5.5). **Branch:** `main`. **Before:** `e80891d` (59b-1);
  59b-2 committed right after (check `git log -3 --oneline`).

### Session History & Objective
Finish CSSD 59b: the MOH GDIPC daily Bowie-Dick requirement as a hard gate on steam loads, the weekly machine tests
(leak, washer soil, ultrasonic foil, sealer), and an instrument repair log fed by inspection.

### What Changed
- New `hms/cssd/qc.py` (blueprint `cssdqc` `/cssd/qc`, menu `cssd_process`): `QC_TESTS`, `tests_for`, `latest`,
  `load_problem`, `status`, `open_repairs`, routes `index` (status + log + record) and `repairs`.
- `hms/schema.sql`: `cssd_qc_tests`, `cssd_repairs`. `hms/cssd/process.py`: `new_load` calls `load_problem`;
  `inspect` calls `open_repairs`; `index` passes QC alerts and the open repair count.
- `hms/__init__.py`, `hms/modules.py` (`cssdqc` on `cssd_process`), `hms/i18n.py` (`cssd.qc` module, test names,
  repair statuses, QC states), `ar.json` (+30). Templates: new `cssd/qc.html`, `cssd/repairs.html`; `cssd/index.html`
  (buttons, QC warnings).
- Tests: `test_cssd_59b2_bowie_dick_gate_qc_log_and_repairs`; helper `cssd_bowie_dick`; the two 59a tests call it.
- Docs: `API.md` (721 routes), `DATABASE.md` (236 tables), plan, `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, `TESTING.md`,
  daily log, this section.

### Errors Encountered & Root Cause Analysis
1. Expected break, handled before it failed: the 59a tests start steam loads, which the new gate refuses without a
   Bowie-Dick test → they call `cssd_bowie_dick(app)` after `login`.
2. `load_problem` messages are built with the machine name and raised through a variable, so the coverage check can't
   see them; their pattern keys (`{0}: record today's Bowie-Dick test …`) were added to `ar.json` by hand.
3. **UNRESOLVED (carried):** ≈ 410 `errors.append` validation messages without Arabic.

### Current System State
- CSSD 59a–59b complete; 33 related tests pass; `i18n-missing` 0; **full suite: 289 passed in 17 min 36 s** (run
  `.venv/Scripts/python -m pytest -q` on the code committed with this section). No new dependencies, no servers
  running, working tree clean after the push.
- For the hospital: record the Bowie-Dick test each morning on CSSD → Machine QC before the first steam load.

### Key Decisions & Constraints
- Only the Bowie-Dick test blocks (MOH GDIPC: daily, before the first load); weekly tests are warnings so a missed
  record doesn't stop sterilization. Plasma / ETO sterilizers have no Bowie-Dick gate.
- A failed QC test needs a note (failure and action).

### Future Plan & Immediate Next Steps
**Development is paused here (user, 16 Dec: "Stop the development after 59b-2").** Don't start 59c or any new phase
until the user asks; the automatic-continuation instruction is suspended.
1. `git log -3 --oneline`: clean tree at the 59b-2 commit.
2. When the user resumes – **59c:** rack / shelf / bin storage with scan put-away, reservations for booked surgeries, department requests
   (approve / allocate FEFO / acknowledge), return inspection, loaner (vendor) implant sets, SFDA / GTIN on instrument
   and implant items.
3. Then 59d (non-conformance / CAPA via incidents, recall workflow, dashboard, MIS), then maternity / NICU.

---

## 14 · Session Handover — 2026-12-16 (Claude Code → next agent): Arabic for validation messages and a whole-app Arabic sweep

### Session Metadata
- **Date:** 16 Dec 2026. **Outgoing agent:** Claude Code (Opus 5.5). **Branch:** `main`. **Before:** `6c386dd` (59b-2);
  this fix is committed right after it. Development stays **paused** (user): this was a fix the user asked for, not
  a new phase.

### Session History & Objective
The user asked about the carried gap "≈ 410 validation messages without Arabic" and said to fix it. Counted exactly:
427 `errors.append` texts, 351 without Arabic (the 410 was an estimate).

### What Changed
- `hms/i18n.py`: `MESSAGE_LISTS = ("errors", "problems")`; `python_messages()` also reads `<list>.append("…")` (f-strings
  → `{0}` pattern keys like the other calls); `orders` added to `MESSAGE_MODULES`. `dr.py` stays out (IT page, English).
- `hms/translations/ar.json`: +353 (351 messages, plural-free Arabic for the three that glue English endings, and the
  qualifiers " other than 0" / " above 0" used by the stock line checks).
- `tests/test_app.py`: `test_form_validation_messages_show_in_arabic` (catalogue keys, Arabic flash for a plain and a
  pattern message).
- Docs: `CLAUDE.md`, `GEMINI.md`, `AGENTS.md` (Arabic rule), `TESTING.md`, daily log, this section.

### Errors Encountered & Root Cause Analysis
1. *Gap (now fixed):* validation messages showed in English to Arabic users. *Why:* forms collect them in a list and
   flash them later; the coverage test only read direct `flash` / `RuleError` / `abort` / `json_error` calls, so
   `i18n-missing` reported 0. *Fix:* the AST walk includes `errors.append` / `problems.append`; Arabic added.
2. Three messages glue English plural endings into the text (`action{'s are'…}`, `bed{'s'…}`, `option{'s'…}`) –
   the placeholder value would have shown "s" inside Arabic. *Fix:* their Arabic leaves that placeholder out.
   *Open (minor):* a lower-cased field label inside "Line {0}: {1} must be a number…" (stock lines) is shown in
   English when it isn't itself a catalogue text.

### Whole-app sweep (user: "Check the full HIS validation pages" / "Check the full HIS for arabic translation")
- **Validation sweep:** 61 more messages outside the error lists – problem-check helpers (`password_problem`,
  `licence_problem`, `format_problem`, `bay_problem`, `usable_problem`, `issuable_problem`, `check_value` …), lists
  named `warnings` / `issues` / `out` (NPHIES checks, merge warnings, MAR scan, ID expiry), Merge Records page
  (`merge` not scanned). Fixed: `MESSAGE_LISTS`, `MESSAGE_RETURNS`, `merge` / `nphies_fhir` in `MESSAGE_MODULES`,
  MAR scan JSON warnings translated server-side (`i18n_message`).
- **Nested messages:** "Identification row 1: a Saudi National ID number has …" came out half English because the
  inner pattern (`{0} {1} number has {2}`) matched the whole text first (patterns were sorted by regex length, which
  rewards placeholders). Fixed: patterns sorted by fixed-text length, then fewest placeholders; values inside a
  message are translated one more level; a lower-cased label ("quantity") uses its capitalised entry.
- **Page sweep:** every GET page (287 rendered, no errors) opened as an Arabic user on a throwaway demo database,
  English phrases listed (`scratchpad/crawl_ar.py`, not in the repo). Interface text fixed: quality KPIs (names,
  formulas, groups – shown with `msg()`), census note, inpatient count text, appointment actions, employee picker
  hint, EMR patient-view cards and list heading, lab rejection tables and stage filter, sample log status filter,
  critical-results empty texts, lab test note, drug interaction note, Code Sets titles and counts, ICD-10 page
  sentence, Deleted Records kinds, ER report triage labels, IVF report labels, IVF stage / package names,
  privilege group labels, registration field sections / list titles, bed charge basis, diagnostics level names
  (`diagnostics.level_name` → `tr`). Registered in `i18n.screen_value_texts()`; +101 Arabic texts.
- **What stays English (by design or planned):** data – ICD-10 descriptions, lab tests, services, dental treatments,
  instrument sets, complaints, interaction descriptions, dropdown values, seeded consent / privacy / questionnaire
  texts (hospital content; the 55b follow-up "dropdown values" / master data in Arabic) – and the IT pages (audit
  trail, recovery, jobs, HL7). The sweep only flags two-word English phrases, so a stray single English word could
  remain.

### Current System State
- **Full suite: 290 passed (17 min 49 s); re-run at the user's request on `043f0bb`: 290 passed (17 min 48 s).** No
  validation message without Arabic in the scanned modules;
  `i18n-missing` 0; full suite
  before the push. No new dependencies; no servers running.

### Key Decisions & Constraints
- IT pages (disaster recovery) stay English, as before.
- The Arabic is a draft for the hospital's review, like the rest of the catalogue.

### Future Plan & Immediate Next Steps
**Development remains paused (user, 16 Dec).** Don't start 59c or a new phase until asked.
1. `git log -3 --oneline`: clean tree at this commit.
2. When the user resumes: CSSD 59c (`IMPLEMENTATION_PLAN.md` → Phase 59).


## 15 · Session Handover — 2026-12-16 (Claude Code → next agent): phase 59c-1 CSSD storage bins and reservations

### Session Metadata
- **Date:** 2026-12-16, about 07:00–08:00 local. **Outgoing agent:** Claude Code. **Branch:** `main`.
- **Base commit:** `0e49d83` (docs); last code commit before this part `043f0bb`. The 59c-1 commit follows this section.

### Session History & Objective
- The user asked "What is next?", then **"Start CSSD 59c"**. That resumes **59c only**: the automatic-continuation
  instruction stays suspended, and after 59c the next agent asks before 59d.
- 59c is split into three parts, each with its own full run and push (plan in `IMPLEMENTATION_PLAN.md` → Phase 59 →
  "59c plan"): **59c-1** storage bins / put-away / reservations (this section), **59c-2** department requests, receipt
  acknowledgement, return-unused integrity check, **59c-3** loaner sets and implant UDI on the OT case.

### What Changed (59c-1)
- `hms/schema.sql`: new table `cssd_bins` (code unique NOCASE, rack, shelf, bin, note, active).
- `hms/db.py`: `EXTRA_COLUMNS` `cssd_packs.bin_id`, `reserved_ot_request_id`, `reserved_at`, `reserved_by`;
  `EXTRA_INDEXES` `cssd_packs(bin_id)`, `cssd_packs(reserved_ot_request_id)` (created after the column loop).
- `hms/cssd/__init__.py`: `EVENTS` + *Put away*, *Moved*, *Reserved*, *Reservation released*; `leave_store(db,
  pack_id)` (clears bin and reservation); `STALE_RESERVATION` + `release_stale_reservations(db, user_id)`; `seed()`
  adds four starter bins `R1-S1-B1` … `R1-S2-B2` when `cssd_bins` is empty.
- `hms/cssd/process.py`: `COPY_SQL` joins bin and reserved request (`bin_code`, `reserved_no`); `index` releases stale
  reservations, store tab filters by bin / not in a bin, counts packs not in a bin; `receive`, `_fail_packs`,
  `reprocess_expired`, `issue` call `leave_store`; `issue` refuses a pack reserved for another case, preselects the
  case's reserved packs; new routes `put_away` (POST `/cssd/put-away`), `reservations` (GET), `reserve` / `unreserve`
  (POST `/cssd/reservations/<rid>/reserve|release`), helper `_upcoming`.
- `hms/cssd/masters.py`: route `bins` (`/master/cssd/bins[/<bid>]`; refuses deactivating a bin holding sterile
  packs). `hms/modules.py`: CSSD Setup child *Storage bins*.
- Templates: new `cssd/master_bins.html`, `cssd/reservations.html`; changed `cssd/index.html` (Reservations button,
  not-in-a-bin banner, put-away form, bin filter, Bin column with reserved badge), `cssd/issue.html` (reserved badge,
  bin, preselect, no checkbox for another case's pack), `cssd/copy.html` (bin / reservation), `cssd/_setup_tabs.html`.
- `hms/translations/ar.json`: +47 entries. `tests/test_app.py`: helper `cssd_sterile_pack`, test
  `test_cssd_59c1_storage_bins_put_away_and_surgery_reservations`.
- Docs: `API.md` (+6 routes, 727), `DATABASE.md` (237 tables, `cssd_bins`, new pack columns), `IMPLEMENTATION_PLAN.md`
  (59c plan, 59c-1 built), `CLAUDE.md` / `GEMINI.md` / `AGENTS.md` (pause note: 59c resumed only; 291 tests),
  `README.md`, `TESTING.md`, this file, the daily log.

### Errors Encountered & Root Cause Analysis
- *Error:* `git diff --stat hms/translations/ar.json` showed 7,399 insertions / 7,352 deletions after adding 47 entries.
  *Why:* the catalogue was rewritten with `json.dumps(..., indent=1)`; the file uses `indent=2`.
  *Fix:* rewritten with `indent=2` (diff 48 insertions / 1 deletion). Always keep `indent=2, ensure_ascii=False` and a
  final newline.
- No test failures: the new test passed on its first run; 56 related tests (CSSD, i18n, Arabic, routes, menus, child
  indexes, OT, merge, JSON helpers) passed.

### Current System State
- 59c-1 works: bins master, put-away / move by scan, store bin column and "not in a bin" count, reservations with
  first-expiry-first valid at the surgery's start, refusal for other use, lapse on cancel / complete / postpone / > 24 h
  past, preselect and clear on issue.
- No new environment variables or dependencies. No servers left running.
- **Full suite: 291 passed (18 min 04 s).** Committed and pushed as 59c-1.

### Key Decisions & Constraints
- **Reservations are columns on the pack, not a status:** the `cssd_packs.status` CHECK list can't change on existing
  databases (same reason the blood bank kept later states in columns).
- **A pack only counts as reserved while its surgery is coming:** stale reservations are freed when the store pages
  load (no job needed), with a *Reservation released* event noted "lapsed".
- **Packs must be valid at the surgery's start:** `expires_at >= max(now, scheduled_start)`.
- **Par levels per location** move to 59d (shortfall report), stated in the plan.
- Rejected: reserving by set (without naming packs) – the store can't then show which pack is held or refuse it.

### Future Plan & Immediate Next Steps
1. `git log -3 --oneline`: the 59c-1 commit on top of `0e49d83`, clean tree.
2. Build **59c-2** (department requests: `cssd_requests` + lines, menu `cssd_requests` view / create / receive granted on
   upgrade to `nursing_indent` / `ot_preop` holders, approve / reject, allocate free packs first expiry first through the
   issue code, acknowledgement `ack_at` / `ack_by`, return-unused integrity check) – full run, push.
3. Build **59c-3** (loaner sets with vendor, implant UDI on the OT case via `drugs.parse_barcode`, `merge.MOVE`) – full
   run, push. Then **stop and ask the user** before 59d.

## 16 · Session Handover — 2026-12-16 (Claude Code → next agent): phase 59c-2 CSSD department requests

### Session Metadata
- **Date:** 2026-12-16, about 08:00–09:00 local. **Outgoing agent:** Claude Code. **Branch:** `main`.
- **Base commit:** `2e71b7f` (59c-1, 291 tests passed). The 59c-2 commit follows this section.

### Session History & Objective
- Second of the three 59c parts the user resumed ("Start CSSD 59c"): department requests for sets (P6 of the user's
  CSSD plan), receipt acknowledgement at the destination and the return of unused intact packs.

### What Changed (59c-2)
- New `hms/cssd/requests.py`: blueprints `cssdreq` (`/cssd/requests`: `index`, `new`, `view`, `cancel`, `acknowledge`)
  and `cssdalloc` (`/cssd/allocation`: `index`, `view`, `decide`, `issue`); `allocation()`, `refresh_status()`.
- `hms/schema.sql`: `cssd_requests` (CRQ…, status CHECK Requested / Approved / Partly issued / Issued / Received /
  Rejected / Cancelled, priority Routine / Urgent), `cssd_request_lines` (qty, issued_qty).
- `hms/db.py`: `EXTRA_COLUMNS` `cssd_packs.request_id`, `ack_at`, `ack_by`; `EXTRA_INDEXES` `cssd_packs(request_id)`;
  `had_cssd_requests` → grant `cssd_requests` view / create / acknowledge to users with `nursing_indent` or `ot_preop`
  view (checked on a throwaway database: a Patient Indent user got all three).
- `hms/modules.py`: CSSD module menu `cssd_requests` "Set Requests"; `cssdalloc` added to `cssd_process` blueprints.
- `hms/cssd/process.py`: `issue_packs()` extracted from `issue` (used by `cssd.issue` and `cssdalloc.issue`; sets
  `request_id`, clears `ack_at`); `COPY_SQL` + `ack_at`, `request_id`; new route `return_unused` (POST
  `/cssd/return-unused`); index passes `waiting_requests`. `hms/cssd/__init__.py`: events *Received at destination*,
  *Returned to store*. `hms/__init__.py`: blueprints registered. `hms/i18n.py`: `cssd.requests` in `MESSAGE_MODULES`.
- Templates: new `cssd/requests.html`, `cssd/request_new.html`, `cssd/request_view.html`; `cssd/index.html` (Set
  requests button with count, unused-return form on the Issued tab, Received badge).
- `hms/translations/ar.json` +49; `tests/test_app.py` + `test_cssd_59c2_department_requests_allocation_acknowledgement_and_unused_return`.
- Docs: `API.md` (+10 routes, 737), `DATABASE.md` (239 tables), `ARCHITECTURE.md`, `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`,
  `README.md`, `TESTING.md`, `IMPLEMENTATION_PLAN.md` (59c-2 built), the daily log.

### Errors Encountered & Root Cause Analysis
- *Error:* the throwaway upgrade check failed three times before it ran: `ValueError: A password for the admin account
  is required (HMS_ADMIN_PASSWORD)`, then `NOT NULL constraint failed: users.role`, then `CHECK constraint failed: role
  IN ('admin', 'receptionist', 'doctor')`. *Why:* the check script, not the app – `init_db` needs the admin password
  from the environment and `users.role` is required with three allowed values. *Fix:* the script set
  `HMS_ADMIN_PASSWORD` for that one process (a throwaway value, not the real one) and inserted the user with role
  `receptionist`.
- No test failures: the new test passed on its first run; 72 related tests passed.

### Current System State
- Working: request → approve / reject → allocate / issue (partial and full) → acknowledge → Received; cancel before
  issue; unused intact packs back to the store. No new environment variables or dependencies; no servers running.
- **Full suite: 292 passed (18 min 22 s).** Committed and pushed as 59c-2.

### Key Decisions & Constraints
- **The destination's receipt is two columns on the pack** (`ack_at`, `ack_by`), not a pack status – CHECK lists
  can't change on existing databases.
- **One issue path:** `issue_packs()` is shared by issue-to-location, issue-for-a-case and issue-for-a-request.
- **Damaged or opened returns are not handled by `return_unused`:** they go through *Receive dirty* as before.
- **Menu split:** departments get `cssd_requests`; CSSD actions stay on `cssd_process` (`cssdalloc`), so a ward user
  can't approve or issue.

### Future Plan & Immediate Next Steps
1. `git log -3 --oneline`: the 59c-2 commit on top of `2e71b7f`.
2. Build **59c-3** (loaner sets from a vendor through the normal cycle and back; implant GTIN / lot / expiry / serial on
   the OT case by GS1 scan, `merge.MOVE`) – full run, push.
3. Then **stop and ask the user** before 59d.

## 17 · Session Handover — 2026-12-16 (Claude Code → next agent): phase 59c-3 CSSD loaner sets and implant register

### Session Metadata
- **Date:** 2026-12-16, about 09:00–10:00 local. **Outgoing agent:** Claude Code. **Branch:** `main`.
- **Base commit:** `68a2029` (59c-2, 292 tests passed). The 59c-3 commit follows this section. **59c is complete.**

### Session History & Objective
- Last of the three 59c parts: vendor loaner sets through the normal cycle and back, and an implant register on the
  OT case for SFDA traceability. After it development pauses again (user) – 59d waits for the user.

### What Changed (59c-3)
- New `hms/cssd/loaners.py`: blueprint `cssdloan` (`/cssd/loaners`: `index` GET / POST receive, `give_back` POST
  `/<lid>/return`, `implants` GET register search), `parse_items`, `RETURNABLE`.
- `hms/schema.sql`: `cssd_loaners`, `ot_implant_uses` (indexes on request, patient, GTIN). `hms/db.py`: `EXTRA_COLUMNS`
  `cssd_sets.vendor_id`.
- `hms/ot_case.py`: `implant_uses()`, routes `implant` (POST `/ot/case/<rid>/implant`) and `implant_remove`; the case page
  gets `implants`, `loaners`. `hms/templates/ot/case.html`: *Implants* section (scan, list, remove with reason).
- `hms/cssd/process.py` `case_target`: adds the surgery's open loaner sets to the sets needed.
- `hms/drugs.py`: `parse_barcode` also returns `serial` (GS1 AI 21); Item Master `sfda_code` checked against the SFDA
  list only for item type Medicine (devices keep the MDNR as typed, spaces removed, upper case);
  `templates/master/drug_items.html` label.
- `hms/merge.py`: `("ot_implant_uses", "patient_id", "implants")`. `hms/modules.py`: `cssdloan` on `cssd_process`.
  `hms/__init__.py`, `hms/i18n.py` (`cssd.loaners`), `hms/cssd/__init__.py` events *Loaner received* / *Loaner returned*.
- Templates: new `cssd/loaners.html`, `cssd/implants.html`; `cssd/index.html` buttons *Loaner sets*, *Implant register*.
- `hms/translations/ar.json` +53; `tests/test_app.py` + `test_cssd_59c3_loaner_sets_and_implant_register`.
- Docs: `API.md` (+5 routes, 742), `DATABASE.md` (241 tables), `ARCHITECTURE.md`, `CLAUDE.md` / `GEMINI.md` / `AGENTS.md`
  (pause: 59c done, 293 tests), `README.md`, `TESTING.md`, `IMPLEMENTATION_PLAN.md` (59a–59c built), the daily log.

### Errors Encountered & Root Cause Analysis
- None: the new test passed on its first run; 64 related tests (CSSD, OT, drugs / barcode, MAR scan, code sets, i18n,
  Arabic, routes, menus, merge, indexes, JSON helpers) passed.

### Current System State
- Working: loaner receive (two-person count) → normal cycle → issue for its surgery → wash → return to vendor (retired);
  implants recorded by UDI on the OT case, register search by GTIN / lot / serial / name, removal kept with a reason.
- No new environment variables or dependencies; no servers running.
- **Full suite: 293 passed (18 min 29 s).** Committed and pushed as 59c-3.

### Key Decisions & Constraints
- **A loaner set is a temporary `cssd_sets` row + one copy** so it reuses every cycle rule (inspection, packing
  checklist, implant BI quarantine, release) instead of a parallel flow; made inactive and the copy Retired on return.
- **Implant records are never deleted:** removal sets `removed_at` / `reason` (traceability for the life of the record).
- **SFDA field on devices = MDNR registration**, not validated against the SFDA drug list (which would refuse it).
- **Out of scope (stated in the plan):** consignment billing of loaner implants; implant charging still goes through OT
  Billing (`ot_charge_items`), and the implant record links to that line when the item matches.

### Future Plan & Immediate Next Steps
1. `git log -3 --oneline`: the 59c-3 commit on top of `68a2029`, clean tree.
2. **Development is paused (user).** Don't start 59d or any new phase until the user asks; when asked, propose 59d
   (non-conformance / CAPA linked to incidents, recall workflow with notification and closure, CSSD dashboard and MIS,
   par levels per location, staff licence check) and wait.

## 18 · Session Handover — 2026-12-16 (Claude Code → next agent): phase 59d-1 CSSD non-conformance, recall, licence

### Session Metadata
- **Date:** 2026-12-16, about 10:00–11:00 local. **Outgoing agent:** Claude Code. **Branch:** `main`.
- **Base commit:** `0897798` (59c-3, 293 tests passed). The 59d-1 commit follows this section.

### Session History & Objective
- The user asked "what is next" and then **"Start CSSD 59d"** – 59d only (two parts: 59d-1 non-conformance / recall,
  59d-2 dashboard / reports / par levels). The licence check planned for 59d-2 was built in 59d-1 because closing a
  recall uses it.

### What Changed (59d-1)
- New `hms/cssd/quality.py`: blueprint `cssdnc` (`/cssd/quality`: `nonconformances` GET / POST, `recalls`, `recall`,
  `recall_by_hand`, `recall_more`, `notify`, `close`); `raise_nc`, `open_recall`, `recall_load`, `suspect_loads`,
  `NC_KINDS`, `NOTICE_KINDS`.
- `hms/schema.sql`: `cssd_nonconformances`, `cssd_recalls` (one per load), `cssd_recall_notices`.
  `hms/db.py`: `EXTRA_COLUMNS` `compliance_settings.require_cssd_licence`. `hms/fields.py`: incident category
  *Sterilization / CSSD* (inserted into existing databases by the lookup seed).
- `hms/cssd/__init__.py`: `licence_problem(db, user_id)`, event *Non-conformance*. `hms/cssd/process.py`: release and
  early release check the licence; a positive BI on a released load calls `quality.recall_load`; load page gets its
  recall; index counts open recalls. `hms/identity.py` + `templates/employees/licences.html`: the CSSD licence setting.
- `hms/merge.py` (both patient columns), `hms/modules.py` (`cssdnc`), `hms/__init__.py`, `hms/i18n.py` (`cssd.quality`
  module; variable texts now also include the 59c request / priority / loaner statuses and the 59d kinds).
- Templates: new `cssd/nonconformances.html`, `cssd/recalls.html`, `cssd/recall.html`; `cssd/load.html` (recall link,
  *Recall this load*), `cssd/index.html` (Non-conformances, Recalls buttons).
- `hms/translations/ar.json` +70; `tests/test_app.py` helper `cssd_load_row`, test
  `test_cssd_59d1_nonconformance_incident_and_recall_workflow`.
- Docs: `API.md` (+7 routes, 749), `DATABASE.md` (244 tables), `ARCHITECTURE.md`, `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`,
  `README.md`, `TESTING.md`, `IMPLEMENTATION_PLAN.md`, the daily log.

### Errors Encountered & Root Cause Analysis
- *Error:* `SyntaxError: closing parenthesis ')' does not match opening parenthesis '{' on line 342` in `hms/i18n.py`
  (the app wouldn't start). *Why:* the line adding the 59d texts to `variable_texts()` ended with `{"Open", "Closed"`
  without the closing brace. *Fix:* added the `}`.
- *Gap found:* the 59c request statuses, priorities and loaner statuses were shown with `tr()` but not listed in
  `variable_texts()`, so the coverage check didn't look at them (their Arabic happened to exist). *Fix:* listed them.

### Current System State
- Working: non-conformance → incident; automatic recall on a positive BI after release, by hand with `override`;
  notices, packs out, sterilizer loads since the last negative BI, closure rules; licence check (off by default).
- No new environment variables or dependencies; no servers running.
- **Full suite: 294 passed (20 min 14 s).** Committed and pushed as 59d-1.

### Key Decisions & Constraints
- **CAPA is not duplicated:** each CSSD non-conformance opens a Quality incident; actions and closure happen there.
- **One recall per load** (`UNIQUE load_id`); loads recalled because of another load's BI point to it (`source_load_id`).
- **Suspect loads are proposed, not recalled automatically** – the supervisor ticks them (avoids silently recalling
  loads the earlier behaviour left alone).
- **Licence check is a setting** (default off), like the doctors' licence requirement.

### Future Plan & Immediate Next Steps
1. `git log -3 --oneline`: the 59d-1 commit on top of `0897798`.
2. Build **59d-2** (CSSD dashboard, MIS report with CSV / print, par levels per location with shortfall → request) –
   full run, push.
3. Then **stop**: development pauses until the user asks.

## 19 · Session Handover — 2026-12-16 (Claude Code → next agent): phase 59d-2 CSSD dashboard, report, par levels

### Session Metadata
- **Date:** 2026-12-16, about 11:00–13:00 local. **Outgoing agent:** Claude Code. **Branch:** `main`.
- **Base commit:** `f99bc4e` (59d-1, 294 tests passed). The 59d-2 commit follows this section. **CSSD (phase 59) is
  complete.**

### Session History & Objective
- Last part of 59d. Mid-way the user started the dev server (`preview_start` "hms", port 5000 from
  `.claude/launch.json`, dev database), asked about the mobile-number check on booking, and described the outpatient
  front-office workflow; a read-only review mapped it against the code (gaps below). The user said **"Finish 59d-2
  first"**; the front-office part waits for the user.

### What Changed (59d-2)
- New `hms/cssd/dashboard.py`: blueprint `cssddash` (`/cssd/dashboard`: `index`, `report` (+ CSV), `par` GET / POST,
  `request_shortfall` POST `/par/<lid>/request`); `figures`, `mis`, `par_rows`, `pct`.
- `hms/schema.sql`: `cssd_par_levels` (UNIQUE location × set). `hms/modules.py`: `cssddash` on `cssd_process`.
  `hms/__init__.py`, `hms/i18n.py` (`cssd.dashboard`).
- Templates: new `cssd/dashboard.html`, `cssd/report.html`, `cssd/par.html`; `cssd/index.html` button *CSSD dashboard*.
- `hms/translations/ar.json` +47; `tests/test_app.py` + `test_cssd_59d2_dashboard_report_and_par_levels`.
- Docs: `API.md` (+4 routes, 753), `DATABASE.md` (245 tables), `ARCHITECTURE.md`, `CLAUDE.md` / `GEMINI.md` /
  `AGENTS.md` (CSSD complete, pause, front-office proposal, 295 tests), `README.md`, `TESTING.md`,
  `IMPLEMENTATION_PLAN.md`, the daily log.

### Errors Encountered & Root Cause Analysis
- *Error:* the related-tests run after wiring 59d-2 never reported (`Background shell command didn't finish before
  the previous session ended`). *Why:* the conversation was rewound / the session restarted while it ran.
  *Fix:* re-checked the files on disk (wiring, templates, test, `i18n-missing` 0), ran the 59d-2 test and the
  route checks again (4 passed), then the full suite before the push.

### Current System State
- CSSD complete: dashboard, period report / CSV, par levels with shortfall requests.
- The dev server may still be running on port 5000 (started from the browser pane; stop it with the pane or
  `preview_stop`). No new environment variables or dependencies.
- **Full suite: 295 passed (20 min 09 s).** Committed and pushed as 59d-2.

### Key Decisions & Constraints
- Par levels count packs **issued to the location and still Issued** (not used / returned) and subtract open request
  lines, so a shortfall isn't requested twice.
- The report reads existing rows only (no new counters); turnaround = last *Received dirty* event before packing →
  sterilized_at.

### Future Plan & Immediate Next Steps (front-office review, 16 Dec – waiting for the user)
Gaps found against the user's outpatient flow (appointment → registration → visit → nurse → doctor → front office →
pharmacy / admission):
1. Nurse token call (only `emr.call` with `emr_patients:consult` exists).
2. Nurse allergy entry (allergies need `emr_patients:consult`) and a structured personal / social history form.
3. Doctor's structured follow-up recommendation (none on `encounters`; front office can't see it).
4. Front-office "doctor completed" queue: `emr_completed_at` isn't shown on the encounters list; bill services or
   print order details (requisition print needs `emr_patients:print`), book the follow-up pre-filled, print the
   prescription, admission link.
5. Prescription print from the pharmacy screens.
6. Mobile number input: block letters and a clearer message ("Enter the mobile number in digits, e.g. 05XXXXXXXX").
Don't start these until the user says so.

## 20 · Session Handover — 2026-12-16 (Claude Code → next agent): "Reason for visit" on the encounter

### Session Metadata
- **Date:** 2026-12-16 afternoon. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `1466579`
  (59d-2, 295 tests passed).

### Session History & Objective
- The user asked why "Chief complaint" is on the encounter form, then: keep it as **Reason for visit** – taken from the
  appointment when there is one, else typed at the desk; shown only to the doctor; the doctor chooses the chief
  complaint himself ("chest pain will be the reason for visit but its real reason can be gas").

### What Changed
- `hms/templates/encounters/form.html`, `encounters/view.html`: label *Reason for visit* (+ hint). Column unchanged
  (`encounters.chief_complaint`; the appointment's `reason` already pre-fills it).
- `hms/templates/encounters/print.html` (visit slip) and `emr/prescription.html`: the line removed.
- `hms/templates/emr/chart.html`: "Reason for visit:" shown in the entry and the read-only view; no longer used as the
  complaints when the doctor picked none, nor as the previous visit's notes; visits table column *Reason for visit /
  notes*. `emr/index.html`: worklist line labelled. `emr/_patient_view.html`: diagnosis column no longer falls back to it.
- `ar.json` +3; tests: `test_walk_in_encounter_numbering_and_follow_up` now checks the slip / prescription don't show it
  and the chart labels it; the EMR test expects "Reason for visit:".

### Errors Encountered & Root Cause Analysis
- None (37 related tests passed first time).

### Current System State / Decisions
- Nursing screens still show it in the patient header beside the doctor's name, and the ER quick registration keeps
  its own "Chief complaint" (presenting complaint at triage) – not changed (the request was about the OPD encounter).
- **Full suite: 295 passed (20 min 45 s).** Committed and pushed.

### Next Steps
- Development paused (user); the front-office flow part (section 19) is proposed and waits for the user.

## 21 · Session Handover — 2026-12-16 (Claude Code → next agent): front-office outpatient flow

### Session Metadata
- **Date:** 2026-12-16 evening. **Outgoing agent:** Claude Code (reviewed and shipped; the code was first written in
  another session that left it uncommitted). **Branch:** `main`. **Base commit:** `c336ab4`.

### Session History & Objective
- After the user's workflow review (section 19) the user approved the six front-office items. A session built them but
  did not run the full suite, commit, or update `handoff.md` / the daily log / plan / README / TESTING. The user asked
  this session to **"Review and push it"**.

### What Changed
- **Built (found uncommitted):** `nursing_intake` table (`schema.sql`) + `merge.MOVE`; `encounters.follow_up`,
  `follow_up_interval`, `follow_up_advice`, `follow_up_by`, `follow_up_at` (`EXTRA_COLUMNS`); `allergies.save_allergy` /
  `save_nka` (shared by the EMR and nursing); `nursing.call_token`, `add_allergy`, `set_nka`, `save_intake` (on
  `nursing_triage:create`) + `templates/nursing/_intake.html` and `nursing/record.html`; `encounters.call_token`,
  `print_orders` (`/encounters/<eid>/orders-print`, new `encounters/orders_print.html`), `print_prescription`, stage filter
  `?stage=completed`, *After the doctor* on `encounters/view.html`; `emr.FOLLOW_UP` / `FOLLOW_UP_INTERVALS`, follow-up
  saved with the EMR entry, `emr.prescription_context`; `orders.encounter_orders`; `pharmacy.prescription_print` (OP and
  IP panels); digits-only mobile (`pattern` on the booking, registration, ER quick / identify forms; messages in
  `appointments.read_guest`, `patients.check_value`); 6 tests; `ar.json` re-sorted alphabetically (no key lost, 33 added).
- **Review fixes (this session):**
  - 10 choice values shown with `tr()` had no Arabic and weren't in `i18n.variable_texts()` (follow-up intervals,
    Never / Former, Sedentary / Light): listed there and translated.
  - *Admit patient* showed for every completed visit → only when the visit has a Requested `admission_requests` row,
    opening `adt.admit?request_id=`.
  - *Book follow-up* showed always and ignored the interval → only when the doctor said Yes; `appt_date` = visit date +
    interval (`encounters.follow_up_date`, `FOLLOW_UP_INTERVAL_DAYS`).
  - *Print prescription* showed without medicines → only when the visit has medicines.
  - The front-office order print included cancelled orders → left out (`encounter_orders` without `order_no`).
  - Nurse allergy / NKA / intake on a cancelled visit → refused ("This encounter is cancelled.").
  - Test `test_front_office_doctor_completed_queue_and_prints` updated to the conditional buttons and the follow-up date.
- Docs: this section, `CLAUDE.md` / `GEMINI.md` pointers (section 21), `IMPLEMENTATION_PLAN.md` (new "Front-office
  outpatient flow" entry), `README.md`, `TESTING.md` (301), daily log. `AGENTS.md`, `API.md`, `DATABASE.md` were updated
  by the building session.

### Errors Encountered & Root Cause Analysis
- *Error:* 22 tests failed with `TypeError: unsupported type for timedelta days component: dict` at `hms/encounters.py:50`.
  *Why:* the new interval map was named `FOLLOW_UP_DAYS`, which already exists in `encounters.py` as the integer 14 used by
  `suggested_visit_types`; the later definition replaced it. *Fix:* renamed the map `FOLLOW_UP_INTERVAL_DAYS`.

### Current System State
- Front-office flow working as above; dev server running on port 5000 (browser pane).
- **Full suite: 301 passed (20 min 23 s).** Committed and pushed.

### Key Decisions & Constraints
- The personal history is the social history only (marital status, occupation, smoking, alcohol, substances,
  activity); past medical / surgical / family history stay in the doctor's consultation template.
- After-the-doctor buttons appear only when they apply, so the front office isn't offered an action the doctor didn't ask
  for.

### Next Steps
- Development paused (user). When asked, propose the next roadmap module (maternity / NICU in the plan's order).

## 22 · Session Handover — 2026-12-17 (Claude Code → next agent): M1 Obstetrics / ANC OPD

### Session Metadata
- **Date:** 2026-12-17. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base:** `e322658` / `743be9a`
  (17 Dec docs sync on `docs/module-catalogue`, 16 Dec code on `main`; M1 is uncommitted in this worktree).
- **Objective:** the user approved **M1** and asked to implement it, then update all project documents with the changes.

### Session History & Objective
- Maternity / NICU is the next Track C roadmap module. The user approved the M1 slice (pregnancy episode + ANC
  visits) and explicitly asked for the documentation sync. The standing "build the next phase automatically" instruction
  remains suspended; no M2 or other phase was started.

### What Changed
- **Database:** `hms/schema.sql` adds `ob_pregnancies` (patient, Active / Closed status, LMP, EDD, gravida / para /
  abortus / living, notes, close reason / at / by) and `ob_anc_visits` (pregnancy, visit date, gest weeks / days,
  weight, BP, fundal height, fetal heart, complaints, plan, next visit, recorded / updated by / at) with indexes on
  patient / status and pregnancy / visit date. `hms/db.py` adds `had_anc` and an idempotent upgrade grant.
- **Code:** new `hms/obstetrics.py` blueprint `obstetrics` (/obstetrics) with ten views: index, patient finder, patient
  page, new / view / edit / close / print episode, new / edit visit. LMP + 280 days derives EDD; gestational age is
  derived from LMP when omitted; one Active episode per patient; visits and edits are refused on a Closed episode;
  writing actions check `anc:create` / `anc:edit`, print checks `anc:print`, every page checks `anc:view`; all writes
  are audited. Registered in `hms/__init__.py`, menu `anc` + four actions in `hms/modules.py`, and `obstetrics` in
  `i18n.MESSAGE_MODULES`.
- **UI:** nine templates in `hms/templates/obstetrics/` (index, find, patient, pregnancy new / view / edit / close,
  visit new / edit, print). The print extends `print_base.html`. All shown texts use `tr()` / `msg()`; 66 new keys in
  `hms/translations/ar.json` (kept sorted).
- **Tests:** `tests/test_app.py` gains `test_anc_pregnancy_and_visits_workflow`,
  `test_anc_access_and_form_validation`, `test_anc_schema_and_privilege_migration` (3 tests, 304 total).
- **Docs:** this section; `API.md` route catalogue (+10 routes); `DATABASE.md` ownership and data dictionary (+2 tables);
  `ARCHITECTURE.md`, `DESIGN.md`, `CLAUDE.md`, `GEMINI.md`, `AGENTS.md`, `IMPLEMENTATION_PLAN.md` (M1 write-up and
  overview row), `README.md`, `TESTING.md`, `vision.md` and the daily log.

### Errors Encountered & Root Cause Analysis
- The first `had_anc` grant copied the EMR `consult` action into a non-existent `anc` action. Root cause: ANC declares
  `view / create / edit / print`, not `consult`. Fixed by inserting four rows with `SELECT DISTINCT user_id, 'anc', ?`
  from EMR holders of view / consult / print; the migration test asserts exactly those four actions and idempotency.
- The access test's "no privilege" user was created with no privileges at all; the app correctly redirected such a
  login to a first-privilege page, so the test saw 302 instead of 403. Fixed by giving that test user an unrelated
  `fo_dashboard:view` privilege, so the ANC page still refuses with 403. No production access rule was changed.
- *Review fix (before the PR):* `merge.MOVE` listed `("ob_anc_visits", "pregnancy_id", …)`. *Why it was wrong:* Merge
  Records rewrites each listed column from the duplicate's patient id to the kept one, so it would have re-pointed the
  visits of whichever pregnancy had the same number as the duplicate patient. *Fix:* the entry was removed; visits
  follow their pregnancy (`ob_pregnancies.patient_id` is still moved).
- Console encoding (cp1252) could not print Arabic catalogue keys during inspection; helper scripts printed `ascii(...)`
  instead. No application or catalogue data was affected.

### Current System State
- M1 implemented end to end, uncommitted. Targeted gates: 14 ANC tests passed; 5 catalogue / access / i18n tests passed;
  `flask --app hms i18n-missing` prints `0 text(s) without a translation in ar.json`.
- **Full suite: 304 passed (20 min 14 s)**, after the review fix below. Committed on branch `docs/module-catalogue`
  and opened as a pull request into `main` (user asked to create the PR, 17 Dec).

### Key Decisions & Constraints
- M1 stays an OPD assessment slice: no diagnosis, investigation ordering, labour / delivery, birth registration or
  postpartum workflow; those belong to later M phases or their owning modules.
- **Grant default (no explicit answer recorded):** upgrade gives ANC view / create / edit / print to existing holders of
  `emr_patients` view / consult / print; all other users, including a fresh admin, are granted by hand. Recorded in
  `IMPLEMENTATION_PLAN.md` §M1; change only on the user's decision.
- No new dependency, top-level folder, JS file, CSS token or component was introduced; existing card / table / form /
  badge patterns and `print_base.html` were reused.

### Next Steps
- Development remains paused. When the user asks, choose M2 (risk / investigations) or the next Track C module, and
  revisit the ANC grant default with the hospital before rollout. Commit / push only on request.

## 23 · Session Handover — 2026-12-18 (Claude Code → next agent): Front Office order and unregistered bookings

### Session Metadata
- **Date:** 2026-12-18. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `8fe33c7` (PR #1 merged:
  M1 Antenatal Care + `vision.md`; branch `docs/module-catalogue` deleted on GitHub and locally).

### Session History & Objective
- User: "Front office module – first Appointment, then Patient Registration. The non-registered patients (appointment
  taken with minimal details) can be selected in Patient Registration."

### What Changed
- `hms/modules.py`: Front Office menu order is Dashboard, **Appointment**, **Patient Registration**, Merge Records, …
- `hms/templates/patients/_bookings.html` (new): the *Booked without registration?* picker (scheduled bookings without
  a patient, today onwards, filter box, *Register* → `patients.create?appt_id=`), moved out of `patients/form.html` and
  now always open.
- `hms/patients.py` `index` + `templates/patients/index.html`: the Patient Registration list shows the picker above the
  list for users with `patients:create`, on page 1 and not while searching.
- Wording: "%(n)s appointment(s) for patients not registered yet" split into singular / plural keys (Arabic for both).
- Test `test_register_patient_picked_from_unregistered_booking`: the list page shows the booking, it is hidden while
  searching, and Appointment comes before Patient Registration in the sidebar.

### Errors Encountered & Root Cause Analysis
- *Error:* `ValueError: substring not found` in the new sidebar-order assertion. *Why:* it read `/`, the module home,
  which has no Front Office sidebar items. *Fix:* the assertion reads the Patient Registration page's sidebar.

### Current System State
- **Full suite: 304 passed (19 min 58 s).** Committed and pushed to `main`.

### Decisions
- The age given at booking stays a note on the form; it is not turned into an estimated date of birth.

### Next Steps
- Development otherwise paused: next options M2 Maternity, ICU, Arabic for master data (`IMPLEMENTATION_PLAN.md`).

## 24 · Session Handover — 2026-12-20 (Claude Code → next agent): M2 Maternity

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `4393263`.

### Session History & Objective
- User: "Start M2 Maternity" – the option proposed after M1: high-risk pregnancy, antenatal investigations, overdue
  visit alert. Plan entry *M2* in `IMPLEMENTATION_PLAN.md` (decisions recorded there per the standing instruction).

### What Changed
- `hms/schema.sql`: `ob_risk_assessments`, `ob_anc_tests`, `ob_investigations` (+ indexes on pregnancy).
- `hms/obstetrics.py`: `RISK_FACTORS` / `RISK_LEVELS` / `DERIVED_FLAGS` / `TEST_STATUSES`, `seed_tests` (called from
  `db.migrate`), `gest_weeks_now`, `derived_flags`, `risk_summary`, `overdue_since`, `schedule`, `open_visits`; routes
  `risk_save` (anc:edit), `order_tests` (anc:create + `can('emr_patients','consult')`, else 403; open editable visit of
  the same patient, `ipd.can_order`, `orders.place_services`, IP → `post_orders`), `test_schedule` (GET anc:view, POST
  `require('anc','edit')`). List: tabs High risk / Overdue visits with counts, columns gestation / risk / next visit.
- Templates: `obstetrics/_risk.html` (badge macro), `test_schedule.html` (new); `index.html`, `pregnancy_view.html`
  (risk card, investigations table with order form, overdue banner), `patient.html`, `pregnancy_print.html`.
- `hms/i18n.py` `variable_texts()`: risk factors, levels, "<level> risk", derived flags, test statuses; 69 Arabic
  entries. `API.md` +3 routes. Test `test_m2_risk_assessment_investigations_and_overdue_visits`.

### Errors Encountered & Root Cause Analysis
- *Error:* the new test failed on `"Not due yet" in page`. *Why:* the status logic checked "no service mapped" before
  the gestational window, so every unmapped future test showed "No service mapped". *Fix:* the status is always the
  window / order state; an unmapped service is shown in the Service column (`tr("No service mapped")`) and the row is
  simply not orderable.

### Current System State
- **Full suite: 305 passed (20 min 13 s)**; pushed as `af1f55a`.
- **Review fixes (follow-up commit):** (1) `open_visits` filtered visits to `encounter_at >= yesterday`, so a visit
  still Open from earlier (e.g. an admission) was never offered and the IP branch was unreachable – now every Open visit
  plus visits closed today (`editable()` decides), `LIMIT 20`, and a doctor sees only their own visits (else
  `get_encounter` would 403). (2) With no LMP / EDD the schedule showed every test *Due now* and pre-ticked all of them
  (one click would order and bill 15 tests) – now status *Gestation unknown*, orderable by hand, never pre-ticked. The
  M2 test covers both. Docs synced (sections 02 / 06, `CLAUDE.md`, plan, README, `GEMINI.md`, `AGENTS.md`).
- **Follow-up full suite: 305 passed (20 min 16 s).** Pushed to `main`.

### Key Decisions & Constraints
- Investigations reuse the EMR order engine on the patient's open visit (no parallel orders / results); ordering is a
  doctor's act (needs EMR consult). Derived risk flags and overdue visits are computed, never stored. The M2 child
  tables are not in `merge.MOVE` (they follow the pregnancy).

### Next Steps
- Development pauses again after M2. Next maternity phases when asked: labour & delivery (partograph, delivery note,
  birth registration with the baby's MRN), postnatal, NICU. The hospital must map the antenatal tests to services.

## 25 · Session Handover — 2026-12-20 (Claude Code → next agent): M3 Labour & delivery (M3-1 + M3-2)

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `783ae7c`.

### Session History & Objective
- User: "Start M3 labour and delivery". Split (plan entry *M3*): **M3-1** labour episode + partograph (this section),
  **M3-2** delivery, babies, birth registration (next). Partograph model checked online and chosen per the standing
  instruction: **WHO Labour Care Guide (2020)** – active phase from 5 cm, per-centimetre time limits.

### What Changed
- `hms/schema.sql`: `ob_labours`, `ob_partograph_entries` (+ indexes). `hms/db.py`: `had_labour` grant (anc holders).
- `hms/modules.py`: menu `labour` "Labour & Delivery" in the Obstetrics module (desc updated). `hms/__init__.py`
  registers `labour.bp`. `hms/i18n.py`: `labour` in `MESSAGE_MODULES`; statuses, membranes, liquor, urine, alerts in
  `variable_texts()`.
- `hms/labour.py` (new): `entry_alerts`, `progress`, `cervicograph_svg`; routes `index`, `start`, `view`, `add_entry`,
  `end`. Templates `labour/index.html`, `start.html`, `view.html`; pregnancy page links *Start labour* / *Labour in
  progress*.
- ~85 Arabic entries incl. the two progress pattern keys; `API.md` +5 routes; test `test_m3_labour_partograph_alerts_and_end`.

### Errors Encountered & Root Cause Analysis
- M3-1: none (the new test passed first time after writing; an unused Arabic stub in the test was replaced by a
  real check that the Arabic page shows the translated progress alert).

### Current System State
- **Full suite (all of M3, as the user asked): 307 passed (20 min 37 s).** Pushed to `main`.

### Key Decisions & Constraints
- Labour hangs off the pregnancy, not the patient (not in `merge.MOVE`); admission / ER visit links are informational.
- Alerts are computed from the entries each time; progress alerts are formatted English strings shown with `msg()`.
- Delivered is only set by recording the delivery (M3-2); the pregnancy then closes with reason "Delivered".

### M3-2 (same push; user: "Don't run the full suite – complete M3 and run")
- `hms/schema.sql`: `ob_deliveries`, `ob_babies` (incl. `stillbirth_type`, `died_at`, `death_cause` – added after the
  user asked "Fetus mortality / newborn death (up to 7 days) handled in this module?"). `merge.MOVE` +
  `("ob_babies", "baby_patient_id", "newborn records")`.
- `hms/labour.py`: `MODES` … `DEATH_KINDS`, `delivery_flags`, `baby_flags`, `death_kind`, `_baby_form`,
  `register_baby`; routes `delivery`, `baby_death`, `print_record`, `birth_notification`. Templates
  `labour/delivery.html`, `_delivery.html`, `print.html`, `birth_notification.html` (bilingual, `patient_print`);
  `labour/view.html` delivery card with babies, flags, neonatal death form. ~95 Arabic entries; `API.md` +4 routes;
  test `test_m3_delivery_babies_registration_and_neonatal_death`.
- Decisions: neonatal death is recorded after delivery (not as a delivery outcome) so its time and cause are known;
  stillbirths need Fresh / Macerated; the baby gets no wristband / admission here (NICU / ADT later). The user then
  asked "What about MTP" – not built; proposed as the next part (see Next Steps).

### Next Steps
- Development pauses after M3. Proposed next: MTP / early pregnancy loss (structured close outcomes – miscarriage,
  ectopic, molar, termination – with the Saudi rules for termination: medical-committee approval, gestation limit,
  consents), then postnatal care (M4) and NICU.

## 26 · Session Handover — 2026-12-20 (Claude Code → next agent): M3-3 Early pregnancy loss & MTP

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `a5ca0ed` (M3 pushed).

### Session History & Objective
- User asked "What about MTP" during M3-2, then "Yes, build MTP and early pregnancy loss". Saudi rules checked online:
  MOH *Law of Practicing Healthcare Professions*, Art. 22 and implementing regulation 22-1 / 22-2 (plan entry *M3-3*).

### What Changed
- `hms/db.py` `EXTRA_COLUMNS`: `ob_pregnancies.outcome`, `outcome_date`, `end_gest_weeks`, `management`.
- `hms/schema.sql`: `ob_mtp_requests`. `hms/modules.py`: `anc` gains `approve` (help text extended; granted by hand –
  the `had_anc` grant stays view / create / edit / print).
- `hms/obstetrics.py`: `CLOSE_OUTCOMES`, `OUTCOMES`, `MANAGEMENT`, `MTP_*`, `mtp_problem`, `gest_days_now`,
  `mtp_requests`; `pregnancy_close` now structured; routes `mtp_request`, `mtp_decide` (anc:approve), `mtp_consent`,
  `mtp_perform`, `mtp_cancel`, `mtp_print`. `hms/labour.py`: a delivery also sets `outcome = 'Delivered'`, date and
  weeks (`_gest_weeks_at`).
- Templates: `obstetrics/pregnancy_view.html` (structured close form, outcome display + molar hCG reminder, MTP card),
  `mtp_print.html` (new), `patient.html` / `index.html` show the outcome. ~75 Arabic entries; `API.md` +6 routes and
  the close row updated; test `test_m3_early_pregnancy_loss_and_mtp_committee_rules`; M1 test's close now posts an outcome.

### Errors Encountered & Root Cause Analysis
- *Error:* `test_anc_pregnancy_and_visits_workflow` failed – `closed_reason == 'Delivered'`. *Why:* closing now needs a
  structured outcome, and the test closed with only a reason "Delivered" (which, in the new model, only a delivery
  sets). *Fix:* the test closes with outcome "Transferred care" and reason "Delivered elsewhere" and asserts both.

### Current System State
- **Full suite: 308 passed (21 min 11 s).** Pushed to `main`.

### Key Decisions & Constraints
- Every MTP needs the committee decision, also within 40 days (conservative). The recorder of the decision has
  `anc:approve` and is not the requester. Performing re-checks the gestation (days since the request added).
- Termination can't be chosen in the manual close; Delivered only from a delivery.

### Next Steps
- Development pauses. Next maternity options: M4 postnatal care (mother and baby follow-up), NICU; grant `anc:approve`
  to the committee secretary / obstetric lead by hand.

## 27 · Session Handover — 2026-12-20 (Claude Code → next agent): M4 Postnatal care

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `235500c`.

### Session History & Objective
- User: "Start M4 postnatal care". Plan entry *M4* (WHO 2022 postnatal contacts, chosen per the standing instruction).

### What Changed
- `hms/schema.sql`: `ob_postnatal_visits`, `ob_newborn_checks`. `hms/db.py`: `had_postnatal` grant (labour holders).
- `hms/modules.py`: menu `postnatal` "Postnatal Care" (Obstetrics desc updated). `hms/__init__.py` registers
  `postnatal.bp`; `hms/i18n.py`: module in `MESSAGE_MODULES`, lists and flags in `variable_texts()`.
- `hms/postnatal.py` (new): `CONTACTS`, lists, `mother_flags`, `baby_flags`, `contacts`; routes `index`, `view`,
  `add_visit`, `add_check`, `print_record`. Templates `postnatal/index.html`, `view.html`, `print.html`; the labour page
  links *Postnatal Care* after a delivery. ~90 Arabic entries; `API.md` +5 routes; test
  `test_m4_postnatal_contacts_visits_and_newborn_checks`.

### Errors Encountered & Root Cause Analysis
- None (the new test passed first time).

### Current System State
- **Full suite: 309 passed (21 min).** Pushed to `main`.

### Key Decisions & Constraints
- Contacts and danger signs are computed, never stored; a contact counts when a visit falls in its window (+1 day).
- Only live-born babies who have not died get checks; vaccines are ticks per check (the latest status is "given" if
  any check ticked it).

### Process decision
- User (20 Dec, during this part's full run): "Use the faster option from next part" – from the next part, the
  module's tests plus the app-wide checks before each push; the full suite once before a group of parts or once a day
  (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, `TESTING.md` updated). This part (M4) still finishes its full run.

### Next Steps
- Development pauses. Next maternity option: NICU (admission of the baby, wristband, APGAR / growth charts,
  ventilation), or another roadmap module.

## 28 · Session Handover — 2026-12-20 (Claude Code → next agent): N1 NICU episode and flowsheet

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `aa9871d`.

### Session History & Objective
- User: "Start NICU". Plan entry *N* (two parts). First part under the new testing rule (module tests + app-wide checks).
  The user also asked "Birth Registration is handled?" – answered in chat (M3-2 baby record + hospital birth
  notification; national civil registration is a future integration).

### What Changed
- `hms/schema.sql`: `nicu_episodes`, `nicu_obs`. `hms/modules.py`: new module `neonatal` (*Neonatal ICU*) with menu
  `nicu` (granted by hand). `hms/merge.py`: `("nicu_episodes", "patient_id", "NICU episodes")`. `hms/__init__.py`
  registers `nicu.bp`; `hms/i18n.py`: `nicu` in `MESSAGE_MODULES`, lists / alerts in `variable_texts()`.
- `hms/nicu.py` (new): `obs_alerts`, `birth_details`, `age_label`; routes `index`, `admit`, `view`, `add_obs`, `end`.
  Templates `nicu/index.html`, `admit.html`, `view.html`. ~70 Arabic entries; `API.md` +5 routes; test
  `test_nicu_episode_on_adt_admission_flowsheet_alerts`.

### Errors Encountered & Root Cause Analysis
- None (the new test passed first time).

### Current System State
- **Checks: module tests + app-wide checks – 50 passed (3 min 29 s).** Pushed to `main` (no full suite, per the
  20 Dec rule; the full suite closes the NICU group with N2).

### Key Decisions & Constraints
- NICU is a clinical layer on the ADT admission (no second admission, bed or account); the menu is granted by hand.
- The ROP oxygen alert uses the birth gestation (< 32 weeks); mean BP alert uses birth gestation weeks (a common
  rule of thumb for the first days).

### Next Steps
- N2: growth entries and weight chart, corrected gestational age, ROP / cranial ultrasound / hearing screening due and
  results, NICU discharge summary print; then the full suite and push.

## 29 · Session Handover — 2026-12-20 (Claude Code → next agent): N2 NICU growth, screening, discharge summary

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `5a62d8d` (N1).

### What Changed
- `hms/schema.sql`: `nicu_growth`, `nicu_screens`. `hms/nicu.py`: `SCREEN_KINDS` / `SCREEN_RESULTS` / `DUE_STATUSES`,
  `corrected_age`, `screening_due`, `weight_svg`, `regained_day`, `n2_context`; routes `add_growth`, `add_screen`,
  `summary`. `nicu/view.html` growth + screening cards and *Discharge summary* link; `nicu/summary.html` (new).
  ~35 Arabic entries; `API.md` +3 routes; test `test_nicu_growth_screening_due_and_discharge_summary`.

### Errors Encountered & Root Cause Analysis
- *Error:* `i18n-missing` listed SVG fragments (`<line x1="{0}" …`) as untranslated messages. *Why:* the chart builder
  appended to a list named `out`, and `out` is one of the names the Arabic check reads as a message list
  (`i18n.MESSAGE_LISTS`). *Fix:* the list in `weight_svg` is named `svg` (the cervicograph already used `parts`).
  Gotcha recorded: never name a non-message list `errors` / `problems` / `warnings` / `issues` / `out`.

### Current System State
- **Full suite (closes the NICU group): 311 passed (21 min 20 s).** Pushed to `main`.

### Next Steps
- Development pauses. Next options: ICU, mortuary, or Arabic for master data. NICU menu is granted by hand.

## 30 · Session Handover — 2026-12-20 (Claude Code → next agent): Rooming-in cradle and newborn band

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `0c2d211`.

### Session History & Objective
- User asked "Baby details can be entered without admission?" (yes – delivery, newborn checks, death, birth
  notification; only NICU needs an admission; gap: the band needed an admission). Then: "add the newborn wristband;
  temporary admission (automatically) in a cradle bed (no admission fee or bed charges), same room and bed as the
  mother …; deleted when the mother is discharged …; NICU / admission → normal ADT flow".

### What Changed
- `hms/schema.sql`: `ob_rooming_in`. `hms/labour.py`: cradle row at delivery for each live birth of an admitted
  mother; `CRADLE_SQL`, `active_cradles`, `cradles_of` (context processor), `cradle_of_baby`; route `baby_band`;
  view passes each baby's cradle. `hms/postnatal.py`: cradle per baby.
- Templates: `labour/baby_band.html` (new); `labour/view.html` (band button, rooming-in location); `postnatal/view.html`;
  `ip/beds.html` and `ip/nursing_list.html` (👶 cradle line). 4 Arabic entries; `API.md` +1 route; test
  `test_rooming_in_cradle_and_newborn_band`.

### Errors Encountered & Root Cause Analysis
- *Error:* the test's Nursing IP check found no cradle. *Why:* the Nursing IP list shows a nursing station only when
  one is chosen (`station_id`). *Fix:* the test passes the mother's station. Then `IndexError: No item with that key` –
  `admit_for_test` returns the raw `admissions` row, which has no `station_id`; the test reads it from
  `current_admission`.

### Key Decisions & Constraints
- Not an ADT admission (advisor review): avoids a doubled bed on the bed board, census / occupancy changes, blocking
  the normal admission, an extra encounter / bill / HL7 A01 and the gender rule. Active state is computed, so no
  discharge / transfer / cancel hooks are needed. Nurses' newborn entries stay in Postnatal newborn checks (the Nursing
  vitals page needs an encounter) – offered to the user as a follow-up if they want vitals / MAR for the baby.

### Current System State
- **Extended checks (module + ADT / nursing / census / billing / pharmacy + app-wide): 70 passed (4 min 54 s).** Pushed to `main`.

## 31 · Session Handover — 2026-12-20 (Claude Code → next agent): Newborn referral and billing

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `31612ec` (cradle).

### Session History & Objective
- User: no admission for the newborn; doctors / nurses need the baby's file, documentation and basic services with
  billing. An OPD referral was built first (not pushed); the user then asked for an "IP referral": the baby's own bill
  when there are orders, the mother's insurance if covered else cash, cash / uncovered services billed like OPD before
  they proceed (deposit idea dropped), and a validation for doctors and nurses. Saudi rule checked online (Insurance
  Authority FAQ: newborn covered under the mother's policy up to 30 days from birth).

### What Changed
- New `hms/newborn_billing.py` (coverage, dependent policy, insurance account, `route_orders`, `unpost`, `summary`,
  Jinja `newborn_cover`). `hms/schema.sql`: `nb_referrals`. `hms/merge.py`: `nb_referrals.patient_id`.
  `hms/labour.py`: `referral_doctors`, `baby_visit`, `baby_refer` (visit with `bill=False`, referral row, dependent
  policy), labour view summary. `hms/orders.py`: `place` routes newborn orders and flashes covered / pay-first;
  `cancel` unposts from the newborn insurance account. `hms/order_sets.py`: same routing after the set is applied.
  Templates: `labour/refer.html` (new), `labour/_newborn_cover.html` (new), `labour/view.html`, `emr/chart.html`,
  `nursing/record.html`, `ip/nursing_list.html` (*Baby's file*). Arabic entries; `API.md` route; tests
  `test_newborn_referral_insured_covered_and_uncovered_services`, `test_newborn_referral_cash_baby_billed_like_opd`.

### Errors Encountered & Root Cause Analysis
- *Error:* `IndexError: No item with that key` – the test read `bills.total`; the columns are `gross` / `net`.
- *Error:* comparing a `sqlite3.Row` with a tuple failed in the test – compared `tuple(row)`.
- *Error:* the nursing notice check returned the dashboard – the vitals page is `/nursing/encounter/<eid>`.
- *Arabic:* an order flash glued an English plural ending and the referral flash joined two strings (the Arabic check
  can't read a `+` expression) – split into separate flashes.

### Key Decisions & Constraints
- Not an IP encounter type: an IP encounter without an admission can't order (`ipd.can_order`, `post_orders`). The visit
  stays Self pay so the front office bills uncovered services as OPD; covered ones go to a separate insurance account
  (one payer per bill). Coverage per service = the insurer's price list in force has the service (no list = covered).

### Current System State
- **Full suite: 314 passed (21 min 44 s).** Pushed to `main`.

### Next Steps
- Development pauses. Options: ICU, mortuary, Arabic for master data; NPHIES newborn claim fields later.

## 32 · Session Handover — 2026-12-20 (Claude Code → next agent): ICU – episode, flowsheet, devices, scores

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `067cc3d`.

### Session History & Objective
- User: "Start ICU". Plan entry *I — Adult ICU* in `IMPLEMENTATION_PLAN.md` (I1 episode / flowsheet / devices; I2 APACHE
  II, daily SOFA, discharge summary). Built like NICU on the ADT admission.

### What Changed
- New `hms/icu.py` (blueprint `icu` /icu: index, admit, view, add_obs, add_device, remove_device, end), templates
  `icu/index.html`, `icu/admit.html`, `icu/view.html` (includes the I2 `icu/_scores.html` if present).
  `hms/schema.sql`: `icu_episodes`, `icu_obs`, `icu_devices`. `hms/modules.py`: module `critical_care`, menu `icu`.
  `hms/merge.py`: `icu_episodes.patient_id`. `hms/__init__.py`: registered. `hms/i18n.py`: `icu` in `MESSAGE_MODULES`,
  lists in `variable_texts()`. ~100 Arabic entries; `API.md` +7 routes; test
  `test_icu_episode_flowsheet_alerts_and_devices`.

- **I2:** `icu.py` APACHE II (`APACHE_BANDS`, `apache_oxygenation`, `apache_score`, `apache_prefill`, route `apache`),
  SOFA (`sofa_score`, `sofa_prefill`, route `sofa`), `ventilator_days`, `scores_context`, route `summary`; tables
  `icu_apache`, `icu_sofa`; templates `icu/_scores.html`, `icu/apache.html`, `icu/sofa.html`, `icu/summary.html`; test
  `test_icu_apache_sofa_and_summary` (worked examples APACHE II 42, SOFA 16).

### Errors Encountered & Root Cause Analysis
- *Error:* `TypeError: 'str' object is not callable` at `print_base.html:29` on the summary. *Why:* `scores_context`
  passed a variable named `today` (a date string), hiding the Jinja `today()` helper. *Fix:* renamed to `today_iso`.
- *Process:* I2 files were edited while the I1 faster checks ran, so that run's Arabic coverage failure was expected and
  the run doesn't count; I1 and I2 were pushed together after one full suite.

### Key Decisions & Constraints
- APACHE II without predicted mortality (needs the diagnostic category weights); missing values count 0 and are flagged.
  SOFA: respiration 3–4 only when ventilated; urine < 500 / < 200 mL a day raises renal to 3 / 4.
- Alert ranges: Surviving Sepsis 2021 (MAP 65, lactate 2), Berlin ARDS P/F bands, lung-protective plateau ≤ 30,
  NICE-SUGAR glucose ceiling 10 mmol/L, KDIGO urine < 0.5 mL/kg/h (over the interval since the previous entry, needs
  the weight). Device days count the insertion day as day 1.

### Current System State
- **Full suite (closes the ICU group): 316 passed (22 min 6 s).** Pushed to `main`.

### Next Steps
- Development pauses. Options: mortuary, Arabic for master data; ICU follow-ups (VAP / CLABSI bundles, sedation
  holidays, infection-control device-day rates in the KPIs).

## 33 · Session Handover — 2026-12-20 (Claude Code → next agent): Clinical pharmacy CP1 – verification

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `dcc5058` (ICU).

### Session History & Objective
- User: "Start clinical pharmacy" with POM (doctor records on admission, pharmacist verifies), IV preparation and
  verification, TPN, protocols such as PCA, and anything else. Plan *CP — Clinical pharmacy* (CP1–CP5) written; CP1
  (pharmacist verification) built first because the rest passes through it.

### What Changed
- New `hms/clinpharm.py` (queue, review / decision, intervention response, interventions report, setting, Jinja
  helpers), templates `clinpharm/index.html`, `verify.html`, `interventions.html`. `hms/db.py`: columns
  `medications.verify_status` / `verified_by` / `verified_at` / `verify_note`, `drug_generics.high_alert` / `lasa`,
  `compliance_settings.require_rx_verification`, `med_administrations.unverified_reason`; upgrade marks older orders
  Verified and grants `pharmacy_verify` view / verify to Inpatient Panel holders. `hms/schema.sql`: `pharm_interventions`.
  `hms/modules.py`: menu `pharmacy_verify`. `hms/pharmacy.py`: dispense gate (`dispense_problem`) + badge in
  `pharmacy/dispense.html`. `hms/mar.py` + `mar/_dose.html`: unverified reason / rejected block. `hms/drugs.py` +
  `master/drug_generics.html`: high-alert / LASA. `emr/chart.html`: verification badge. `merge.py`, `i18n.py`,
  `__init__.py`, ~70 Arabic entries, `API.md` +4 routes, tests `test_cp1_pharmacist_verification_gate_and_interventions`,
  `test_cp1_mar_unverified_reason_and_rejected_block`.

### Errors Encountered & Root Cause Analysis
- *Error:* `AttributeError: 'NoneType' object has no attribute 'group'` in `token()` from `admit_for_test`. *Why:*
  `admit_for_test` checks patient 1 in again, but patient 1 already had an open OP visit in the same test, so the page
  had no form. *Fix:* the MAR part is a separate test.
- *Design:* the dispense check was first a `(ok, why)` helper whose message the Arabic check can't read; renamed
  `dispense_problem` returning the message (read by `MESSAGE_RETURNS`).

### Key Decisions & Constraints
- A new column instead of new `dispense_status` values (many filters read that column). Verification gated by a setting
  (off by default) so the hospital decides when it starts; the MAR is never hard-blocked except for Rejected (emergency /
  STAT first doses with a reason, as CBAHI allows).

### Current System State
- **Full suite: 318 passed (22 min 43 s).** Pushed to `main`.

### Next Steps
- CP2 patient's own medication and admission reconciliation, then CP3–CP5 (when the user continues).

## 34 · Session Handover — 2026-12-20 (Claude Code → next agent): CP2 patient's own medicines

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `bfeb619` (CP1).
  User: "Continue without me… find answers online if there are any questions" – CP2–CP5 built in order.

### What Changed
- New `hms/pom.py` (blueprint `pom`: `admission`, `decide`, `verify_item`), templates `pom/admission.html`,
  `clinpharm/pom.html`; `hms/clinpharm.py` `pom`, `pom_verify`, `pom_dispose`; `hms/schema.sql` `pom_items`;
  `hms/db.py` `medications.supply`; `hms/modules.py` `pom` on `emr_patients`; `hms/mar.py` + `mar/patient.html`
  (supply badge, no "not issued" warning); `ip/_chart_panel.html` link; `merge.py`, `i18n.py`, `__init__.py`, Arabic,
  `API.md` +5 routes; test `test_cp2_patients_own_medicines_reconciliation_and_disposal`.

### Errors Encountered & Root Cause Analysis
- *Error:* `TypeError: 'NoneType' object is not subscriptable` reading the witness user. *Why:* `make_user` privileges
  are `"menu:action"` strings; a tuple of pairs created no login. *Fix:* `privs=["pharmacy_verify:view"]`.

### Key Decisions & Constraints
- POM continued medicines are IP medications with `dispense_status` NULL (the pharmacy panels never list them) and
  `verify_status` Verified (the pharmacist's check is the verification). Disposal is the pharmacist's; a destroyed
  medicine needs another user as witness (CBAHI medication disposal).

### Current System State
- **Faster checks (module + pharmacy / MAR / verbal / order sets + app-wide): 70 passed (5 min 13 s).** Pushed to `main`.

### Next Steps
- CP3 controlled drugs and high-alert double-check, CP4 IV admixture / TPN, CP5 PCA, stewardship, ADR.

## 35 · Session Handover — 2026-12-20 (Claude Code → next agent): CP3 controlled drugs and high-alert double-check

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `07aa0ca` (CP2).

### What Changed
- New `hms/controlled.py` (register from `stock_moves`, wastage, shift counts, `is_controlled`, `witness_problem`),
  template `controlled/index.html`; `hms/schema.sql` `cd_wastage`, `cd_counts`; `hms/db.py` columns
  `drug_generics.controlled`, `med_administrations.double_check_by`, `bill_items.cd_witness_id` + grant of
  `controlled_drugs` to Inpatient Panel holders; `hms/modules.py` menu `controlled_drugs`; `hms/drugs.py` +
  `master/drug_generics.html` controlled class; `hms/pharmacy.py` + `pharmacy/dispense.html` witness for controlled
  items; `hms/mar.py` + `mar/_dose.html` double-check (`needs_double_check`, context helpers); `merge.py`
  (`cd_wastage.patient_id`), `i18n.py`, `__init__.py`, Arabic, `API.md` +3 routes; tests
  `test_cp3_controlled_drugs_witness_register_count_wastage`, `test_cp3_mar_high_alert_double_check`.

### Errors Encountered & Root Cause Analysis
- *Error:* `AttributeError: 'NoneType' object has no attribute 'group'` in `token()` again from `admit_for_test` after an
  OP visit of patient 1 in the same test (setting the visit Closed by SQL didn't help). *Fix:* the MAR part is its own
  test (same fix as CP1).

### Key Decisions & Constraints
- Register derived from `stock_moves` (no second balance); wastage records no stock move. Second person = any other
  active user with a login (as the blood transfusion bedside check).

### Current System State
- **Faster checks (module + pharmacy / MAR / stock + app-wide): 74 passed (5 min 31 s).** Pushed to `main`.

### Next Steps
- CP4 IV admixture and TPN, CP5 PCA, stewardship, ADR.

## 36 · Session Handover — 2026-12-20 (Claude Code → next agent): CP4 IV admixture and TPN compounding

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `82e34f3` (CP3).

### What Changed
- New `hms/compounding.py` (blueprints `compound` and `tpndoc`; `tpn_figures`, `iv_figures`, steps, label), templates
  `compounding/index.html`, `view.html`, `label.html`, `tpn_order.html`, `_figures.html`; `hms/schema.sql` `cmp_orders`;
  `hms/modules.py` menu `pharmacy_compounding` (actions view / create / verify / release – existing action names, no new
  one) and `tpndoc` on `emr_patients`; `hms/db.py` grant to Inpatient Panel holders; `ip/_chart_panel.html` TPN link;
  `merge.py`, `i18n.py`, `__init__.py`, Arabic, `API.md` +6 routes; test `test_cp4_tpn_figures_and_compounding_steps`.

### Errors Encountered & Root Cause Analysis
- None: the test passed on the first run. (Design: a new `check` action was avoided – `verify` / `release` already exist
  in `modules.ACTIONS` with their help text.)

### Key Decisions & Constraints
- Formulas checked online: osmolarity = dextrose g/L × 5 + amino acid g/L × 10 + cation mEq/L × 2, peripheral limit
  900 mOsm/L; Ca (mEq/L) × PO4 (mmol/L) > 200 as a screen (pharmacist confirms with the product's curve). Ingredients
  are still issued and charged through the IP panel; compounding has no separate fee.

### Current System State
- **Faster checks (module + pharmacy / MAR + app-wide): 64 passed (4 min 35 s).** Pushed to `main`.

### Next Steps
- CP5: PCA order and monitoring, antimicrobial stewardship (restricted antibiotics, 72 h review), ADR reports; then the
  full suite closes the clinical-pharmacy group.

## 37 · Session Handover — 2026-12-20 (Claude Code → next agent): CP5 PCA, stewardship, ADR – clinical pharmacy complete

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `2311e95` (CP4).

### What Changed
- New `hms/protocols.py` (blueprints `pcadoc`, `pcanurse`, `amr`, `adr`; `pca_alerts`, `amr_problem`, `review_due`),
  templates `protocols/pca_order.html`, `pca_list.html`, `pca_chart.html`, `stewardship.html`, `adr.html`;
  `hms/schema.sql` `pca_orders`, `pca_obs`, `amr_reviews`, `adr_reports`; `hms/db.py` `drug_generics.restricted_amr`,
  `medications.amr_status`; `hms/modules.py` (`pcadoc` on `emr_patients`, `pcanurse` on `nursing_mar`, `amr` / `adr` on
  `pharmacy_verify` + action `approve`); `hms/clinpharm.py` `dispense_problem` also checks stewardship; Generic Master
  restricted flag; links on the IP chart bar (PCA), the MAR station (PCA monitoring) and the verification queue
  (Stewardship, ADR reports); `merge.py`, `i18n.py`, `__init__.py`, Arabic, `API.md` +8 routes; tests
  `test_cp5_pca_order_and_monitoring_alerts`, `test_cp5_stewardship_approval_review_and_adr`.

### Errors Encountered & Root Cause Analysis
- *Avoided before running:* a template variable named `today` (it hides the `today()` helper – the ICU summary error)
  renamed `today_iso`; a message built from a lower-cased label (`Enter {label.lower()}.`) changed to `{label}: enter a value.`
  (Arabic rule). *Process error in this session:* the CP1 document script failed silently in a background run
  (`DATABASE.md`'s last section had no following heading); fixed with CP2 – always check document scripts' output.

### Key Decisions & Constraints
- PCA limit must not exceed what the lockout allows (bolus × 60 / lockout + basal, per 1 or 4 hours). POSS 3–4, RR < 10,
  SpO2 < 92 per common PCA protocols. Stewardship applies only to generics the hospital flags as restricted; the
  72-hour review lists every antimicrobial order (flag or drug class). `pharmacy_verify:approve` is granted by hand
  (ID physician / stewardship pharmacist).

### Current System State
- **Full suite (closes clinical pharmacy CP1–CP5): 323 passed, 1 failed (23 min 41 s)** – `test_unregistered_booking_validation` hit `sqlite3.OperationalError: disk I/O error` at `hms/auth.py:20` (the temporary test database on this machine, not the code); re-run alone it passes. Pushed to `main`.

### Next Steps
- Development pauses. Hospital: grant `pharmacy_verify:approve`, flag high-alert / LASA / controlled / restricted
  generics, decide when to switch on "Require pharmacist verification before dispensing".

## 38 · Session Handover — 2026-12-20 (Claude Code → next agent): Histopathology and cytology

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `0a9e3ee` (CP5).

### Session History & Objective
- User asked whether lab histopathology was done (only a biopsy service with a free-text report existed), then
  "build histopathology and cytology". Plan *HP* in `IMPLEMENTATION_PLAN.md`.

### What Changed
- New `hms/pathology.py` (blueprint `pathology`, `seed_pathology`, cases, specimens, gross / blocks, slides, bench
  steps, frozen sections, report + sign-out into `diag_results`, addenda / amended reports, archive, loans, print),
  templates `pathology/index.html`, `accession.html`, `view.html`, `print.html`; `hms/schema.sql` 7 `path_*` tables;
  `hms/modules.py` menu `histopathology`; `hms/db.py` grant + `seed_pathology` call after `seed_services`;
  `hms/lab.py` result entry refuses an order with a case; `merge.py`, `i18n.py`, `__init__.py`, ~150 Arabic entries,
  `API.md` +14 routes; test `test_hp_histopathology_case_to_signed_out_report`.

### Errors Encountered & Root Cause Analysis
- *Arabic check:* `report_text` built the report in a list named `out` (read by the check as messages) – renamed.
- *Test:* `login(client)` while signed in as another user found no form – used `relogin(client, "admin", "admin-pass-123")`.

### Key Decisions & Constraints
- Sign-out writes the standard lab result (Authorised, one level) instead of a separate report store, so the EMR,
  report printing and critical paths need no change; the pathologist's sign-out is the authorisation (the lab's 1–3
  levels don't apply to pathology). Amended reports keep the previous diagnosis and the reason (CAP / CBAHI).

### Current System State
- **Full suite: 325 passed (24 min).** Pushed to `main`.

### Next Steps
- Development pauses. Hospital: grant `histopathology:authorise` to pathologists; map their biopsy / cytology services
  to the Histopathology / Cytology sub-categories.

## 39 · Session Handover — 2026-12-20 (Claude Code → next agent): Microbiology and cumulative antibiogram

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `6426c89` (HP).

### What Changed
- New `hms/microbiology.py` (blueprint `micro`, `seed_microbiology`, receive, work, isolates, susceptibility, reports,
  setup, `antibiogram_data` / antibiogram, alerts, print), templates `micro/index.html`, `receive.html`, `view.html`,
  `setup.html`, `antibiogram.html`, `alerts.html`, `print.html`; `hms/schema.sql` 5 `micro_*` tables; `hms/modules.py`
  menu `microbiology`, `micro.antibiogram` / `micro.alerts` in SHARED_ENDPOINTS; `hms/db.py` grant + seed;
  `hms/lab.py` entry refuses an order with a microbiology case; `merge.py`, `i18n.py`, `__init__.py`, Arabic, `API.md`
  +11 routes; test `test_mb_microbiology_culture_reports_and_antibiogram`.

### Errors Encountered & Root Cause Analysis
- *Test:* an antibiogram fixture case pointed at a non-existent order → `sqlite3.IntegrityError: FOREIGN KEY constraint
  failed`; fixed by copying a real `service_orders` row for the same patient.

### Key Decisions & Constraints
- S / I / R is entered, not computed: CLSI / EUCAST breakpoint tables are licensed. Cascade reporting by the
  *report to clinician* tick. Positive blood / CSF culture = critical call recorded on the preliminary report.
  Antibiogram per CLSI M39 (first isolate per patient per organism, significant isolates of final cases, < 30 flagged).

### Current System State
- **Full suite: 326 passed (24 min 44 s).** Pushed to `main`.

### Next Steps
- Development pauses. Hospital: grant `microbiology:authorise` to microbiologists; review the organism / antibiotic
  lists; map culture services to the Microbiology sub-category.

## 40 · Session Handover — 2026-12-20 (Claude Code → next agent): Mortuary

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `fabbca6` (MB).

### What Changed
- New `hms/mortuary.py` (blueprint `mortuary`, `seed_mortuary`, `PENDING_SQL` / `pending`, register, certify, legal,
  receive, move, release, certificate, tag, slots, report), templates `mortuary/index.html`, `register.html`,
  `view.html`, `certificate.html` (bilingual patient print), `tag.html`, `slots.html`, `report.html`; `hms/schema.sql`
  `mort_deaths`, `mort_corrections`, `mort_slots`, `mort_bodies`; `hms/modules.py` module *Mortuary*, menu `mortuary`;
  `hms/db.py` seed call; `merge.py`, `i18n.py`, `__init__.py`, Arabic, `API.md` +12 routes; test
  `test_mo_mortuary_death_certificate_body_release`.

### Errors Encountered & Root Cause Analysis
- None in this part (the test passed on the first run).

### Key Decisions & Constraints
- The five existing death notes are read, not changed: *Deaths to register* is computed. Only the ER flow marked the
  patient Deceased before; registering a death now does it for all. The hospital issues the WHO medical certificate of
  cause of death; the official certificate is Civil Affairs' (not printed here). Non-natural or undetermined manner =
  medico-legal (police report, hold). Release is refused while a hold or a requested autopsy is open, or a natural death
  is uncertified. No mortuary charges (none in Saudi public practice; can be added via services later).

### Current System State
- **Full suite: 327 passed (24 min 54 s).** Pushed to `main`.

### Next Steps
- Development pauses. Hospital: grant the *Deaths & Mortuary* menu (verify = certifying doctors, release = mortuary
  staff); set up the real fridge slots.

## 41 · Session Handover — 2026-12-20 (Claude Code → next agent): Medical records

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `52fe455` (MO).

### What Changed
- New `hms/medrecords.py` (blueprints `mr` /records and `mrdoc` /emr/my-records; `DEFICIENCY_SQL` / `deficiencies`,
  coding queue / abstract / queries, release of information with `roi_problems`), templates `medrecords/_nav.html`,
  `_deficiencies.html`, `index.html`, `coding.html`, `code_visit.html`, `roi.html`, `roi_view.html`, `mine.html`;
  `hms/schema.sql` `mr_coding`, `mr_queries`, `mr_roi_requests`; `hms/modules.py` module *Medical Records*, `mrdoc` on
  `emr_patients`; `hms/templates/emr/index.html` link *My incomplete records*; `merge.py`, `i18n.py`, `__init__.py`,
  Arabic, `API.md` +6 routes; test `test_mr_medical_records_deficiencies_coding_roi`.

### Errors Encountered & Root Cause Analysis
- *Error:* `test_no_code_stores_utc_times` – `medrecords.py` used `date('now', '-365 days')` and `date('now', ?)`.
  *Why:* plain `date('now')` is UTC (project rule: local time). *Fix:* `date('now', 'localtime', …)`.
- *Process error (previous part, MO):* the document check ran while the background script was still writing and showed
  0 – the updates were in fact applied. Run document scripts in the foreground and check them afterwards.

### Key Decisions & Constraints
- Deficiencies are computed, not stored (no reconciliation job). The coder never edits the clinician's diagnoses; the
  abstract is separate. ROI due date 30 days (PDPL access request); a third party needs the patient's authorisation
  reference, court / police the order reference. Not built: paper chart tracking (records are electronic), ROI fees.

### Current System State
- **Full suite: 327 passed, 1 failed (25 min 12 s)** – `test_no_code_stores_utc_times`: three filters in
  `hms/medrecords.py` (lines 36, 48, 115) used `date('now', …)` (UTC) instead of `date('now', 'localtime', …)`; fixed,
  then that test, the MR test and the app-wide checks re-run: **48 passed (3 min 39 s)**. Pushed to `main`.

### Next Steps
- Development pauses. Hospital: grant *Medical Records* (edit = coders, approve / release = HIM officer); link doctors'
  logins to their doctor profile so *My incomplete records* works.

## 42 · Session Handover — 2026-12-20 (Claude Code → next agent): Rehabilitation

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `085013c` (MR).

### Session History & Objective
- User: "Rehabilitation (physiotherapy, occupational and speech therapy)", then session-wise ordering (2 units × 3
  sessions = 6 billed; the therapist sees billed / done / pending), appointments against a service or a room, and for
  insurance the sessions approved by the insurer with the payer's amount. Last request (not built yet): eligibility at
  registration, payer contracts with services needing approval, inpatient pre-approval, for all patients – phase *PC*.

### What Changed
- New `hms/rehab.py` (blueprints `rehab`, `rehabdoc`; `seed_rehab`, `lines_of`, referral, accept, assessment, goal,
  session, discharge, print, book / appointment / board / rooms, `approvals` + `_post_order`), templates `rehab/*.html`
  (refer, index, view, _lines, _chart_panel, print, board, rooms, approvals); `hms/schema.sql` 8 `rehab_*` tables;
  `hms/modules.py` module *Rehabilitation*, `rehabdoc` on `emr_patients`, `rehab.approvals` shared; `hms/db.py` seed;
  `hms/templates/emr/chart.html` (panel), `hms/templates/billing/index.html` (link); `merge.py`, `i18n.py`,
  `__init__.py`, Arabic, `API.md` +14 routes; tests `test_rh_rehab_session_billing_appointments`,
  `test_rh_rehab_insurance_approved_sessions`.

### Errors Encountered & Root Cause Analysis
- None at test time; two leftover `if False else` expressions and a joined-string message were removed before testing.

### Key Decisions & Constraints
- A line is one service order (qty = units × sessions) so billing, price lists and claims are unchanged. Insured OP lines
  are held for the insurer (NPHIES "professional" pre-authorisation adjudicates quantity and amount per item); the
  approved part is billed to the insurer at the payer's approved amount, the rest self-pay or dropped. S / I / R-style
  rules: none. Therapists are any active user.

### Current System State
- Faster checks (`rh_rehab` + app-wide): 49 passed (3 min 57 s). Full suite on `352d928` afterwards (baseline before PC): **330 passed (25 min 45 s)**.

### Next Steps
- Phase PC (payer contracts, eligibility at registration, approval only for contract-flagged services, IP
  pre-approval) – user request, being planned.

## 43 · Session Handover — 2026-12-20 (Claude Code → next agent): Payer contracts, eligibility, prior approval (PC1–PC3)

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `352d928` (RH; baseline full
  suite 330 passed).

### Session History & Objective
- User: eligibility at / after registration against the payer contract; only services needing approval go for approval;
  IP pre-approval; "implement it for all types of patients and services going forward"; "search online if any doubts".
  Online: NPHIES HFS IG (eligibility, per-item prior authorisation), CHI beneficiary rights (insurer answers within 60
  minutes, silence = approved), emergencies treated first and notified within 24 hours; draft unified provider contract
  (OP < SAR 500 without approval – consultation until 22 Dec 2026, not hard-coded). A reviewer pass (advisor) shaped the
  design: fail open, one rule function at every charge path, extend pre-auth per item, eligibility never blocking and
  after the commit, no co-pay in this phase.

### What Changed
- New `hms/contracts.py`; templates `contracts/index.html`, `view.html`, `desk.html`; `hms/schema.sql` `payer_contracts`,
  `payer_contract_rules`, `insurance_preauth_items`; `hms/db.py` EXTRA_COLUMNS (`service_orders.approval_status /
  preauth_id / approval_no`, `encounters.eligibility_override`, `medications.approval_status / approval_no`,
  `admissions.preauth_id`), `patient_insurance.eligibility_*` after `ensure_schema`, grant `payer_contracts`;
  `hms/modules.py` menu + shared desk; hooks in `orders.py`, `emr.py`, `clinpharm.py`, `billing.py` + `billing/new.html`,
  `billing/index.html`, `insurance.py` + `preauth_view.html`, `nphies.py`, `patients.py`, `encounters.py` +
  `encounters/form.html`, `ipd/adt_views.py`, `rehab.py`; i18n, Arabic, `API.md` +3; tests
  `test_pc_contracts_eligibility_and_held_services`, `test_pc_deemed_approval_medicines_and_ip_admission`; the RH insured
  test now creates a contract rule.

### Errors Encountered & Root Cause Analysis
- `sqlite3.OperationalError: no such table: patient_insurance` at `db.migrate` – the list table is created by
  `fields.ensure_schema`, after the EXTRA_COLUMNS loop; the three eligibility columns are added after `ensure_schema`.
- `test_nphies_setup_payers_fhir_validation_and_mock_transport`: claim not created – my per-item block was inserted
  between `elif decision == "Rejected"` and its `else`, so a full approval fell into "Specify what information the insurer
  requested"; moved after the `else`.
- Partly approved with items asked for a total amount → the total now comes from the items.
- An approved service pre-auth (with items) counted as admission pre-approval → `approved_preauth` excludes pre-auths
  with item lines.
- Two leftover `if False else` expressions removed (patients flash, rehab).

### Key Decisions & Constraints
- Fail open; ER never held; IP care never delayed (orders posted, flagged; IP medicines not held); OP held at billing.
  Eligibility never blocks: Ineligible → visit defaults to Self pay, Insurance needs a reason. Deemed approval only after
  60 minutes. Not built: patient share, rehab approved-part orders still posted by `rehab._post_order` (not
  `place_services`), planned admission with a linked approved pre-auth not covered by a test.

### Current System State
- **Full suite: 332 passed (26 min 19 s).** Pushed to `main`.

### Next Steps
- Development pauses. Hospital: enter payer contracts and their approval rules; switch on NPHIES for live eligibility.

## 44 · Session Handover — 2026-12-20 (Claude Code → next agent): MB2 – microbiology over days, panels, cascade, stewardship link

### Session Metadata
- **Date:** 2026-12-20. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `2153f2f` (PC).

### Session History & Objective
- User asked how antibiotics and multi-day results are handled, then "Check how other systems handling it (Saudi
  Market)" and "Yes, build MB2". Online: ASM Cumitech 1C (daily no-growth updates, preliminary with days to detection,
  bottle type and source, critical call with read-back, negative final states days incubated), King Fahad Hospital
  Madinah (BACTEC, 5-day incubation, MicroScan with expert rules), Saudi stewardship programmes (selective / cascade
  reporting, MOH national AMR plan), CLSI M100 tiers / intrinsic resistance.

### What Changed
- `hms/microbiology.py`: incubation rules, bottles / TTP, readings, calls, report versions (`_write_result(kind)`),
  interim / amended reports, `amend`, `reading`, `bottle`, `call` routes, Incubation due tab; groups, panels, intrinsic,
  cascade (`seed_rules`, `panel_for`, `apply_cascade`, `cascade_rules`), generic link, `bug_drug_mismatches`; setup
  editing. `hms/protocols.py` (stewardship queue shows mismatches). `hms/schema.sql` 8 tables; `hms/db.py`
  `micro_cases.amend_reason`, `micro_organisms.group_name`, `micro_antibiotics.generic_id`, `micro_ast.forced`.
  Templates `micro/view.html`, `index.html`, `setup.html`, `protocols/stewardship.html`; i18n, Arabic, `API.md` +4; test
  `test_mb2_reports_over_days_panels_cascade_and_mismatch`; `test_mb_microbiology_culture_reports_and_antibiogram`
  updated (call log, interim before final).

### Errors Encountered & Root Cause Analysis
- Existing MB test expected the old "enter the clinician informed" message – changed behaviour (read-back call log).
- MB2 test's incubation-due check used 3 days for a blood culture (rule 5 days) – test corrected to 6 days.

### Key Decisions & Constraints
- S / I / R stays manual (breakpoints licensed; no analyser interface). Cascade hides a reported line unless forced; the
  antibiogram still counts every result. Interim versions are visible as history on the EMR result; no push alert.

### Current System State
- **Full suite: 333 passed (26 min 54 s).** Pushed to `main`.

### Next Steps
- Development pauses. Hospital: review panels, intrinsic list, cascade rules and incubation hours with the stewardship
  committee; link antibiotics to pharmacy generics where the name match failed.

## 45 · Session Handover — 2026-12-20 (Claude Code → next agent): HP2 – histopathology to Saudi / CAP practice

### Session Metadata
- **Date:** 2026-12-20 (started 23:01 as the user asked). **Outgoing agent:** Claude Code. **Branch:** `main`.
  **Base commit:** `08743c7` (MB2).

### Session History & Objective
- User asked how histopathology reports are handled, then "Yes" to checking Saudi requirements, then "Build HP2 after
  23:01" and "After HP2 successfully build and push … build plan Oncology automatically". Online: Saudi Cancer Registry
  (1992 ministerial decree – notification of every cancer mandatory for hospitals, clinics, laboratories; registrars find
  cases from pathology reports; ICD-O-3; CBAHI requires a cancer database), CAP cancer protocols (core / conditional
  elements, synoptic "Element: Response", ≥ 90 % audited) and CAP turnaround (≥ 90 % of routine cases within 2 days).

### What Changed
- `hms/pathology.py`: `TEMPLATES` (7 organ templates), `CASE_TYPES`, `SEED_TAT`, ICD-O-3 regexes, `working_days`
  (Fri / Sat weekend), `tat_target`, `tat_of`, `template_fields`, `synoptic_problems`; report saves template, malignant,
  unexpected, ICD-O-3, frozen concordance; sign-out checks; cancer log row at sign-out; routes `review`, `call`,
  `add_image`, `image`, `cancer` (notify / board / CSV), `turnaround`. Schema: 7 tables; 7 `path_cases` columns in
  `EXTRA_COLUMNS`; `merge.MOVE` + `path_cancer_cases.patient_id`. Templates `pathology/view.html`, `index.html`,
  `print.html`, new `cancer.html`, `turnaround.html`. i18n lists + Arabic; `API.md` +6; test
  `test_hp2_templates_icdo_second_review_cancer_log_turnaround`; HP test adds frozen concordance.

### Errors Encountered & Root Cause Analysis
- Existing HP test failed sign-out: new rule (frozen section needs concordance) – test updated.
- `o["service_code"]` doesn't exist on the pathology order query – used `v.code AS svc_code`.

### Key Decisions & Constraints
- Templates are CAP-style starters, not the licensed CAP checklists; the hospital edits answers / requirements.
- Registry notification is recorded (reference) – no electronic submission (no national API agreement).
- Second review required for every malignant case (configurable later); disagreeing needs a note.

### Current System State
- Faster checks (HP / MB / app-wide set): 51 passed (4 min 18 s). Pushed to `main`; full suite runs with Oncology.

### Next Steps
- Oncology (user instruction): research and plan, then build automatically.

## 46 · Session Handover — 2026-12-21 (Claude Code → next agent): Oncology (ONC)

### Session Metadata
- **Date:** 2026-12-20 / 21 (night). **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `56073f8` (HP2).

### Session History & Objective
- User: "After HP2 successfully build and push (take help online if needed all functions should follow Saudi market and
  guidelines) build plan Oncology automatically (medicine protocols, oral chemo, chemotherapy sections ect...)". Online:
  CBAHI National Standards for Oncology Centers, CBAHI MM.28 / MM.31.7, ASCO–ONS Antineoplastic Therapy Administration
  Safety Standards (independent verification at order and bedside, cumulative dose, oral chemotherapy), ISMP vinca IT.
  Plan in `IMPLEMENTATION_PLAN.md` → ONC; an advisor review before the push found four gaps (fixed, below).

### What Changed
- New `hms/oncology.py` (blueprint `onc`), templates `oncology/index, new, view, order, cycle, regimens, print`; schema
  11 tables; `drug_generics.hazardous`; `modules.py` module *Oncology* + action `administer`; `__init__.py`; `db.py`
  seed; `merge.MOVE`; `clinpharm.py` (dispense block, queue exclusion, verify redirect for oncology lines); `mar.py`
  (oncology lines off the MAR, Given refused); i18n + Arabic; `API.md` +18; test
  `test_onc_regimen_cycle_double_check_administration_oral`.

### Errors Encountered & Root Cause Analysis
- Advisor findings (pre-push): (1) all-oral cycles never reached Given → next cycle refused – fixed: Given at
  verification when no parenteral line; (2) cycle orders skipped allergy / interaction checks – fixed with override
  reasons recorded; (3) pharmacy could dispense / CP1 could verify before the oncology double check – fixed in
  `clinpharm`; (4) MAR would show given chemotherapy as due – oncology lines left off the MAR. Also generic resolved at
  order time.
- After (2), cycle 2 was flagged duplicate therapy against cycle 1's still-active orders – fixed: a fully given line
  stops its medication; ordering a cycle stops the earlier cycles' active orders of the plan.
- Oral PO give check came after the status check (all-oral cycle already Given) – reordered.

### Key Decisions & Constraints
- Drugs go through the existing pharmacy (dispensing, billing) as medication orders; the oncology module owns the
  double check and the bedside record. Regimens are starters for the oncology / pharmacy committee.
- Creatinine in µmol/L (Saudi SI units); Calvert GFR cap 125 mL/min; tolerance 5 %; labs within 72 h.

### Current System State
- **Full suite: 335 passed (28 min 8 s).** Pushed to `main`.

### Next Steps
- Hospital: review the regimen library, grant *Oncology* (verify to oncology pharmacists, administer to chemotherapy
  nurses), flag hazardous generics. Development pauses after this push.

## 47 · Session Handover — 2026-12-21 (Claude Code → next agent): PS – patient share (deductible / co-payment)

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `93f3cbd` (ONC).

### Session History & Objective
- User: "Start patient share after oncology push". Online: CHI unified policy *Health Benefits Schedule* (primary care
  0–5 % ≤ SAR 25; specialist with referral 0–10 % ≤ SAR 75; without referral 0–50 % ≤ SAR 500; outpatient medicines
  20 % ≤ SAR 30 per visit; emergency no co-payment), NPHIES IG (`extension-patientShare`, adjudication `patientShare`).

### What Changed
- `hms/contracts.py`: `CHI_SHARE`, `SHARE_TYPES`, `VISIT_CATEGORIES`, `share_problem`, `bill_care_type`, `apply_share`,
  `share_figures`; contract view handles share rules / Fill CHI maximums. `hms/billing.py` recalc hook;
  `hms/insurance.py` insurer-share claim balance + remittance payments `payer = 'Insurer'`; `hms/encounters.py` visit
  type of care (create / edit); `hms/nphies.py` + `nphies_fhir.py` item patientShare; `__init__.py` Jinja `bill_share`;
  templates `contracts/view.html`, `encounters/form.html`, `billing/_lines.html`, `billing/view.html`,
  `insurance/claim_new.html`; schema `payer_contract_shares`, 4 columns; Arabic; test
  `test_ps_patient_share_chi_ceilings_cap_per_visit_and_claims`.

### Errors Encountered & Root Cause Analysis
- Test expected 25 / 0 after switching to primary care; the per-visit cap correctly split 20 + 5 – test corrected.

### Key Decisions & Constraints
- Fail open (no rule = no share). Share stored on the bill and collected as a normal payment; claims and the patient's
  due are derived (no second bill). Not built: annual ceilings, a separate ZATCA invoice for the share.

### Current System State
- **Full suite: 335 passed, 1 failed** – `test_nphies_setup_payers_fhir_validation_and_mock_transport` hard-coded the OT planned date 2026-12-20, which became a past date at midnight (request refused, `ot_id` None); test now uses tomorrow; it and the PS test re-run: 2 passed. Pushed to `main`.

### Next Steps
- Hospital: enter each contract's share rules (or Fill CHI maximums); choose the type of visit at the front office.
  Development pauses after this push.

## 48 · Session Handover — 2026-12-21 (Claude Code → next agent): BC / CS – line cancellation, cashier shifts, payment-method change

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `7d30eeb` (PS).

### Session History & Objective
- User asked how service cancellations work, then "Yes, build line-level cancellation and refund", then "submit the
  collection to cashier or finance workflow (with collection and refund details)", "Authorized user can change the
  payment method (cash to card or vice Versa)" and "Check other possibilities before building Finance & General Ledger".

### What Changed
- New `hms/bill_cancel.py`, `hms/cashier.py`; templates `billing/cancellations.html`, `cashier.html`,
  `cashier_shift.html`; `billing/view.html` (cancel one line, change method), `billing/index.html` links;
  `billing.py` (shift stamp in recalc, shift gate in `pay_bill`, cancel reasons to the view); `modules.py` (billing
  `approve`, menu `cashier_shifts`); `fields.py` list `bill_cancel_reason`; schema 3 tables + 3 columns; `db.py` upgrade
  grant; i18n + Arabic; `API.md` +6; test `test_bc_line_cancel_refund_approval_cashier_shift_mode_change`.

### Errors Encountered & Root Cause Analysis
- PS full run (previous section) had one date-dependent failure, fixed there. BC / CS test passed first run.

### Key Decisions & Constraints
- A cancelled line is removed from `bill_items` (totals, ZATCA, claims unchanged in code) and kept in
  `bill_line_cancellations` for the report; a tax invoice is credited in full and reissued for the remaining lines.
- Supervisor = `billing:approve` (granted by hand); a supervisor's own cancellation above the limit runs directly, a
  pending request is decided by someone else. Shift gate off by default.
- Other possibilities recorded in the plan (receipt numbers, discount authority, OP advances, corporate credit, mada
  settlement / bank deposit, petty cash) – before Finance & GL.

### Current System State
- **Full suite: 337 passed (29 min 3 s).** Pushed to `main`.

### Next Steps
- Hospital: grant `billing:approve` to supervisors, `cashier_shifts:approve` to finance, set the approval limit and
  decide whether to require shifts. Development pauses after this push.

## 49 · Session Handover — 2026-12-21 (Claude Code → next agent): FA1 – receipts, refund vouchers, discount authority

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `542773c` (BC / CS).

### Session History & Objective
- User (00:40): "Continue building (don't stop) automatically plan next phases, check how existing systems are working
  based on Saudi Market and standards; restart at 04:01 if the limit is reached" – scheduled task
  `his-resume-development` created (one-time, 04:01 +05:30). Plan FA1–FA5 then GL. Online: a Saudi hospital billing
  policy (refunds above SAR 5,000 not in cash, finance authorises refunds, original deposit receipt), ZATCA advance 386.

### What Changed
- New `hms/receipts.py`; templates `billing/receipt.html`, `billing/discount_authority.html`; `billing.py` (receipt
  numbers in recalc, discount reason + authority, cash refund limit on bill cancel); `bill_cancel.py` (cash refund
  limit); `billing/view.html` (receipt links, discount reason), `billing/index.html` link; schema `discount_authority`
  + 5 columns; modules / __init__ / i18n; Arabic; `API.md` +2; test `test_fa1_receipts_refund_vouchers_discount_authority`;
  6 older discount posts now send `discount_reason`.

### Errors Encountered & Root Cause Analysis
- None in this part (test passed first run).

### Key Decisions & Constraints
- Receipt numbers per payment row (RCT / RFV + year), not per bill; insurer remittances get none.
- Discount authority fails open (no row = old behaviour) unless the hospital switches it on.

### Current System State
- **Faster checks + billing / claims / pharmacy / e-invoice tests: 80 passed (7 min 28 s).** Pushed to `main`; full suite closes the FA group.

### Next Steps
- FA2 patient advances, FA3 corporate credit, FA4 card / bank reconciliation, FA5 petty cash; then GL.

## 50 · Session Handover — 2026-12-21 (Claude Code → next agent): FA2 – patient advances (deposits on account)

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `ed7f757` (FA1).

### What Changed
- New `hms/advances.py`; templates `billing/advances.html`, `advance_patient.html`, `advance_receipt.html`;
  `billing.py` (bill cancel returns the advance part); `cashier.py` (totals with advances, no Advance-mode payments;
  method change refused for Advance; `type=finite_float` form reads); `receipts.py` (same form reads); schema
  `patient_advances`, `advance_allocations`; modules / __init__ / i18n; Arabic; `API.md` +4; test
  `test_fa2_patient_advance_apply_cancel_refund_approval`.

### Errors Encountered & Root Cause Analysis
- `ValueError: could not convert string to float: ''` – `finite_float(f.get(k) or "")` raises on an empty field;
  fixed with `f.get(k, type=finite_float)` (None on bad input) in advances, receipts and cashier.

### Key Decisions & Constraints
- An advance application is an ordinary bill payment (mode `Advance`) so bill status, receipts and claims work
  unchanged; IP deposits stay in IP Billing; no ZATCA prepayment invoice yet (phase 49).

### Current System State
- **Checks: 80 passed, 1 failed** – `test_merge_covers_every_patient_column`: the two new tables have `patient_id` and weren't in `merge.MOVE`; added; merge + FA2 tests re-run: 7 passed. Pushed to `main`.

### Next Steps
- FA3 corporate credit accounts, FA4 card / bank reconciliation, FA5 petty cash; then GL.

## 51 · Session Handover — 2026-12-21 (Claude Code → next agent): FA3 – corporate credit accounts

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `c378ee9` (FA2).

### What Changed
- New `hms/corporate.py`; templates `billing/corporate_index.html`, `corporate_view.html`, `corporate_statement.html`;
  `encounters.py` (company on Corporate visits, credit check, `keep_corporate`), `templates/encounters/form.html` +
  `static/pages.js` (company box shown for Corporate); `billing.py` (bill copies the company); schema 4 tables + 2
  columns; `db.py` upgrade grant; modules / __init__ / i18n; Arabic; `API.md` +3; test
  `test_fa3_corporate_visit_credit_limit_statement_payment`.

### Errors Encountered & Root Cause Analysis
- None (test passed first run).

### Key Decisions & Constraints
- Company payments are bill payments with `payer = 'Company'` (bill status works; no patient receipt; not on shifts).
- Price lists per company not added (payer-type Corporate list applies); ZATCA standard invoices to the company's VAT
  number use the existing *Standard* e-invoice on each bill.

### Current System State
- **Checks: 85 passed, 1 failed** – `test_completing_appointment_closes_encounter_and_edit` switched a visit to Corporate without a company (now required); the test creates a company; it and FA3 re-run: 2 passed. Pushed to `main`.

### Next Steps
- FA4 card / bank reconciliation, FA5 petty cash; then GL.

## 52 · Session Handover — 2026-12-21 (Claude Code → next agent): FA4 – card settlement and bank deposits (Finance module)

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `991579b` (FA3).

### What Changed
- New `hms/reconcile.py` (module *Finance*, menu `finance_recon`), template `finance/reconciliation.html`; schema
  `bank_accounts`, `card_settlements`, `bank_deposits` + `cashier_shifts.deposit_id`; modules / __init__ / i18n;
  Arabic; `API.md` +1; test `test_fa4_card_settlement_and_bank_deposit`.

### Errors Encountered & Root Cause Analysis
- The FA4 test's cashier lacked `billing:edit` (collect payment), so her payments weren't recorded and the shift
  couldn't close without a variance note – test user given the privilege.

### Key Decisions & Constraints
- Card takings compared per day (all terminals' card payments of the day) – terminal-level matching would need the
  terminal on each payment (not recorded today).

### Current System State
- **Checks: 50 passed (4 min 25 s).** Pushed to `main`.

### Next Steps
- FA5 petty cash; full suite to close the FA group; then Finance & GL.

## 53 · Session Handover — 2026-12-21 (Claude Code → next agent): FA5 – petty cash; FA group closed by the full suite

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `5a18c32` (FA4).

### What Changed
- New `hms/pettycash.py` (menu `petty_cash` in Finance), templates `finance/petty_index.html`, `petty_fund.html`;
  schema 4 tables; modules / __init__ / i18n; Arabic; `API.md` +2; test
  `test_fa5_petty_cash_vouchers_limit_replenish_count`.

### Errors Encountered & Root Cause Analysis
- None (test passed first run).

### Current System State
- **Full suite (closes FA1–FA5): 342 passed (31 min 12 s).** Pushed to `main`.

### Next Steps
- Finance & General Ledger in parts (plan entry GL): chart of accounts, cost centres, fiscal periods, manual journals
  with approval; then automatic postings from billing, payments, advances, corporate, insurance remittances, pharmacy /
  stores, supplier invoices, petty cash; then receivables / bank reconciliation / period close; then trial balance,
  P&L, balance sheet and the VAT return.

## 54 · Session Handover — 2026-12-21 (Claude Code → next agent): GL1 – general ledger core

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `4913b9d` (FA5).

### Session History & Objective
- Online: SOCPA-endorsed IFRS (IFRS for SMEs default for private entities), Saudi chart 1xxx–5xxx with VAT output /
  input / settlement apart, ZATCA VAT return 16 boxes (box 2 = private healthcare to citizens). Plan GL1–GL4 recorded.
  Advisor review: UNIQUE keys for idempotent seeding, no hard delete of drafts, GL2 as a sweep (not inline hooks), and
  an FA2 bug (advance rows numbered as receipts / refund vouchers).

### What Changed
- New `hms/gl.py`; templates `finance/_acc.html`, `gl_accounts.html`, `gl_journals.html`, `gl_journal.html`,
  `gl_ledger.html`, `gl_trial_balance.html`, `gl_periods.html`; schema 5 tables; `db.py` calls `seed_gl`; modules
  (3 menus by endpoints), __init__, i18n; Arabic; `API.md` +6; `receipts.number_payments` skips mode Advance; tests
  `test_gl1_chart_journal_post_reverse_periods_trial_balance`, `test_fa2_advance_rows_get_no_receipt_numbers`.

### Errors Encountered & Root Cause Analysis
- `TypeError: migrate() takes 0 positional arguments` in the new test – `db.migrate()` uses the app context; the test
  calls `seed_gl(db)` instead.
- i18n check listed "Period {0} {1}." – a conditional inside an f-string flash; split into two flashes.

### Key Decisions & Constraints
- Drafts are Cancelled, never deleted; posted journals change only by reversal; another user posts.
- GL2 automatic postings: sweep + worker job, idempotent `gl_postings`, closed period → first open period with a
  note, unmapped → exceptions list (recorded in the plan).

### Current System State
- **Checks: 67 passed (6 min 17 s)** – GL1, FA, billing and app-wide set. Pushed to `main`.

### Next Steps
- GL2 automatic postings (sweep), GL3 close / bank reconciliation, GL4 statements and VAT return.

## 55 · Session Handover — 2026-12-21 (Claude Code → next agent): GL2 – automatic ledger postings (sweep)

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `9416a30` (GL1).

### What Changed
- New `hms/gl_post.py` (targets per document, delta posting, fingerprints, exceptions, `job`); `gl.py` (`seed_rules`
  in `seed_gl`, route `gl.postings`); template `finance/gl_postings.html` (+ link on the journals page); `jobs.py`
  (job `gl_post`, 60 min); schema `gl_posting_rules`, `gl_doc_state`, `gl_exceptions` + index on journal source;
  modules (endpoint added to `gl_journals`), i18n; Arabic; `API.md` +1; test
  `test_gl2_sweep_posts_bills_payments_changes_and_reversals`.

### Errors Encountered & Root Cause Analysis
- Test expected only the lab bill on patient receivables; the visit's consultation bill is posted too – the test
  compares with all live bills.
- A stale exception stayed after the payment mode was put back: the document's fingerprint matched the stored state,
  so it was skipped – the state is now forgotten when a document raises an exception.
- `test_job_worker_runs_due_jobs_once_with_lease_and_retry` lists every job: `gl_post` added (and set inactive there).
- Advisor review before the push: (1) only `Unmapped` was caught – any other error (e.g. a deactivated rule account
  → `RuleError` in `create_journal`) rolled back the whole sweep; now each document runs in `SAVEPOINT gl_doc`, any
  exception goes to `gl_exceptions`, and GL1 refuses deactivating an account a rule uses; (2) a hand reversal of an
  automatic journal left the document netted to zero while the sweep thought it posted – `gl.journal` refuses it
  (button hidden); (3) closing December left no later open period – `seed_gl` / `_posting_day` create next year's
  periods (GL1 test now expects 24 periods). GL2 test covers all three.

### Key Decisions & Constraints
- No hooks in billing / pharmacy / stores: a ledger problem never blocks operations (sweep + job).
- For GL3: consignment supplier invoices (stock already used) should debit cost of goods, not inventory; petty cash
  replenishment paid in Cash credits the cashiers' cash (1110) – consider a `petty_replenish` rule defaulting to bank.
- Stock issues (cost of goods) are not posted yet: the inventory account receives supplier invoices; cost of sales
  from `stock_moves` comes with GL3 / GL4 together with the inventory valuation.
- Without e-invoicing switched on, VAT isn't split out of revenue (prices are treated as VAT-free).

### Current System State
- **Checks: 76 passed (7 min)** – GL, finance, billing, jobs and app-wide set. Pushed to `main`.

### Next Steps
- GL3: cost of goods from stock issues, bank reconciliation in the ledger, receivables ageing, period close checklist;
  GL4: income statement, balance sheet, VAT return boxes.

## 56 · Session Handover — 2026-12-21 (Claude Code → next agent): GL3 – stock cost, bank reconciliation, close checklist

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `d98faa8` (GL2).

### What Changed
- `hms/gl_post.py`: source `stock_day`, rules `cogs` / `stock_adjust` / `stock_opening` / `petty_replenish`,
  consignment invoices to cost. `hms/gl.py`: account 5110, later starter accounts added when free, `bank_rec`,
  `CLOSE_CHECKS` / `close_checklist` on the periods page. Template `finance/gl_bank_rec.html`; periods / journals pages
  link it; schema `gl_bank_recs` + `gl_lines.reconciled_on`; modules, i18n; Arabic; `API.md` +1; test
  `test_gl3_stock_cost_consignment_bank_rec_close_checklist`.

### Errors Encountered & Root Cause Analysis
- i18n: a template placeholder with an escaped apostrophe (`doesn\'t`) became its own untranslated key – replaced with
  the existing "Note (required for a difference)".

### Key Decisions & Constraints
- Stock cost posted per day (not per movement) to keep the journal list short; value = batch cost excluding the GRN
  tax rate so the inventory account matches what the supplier invoices put in (net of input VAT).
- Close checklist informs; only draft journals block a close.

### Current System State
- **Checks: 76 passed (7 min)** – GL, finance, stock / inventory / pharmacy, jobs and app-wide set. Pushed to `main`.

### Next Steps
- GL4: income statement (by cost centre), balance sheet, cash summary, VAT return boxes; then the full suite.

## 57 · Session Handover — 2026-12-21 (Claude Code → next agent): GL4 – financial statements and VAT return; Finance & GL complete

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `84da998` (GL3).

### What Changed
- New `hms/gl_reports.py` (income statement, balance sheet, VAT return); templates `finance/gl_income.html`,
  `gl_balance.html`, `gl_vat.html`; report links on the trial balance; modules (3 endpoints on `gl_reports`),
  __init__, i18n (`VAT_BOXES`); Arabic; `API.md` +3; test `test_gl4_income_statement_balance_sheet_vat_return`.

### Errors Encountered & Root Cause Analysis
- Test switched language with field `lang`; the route reads `language` – test corrected.

### Key Decisions & Constraints
- VAT return boxes come from the documents (the authority the return is filed on), the ledger VAT accounts beside them
  as a check; box 14 / carried-forward credit are entered on the ZATCA portal. Statements are by nature (IFRS for
  SMEs); zakat base and notes stay with the accountant.

### Current System State
- **Full suite (closes GL1–GL4): 347 passed (31 min 21 s).** Pushed to `main`.

### Next Steps
- Development continues automatically with the next module in `IMPLEMENTATION_PLAN.md` / `vision.md` (largest gaps:
  HR / payroll, dietary, home healthcare, lab QC).

## 58 · Session Handover — 2026-12-21 (Claude Code → next agent): HR1 – staff file, approvals engine, leave

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `37abf69` (GL4).

### Session History & Objective
- User: "Continue with HR and payroll (personnel module already available Check before build)", then during HR1:
  "Look for a full HR & Payroll module like department wise budgeting, Interview, Approvals, Leaves etc. (check online
  for a full module workflow)". Checked the existing Personnel module (employees are `users` rows, licences, nursing
  shifts) and online (GOSI 2026 rates, Mudad WPS fields, Labour Law as amended Feb 2025: probation ≤ 180 days, notice
  60 / 30, leave, end of service; Nitaqat half count below SAR 4,000; Saudi HRMS lifecycles). Plan HR1–HR6 recorded.

### What Changed
- New `hms/hr.py` (HR file, salary history, approvals engine, leave, My leave, My team, expiring list); templates
  `hr/index.html`, `staff.html`, `leave.html`, `my_leave.html`, `my_team.html`; user-menu links in `base.html`; schema
  `hr_profiles`, `hr_salaries`, `hr_leave_types`, `hr_leaves`, `hr_leave_adjustments`, `hr_approvals`; `db.py` seeds
  leave types; modules (module *Human Resources*, 2 menus, 2 signed-in endpoints), __init__, i18n; Arabic; `API.md` +5;
  test `test_hr1_staff_file_salary_leave_two_level_approval`.

### Errors Encountered & Root Cause Analysis
- First draft re-checked the annual balance on approval by matching the error text (the request's own days counted as
  pending) – replaced by `annual_balance(..., exclude_id=)`.

### Key Decisions & Constraints
- No second staff list: HR data hangs off `users`. One approvals engine for all HR requests (later requisitions,
  offers, payroll, separation). Leave counts calendar days; sick-leave pay tiers are applied by payroll (HR4).

### Current System State
- **Checks: 58 passed (5 min 9 s)** – HR1, employees / users and app-wide set. Pushed to `main`.

### Next Steps
- HR2 workforce plan and department budget (positions, budget vs actual, Nitaqat), HR3 recruitment, HR4 payroll,
  HR5 performance / training / disciplinary / letters, HR6 separation.

## 59 · Session Handover — 2026-12-21 (Claude Code → next agent): HR2 – workforce plan and department budget

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `23ed7f8` (HR1).

### What Changed
- New `hms/hr_plan.py`, template `hr/workforce.html`; `hr.py` (flow `budget`, position on the HR file); staff page
  position field; schema `hr_positions`, `hr_budgets` + `hr_profiles.position_id`; modules (menu `hr_budget`),
  __init__, i18n; Arabic; `API.md` +1; test `test_hr2_positions_budget_approvals_nitaqat`.

### Errors Encountered & Root Cause Analysis
- None (test passed first run).

### Key Decisions & Constraints
- Committed cost uses the salaries in force; payroll actuals join in HR4. Saudization is indicative (Qiwa's figure
  binds: Qiwa-documented contracts and the GOSI-registered wage).

### Current System State
- **Checks: 54 passed (4 min 50 s).** Pushed to `main`.

### Next Steps
- HR3 recruitment (requisition with budget check, candidates, interviews and scorecards, offer, onboarding → employee).

## 60 · Session Handover — 2026-12-21 (Claude Code → next agent): HR3 – recruitment

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `9c9cc15` (HR2).

### What Changed
- New `hms/hr_recruit.py`; templates `hr/recruitment.html`, `requisition.html`, `candidate.html`, `my_interviews.html`;
  `hr.py` flows `requisition` / `offer`; user-menu link *My interviews*; schema 6 tables; modules (menu `hr_recruit`,
  signed-in endpoint), __init__, i18n; Arabic; `API.md` +4; test `test_hr3_requisition_interview_offer_onboarding_hire`.

### Errors Encountered & Root Cause Analysis
- None (test passed first run).

### Key Decisions & Constraints
- A hire creates a Personnel employee without a login; logins stay in User Management. Qiwa / GOSI / insurance are
  checklist items with references (no national API yet).

### Current System State
- **Checks: 55 passed (5 min 2 s).** Pushed to `main`.

### Next Steps
- HR4 payroll (run, GOSI, leave deductions, overtime, loans, payslip, WPS file, ledger posting).

## 61 · Session Handover — 2026-12-21 (Claude Code → next agent): HR4 – payroll

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `fed4716` (HR3).

### What Changed
- New `hms/hr_payroll.py`; templates `hr/payroll.html`, `payroll_run.html`, `payslip.html`, `my_payslips.html`;
  `hr.py` flows `payroll` / `loan`; `gl_post.py` sources `payroll`, `payroll_paid`, `hr_loan` + rules; `gl.py` account
  1250; `hr_plan.py` / `workforce.html` payroll actuals; user-menu link *My payslips*; schema 3 tables; modules (menu
  `hr_payroll`, signed-in endpoint), __init__, i18n; Arabic; `API.md` +6; test
  `test_hr4_payroll_gosi_leave_overtime_loan_wps_ledger`.

### Errors Encountered & Root Cause Analysis
- First draft of the sick-leave tiers was convoluted (and wrong across leaves); rewritten day by day with
  `sick_share(n)`.
- Ledger design slip caught before testing: unpaid / sick deductions would have stayed in accrued salaries; salaries
  expense is now gross less those deductions, so after payment accrued salaries hold only GOSI payable.
- Test used a payslip id from before a recalculation (payslips are rebuilt while Draft) – re-read.

### Key Decisions & Constraints
- GOSI on the contract wage (not prorated); paying GOSI to GOSI is a manual journal (Dr accrued, Cr bank).
- WPS file is a generic CSV of the HRSD fields; banks reorder columns in their own template.

### Current System State
- **Checks: 61 passed (5 min 44 s)** – HR, GL, jobs and app-wide set. Pushed to `main`.

### Next Steps
- HR5 performance appraisal, probation review, training / CME, disciplinary, letters; HR6 separation and end of
  service; then the full suite for the HR group.

## 62 · Session Handover — 2026-12-21 (Claude Code → next agent): HR5 – performance and development

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `dceb4db` (HR4).

### What Changed
- New `hms/hr_perf.py`; templates `hr/performance.html`, `my_hr.html`, `letter.html`; user-menu link *My HR*; schema
  6 tables + `hr_profiles.probation_confirmed`; modules (menu `hr_perf`, signed-in and self-checked endpoints),
  __init__, i18n; Arabic; `API.md` +3; test `test_hr5_appraisal_probation_training_discipline_letters`.

### Errors Encountered & Root Cause Analysis
- None (test passed first run).

### Key Decisions & Constraints
- Disciplinary levels follow a typical approved work regulation (verbal → final written warning, suspension,
  deduction); the hospital's own MHRSD-approved regulation governs the details.

### Current System State
- **Checks: 57 passed (5 min 22 s).** Pushed to `main`.

### Next Steps
- HR6 separation (resignation / termination with notice, clearance, exit interview, end-of-service award and final
  settlement); then the full suite for the HR group.

## 63 · Session Handover — 2026-12-21 (Claude Code → next agent): HR6 – separation; HR & payroll complete

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `164b6b6` (HR5).

### What Changed
- New `hms/hr_exit.py`; templates `hr/separations.html`, `separation.html`; resignation form on `hr/my_hr.html`;
  leavers on `hr/my_team.html`; `hr.py` flow `separation`; `gl_post.py` source `settlement` (+ rule `end_of_service`);
  schema 3 tables; modules (menu `hr_exit`, signed-in `hrexit.resign`), __init__, i18n (`EOS_RULES`); Arabic; `API.md`
  +3; test `test_hr6_resignation_clearance_end_of_service_settlement`.

### Errors Encountered & Root Cause Analysis
- Separation flow first had a Line manager level, but line managers have no access to the separation screen (it would
  have stuck) – the flow is HR only; managers see leavers on My team.
- Test compared the award with service years rounded to 0.01 – compared within 0.01 year.

### Key Decisions & Constraints
- End-of-service wage = the full monthly wage in force (basic + allowances); service counted in calendar days / 365.25
  (unpaid-leave exclusions are left to HR's adjustment of the last day / other deductions).
- End-of-service is expensed at settlement (no monthly provision yet; the provision report is a follow-up).

### Current System State
- **Full suite (closes HR1–HR6): 353 passed (33 min 16 s).** Pushed to `main`.

### Next Steps
- Continue with the next module (vision.md gaps: dietary, home healthcare, lab QC, patient portal), or HR follow-ups:
  monthly end-of-service provision, attendance / rosters feeding payroll, Qiwa / Mudad / GOSI interfaces.

## 64 · Session Handover — 2026-12-21 (Claude Code → next agent): LQC – laboratory quality control

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `27b3cd0` (HR6).

### Session History & Objective
- User: "lab quality control". Plan entry LQC recorded (Westgard / CLSI C24, CBAHI / CAP daily QC, EQA, TAT).

### What Changed
- New `hms/lab_qc.py`; new folder `templates/lab/` (`qc_index.html`, `qc_parameter.html`, `qc_eqa.html`, `qc_tat.html`);
  `diagnostics.py` (`_qc_blocked` gate in `authorise_result`); `templates/diag/result_view.html` (QC override reason for
  QC supervisors); schema 5 tables; modules (menu `lab_qc`), __init__, i18n; Arabic; `API.md` +4; tests
  `test_lqc_westgard_rules_unit`, `test_lqc_qc_runs_gate_authorisation_eqa_turnaround`.

### Errors Encountered & Root Cause Analysis
- Templates written with `cd templates/lab && …` landed in `hms/` (the folder didn't exist, `cd` failed, the shell
  stayed in `hms/`) and the shared nav variable was empty – created `templates/lab/`, moved the files, re-added nav.
- First draft of the across-levels 4-1s check mixed values from different runs – replaced by "the last two runs of every
  level" (two levels × two runs).

### Key Decisions & Constraints
- Gate fails open (no lots → no check); override only with `lab_qc:approve` and a reason. QC values are typed (no
  analyser interface).

### Current System State
- **Checks: 67 passed (6 min 25 s)** – LQC, all lab / diagnostics / critical / microbiology / pathology tests and app-wide set. Pushed to `main`.

### Next Steps
- Next roadmap modules: dietary & nutrition, home healthcare, patient portal; lab follow-ups: analyser interface, Sigma.

## 65 · Session Handover — 2026-12-21 (Claude Code → next agent): security hardening of requests

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `007d249` (docs).

### Session History & Objective
- User asked whether API calls are hidden (no – visible in the browser's network panel), then asked to build the
  hardening after a check of current standards (OWASP ASVS 3.1.1 / 3.4, CSRF cheat sheet, API Security Top 10 2023).

### What Changed
- `hms/__init__.py`: `check_csrf` – POST refused when cross-site; `@json_endpoint` calls need `X-CSRF-Token` (signed-in
  only, so signed-out calls still get 401) and are rate limited; `__Host-hms_session` cookie when Secure (after the
  test-config update); config `JSON_RATE_LIMIT` (120), `TRUSTED_ORIGINS` (`HMS_TRUSTED_ORIGINS`).
- `hms/security.py`: `cross_site_problem(app)`, `rate_limited(app)` (state in `app.extensions["hms_rate"]`).
- `hms/static/api.js`: `hmsHeaders()` (token from the `csrf-token` meta) used by `hmsJSON`; `static/emr_entry.js`
  note-template fetch sends it (`mar_scan.js` already sent the token).
- `hms/purchase.py` `invapi.items`: last purchase rate / discount only for users with an inventory menu.
- `tests/test_app.py`: `HisClient` (adds the header to JSON calls), set in the `app` fixture; new test
  `test_security_hardening_json_token_cross_site_rate_limit_cookie`. Arabic for the two messages; README (proxy
  Host header, `HMS_TRUSTED_ORIGINS`, cookie rename), ARCHITECTURE 7.2, CLAUDE / TESTING.

### Errors Encountered & Root Cause Analysis
- `test_json_helpers_answer_errors_with_json`: signed-out JSON call got 403 instead of 401 – the token check ran before
  the access gate; it now runs only when `session["user_id"]` is set.
- Review: rate-limit state was a module global (leaks across tests / apps) → per app; the `__Host-` rename ran before
  `test_config` was applied → moved after; `HisClient` was set only on the `client` fixture (24 direct
  `app.test_client()` calls) → set in the `app` fixture.
- Rate-limit test expected the 4th call to fail but the endpoint had been called once earlier → counter cleared.

### Current System State
- Live check on a throwaway demo server (port 5050, temporary database) in the browser pane: sign-in, department
  save, language switch, five script calls OK; a script address opened directly and a fetch without the token 403.
- **Full suite: 355 passed, 1 failed** (`test_rule_error_rolls_back_and_explains` builds its own app with the plain test client → its JSON calls had no header; fixed by `app.test_client_class = HisClient`, re-run passes). Pushed to `main`.

### Key Decisions & Constraints
- Session token never in URLs (ASVS 3.1.1). Per-tab sign-in (user, same message): explained the limits (duplicate tab
  copies sessionStorage, navigation can't carry a header, print tabs) – waiting for the user's choice; `auth.py` sets
  `session.permanent = True` (8 h cookie survives closing the browser) – a non-permanent cookie is the server-side
  option offered.

### Next Steps
- Per-tab sign-in / sign-out on browser close, once the user chooses.

## 66 · Session Handover — 2026-12-21 (Claude Code → next agent): security audit – uploads, sessions, CSV, SSRF

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `62ab544` (section 65).

### Session History & Objective
- User: "Run a full security check on front end, backend and database … think like the world's number one hacker …
  check for ransomware … if any problem found fix it."

### What was attacked (and the result)
- **Injection:** a script (`scratchpad/fuzz.py`) signed in on a throwaway database and sent SQL-injection and
  script-injection payloads in 27 common parameters to all 592 GET routes: no 500, no SQL error text, no reflected
  script. Code review: SQL uses placeholders; dynamic column names come from code dicts; rich text is sanitised on
  save (`form_templates.sanitize_html`); server-built SVG charts carry only server values.
- **Access:** fail-closed menu gate on every endpoint; `SELF_CHECKED_ENDPOINTS` reviewed; JSON calls need the header
  token (section 65).
- **Dependencies:** Flask 3.1.3, Werkzeug 3.1.9, Jinja2 3.1.6 (current).
- **Database / files:** database, uploads, logs and the secret key live in `instance/` (never served); backups
  integrity-checked; DR bundles pulled by the standby (main can't delete them); S3 Object Lock already supported.

### Findings and fixes
1. **Uploads checked only the file name** (a script renamed `.png` was stored; served by extension, so low impact,
   and the patient photo's extension *was* checked in validation – an earlier note to the user overstated it) →
   new `hms/uploads.py`: `check()` = allowed extension **and** magic bytes at every upload (patients, dental,
   diagnostics, EMR reports, IVF consents, pathology, vendor contracts); `send()` serves only allowed kinds with the
   exact type and a no-script CSP (PDF viewer checked live in the browser).
2. **A copied session cookie survived sign-out** (client-side Flask sessions) → `user_sessions` register;
   `auth.session_alive` (open row, < 8 h since sign-in, last_seen refreshed once a minute; no commit during a POST so
   BEGIN IMMEDIATE isn't broken) and `end_session` (sign-out, idle, expired).
3. **CSV formula injection** (a patient named `=HYPERLINK(…)` runs in Excel) → `security.csv_writer` in all 8 exports.
4. **SSRF in the NPHIES endpoint** (`file:` / internal addresses) → `nphies.endpoint_problem` on save and on send.
   (DNS names that resolve to private addresses are not checked – admin-only setting.)
5. **Username enumeration by timing** → dummy hash check for unknown usernames (`auth._password_ok`).
6. JSON / CSV responses `Cache-Control: no-store`; `Permissions-Policy`; `Cross-Origin-Opener-Policy`.
7. Robustness: pathology archive ignores non-numeric field names (was a 500).

### Errors Encountered & Root Cause Analysis
- Test uploads used fake bytes (`b"\x89PNG fake"`) → rejected by the new content check; tests now use real
  signatures.

### Ransomware / operations (hospital's part, README → Going to production → Security and ransomware checklist)
- BitLocker on both servers, own service account, EDR, no internet RDP, MFA for administrators, immutable / offline
  backups, `HMS_SECRET_KEY` in the environment, quarterly restore test.

### Current System State
- **Full suite: 357 passed (36 min 32 s).** Documents updated (API, ARCHITECTURE, IMPLEMENTATION_PLAN, vision,
  README, DATABASE, TESTING, CLAUDE / GEMINI / AGENTS). Pushed to `main`.

### Next Steps
- Per-tab sign-in / sign-out on browser close – built in section 67.

## 67 · Session Handover — 2026-12-21 (Claude Code → next agent): per-tab sign-in and sign-out on browser close

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `9863191` (section 66).

### Session History & Objective
- User: a duplicated tab or a pasted address in the same browser should ask for sign-in again ("Per-tab guard + close").

### What Changed
- `hms/auth.py`: `add_tab` / `take_new_tab` / `tab_ok`, route `auth.tab_check` (`/tab-check`, JSON, SIGNED_IN);
  `login` shows the form for `?tab=1` while signed in and, for the same user, adds a tab key (audit `tab_signin`)
  instead of a new session; `start_session` makes the cookie non-permanent and issues the first key.
- `hms/__init__.py`: `TAB_FREE`, `tab_guard_on`; `check_csrf` refuses POST / JSON without a valid key; tab check not
  rate limited.
- `hms/static/tab_guard.js` (new), `common.js` (`_tab` on POST forms, `rel="opener"` on `target="_blank"` links),
  `api.js` / `mar_scan.js` (`X-Tab-Token`); `templates/base.html` / `print_base.html` (`<meta name="hms-tab">`,
  hide-until-checked style, `shell` = signed-in layout except on the sign-in pages); `templates/login.html` notice.
- Tests: `HisClient` sends the newest tab key on POST / JSON; `test_json_helpers…` counts `auth.tab_check`; new test
  `test_per_tab_sign_in_and_browser_close`. API.md route; Arabic.

### Errors Encountered & Root Cause Analysis
- `NameError: login_required` – the tab-check route was placed above the decorator's definition → moved to the end of
  `auth.py`.
- Tests compare `<html lang="en" dir="ltr">` exactly → the settings moved from `<html>` attributes to a `<meta>`.
- Live: `/login?tab=1` showed the signed-in top bar and no form (base.html chose the layout by `g.user`) → `shell`.

### Current System State
- Live check (throwaway demo, browser pane): sign-in, moving between pages, form save, a pasted address in a new tab
  → sign-in page; signing that tab in kept the first tab working; a duplicated tab (copied key) → sign-in page, the
  original unaffected; print page in the same tab OK. Not verifiable in the pane: a print link opening a *new* tab
  (the pane opens it in the same tab) – by the HTML spec a tab opened with an opener copies sessionStorage.
- **Full suite: 357 passed, 1 failed** (`test_dr_restore_runs_with_banner_and_recovery_page` builds a restored app with the plain test client → its POST had no tab key; fixed with `restored.test_client_class = HisClient`, re-run passes). Pushed to `main`.

### Key Decisions & Constraints
- Client-side display guard + server-side refusal of writes / script calls; GET pages are sent before the check
  (documented limit). Chrome / Edge "Continue where you left off" restores session cookies (README note).

### Next Steps (section 67)
- Ask the user to confirm that a print page opened in a new tab keeps the sign-in (the browser pane opens such links
  in the same tab, so it wasn't verified live); if it asks for a password, look at `rel="opener"` in `common.js`.
- Environment note (not part of the HIS): the user asked to install ruflo; the `ruflo-core` Claude Code plugin is
  installed at user scope and **disabled**. Its hooks run `npx ruflo@latest` on every Bash / edit and answer
  `{"permission":"allow"}` before them, so an agent must not enable it; the user enables it with
  `claude plugin enable ruflo-core@ruflo` if wanted. Nothing from ruflo is in this repository.
- Then the next roadmap modules (vision.md gaps): dietary & nutrition, home healthcare & telemedicine, patient portal.

## 68 · Session Handover — 2026-12-21 (Antigravity → next agent): DIET – Dietary & Nutrition

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Antigravity (Gemini). **Branch:** `main`. **Base commit:** `a11dd5f` (section 67).

### Session History & Objective
- User asked to read all 13 docs and suggest what is next, then chose: "lets build Dietary & Nutrition next".
- Built the complete Dietary & Nutrition module aligned with CBAHI 24-hour inpatient nutritional screening and therapeutic diet safety.

### What Changed
- **New `hms/dietary.py`:** blueprint `dietary` (`/dietary`), 11 routes (`index`, `patient`, `order_diet`, `stop_order`, `screen`, `assess`, `kitchen`, `tray_status`, `kitchen_print`, `tray_card`, `setup`), `seed_dietary` (14 starter diet types), `compute_bmi`, `compute_screen_score`.
- **New templates (`hms/templates/dietary/`):** `index.html`, `patient.html`, `kitchen.html`, `kitchen_print.html`, `tray_card.html` (bilingual `patient_print` with Code 128 barcode + allergy box), `setup.html`.
- **`hms/schema.sql`:** added `diet_types`, `diet_orders`, `nutrition_screens`, `diet_trays` + indexes.
- **`hms/db.py`:** calls `seed_dietary(db)` in `migrate()`.
- **`hms/__init__.py` & `hms/modules.py`:** registered `dietary` module/menu (`view`, `create`, `edit`, `print`, granted by hand) and blueprint.
- **`hms/merge.py`:** added `diet_orders`, `nutrition_screens`, `diet_trays` to `MOVE`.
- **`hms/i18n.py` & `hms/translations/ar.json`:** added `"dietary"` to `MESSAGE_MODULES`, dietary constant lists to `variable_texts()`, and 141 Arabic entries.
- **`tests/test_app.py`:** added `test_dietary_orders_screening_trays_and_allergies` and `test_dietary_pages_in_arabic`.
- **Docs updated:** `API.md`, `IMPLEMENTATION_PLAN.md`, `vision.md`, `README.md`, `Daily Development/Daily Update.md`, `handoff.md`.

### Current System State
- **`flask --app hms i18n-missing`:** `0 text(s) without a translation in ar.json`.
- **Targeted suite (`dietary or i18n or arabic or every_route or route_catalogue or menu_action or inline_code or json_helpers or merge or privilege`):** **`47 passed, 313 deselected in 286.25s (0:04:46)`** (360 total tests).
- **Fixes during verification:** split `tr('Active' if d.active else 'Inactive')` in `setup.html`, added `"Regular": "عادي"` to `ar.json`, unpacked `admit_for_test` 3-tuple and added `login(client)` + language reset in `test_dietary_*`.
- **Status:** verified and ready to commit / push.

### Next Steps
1. Commit and push to `main` (and grant the `dietary` menu in User Management for dietitians/nurses/kitchen staff).
2. Also verify the section-67 new-tab print edge case in a real browser.
3. Next unbuilt `vision.md` modules: Dialysis / Nephrology, Biomedical & Assets / FMS, Ambulance, Home Healthcare & Telemedicine, Patient Portal.

## 69 · Session Handover — 2026-12-21 (Antigravity → next agent): HD – Dialysis & Nephrology

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Antigravity (Gemini). **Branch:** `main`. **Base commit:** `b153507` (section 68 DIET).

### What Changed
- **New `hms/dialysis.py`:** blueprint `dialysis` (`/dialysis`), 15 routes, `seed_dialysis` (6 starter chairs: 4 General, Hep B & Hep C isolation), `chair_problem` (CBAHI serology isolation hard block), `evaluate_water_qc` (AAMI/CBAHI RO water limits), `obs_alerts`.
- **New templates (`hms/templates/dialysis/`):** `index.html`, `patients.html`, `patient.html`, `session.html`, `session_print.html`, `water_qc.html`, `chairs.html`.
- **`hms/schema.sql`:** added `dialysis_chairs`, `dialysis_patients`, `dialysis_access`, `dialysis_sessions`, `dialysis_obs`, `dialysis_water_qc` + indexes.
- **`hms/db.py`:** calls `seed_dialysis(db)` in `migrate()`.
- **`hms/__init__.py` & `hms/modules.py`:** registered `dialysis` module/menu (`view`, `create`, `edit`, `print`, granted by hand) and blueprint.
- **`hms/merge.py`:** added `dialysis_patients`, `dialysis_access`, `dialysis_sessions` to `MOVE`.
- **`hms/i18n.py` & `hms/translations/ar.json`:** added `"dialysis"` to `MESSAGE_MODULES`, dialysis constant lists to `variable_texts()`, and 180 Arabic entries.
- **`tests/test_app.py`:** added `test_dialysis_isolation_sessions_water_qc` and `test_dialysis_pages_in_arabic` (362 total tests).
- **Docs updated:** `API.md`, `CLAUDE.md`, `README.md`, `vision.md`, `IMPLEMENTATION_PLAN.md`, `Daily Development/Daily Update.md`, `handoff.md`.

### Next Steps
1. Verify `i18n-missing` (0) and targeted pytest pass, then commit and push.
2. Next unbuilt `vision.md` modules: Biomedical & Assets / FMS, Ambulance, Home Healthcare & Telemedicine, Patient Portal.


## 70 · Session Handover — 2026-12-21 (Claude Code → next agent): DIET fixes – orders, NRS-2002, allergens, meals

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `270a616` (dialysis as
  built by Antigravity, committed unchanged after review).

### Session History & Objective
- Another agent (Antigravity, sections 68–69) built Dietary & Nutrition (`b153507`) and Dialysis (left uncommitted).
  User: review both → "fix them" (dietary findings 1–6) → "extra food order to kitchen and food order for bystander,
  by provider or nurse" → "nurse can order diet (requested by admitting provider or any other provider) will go to
  dietitian; dietitian should take confirmation before changing the existing diet" → "finish Dietary first then
  Dialysis". A one-time scheduled task `his-resume-dietary-dialysis` restarts at 14:01 on 21 Dec if a session stopped.

### What Changed
- `hms/dietary.py`: `check_diet_order` / `save_diet_order` / `place_diet_order`, `_refuse`, `allergen_groups`
  (`ALLERGEN_GROUPS`, word match with plurals, Arabic), `nrs2002`, `risk_label`, `_screen_state` (Re-screen due),
  `store_request` / `apply_request` / `pending_requests`, `decide_request`, NRS-2002 `screen`, dietitian `order_diet`
  (first diet starts; change → request or phone + read-back), blueprint `dietdoc` (`order`, `request_diet`, `refer`),
  `apply_request_diet` (called in `ipd/adt_views.py` admit), outpatient `outpatients` / `consult` / `consult_print`,
  blueprint `dietmeal` (`meals`, `nurse_diet`), `meal_request_status`, `diet_of` / `nutrition_consults_of` helpers.
- Schema: `nutrition_consults`, `meal_requests`, `diet_order_requests`; EXTRA_COLUMNS on `diet_orders`,
  `diet_trays`, `nutrition_screens`, `admission_requests`. `merge.MOVE` +3. Menus: `dietdoc` on `emr_patients`,
  `dietmeal.*` in SELF_CHECKED_ENDPOINTS; `__init__` registers `dietary.doc`, `dietary.meals_bp`.
- Templates: `dietary/_order_fields.html`, `emr_order.html`, `_chart_panel.html` (EMR chart), `outpatients.html`,
  `consult.html`, `consult_print.html`, `meals.html`, `nurse_diet.html`; edits to `patient.html`, `index.html`
  (tab *Diet requests*), `kitchen.html` / `kitchen_print.html` (extra and companion meals), `emr/chart.html`,
  `ip/nursing_list.html` (diet line, links), `ip/request_orders.html` (diet on admission); `ipd/emr.py` passes it.
- Tests: existing dietary test updated (allergen exclusion, NRS-2002, phone confirmation for the NPO change); new
  `test_dietary_doctor_orders_nrs2002_rescreen_allergens_counselling`, `test_dietary_extra_and_companion_meals`,
  `test_dietary_nurse_order_and_dietitian_change_confirmation`. Arabic (143 texts). Docs: API, DATABASE (406 tables,
  dietary and dialysis tables described), TESTING, ARCHITECTURE, CLAUDE (one dietary entry – it was listed twice),
  GEMINI / AGENTS, IMPLEMENTATION_PLAN, vision, daily log.

### Errors Encountered & Root Cause Analysis
- `no such column: name` – `doctors` has `full_name` → queries fixed.
- Print sheet empty – `print_base.html` uses `{% block sheet %}`, not `content` → template fixed.
- A test created a user while signed in as the nurse (no user-management right) → users created first.
- The other agent's earlier merge-coverage failure (dialysis tables) was already fixed in its uncommitted work.

### Key Decisions & Constraints
- `nutrition_screens.risk_level` keeps its CHECK list: NRS-2002 at risk is stored as High, shown via `risk_label`.
- `diet_orders.status` keeps Active / Stopped: waiting orders live in `diet_order_requests`.
- Companion meals: a chargeable flag only (no bill line yet).

### Current System State
- **Checks: 76 passed (8 min)** – dietary, nursing, EMR, admission, ADT and the app-wide set. Pushed to `main`.

### Next Steps
- Dialysis improvements (agreed with the user): billing per session, serology currency, patient double-booking, Kt/V /
  URR calculation, water action levels and QC due, nephrologist prescription and EPO / iron.

## 71 · Session Handover — 2026-12-21 (Claude Code → next agent): HD fixes – serology, prescription, Kt/V, charge, water

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `559ca4b` (dietary fixes).

### Session History & Objective
- User: "finish Dietary & Nutrition module first then the dialysis module" (dialysis review gaps 1–6). Dietary pushed as
  `559ca4b` (76 checks passed); then the dialysis improvements below. Researched the MOH / GDIPC dialysis IPC guideline.

### What Changed
- `hms/dialysis.py`: `HBV_STATUSES`, `SERVICE_CODE` HD01, `SEROLOGY_DAYS`, `WATER_ACTION`, `WATER_DUE_DAYS`;
  `seed_dialysis` adds chair UNK-01 (`unknown_status`) and service HD01 (OP Procedures → Dialysis, SAR 900) when missing;
  `chair_problem(serology, zone, unknown_chair)`; `serology_due`, `spktv` (Daugirdas II), `water_warnings`, `water_due`;
  patient double-booking check in `schedule`; `save_pre` requires `presc_signed_at` and links today's open visit;
  `complete` calculates Kt/V / URR from urea and calls `post_charge`; new routes `prescribe`, `serology`, `charge`,
  `give_med`; `update_patient` now edits profile only (serology / prescription have their own forms).
- Schema: `dialysis_session_meds`; EXTRA_COLUMNS on `dialysis_patients`, `dialysis_chairs`, `dialysis_sessions`,
  `dialysis_water_qc`. Templates: `dialysis/patient.html` (prescription + serology sections), `session.html` (urea,
  charge, medicines), `index.html` (water / serology due), `water_qc.html` (action levels, due, warnings).
- Tests: existing dialysis test signs the prescription first; new `test_dialysis_serology_prescription_ktv_charge_and_water`.
  Arabic (61 texts). Docs: API, DATABASE (407 tables), TESTING (366), CLAUDE, GEMINI / AGENTS, IMPLEMENTATION_PLAN,
  vision, daily log.

### Errors Encountered & Root Cause Analysis
- None new; the earlier dietary test failure (user created while signed in as the nurse) is in section 70.

### Key Decisions & Constraints
- The charge goes through `orders.place_services` on the day's open visit (front office checks the patient in), so
  payer contracts / prior approval and normal billing apply; no visit → the session shows *Post charge* for later.
- Serology test dates only (no per-test result values); HCV-positive patients aren't required on a separate chair
  (guideline: no consensus), the existing Hep C isolation zone is kept.

### Current System State
- **Full suite: 366 passed (39 min 48 s).** Pushed to `main`.

### Next Steps
- Next unbuilt `vision.md` modules: Home Healthcare & Telemedicine, Biomedical & Assets, Ambulance, Patient Portal.

## 72 · Session Handover — 2026-12-21 (Claude Code → next agent): Dialysis D1–D3 – EMR order, booking, session billing

### Session Metadata
- **Date:** 2026-12-21. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base commit:** `35e235b` (HD fixes).

### Session History & Objective
- User: "plan dialysis (ordering from emr, section wise billing, appointment booking check other workflows online an
  build)"; asked what "section wise billing" means, the user answered **Both** (one charge per session + itemised
  sections); then "build D1, D3, D2 and run full module after current task". Online: HIS dialysis workflows (standing
  chronic-HD order plan signed by the prescriber, outpatient recurring visits, chair scheduling, automatic capture of
  sessions and consumables for billing); no published CHI price or SBS code for an HD session.

### What Changed
- New `hms/dialysis_orders.py` (blueprint `dialysisdoc` + routes on `dialysis.bp`: `orders`, `accept`, `book_series`,
  `cancel_series`, `reschedule`, `missed`) and `hms/dialysis_billing.py` (`seed_dialysis_billing`, `session_visit`,
  `charge_session`, `issue_item`, `bill_sections`; routes `today`, `arrive`, `approvals`, `kits`, `issue`, `bill_print`).
- `hms/dialysis.py`: `schedule` uses `slot_problems` / `insert_session`; `save_pre` → `session_visit(required=False)`;
  `post_charge` → `charge_session`; Missed / Cancelled need a reason (refused while items sit on a live bill); profile
  status leaving cancels booked sessions; `prescribe` writes a dialysis order; `give_med` can issue from unit stock.
- Schema: `dialysis_orders`, `dialysis_order_meds`, `dialysis_approvals`, `dialysis_kit_items`, `dialysis_session_items`;
  EXTRA_COLUMNS on `dialysis_sessions`, `dialysis_session_meds`, `medications`, `inv_stores`; indexes. `billing`
  bill type *Dialysis* (DLB). Seeds: HD02–HD04, encounter type *Dialysis*, *Dialysis Sub-Store*, 4 consumables, HD / HDF
  kits. `merge.MOVE` (orders, approvals), retention block *Active dialysis order*, SHARED_ENDPOINTS `dialysis.today` /
  `arrive` / `approvals`, `emr_patients` blueprints + `dialysisdoc`, EMR chart bar `dialysis/_chart_panel.html`.
- Templates: `order`, `orders`, `today`, `approvals`, `kits`, `missed`, `bill_print`, `_med_schedule`, `_chart_panel`;
  `session.html` (visit / check-in / move, items and bill sections), `patient.html` (order + series booking), board links.
- Arabic: 154 texts. API.md 16 routes. Test `test_dialysis_emr_order_series_checkin_approval_and_sectioned_bill`;
  the Arabic page test covers `dialysisdoc`.

### Errors Encountered & Root Cause Analysis
- Old test started a session where the prescription signer has no doctor record → no visit could be opened; fixed with
  `session_visit(required=False)` at session start (warning, charge later), check-in stays strict.
- Each kit item made its own bill: `session_bill` read `bill_id` from a stale session row → re-read from the database.
- `ar.json` rewritten with the wrong layout (indent 1) → restored; the file is `indent=2, sort_keys=True`, LF.

### Key Decisions & Constraints
- One visit per session (NPHIES per encounter; no front-office dependency); today's FO visit or the admission are used
  when present. Block approvals only when the payer contract rule asks (fail open). Bookings stay in `dialysis_sessions`.

### Current System State
- Module + app-wide checks: 73 passed (8 min 30 s). Full suite: 367 passed (42 min).

### Next Steps
- Monthly dialysis lab order set / dashboard (Hb, ferritin, PTH, Kt/V trend); peritoneal / home dialysis; then the
  next unbuilt `vision.md` modules (Home Healthcare & Telemedicine, Biomedical & Assets, Ambulance, Patient Portal).

---

## 73 · Session Handover — 2026-12-21 (OpenCode → next agent): AMB-1 – Ambulance & Fleet register and readiness checks

### Metadata / history
- Requested after the 21 Dec pause: implement **AMB-1** first, then return to five defect reports. AMB-1 is
  foundation only: internal fleet register, shift readiness checks, equipment / medication checklists, check history
  and print; no GPS / AVL, dispatch app or integration, crew rostering, stock movement or encounter creation.
- Recommended Saudi-market choice recorded in `IMPLEMENTATION_PLAN.md`: CBAHI / MOH operational readiness for the
  hospital's own vehicles. Menu `ambulance` is granted by hand. No commit or push was requested.

### What Changed
- `hms/ambulance.py`: blueprint `ambulance` at `/ambulance`; `VEHICLE_TYPES` / `VEHICLE_STATUSES` / `SECTIONS` /
  `SHIFTS` / `LINE_RESULTS`; 22 seeded checklist lines; validation for vehicle, checklist and check forms; 8 routes
  (dashboard, register, vehicle card, history, new check, saved check, print, checklist setup); audit + one commit per
  write; checks due from last checked date and document-expiry warnings.
- `hms/schema.sql`: `amb_vehicles`, `amb_checklist_items`, `amb_checks`, `amb_check_lines` and five indexes; check
  lines snapshot section / name / quantities / result / seal / lot / expiry / note so old checks stay truthful.
- `hms/db.py`: `seed_ambulance(db)` from `migrate()` (when the checklist table is empty). `hms/__init__.py`: import and
  register the blueprint. `hms/modules.py`: Ambulance & Fleet module + `ambulance` menu (view / create / edit / print).
- `hms/i18n.py`: `ambulance` in `MESSAGE_MODULES`; constants in `variable_texts()`. `hms/translations/ar.json`: 93
  new entries (UI, menu, validation and flash messages); `i18n-missing` reports 0.
- 8 templates in `hms/templates/ambulance/` (`index`, `vehicles`, `vehicle`, `checks`, `check_form`, `check`,
  `check_print`, `checklist`); every POST has `_csrf`; translated option labels never replace English values.
- `tests/test_app.py`: 4 tests for migration / seed, the full register → checklist → failed + passing check → view /
  history / print workflow, access (anonymous → login, no privilege → 403, view-only cannot write) and Arabic / RTL.
- `API.md` (8 routes), `DATABASE.md` (ownership, index paths, table summary), `CLAUDE.md`, `README.md`,
  `ARCHITECTURE.md`, `DESIGN.md`, `IMPLEMENTATION_PLAN.md`, `vision.md`, daily log.

### Rules and decisions
- Pass only when every line is OK or Not applicable. Short quantity cannot be OK; expired item cannot be OK;
  Missing / Damaged / Expired fails the check and requires the action note. Decommissioned vehicles are refused.
- Master checklist edits or deactivation never rewrite an old check. Quantities, seal and lot numbers are recorded as
  seen and do not move stock. No auto-created ER visit or charge in this slice.

### Errors Encountered & Root Cause Analysis
- Initial migration test expected an empty checklist after `migrate()`; `seed_ambulance` is called from `migrate()`,
  so the expectation was corrected to 22 and re-running the seed was tested for idempotence.
- `_ordered()` assumed a `sort` column; `amb_check_lines` snapshots have no `sort`. It now detects the column and
  uses insertion order for snapshots.
- A user with no privileges must still have one menu to sign in; the access test gives `fo_dashboard:view` before
  checking that `ambulance` is refused. Users are created before switching logins (one `users` row per employee).
- Check number is `AMBC` + year + 6 digits (14 characters), not 16; the assertion was corrected.
- Printed HTML escapes `&` in the title; the print assertion checks a stable phrase rather than the raw ampersand.
- App-wide re-run showed 51 dots (all passed) but exit code 1 from pytest's session-finish cleanup on Windows
  (`PermissionError` unlinking the `pytest-current` link in the default temp root) – a `--basetemp` re-run exits clean.
- First full-suite background run was killed by a 600 s tool timeout at ~19% (no failures seen); re-run without a
  timeout completed: 371 passed in 41 min 47 s.

### Current System State
- AMB-1 tests: 4 passed. App-wide access / i18n / route checks: 50 passed, 1 failed (API.md catalogue missing), fixed
  by adding the 8 AMB-1 routes and re-run clean on 21 Dec (51 passed; AMB + catalogue subset: 7 passed with a custom
  `--basetemp`). `i18n-missing`: 0. **Full suite: 371 passed in 41 min 47 s (21 Dec).**
- Worktree is uncommitted; no push.

### Next Steps
- Investigate and fix the five reported defects in this
  order: HR Exit settlement loans, Corporate Billing cancelled bills, Revenue Reports advance cash flow, Card
  Reconciliation terminal totals, Payroll joining-date proration.
- Later Ambulance slices: dispatch / trip log, en-route care / ER handover / transport billing, maintenance / reports.

## 74 · Session Handover — 2026-12-21 (Claude Code → next agent): the five defects OpenCode left open

### Session Metadata
- **Date:** 2026-12-21 evening. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base:** `e25143e` (AMB-1 by
  OpenCode, section 73) plus its uncommitted `hms/reports.py` change. User: "Complete anything left by opencode".

### Session History & Objective
- Section 73 listed five defects to fix after AMB-1 (titles only – the reports were not saved in the repo). Each was
  reproduced with a test that fails on the old code, then fixed. The later Ambulance slices are roadmap, not leftovers.

### What Changed (one test per defect, each fails on the old code)
1. **Revenue Reports advance cash flow** (OpenCode's uncommitted fix, committed as `0695224` with
   `test_revenue_report_counts_advance_cash_when_received`): cash = real receipts (payments other than mode Advance)
   + completed advance deposits / refunds in their real mode. Old: a 1000 cash deposit applied to a 250 bill showed 250.
2. **HR Exit settlement loans** (`hr_exit.py`, `hr_payroll.py`, `templates/hr/separation.html`;
   `test_hr6_settlement_loans_match_what_is_owed`): loans recovered only up to the final dues (`loan_left` stays owed,
   warning; old code zeroed every loan whatever was deducted); `recover_loans` applies the amount oldest first (fully
   repaid → Settled, else stays Disbursed); paying refuses when the recalculated loan figure differs from the
   settlement's ("calculate the settlement again"); payroll takes no instalment from an employee with an Approved
   separation (recovered once, in the settlement).
3. **Corporate Billing cancelled bills** (`corporate.py`, `billing.py`, statement print;
   `test_fa3_cancelled_bill_leaves_the_corporate_statement`): `refresh_statement` (total and due) and `ageing` leave
   cancelled bills out; `billing.cancel` refreshes the open statements holding the bill; the statement print marks it
   Cancelled; a bill the company has paid part of can't be cancelled (`corporate.cancel_problem`). Old: the statement
   still owed the cancelled bill and could never be paid off.
4. **Card Reconciliation terminal totals** (`reconcile.py`, `templates/finance/reconciliation.html`;
   `test_fa4_card_settlements_of_two_terminals_match_the_day`): card payments don't record a terminal, so the day is
   matched as a whole (`match_day`: all terminals' settled + fee vs the day's takings, every row of the day updated);
   *More terminals to settle for this day* lets the first terminal wait without a note; one settlement per terminal and
   day. Old: with two terminals each was compared with the whole day, so both showed a variance.
5. **Payroll joining-date proration** (`hr_payroll.compute_slip`, payslip "/ 30" removed;
   `test_hr4_payroll_prorates_a_joiner_by_calendar_days`): a joiner is paid calendar days from the joining date ÷ days
   in that month (full month = full salary). Old: `30 − (day − 1)` paid 0 for joining on 31 March and 3/30 for 28 Feb.
- Arabic (8 texts); docs: CLAUDE (payroll rule, count), TESTING / AGENTS / handoff counts (376), daily log.

### Key Decisions & Constraints
- Card terminal per payment is not captured (a follow-up if the hospital needs per-terminal matching).
- A company's money on a cancelled bill is not refunded to the patient: such a bill can't be cancelled here.
- Daily wage for leave / encashment stays monthly ÷ 30 (Saudi convention); only the joiner's proration changed.

### Current System State
- **Full suite: 376 passed (39 min 54 s;** run with its temporary files on D: – C: was full). Pushed to `main`.

### Next Steps
- Development stays paused (user, 21 Dec evening) – wait for the next instruction. Note: OpenCode worked in this folder
  after the pause; only one agent should work here at a time.


## 75 - Session Handover - 2026-12-22 (OpenCode): AMB-2 transport requests and dispatch board

### Session Metadata
- **Date:** 2026-12-22. **Agent:** OpenCode. **Branch:** `main`. **Base:** `e25143e` (AMB-1) plus the five defect fixes.
  User: "Develop AMP-2 once you got the plan" then "Yes build AMB-2" and "Finish AMB-2".
- **Scope:** AMB-2 only (transport requests + dispatch board). AMB-3 to AMB-7 stay roadmap.

### Session History & Objective
- Read the AMB plan in `IMPLEMENTATION_PLAN.md`, explored the AMB-1 code and the ER / ICU / NICU / ADT integration
  points, then built AMB-2. The part is built and its targeted checks pass; docs are being updated in this change.

### What Changed
1. **Schema (`hms/schema.sql`):** `amb_requests` (AMR..., unique request number; source, urgency, level needed, status,
   optional patient / encounter / admission / ICU / NICU episode links, from / to, MRC / EHALA and 1937 references,
   receiving physician and acceptance time, consent, unstable reason, oxygen / ventilator / incubator / isolation
   needs, note, who / when) and `amb_trips` (AMT..., request, vehicle, status, one time stamp per step, cancel /
   divert reason and 1937 reference, crew note, dispatched by, who / when). Indexes on request status / patient and
   trip request / vehicle / status.
2. **Column:** `amb_vehicles.service_level` (BLS / ALS / Critical care, default BLS) added to `schema.sql` and to
   `EXTRA_COLUMNS` in `hms/db.py`, so an upgraded database stays valid.
3. **`hms/ambulance.py`:** request list / new / detail, dispatch board, dispatch, trip status transitions
   (Dispatched -> At pick-up -> Patient loaded -> Arrived -> Handover done -> Back in service; Cancelled / Diverted
   with a required reason, diversion stores the 1937 reference), vehicle status sync, and
   `create_request_from_source()` for the clinical hooks. Server-side guards: the vehicle must be active, Available,
   not on another active trip, its latest readiness check must be Pass, and its service level must cover the request.
   The AMB-1 routes (index, vehicles, vehicle, checks, check, check print, checklist) were kept/restored.
4. **Integration:** ER disposition *Transferred out* creates a prefilled request (`hms/er.py`,
   `templates/er/disposition.html`); IP discharge *Referred to another hospital* and the optional home-transport
   checkbox create a request (`hms/ipd/adt_views.py`, `templates/ip/admission.html`); ICU / NICU end as transferred
   creates a request (`hms/icu.py`, `hms/nicu.py`).
5. **UI / i18n / docs:** `templates/ambulance/requests.html`, `request_form.html`, `request.html`, `board.html`;
   ambulance index links; vehicle form / view show the service level; `hms/merge.py` maps `amb_requests.patient_id`;
   `API.md` route catalogue; 95 Arabic entries added (`hms/translations/ar.json`), `i18n-missing` = 0.
6. **Tests (`tests/test_app.py`):** `test_ambulance_request_dispatch_board_flow` (ready ALS vehicle dispatched, a
   failed-check vehicle refused, time stamps, vehicle returns Available, request Completed) and
   `test_ambulance_request_prefill_from_er_transfer` (ER transfer-out creates the linked request). The Arabic page
   count for the ambulance module moved from 3 to 6 pages (AMB-2 added three GET pages), so that test's expectation
   was updated with the reason.

### Key Decisions & Constraints
- `amb_vehicles.service_level` is the dispatch level gate (BLS covers BLS, ALS covers BLS + ALS, Critical care
  covers all). A vehicle with no check yet is not assignable.
- Trip numbers are generated with the existing `next_no()` helper (AMR / AMT), same pattern as AMBC.
- Crew is a free-text note on the trip until AMB-3 adds the roster; competence rules are AMB-3.
- EHALA / MRC / 1937 are typed references only (no external integration), as the plan says.
- ADT transfer semantics were not changed: the "referred to another hospital" discharge is the IP transfer-out hook.

### Current System State
- AMB-2 targeted tests: 2 passed. Ambulance + app-wide check batch: 38 passed, 340 deselected
  (`ambulance or every_route or route_catalogue or menu_action or inline_code or json_helpers or merge or privilege`).
  `i18n-missing`: 0. `py_compile` clean on the touched Python modules.
- **Full suite: 378 passed in 43 min 05 s (22 Dec,** `--basetemp` on `D:`). After the last template cleanup the
  ambulance + app-wide batch was re-run: 38 passed, `i18n-missing` 0.
- Worktree uncommitted; no push.

### Next Steps
- Commit / push when the user asks.
- Build AMB-3 (crew, shifts and competence), then AMB-4 to AMB-7 in order.

## 76 - Session Handover - 2026-12-22 (OpenCode): AMB-3 crew, shifts and competence

### Session Metadata
- **Date:** 2026-12-22. **Agent:** OpenCode. **Branch:** `main`. **Base:** `e25143e` (AMB-1) plus the five defect fixes
  (AMB-2 and AMB-3 uncommitted on top). User: "develop full AMB then only run full suite / start with AMB-3".
- **Scope:** AMB-3 only; AMB-4 to AMB-7 follow in the same group.

### What Changed
1. **Schema (`hms/schema.sql`):** `amb_staff`, `amb_crew_shifts`, `amb_crew_members`, `amb_trip_crew`; a partial
   unique index allows one Active roster per vehicle / date / shift. `amb_vehicles.has_incubator` is an
   `EXTRA_COLUMNS` addition in `hms/db.py`.
2. **`hms/identity.py`:** `staff_licence_problem()` - the general (non-doctor) practising-licence check used for EMS
   staff (missing, expired, not yet valid).
3. **`hms/ambulance.py`:** EMS staff profiles, the shift window (night after midnight belongs to the day it began),
   certificate status from HR training titles (BLS / ACLS / PALS / NRP), competence checks (SCFHS licence or driver
   licence expiry, expired certificates), crew composition rules (BLS: driver + EMT / paramedic; ALS: paramedic;
   critical care: paramedic + physician or ICU nurse; neonatal: NICU nurse and an incubator vehicle), daily roster
   list / new / edit / cancel, and dispatch validating and snapshotting the current shift's crew onto
   `amb_trip_crew`.
4. **Privilege:** the `override` action on the ambulance menu; `migrate()` grants it to existing users who had
   ambulance `edit` (behind the `had_amb_crew` check).
5. **UI / i18n:** `templates/ambulance/crew.html`, `rosters.html`, `roster_form.html`; the vehicle form / card show
   the incubator flag; the request page shows the crew and dispatch table. 95 Arabic entries added,
   `i18n-missing` = 0.
6. **Tests (`tests/test_app.py`):** `test_ambulance_crew_roster_competence_and_dispatch` (expired licence blocked,
   ALS request refused with a BLS-only crew, dispatch snapshots the crew, override with reason recorded and
   audited); the AMB-2 board test rosters a crew; the Arabic page count moved 6 -> 9.

### Key Decisions
- Rosters are per vehicle / date / fixed shift (Morning 07-15, Afternoon 15-23, Night 23-07), matching AMB-1's
  `SHIFTS`; competence is checked on the roster, composition again at dispatch.
- Override needs the `override` privilege and a reason per crew member; the line keeps who / when and the audit log
  records the override.
- Certificates are read from HR training titles (word-boundary match), so HR stays the single source; no duplicate
  certificate table.

### Current System State
- Ambulance tests: 7 passed. App-wide batch: 39 passed, 340 deselected. `i18n-missing`: 0.
- Worktree uncommitted; no push. Full suite deferred to the end of the AMB group (user instruction).

### Next Steps
- AMB-4 (ePCR and handover), then AMB-5 to AMB-7; full suite once at the end.

## 77 - Session Handover - 2026-12-22 (OpenCode): AMB-4 transfer record (ePCR) and handover

### Session Metadata
- **Date:** 2026-12-22. **Agent:** OpenCode. **Branch:** `main`. **Base:** `e25143e` (AMB-1) plus the five defect fixes
  (AMB-2, AMB-3 and AMB-4 uncommitted on top). User: "develop full AMB then only run full suite".
- **Scope:** AMB-4; AMB-5 to AMB-7 follow in the same group.

### What Changed
1. **Schema (`hms/schema.sql`):** `amb_transfer_records` (one per trip, AECR…, status, time stamps, checklist JSON
   and completeness, RSTP, oxygen, ISBAR and signature), `amb_transfer_vitals` (NEWS2 en-route observations,
   incubator temperature), `amb_transfer_medicines` (witness for controlled drugs), `amb_transfer_events`.
2. **`hms/ambulance.py`:** ePCR page and printable record. IFCT pre-transfer checklist with oxygen sufficiency
   (flow × minutes + 30 % reserve), RSTP score with the suggested level, en-route vitals scored with the existing
   `ews.news2`, medicines, events, ISBAR / ATMIST handover with the receiver and signature. The record can be
   started from any section (the critical-care checklist must be complete before *Patient loaded*); *Handover done*
   needs a signed handover.
3. **UI / i18n:** `templates/ambulance/transfer_record.html`, `transfer_record_print.html` (extends
   `print_base.html`, bilingual); the request page links the ePCR once the trip is not closed. 68 Arabic entries
   added, `i18n-missing` = 0.
4. **Tests (`tests/test_app.py`):** `test_ambulance_epcr_transfer_record_flow` - critical-care departure blocked by
   an incomplete checklist, NEWS2 vitals, medicine with a crew witness, event, unsigned handover blocks Handover
   done, signed handover completes the trip, print renders. The AMB-2 board test now signs the handover on the way.

### Key Decisions
- RSTP is a suggestion (urgency, oxygen / ventilator, incubator, isolation, instability); it never lowers the
  clinician's chosen level.
- En-route observations reuse the NEWS2 engine but stay in `amb_transfer_vitals` (the trip has no encounter);
  they are not linked into the ward `vitals`/alert flow.
- Handover is signed by the recording user; the receiver's name and role are typed.
- Oxygen sufficiency uses the carried-cylinder assumption (600 L usable at the recorded flow × 1.3 reserve); it is
  a warning value, not a hard block.

### Current System State
- Ambulance tests: 8 passed. App-wide batch: 55 passed, 325 deselected. `i18n-missing`: 0.
- Worktree uncommitted; no push. Full suite deferred to the end of the AMB group.

### Next Steps
- AMB-5 (charges, vehicle stock and restocking), AMB-6, AMB-7; then the full suite once.

## 78 - Session Handover - 2026-12-22 (OpenCode): AMB-5 vehicle stock and transport charges

### Session Metadata
- **Date:** 2026-12-22. **Agent:** OpenCode. **Branch:** `main`. **Base:** `e25143e` (AMB-1) plus the five defect
  fixes (AMB-2 to AMB-5 uncommitted on top). User: "develop full AMB then only run full suite".
- **Scope:** AMB-5; AMB-6 and AMB-7 follow in the same group.

### What Changed
1. **Columns (`EXTRA_COLUMNS`, `hms/db.py`):** `inv_stores.is_ambulance`, `amb_vehicles.store_id`,
   `amb_checklist_items.item_id`, `amb_transfer_medicines.item_id`, `amb_trips.charge_order_id`.
2. **Reuse moves:** `open_visit` moved from `dialysis.py` to `encounters.py`; `bill_order` moved from
   `dialysis_billing.py` to `billing.py` (both imported back, no behaviour change).
3. **`hms/ambulance.py`:**
   - **Vehicle stock** (`/ambulance/vehicle/<vid>/stock`): create / link the vehicle sub-store, levels with
     expired quantity and next expiry, restock by transfer from the General Main Store, and a restock request
     (`store_requests`) for checklist items whose usable store quantity is below the expected.
   - **Checklist link:** a checklist line can name an Item Master item; the readiness-check page shows the
     vehicle store's usable quantity and a *Short* badge.
   - **ePCR medicines:** the medicine form lists the vehicle store's items; giving one issues it first-expiry-first
     (ref the trip) and stores the item on the line. The witness must be another user.
   - **Charge:** on *Back in service* `charge_trip` posts the transport service by level (AMB01/02/03) on the
     request's encounter (IP account or an *Ambulance* bill), once (`charge_order_id`); `/trip/<tid>/charge`
     retries from the request page.
4. **Service Master:** `seed_ambulance` now also seeds an *Ambulance* category with AMB01 BLS (300), AMB02 ALS
   (600) and AMB03 critical care (1200) transport services, `INSERT OR IGNORE` by code.
5. **Billing:** `BILL_TYPES` and `PREFIX` add *Ambulance* (AMB numbers).
6. **Tests:** `test_ambulance_vehicle_stock_and_transport_charge` - vehicle store created and linked, restock
   request for the short linked item, transfer in from the main store, a medicine given en route leaving the
   store, and the completed trip posting the ALS transport on the visit's Ambulance bill.

### Key Decisions
- One sub-store per vehicle, linked from `amb_vehicles.store_id`; the store itself is a normal `inv_stores` row
  (`is_ambulance`), so transfers, batches and expiry all reuse the inventory engine.
- The charge is posted at *Back in service* (trip completion), not at handover, so a trip that is cancelled or
  diverted is not charged. A missing patient / open visit / service is a warning, never a block, and can be retried.
- Medicines given from stock are stock issues only (not charged through the pharmacy bill) in this part; the
  transport service is the patient charge.
- Witness for controlled drugs must be a different signed-in user.

### Current System State
- Ambulance tests: 9 passed. Ambulance + dialysis + app-wide batch: 59 passed, 322 deselected.
  `i18n-missing`: 0. `py_compile` clean.
- Worktree uncommitted; no push. Full suite deferred to the end of the AMB group.

### Next Steps
- AMB-6 (maintenance, fuel, compliance, disinfection), AMB-7 (KPIs); then the full suite once.

## 79 - Session Handover - 2026-12-22 (OpenCode): AMB-6 fleet maintenance, fuel and compliance

### Session Metadata
- **Date:** 2026-12-22. **Agent:** OpenCode. **Branch:** `main`. **Base:** `e25143e` (AMB-1) plus the five defect
  fixes (AMB-2 to AMB-6 uncommitted on top). User: "develop full AMB then only run full suite".
- **Scope:** AMB-6; AMB-7 follows.

### What Changed
1. **Schema (`hms/schema.sql`):** `amb_maint_plans`, `amb_work_orders` (AMWO…), `amb_fuel_log`, `amb_accidents`
   (AMAC…, linked to a Quality `incidents` row) and `amb_disinfections`.
2. **Columns (`EXTRA_COLUMNS`):** `amb_vehicles.odometer_km` / `mvpi_expiry` / `operating_permit_expiry` /
   `needs_disinfection`; `amb_trips.start_km` / `end_km`.
3. **`hms/ambulance.py`:**
   - **Maintenance** (`/ambulance/maintenance`): plans by km / days with due detection, activate / deactivate,
     work orders opened against a plan (cost, vendor, optional supplier invoice). An open work order sets the
     vehicle *Out of service*; completing or cancelling it updates the plan and frees the vehicle.
   - **Fuel** (`/ambulance/fuel`): entries with litres / cost / odometer (only increasing) and the cost per km per
     vehicle.
   - **Accidents** (`/ambulance/accidents`): Najm reference, damage, injuries, driver, harm; the same save opens a
     Quality incident (sentinel when severe / death, with the RCA date).
   - **Disinfection:** a trip with `need_isolation` sets `needs_disinfection` at Back in service; the vehicle page
     records the terminal disinfection and clears it.
   - **Dispatch** now refuses an expired registration / insurance / MVPI / operating permit, an open work order, a
     due maintenance plan or an uncleared disinfection; trip start / end km are kept and must increase.
4. **UI / i18n:** vehicle form and card (documents, odometer, maintenance, disinfection history), `maintenance.html`,
   `fuel.html`, `accidents.html`, index links; 88 Arabic entries added, `i18n-missing` = 0.
5. **Tests:** `test_ambulance_fleet_maintenance_fuel_accidents_and_disinfection` - expired MVPI blocks dispatch,
   due plan blocks, open work order takes the vehicle out and completing frees it, fuel odometer must increase,
   an accident opens an incident, an isolation trip forces disinfection and dispatch resumes after recording it.
   The Arabic page count moved 9 -> 12 (maintenance / fuel / accidents are new GET pages).

### Key Decisions
- Document expiry blocks dispatch for all four documents (Istimara, insurance, MVPI / Fahas, operating permit);
  the vehicle form warns 30 days ahead.
- One odometer (vehicle) is the source; fuel entries, work orders and trip returns can only raise it.
- A work order is the downtime record: opening sets Out of service, completing restores Available only when no
  other open order remains.
- Accidents create a normal Quality incident (category *Ambulance accident*) so the safety review stays in one place.

### Current System State
- Ambulance tests: 10 passed. Ambulance + dialysis + app-wide batch: 60 passed, 322 deselected.
  `i18n-missing`: 0. `py_compile` clean.
- Worktree uncommitted; no push. Full suite deferred to the end of the AMB group.

### Next Steps
- AMB-7 (reports and KPIs); then the full suite once and the group docs.

## 80 - Session Handover - 2026-12-22 (OpenCode): AMB-7 reports and KPIs (AMB module complete)

### Session Metadata
- **Date:** 2026-12-22. **Agent:** OpenCode. **Branch:** `main`. **Base:** `e25143e` (AMB-1) plus the five defect
  fixes (AMB-2 to AMB-7 uncommitted on top). User: "develop full AMB then only run full suite".
- **Scope:** AMB-7, the last AMB part.

### What Changed
1. **`hms/ambulance.py`:** `_report_data()` aggregates a date range and `/ambulance/reports` renders it:
   - **Times:** request to dispatch, dispatch to pick-up and total trip minutes (average / median); life-saving
     requests completed within 24 h (percentage).
   - **Volumes:** trips by level, source and destination (top 20).
   - **Cancellations / diversions:** reasons and the 1937 reference.
   - **Fleet:** per vehicle trips, busy hours, utilisation % (busy over calendar hours), readiness % (passed / all
     checks), downtime days from work orders, fuel and maintenance cost, km covered and cost per km.
   - **Crew hours:** distinct shift slots per crew member x 8 hours.
   - **Quality:** deterioration events during transfer for the monthly morbidity / mortality review.
2. **Output:** `/ambulance/reports/print` (print_base layout) and `/ambulance/reports/export.csv`
   (`security.csv_writer`, formula-safe); both need the `print` action and are audited.
3. **UI / i18n:** `reports.html`, `reports_print.html`, index link; 36 Arabic entries added, `i18n-missing` = 0.
4. **Tests:** `test_ambulance_reports_and_kpis` - a completed life-saving trip, two fuel entries and a roster, then
   the page shows the times / fleet / crew rows, the CSV has the sections and the print renders. Arabic page count
   12 -> 14 (reports + reports print).

### Key Decisions
- Utilisation is busy trip hours over calendar hours of the period (vehicles are 24/7 resources); readiness is
  passed checks over all checks; cost per km uses fuel + maintenance cost over the odometer span of the fuel rows.
- Crew hours are 8 per rostered shift slot (rosters have no start / end clock times).
- No schema change in this part.

### Current System State
- Ambulance tests: 11 passed. Ambulance + dialysis + app-wide batch: 61 passed, 322 deselected.
  `i18n-missing`: 0. `py_compile` clean.
- Worktree uncommitted; no push. **The AMB module is complete (AMB-1 to AMB-7).** Full suite is the last step.

### Next Steps
- Run the full suite once (about 45 minutes), record it here and in the other documents; commit / push only when
  the user asks.

### Final verification (AMB group)
- Full suite after AMB-7: **383 passed** in 43 min 28 s (22 Dec, `--basetemp` on `D:`). The AMB group (AMB-2 to
  AMB-7) is complete and verified; worktree uncommitted, no push.

## 81 - Session Handover - 2026-12-22 (OpenCode): TM-2, home care P1 clinical items, HHC-3 delivery

### Session Metadata
- **Date:** 2026-12-22. **Agent:** OpenCode. **Branch:** `main`. **Base:** `eebbcee` (AMB-1..7 pushed). User:
  "build TM-2 then P1 then P2 then continue Home Healthcare & Telemedicine then only run full suite".
- **Scope:** telemedicine TM-2, Home Healthcare P1 items and HHC-3 pharmacy delivery. Worktree uncommitted.

### What Changed
1. **TM-2 (telemedicine):** `appointments.telemedicine` checkbox and badges; the telemedicine day list; a session
   opened from the appointment (`tm_sessions.appointment_id`); the meeting link released only when the patient share
   is settled (`contracts.share_figures` for insured, the bill balance for self pay), then a patient message is
   queued (`tm_link_messages`, SMS/WhatsApp – no gateway yet) and the appointment slip prints the link; the session
   links the EMR chart of the same encounter. `test_telemedicine_appointment_payment_and_meeting_link`.
2. **Home care P1:** `users.gender` (employee form) and `hc_enrolments.preferred_clinician_gender` (mandatory) are
   checked when scheduling; guardian/family consent (relation, method, guardian ID); GPS check-in / check-out pins on
   the visit; a NEWS2 Medium/High visit completion puts the enrolment On hold with the reason (on-call alert,
   ER / Red Crescent protocol) and `hold_reason` shows on the card. Extended `test_homecare_enrolment_plan_visits_and_discharge`.
3. **HHC-3 (pharmacy delivery):** `hc_deliveries`; prepare a delivery from a pharmacy invoice of the patient;
   dispatch refuses an unpaid invoice unless collect-on-delivery, a collected shift is open, controlled medicines
   have a pharmacist ID check and refrigerated items use a temperature-monitored bag (`drug_items.requires_cold`);
   the courier collects the balance at the door (payments row, receipt); a failed delivery cancels the invoice
   through `billing.cancel` (credit note, refund, stock returned to batches).
   `test_homecare_pharmacy_delivery_prepayment_and_failed_reversal`.

### Current System State
- Homecare + telemedicine tests: 5 passed. `i18n-missing`: 0. No full suite yet (user instruction: at the end).

### Next Steps
- Remaining P1: split Simplified/Standard invoicing with partial credit notes, eligibility at booking, preauth
  enforcement + preAuthRef on claims, cold-box temperature log on laboratory visits.
- Then the buildable P2 parts, then HHC-2 / HHC-4 and TM-3; the full suite at the end.

## 82 - Session Handover - 2026-12-22 (OpenCode): home sample collection, cross-module markers

### What Changed
1. **Home Healthcare sample flow (HHC-2):** `hc_visits.sample_id`; a visit collects pending laboratory orders
   (shared `lab.collect_orders`, extracted from the collection route), dispatches the sample to the laboratory and
   records cold-box temperatures at collection and hand-off (2–8 °C warning). `test_homecare_home_sample_collection_and_dispatch`.
2. **Cross-module differentiation:** the lab dispatch and acceptance windows badge a sample as *Home care* with the
   episode and link the visit; the pharmacy dispense screen shows the active home-care episode and a *Home delivery*
   badge on invoices with a delivery; the home-care card links EMR chart, billing, pharmacy, lab samples, telemedicine
   and the visit worklist.
3. **Eligibility at booking:** the appointment page lists the patient's policies with eligibility status, note and time, and a *Check eligibility now* button (`ins_eligibility` create) that runs `contracts.check_patient`.
4. **Preauth enforcement (home care):** scheduling a visit is refused when the insurer's contract requires approval
   for the plan service and no valid approved preauth exists (`preAuthRef` is already carried into claims by
   `build_for_claim`).
5. **Employee gender** (`users.gender`) on the employee form for the clinician gender preference.
6. **HHC-3 pharmacy delivery:** `hc_deliveries`; pre-payment default, collect-on-delivery with the cashier rule,
   controlled-medicine ID check, cold-chain bag for refrigerated items (`drug_items.requires_cold`), courier cash
   collection, failed delivery reversed through `billing.cancel` (credit note, refund, stock returned).

### Current System State
- Homecare + telemedicine + lab / pharmacy / billing / einvoice / appointments / employees batch: 38 passed.
  `i18n-missing`: 0. No full suite yet (user instruction: at the end).

## 83 - Session Handover - 2026-12-22 (OpenCode): OT Track B follow-ups

### What Changed
1. **Operation-note print:** `otcase.note_print` (`/ot/case/<rid>/note/print`) with `ot/note_print.html` (print_base); linked from the case page.
2. **Specimens to histopathology:** `otcase.send_specimen` places a billed order for a Histopathology / Cytology service on the request encounter (IP account, or an OP Services bill), so the pathology module receives the specimen with the patient and the OT case.
3. **CSSD instrument trays:** already integrated (AMB-era CSSD work): packs issued for the OT request, confirmed used on the case, reservations and loaners; nothing new was needed (verified in `ot_case.cssd_use`, `cssd.process.case_target`).
4. **Surgery packages:** `price_list_surgery_packages` gains `stay_days`, `room_category_id`, `multi_procedures`, `bilateral` (`EXTRA_COLUMNS`); `price_lists.surgery_package` is room-category aware and `ot_tariff.package_for` honours the flags; the package line and snapshot show the stay days; the price-list surgery tab edits the settings.
5. **Tests:** `test_ot_operation_note_print_and_specimen_order`, `test_ot_surgery_package_multi_bilateral_room_and_stay`; the OT / price-list / Arabic / route batch: 29 passed. `i18n-missing`: 0.

### (Section 83 ended here – OpenCode stopped without "Current System State" / "Next Steps"; see section 84.)

## 84 · Session Handover — 2026-12-22 (Claude Code → next agent): OpenCode's uncommitted work completed and pushed

### Session Metadata
- **Date:** 2026-12-22 night. **Outgoing agent:** Claude Code. **Branch:** `main`. **Base:** `eebbcee` (AMB-2 to AMB-7,
  pushed by OpenCode) with 59 changed and 11 new files left uncommitted by OpenCode (last edit 21:37, then idle).
  User: "Complete anything left by opencode".

### What OpenCode left uncommitted (sections 81–83, plus work it never wrote up)
- **Home Healthcare HHC-1 to HHC-3, Telemedicine TM-1 / TM-2** (sections 81–82; `homecare.py`, `telemedicine.py`).
- **NPHIES-first / compliance P1 and buildable P2** (plan entry in `IMPLEMENTATION_PLAN.md`): split ZATCA invoices
  (patient share Simplified, insurer share Standard, `einvoices.portion`) and partial credit notes; payment links
  (`payment_links`: mada / Apple Pay / STC Pay modes, closed by a recorded payment); Fatoora submission payload with an
  attempt log (`einvoice_submissions`); Nafath request / outcome record on the patient (`nafath.py`, `nafath_requests`
  – no live SSO); SFDA RSD dispense-event queue (`rsd_events`); National Address on enrolment.
- **OT Track B** (section 83): operation-note print, specimens to histopathology, surgery packages by room category /
  stay / multiple / bilateral procedures.
- **Not written up by OpenCode (found in the diff):** payer prices for consultations and beds (`price_list_consultations`,
  `price_list_beds`), two-step sign-in recovery codes (`mfa_recovery_codes`), merge-candidate list, dental external-lab
  charge booked as a supplier invoice and the PACS link on dental images, LOINC on whole lab services, SNOMED CT on the
  ICD-10 master and copied with the diagnosis, AR-DRG fields on claims, the insurer address on the NPHIES payer
  (printed on Standard invoices), LOINC coding in NPHIES claim items.

### What Claude Code did
- Waited until the folder was idle (no file changed for > 5 min), then checked instead of rewriting: every new feature
  already has a test (14 new tests, others extended – SNOMED, LOINC, DRG, dental supplier invoice / PACS).
- Checks: new and app-wide tests **70 passed**; `i18n-missing` 0; **full suite 397 passed (47 min 26 s)**.
- Docs: DATABASE (3 missing tables described; table count 445), TESTING / CLAUDE / AGENTS / handoff counts (397), vision
  (Home Healthcare & Telemedicine ~70 %, Ambulance ~85 %), README (22 Dec work), this section, daily log.

### Current System State
- **Full suite: 397 passed (47 min 26 s, temporary files on D:).** Pushed to `main`.

### Next Steps
- Development stays paused; build only on request. Only one agent should work in this folder at a time (OpenCode and
  Claude Code both worked here on 21–22 Dec).
- Open items from OpenCode's plan: HHC-4 routing / e-prescription, TM-3 follow-up queue; P2 items needing outside
  parties (Nafath SSO, payment gateway, ZATCA CSID / Fatoora, CHI sandbox, SFDA RSD, Wasfaty, SMS / WhatsApp).

## 84 - Session Handover - 2026-12-22 (OpenCode): Home care / telemedicine and Track B

### Session Metadata
- **Date:** 2026-12-22. **Agent:** OpenCode. **Branch:** `main`. **Base:** `eebbcee` (AMB-1..7 pushed). User:
  "make Home Healthcare & Telemedicine separate", "build TM-2 then P1 then P2 ...", "check for this",
  "run Full Suite test after Track B completed", "Close every task".
- **Scope:** the two new modules (Home Healthcare, Telemedicine) with the P1 / P2 compliance parts, and every Track B follow-up.

### What Changed
1. **Two separate modules (user):** `homecare.py` (HHC-1: enrolment with consent, care plan, visits with NEWS2, GPS, gender preference, guardian consent, escalation, home sample collection / dispatch, prescription, pharmacy delivery, route list) and `telemedicine.py` (TM-1 / TM-2 / TM-3: sessions, telemedicine appointments with payment-gated meeting link, EMR link, queued messages, remote monitoring). Each has its own menu, blueprint and privilege.
2. **P1:** split Simplified / Standard invoicing from the patient share with partial credit notes; eligibility shown at booking; home-care preauth guard (`preAuthRef` already carried into claims); cold-box temperatures; pharmacy home delivery with pre-payment, cash collection, controlled-medicine ID check, cold-chain bag and failed-delivery reversal through `billing.cancel`.
3. **P2 (buildable parts):** mada / Apple Pay / STC Pay payment modes and payment-link records; Fatoora payload and submission log (`einvoice_submissions`); Nafath request / outcome seam; SFDA RSD dispense-event queue; National Address on home care.
4. **Track B:**
   - Billing / insurance: insurer master address, Standard-invoice buyer prefill, consultation and bed price lists.
   - Security: recovery codes for two-step sign-in.
   - Code sets: LOINC on services (and NPHIES claim items), SNOMED CT on diagnoses with the encounter snapshot, AR-DRG / MDC / weight on claims.
   - Identity: duplicate-patient candidates on the merge page, undo a merge on screen, authority role and secondment limit date.
   - Dental: external lab invoice in Payables, PACS viewer link.
5. **Docs:** `IMPLEMENTATION_PLAN.md` (HHC/TM plan, compliance matrix, Track B statuses), `DATABASE.md`, `API.md`, `CLAUDE.md`, `vision.md`, `AGENTS.md`, `GEMINI.md`, this handoff.

### Current System State
- Full suite after Track B: **395 passed, 2 failed** (both from one LOINC join in `nphies.build_for_claim`), fixed and re-verified: the two tests pass (per the user: re-run from the failed test, not the whole suite).
- `i18n-messages`: 0 missing texts. Worktree was uncommitted at the start of this close-out.

### Next Steps
- Remaining roadmap modules: Biomedical & Assets, Patient Portal; outside-dependent: Nafath SSO, payment gateway, ZATCA CSID clearance, CHI sandbox, SFDA RSD, Wasfaty, WhatsApp / portal.

## 85 · Session Handover — 2026-12-22 (Claude Code → next agent): review of OpenCode's work against the plans, fixes

### Session Metadata
- **Date:** 2026-12-22 night. **Outgoing agent:** Claude Code (reviewer). **Branch:** `main`. **Base:** `8a8840c`.
  User: "fix all 8 ambulance gaps … check other works by opencode, check them with the plan and fix them … run full
  suite"; plan: OpenCode develops, Claude Code reviews, corrects, commits and pushes.

### Found and fixed (each with a test that exercises the fixed path)
1. **Ambulance (my AMB-2…7 plan vs OpenCode's code)** – `test_ambulance_plan_gaps_acceptance_divert_level_isolation_witness_charges`,
   `test_ambulance_charge_respects_insurer_hold`, `test_er_ems_handover_from_outside_ambulance`:
   - **Dispatch rules:** outbound transfer refused at dispatch without receiving physician / acceptance time / consent (MOH IFCT), plus the new *Complete the request* form; RSTP level lower than suggested needs a reason.
   - **Isolation:** taken from infection control.
   - **Diversion:** needs reason + 1937 ref + new destination and the trip continues (it used to end the trip).
   - **Controlled medicines:** need a witness.
   - **Charges:** an insured OP charge held by the contract is no longer billed; a trip without a visit gets a self-pay invoice.
   - **ER handover:** of SRCA 997 / other-hospital / private ambulances (ATMIST).
   - **Existing test updated:** the ICU-transfer test now records acceptance / consent.
2. **Home healthcare** – prescribing from a visit needed only `homecare:edit` and dropped the allergy / interaction
   override reasons: now needs `emr_patients:consult` and records the overrides (`test_review_fixes_homecare_prescribing_and_rsd_return`).
3. **Telemedicine** – an appointment consultation could start before payment (only the link waited): start now needs
   the released link; consent defaulted to the staff user's name: now "who gave it" is required.
4. **Payment links** – any desk payment closed every pending link of the bill: links now close only when the bill is
   paid off.
5. **Fatoora** – the ZATCA URL wasn't checked (now `nphies.endpoint_problem`: HTTPS, no local / private host); a
   NOT_CLEARED / NOT_REPORTED answer was logged as Cleared (now *Rejected* with the validation messages); credit /
   debit notes (381 / 383) were refused (now submitted).
6. **Nafath** – a by-hand *Verified* needs how the identity was confirmed.
7. **SFDA RSD** – cancelling a pharmacy invoice now queues the *Return* event of each queued dispense.
8. **Recovery codes** – were shown with `flash()` (stored in the readable session cookie): now on `mfa_codes.html`
   only; the enrolment-at-sign-in test expects that page.
- Reviewed without changes: OT Track B, dental Track B, SNOMED / LOINC / DRG, payer consultation / bed prices (CLAUDE.md
  line corrected – they *are* in price lists now), merge candidates.
- Gotcha: tests that book "tomorrow" must compute the date inside the test, not use `TOMORROW` (a full run can cross
  midnight).
- Arabic: 46 texts; docs: CLAUDE (ambulance fixes, flash-secret rule, price-list line, 402 tests), DATABASE (446 tables),
  TESTING / AGENTS / handoff counts, daily log.

### Not built (OpenCode's own open items, not defects)
- TM-3 follow-up queue for remote-monitoring alerts; HHC-4 routing is a page only; live Nafath / gateway / Fatoora / RSD
  / SMS need outside agreements.

### Current System State
- **Full suite: 401 passed, 1 failed (48 min 22 s)** – the failure was a date boundary: the run crossed midnight
  and the new review test used the module-level `TOMORROW` (computed at import). The test now computes the date
  itself; it and the related telemedicine test pass. Pushed to `main`.

## 86 · Session Handover — 2026-12-23 (Claude Code): TM-3 / HHC-4 phase plan for OpenCode

- **Base:** `bd93c0e`. Docs only – no code changed, no tests needed.
- **User:** "Plan them phase by phase update them to claude.md so opencode can develop them".
- **Plan:** `IMPLEMENTATION_PLAN.md` → *TM-3 / HHC-4* (six parts with numbered rules, built after the NHIC
  Governing Rules of Telehealth, the MOH home-healthcare access rules and the CBAHI home-care standards);
  brief and review rules in `CLAUDE.md` (*Next for OpenCode*), pointers in `AGENTS.md` / `GEMINI.md`.
- **Next step:** OpenCode builds **TM-3a** only, writes its section here and stops; Claude Code reviews, fixes,
  runs the full suite and pushes.
- **Documents connected (23 Dec, user):** every project document opens with the same *Document map* (13 files, what
  each holds, when to update it, the update order). Change it only through `scripts/sync_doc_map.py` (edit `DOCS`, run
  it; it rewrites every copy, links relative to each file).

## 87 · Session Handover — 2026-12-23 (Claude Code): TM-3 remote monitoring and HHC-4 home-care routing built

### Session Metadata
- **Agent:** Claude Code. **Branch:** `main`. **Base:** `7c44e58`. User: "Develop TM-3" (OpenCode was open but idle;
  the folder matched GitHub), then "Don't run full suite / Develop Home-care routing (HHC-4) after TM-3 / Then run full
  suite / Update relavant documents / Commit & Push".

### What changed
- **New:** `hms/rpm.py`; templates `rpm/` (index, form, enrolment, alerts, alert, print, `_chart_panel.html`),
  `homecare/route_print.html`.
- **Changed:** `homecare.py` (route planner, clash, distance, visit bag, check-out, missed reason, home medicines,
  print), `telemedicine.py` (session reading → Active enrolment), `schema.sql` (6 tables), `db.py` (columns, `seed_bag`),
  `fields.py` (`hc_zone`), `modules.py` (`rpm` on menu `telemedicine`), `__init__.py`, `merge.py`, `i18n.py`,
  `ar.json` (≈ 160 texts), templates `base.html` (badge), `emr/chart.html` (panel), `telemedicine/index.html` /
  `session.html`, `homecare/route.html` / `visit.html` / `enrol_form.html` / `print_plan.html`; `API.md`; 4 new
  tests + 2 updated (`test_homecare_enrolment_plan_visits_and_discharge` ticks the bag and *No home medicines*;
  `test_homecare_and_telemedicine_pages_in_arabic` now 10 pages with `rpm`).

### Errors and fixes
- *Error:* the route planner showed no Move buttons. *Why:* the inner `{% for dir … %}` loop's `loop` hid the outer
  one, so `loop.first` / `loop.last` were the inner loop's. *Fix:* `{% set is_first, is_last = loop.first, loop.last %}`
  before the inner loop (now a CLAUDE.md rule).
- *Error:* a test looked for the visit number on the route page. *Why:* the route doesn't show it. *Fix:* the test
  counts the Move forms instead.

### State / next
- **Full suite: 406 passed (50 min 4 s).** Pushed to `main`. Development pauses after the push; OpenCode can take the next part with the
  standing rules in `CLAUDE.md` → *Rules for OpenCode*.

## 88 · Session Handover — 2026-12-23 (Claude Code): Biomedical, IT & Asset Management plan for OpenCode

- **Asked:** "Biomedical, IT & Asset Management – IT equipment details, AMC details, asset management, software
  licence register, other users can create tickets to Biomedical and IT … plan them for OpenCode."
- **Done:** researched CBAHI FMS.25 / FMS.26, SFDA MDS-REQ 11 (NCMDR, FSCA), NCA ECC-2:2024 2-1 and Saudi CMMS /
  ITSM practice; wrote the seven-part plan *BIT* in `IMPLEMENTATION_PLAN.md` (before *NPHIES-first*), the brief in
  `CLAUDE.md` → *Next for OpenCode*, pointers in `AGENTS.md` / `GEMINI.md`, a plan line in `vision.md`. No code.
- **Next step:** OpenCode builds BIT-1 only, writes its section here and stops; the user tells Claude Code
  "review BIT-1".

## 89 · Session Handover — 2026-12-23 (OpenCode built, Claude Code reviewed): BIT-1 asset register

- **Built by OpenCode:** `hms/assets.py` (blueprint `assets` /assets, menu `assets` view / create / edit / approve /
  print in the new module *Biomedical, IT & Assets*), tables `assets`, `asset_acceptances`, `asset_moves`, templates
  `templates/assets/` (list with class / status / department / warranty-60-days / no-back-up filters, form, view with
  acceptance and move, Code 128 tag with PM / electrical-safety dates and *OUT OF SERVICE*), CSV export, Arabic, API rows,
  seven tests. It left no handover section, no `DATABASE.md` entry and eight `_dbg*.py` scripts in the project root.
- **Review fixes (Claude Code):** acceptance passes only with every checklist line ticked and – medical equipment –
  electrical safety Pass and user training (`assets.acceptance_result`); a failure needs a note; acceptance only for
  *Awaiting acceptance* or a failed acceptance (`assets.acceptable` – an in-service or disposed asset could be
  re-accepted); no future inspection time; medical equipment needs the three risk scores; the back-up must be usable
  medical equipment; removed the automatic grant of `assets` to ambulance holders (plan: granted by hand); tests used a
  fixed "today 09:00" time (future in the morning) – now computed. New test
  `test_bit1_review_acceptance_gate_risk_backup_lists_and_csv`. Debug scripts removed.
- **Tests:** BIT-1 + app-wide checks (result in the daily log); full suite not run (user: "Don't run full suite").
- **Next:** OpenCode builds BIT-2 (warranty / AMC / CMC contracts) only, writes its handover section and stops.

## 90 · Session Handover — 2026-12-23 (Claude Code): BIT-2 … BIT-7 reviewed and rebuilt

- **Asked:** "Fix BIT-1 to BIT-7, then run the full suite, commit & push."
- **Found in OpenCode's draft (all parts at once, no tests):** work-order page and completion crashed (`inv_items`,
  `post_movement`, `weighted_avg_cost`, `_now_s` don't exist); uploads called a missing `uploads.save`; nine templates
  missing (PM, work orders, recalls, depreciation, dashboard); service desk not open to ordinary staff, patient-safety
  ticket crashed (invalid `harm`), no team queues / work order / auto-close / badge; disposal approval read missing
  columns and skipped the committee; depreciation never reached the ledger and needed a non-existent action; licence
  true-up impossible; grants written to non-existent `roles` / `role_privileges` inside a swallowed `try`; `tr()` called
  with positional values; OpenCode also overwrote one of the BIT-1 review fixes (the acceptance-form flag).
- **Done:** rebuilt as described in `CLAUDE.md` → *Biomedical, IT & Assets*; new `hms/assets_pm.py`, rewritten
  `hms/helpdesk.py`, fixes in `assets.py`, `sw_licences.py`, `gl_post.py` (sources), `gl.py` (account 5700), `modules.py`,
  `db.py` (columns, seed, removed the broken grants), `fields.py` (ticket category lists), `schema.sql`
  (`asset_wo_parts.item_id` → `drug_items`, `asset_depreciation_lines`), 14 templates, ~410 Arabic texts, API rows,
  DATABASE (472 tables), 7 new tests (421 in all).
- **Dev database note:** `instance/hms.sqlite` already has OpenCode's draft BIT tables; `seed_assets` rebuilds the empty
  `asset_wo_parts` with the right foreign key at the next start; new columns come through `EXTRA_COLUMNS`.
- **Tests:** BIT + app-wide checks passed. **Full suite: 421 passed (55 min 23 s).** Pushed to `main`.

## 91 · Session Handover — 2026-12-23 (Claude Code): front office gaps plan for OpenCode

- **Asked:** plan the front office gaps (weekday schedules with leave blocking, waitlist, family linking, VIP access,
  referral appointments, no-show rules).
- **Done:** checked the current booking engine (`appointments.free_slots` – one daily window per doctor; no server slot
  check in `_save`), HR leave, `patients.vip`; researched MOH Mawid (4-hour cancellation cut-off, 2 no-shows in 60 days →
  30-day block) and CBAHI / PDPL confidentiality; wrote *FO-1 … FO-6* in `IMPLEMENTATION_PLAN.md`, the brief in
  `CLAUDE.md` → *Next for OpenCode*, pointers in `AGENTS.md` / `GEMINI.md`, a plan line in `vision.md`. No code.
- **Next step:** OpenCode builds FO-1 only, runs its tests, writes its section here and stops; then "review FO-1".

## 92 · Session Handover — 2026-12-23 (Claude Code): front office gaps FO-1 … FO-6 built

- **Asked:** "develop FO-1 to FO-6" (built here, not by OpenCode); then "dont run the full suite".
- **Changed:** new `hms/frontdesk.py` (+ `templates/frontdesk/` 10 templates); `appointments.py` (`free_slots` →
  `frontdesk.slot_table`, `_save` → `booking_problems`, No-show only after the slot, late cancellation, freed-slot
  notice, referral picker); `patients.py` (*Register a family member*); `patients/view.html` (`frontdesk/_patient_panel.html`:
  family, access level, no-show state); `emr/chart.html` (referral and letter on the visit); `merge.py`; `modules.py`
  (4 Front Office menus, `restricted_access`, action `restrict`, `fo.break_glass` SIGNED_IN, `fo.referral_letter`
  SELF_CHECKED); `__init__.py` (blueprint + `restricted_gate`); `schema.sql` (7 tables), `db.py` (columns, settings row,
  vip → VIP); `i18n.py`, `ar.json` (182 texts); `API.md` (25 routes); docs.
- **Errors:** an old test marked a tomorrow booking No-show – refused by the new rule (FO-6.2); the test now moves the
  booking into the past first. `link_after_register` had its arguments swapped (link stored reversed) – fixed, caught by
  `test_fo4_*`. `in_care_team` used `encounters.created_at` (doesn't exist) – now `encounter_at`.
- **Tests:** 7 new FO tests + 27 appointment / merge tests + app-wide checks (54) passed; i18n-missing 0.
  **Full suite not run** (user). Not committed yet.
- **Next:** run the full suite before the next push (or once the user allows); grant the new menus by hand; open item:
  mask restricted names on printed lists that leave a department.

## 93 · Session Handover — 2026-12-23 (Claude Code): housekeeping & facilities, report builder / MOH return, patient portal

- **Asked:** "develop 2. Housekeeping, laundry & facilities"; then Reports & BI (report builder, MOH statistical
  returns) and the patient portal & mobile, "plan based on existing systems and adaptable for Saudi market", app-wide
  checks after each, then the full suite.
- **Changed:** new `hms/facilities.py`, `hms/bi_builder.py`, `hms/portal.py`; templates `facilities/` (7), `bi/` (6),
  `portal/` (11); `static/portal.webmanifest`, portal CSS in `style.css`; `helpdesk.py` (team Facilities, queue
  `helpdesk.facilities`, `QUEUE_ENDPOINT`), `fields.py` (facility ticket categories), `modules.py` (module renamed
  *Housekeeping & Facilities*, menus, BI menus, `portal_admin`, portal endpoints public), `db.py` (seeds, settings rows,
  `helpdesk_tickets` rebuilt for the new team), `schema.sql` (20 tables → 500), `merge.py`, `i18n.py`, `ar.json`,
  `base.html` (ticket link mentions Facilities), API rows (24 + 8 + 16), plan / database / docs.
- **Errors:** cleaning board query missed the users join (`no such column: u.full_name`) – fixed; three flashes built by
  string concatenation / an English word inside a message – split into whole messages for Arabic; an R-2 test inserted
  `visit_type` NULL (NOT NULL column) – test fixed.
- **Tests:** HK 5, BI 3, portal 5 new tests pass; app-wide checks after HK (57) and BI (72) passed. **Full suite:
  440 passed, 1 failed (66 min)** – `test_every_route_needs_sign_in` listed the portal's own sign-in / activation pages
  (public on purpose, like `auth.login`); the test now accepts those two only when they show the sign-in form, and
  passes on its own. Not re-run as a full suite.
- **Not committed** (user hasn't asked). Grant the new menus by hand; issue portal codes from Front Office → Patient Portal.

## 94 · Session Handover — 2026-12-23 (Claude Code): ICU, radiology, oncology, breach register, quality audits, portal extras

- **Asked:** "3. ICU … 4. Radiology … 5. Oncology …", then "1. PDPL breach notification register … 2. Quality: hand-hygiene
  audits … CBAHI accreditation checklists", then "6. Restricted names on printouts … 7. NPHIES denial analytics … 8. Patient
  portal extras". No commit or full suite requested.
- **Changed:** new `hms/icu_bundles.py`, `rad_safety.py`, `onc_ext.py`, `governance.py`, `portal_extras.py`; templates
  `icu/bundles.html`, `icu/compliance.html`, `radiology/` (3), `oncology/` (rt, boards, board, followup, survival),
  `governance/` (7), `portal/` (discharge, survey, questionnaires, experience, pro_alerts, `_pro_panel.html`); edits to
  `imaging.py` (start / complete gate), `diagnostics.py` (Radiology authorise gate + alert), `bi_builder.py` (dataset
  claims), `frontdesk.py` (`list_name`), print templates (kitchen, tray card, route sheet, census), `icu/view.html`,
  `oncology/view.html` / `index.html`, `diag/imaging_worklist.html` / `imaging_report.html`, `emr/chart.html`, portal
  `base.html` / `home.html`, `base.html` (breach link), `modules.py`, `__init__.py` (blueprints, CSRF exempt `icub.feed`),
  `db.py`, `schema.sql` (23 tables → 523), `merge.py`, `i18n.py`, `ar.json` (≈ 470 entries), API (43 rows), docs.
- **Errors:** `tr()` takes keyword arguments only; messages joined with `+` / "(s)" split into whole messages;
  `rad_doses.patient_id` missing from `merge.MOVE` (merge test) – added; `admit_for_test` returns the admission row
  (test used it as an id) – fixed; `test_every_route_needs_sign_in` now expects 401 JSON for `icub.feed`; the old
  radiology test now records the safety screening before *Start*.
- **Review fixes (advisor):** header badges for PHQ-9 self-harm answers (sending doctor) and open breaches (privacy
  officer); RT last fraction allowed for rounding (40 Gy / 15) and gives exactly the rest; radiology modality from the
  sub-category / whole words ("tract" isn't CT), machine must match the exam, re-screening with a reason before the
  start, "no eGFR available" needs approval, a changed finding needs a new call, approvals need `rad_authorise:level1`;
  RT plan approval needs a doctor login; survival uses `onc_episodes.diagnosed_on`, deaths from mortuary / episode,
  censoring at the last contact; PDPL: people affected are told under the same harm test as SDAIA (IR art. 24, Law art.
  20(2)) – medium risk too; SDAIA contents include whether people were told; bad dates fall back; PRO needs a portal
  account; cashier shift print masks restricted names.
- **Tests:** 12 new tests pass; changed modules + app-wide checks: 117 passed (17 min). **Full suite: 452 passed (1 h 9 min).**
- **Behaviour change for staff:** a Radiology exam can't start until its safety screening is saved; CT / fluoroscopy /
  nuclear medicine need the dose before completion.
- **Not committed.** Grant by hand: `privacy_breaches`, `hh_audits`, `accreditation`, `patient_experience`; set
  `HMS_ICU_DEVICE_KEYS` before connecting monitors; import the hospital's CBAHI standards CSV.

## 95 · Session Handover — 2026-12-23 (Claude Code): attendance, ICU 2, dialysis follow-ups, kiosk, finance, staff mobile

- **Session:** Claude Code, branch `main`, last commit `749d260` (this work uncommitted).
- **Asked:** after the full suite, build (1) attendance and rosters to the Saudi Labour Law linked to nursing assignment,
  holidays and payroll, (2) ICU infusions + CCU / PICU, (3) dialysis monthly labs + peritoneal dialysis, (4) kiosk,
  (5) end-of-service provision + budget vs actual, (6) staff mobile pages. No commit or full suite requested yet.
- **Changed:** new `hms/hr_attendance.py` (`hratt`), `icu_infusions.py` (`icuinf`), `dialysis_ext.py` (`dialx`,
  `portalpd`), `kiosk.py` (`kiosk`), `gl_extras.py` (`glx`), `mobile.py` (`m`); templates `hr/` (6), `icu/infusions.html`,
  `dialysis/` (labs, pd, pd_alerts), `portal/pd.html`, `kiosk/` (base, start, home, token), `finance/` (eos, budgets),
  `mobile/` (6); edits to `hr_payroll.compute_slip` (approved overtime and absences from attendance), `nursing_shift`
  (assignment follows the roster and leave), `hr.py` (religion), `icu.py` (unit, PICU age bands, PALS hypotension, CCU
  rhythm / chest pain), `gl_post.py` (source `eos_provision`; a settlement award after a provision run is taken from 2600),
  `mar.record` (`next=/m/…`), `modules.py`, `__init__.py`, `i18n.py`, `ar.json`, `db.py`, `schema.sql` (10 tables → 533),
  `style.css`, `base.html` / portal `base.html` links, API (34 rows).
- **Errors fixed:** `make_user` full names are `username.title()`; a Row has no `.get` (dashboard); patients' ID numbers
  are in `patient_documents`, not `patients`; journals use `entry_date`, accounts `type`; finance templates live in
  `templates/finance/`; mobile dose times need seconds (`%H:%M:%S`) or the MAR says "Unknown dose time".
- **Rules:** kiosk mode confines the browser to kiosk pages until the starting user's password; two identifiers (MRN or
  ID + date of birth), 5 tries → 2-minute pause, check-in 60 min before to 30 min after through `read_form` /
  `create_encounter`; PD cloudy bag = presumed peritonitis (ISPD) → alert closed with the action; KDIGO targets Hb 10–11.5,
  albumin ≥ 35, phosphate 1.13–1.78, PTH 130–585, Kt/V ≥ 1.2; EOS provision art. 84, second approver.
- **Tests:** 12 new; module tests + app-wide checks 122 passed (18 min). Full suite not run for this batch.
- **Next:** the user decides on the full suite / commit; the EMR documentation upgrade and the Siratech priorities
  (`research/siratech_review.md`) wait for the user's go-ahead. New menus granted once on upgrade (`upgrade_steps`): Rosters & Attendance (HR editors, nurse managers, leave approvers),
  Self Check-in Kiosk (whoever creates encounters).
- **Review fixes (user's list, same session):** `icu.end` / `nicu.end` read `admissions.bed_id`, which doesn't exist –
  a transfer to another hospital could fail before the ambulance request; now the bed comes from `ipd.ADM_SQL` (the
  main bed stay). `nphies.build_for_preauth` selected `ot_request_procedures.service_name` – the column is `name`.
  `einvoice.fatoora_submit` called `abort` without importing it. Tests `test_icu_nicu_transfer_out_creates_transport_request`,
  `test_nphies_surgical_preauth_bundle_and_missing_einvoice_404`; ICU / NICU / NPHIES / e-invoice / ambulance tests 23 passed.
- **Upgrade grant:** new table `upgrade_steps`; step `grant_hr_attendance_kiosk` (test `test_upgrade_grants_attendance_and_kiosk_once`).
- **vision.md:** eleven out-of-date module lines raised; overall ≈ 86 % (sections 90 / 87 / 86 / 87 / 83 %). 467 tests.

## 96 · Session Handover — 2026-12-23 (Claude Code): vision rewritten for a multi-facility group

- **Session:** Claude Code, new branch `docs/enterprise-vision` (from `main` at `749d260`); the uncommitted work of section 95 is
  still in the working tree. Nothing committed. Documents only – no code changed, no tests run.
- **Asked:** improve the vision for a large multi-site hospital group (Epic / Oracle Health breadth, Saudi-aligned), then
  "Rewrite the vision".
- **Changed:** `vision.md` – direction (one shared system, many facilities; assumes one hospital group), enterprise foundation
  (organisation structure, data ownership, patient index, access per facility, shared services, group finance), enterprise
  capabilities, proposed service targets, roadmap E0–E6 with exit criteria, Saudi questions to confirm. The 36 modules keep their
  Screens / Flows / Saudi Alignment; status lines were cleaned (built items no longer listed as gaps) and each has a
  *Multi-facility target*. Progress now has four measures; multi-site ready = 0 of 36.
- **Findings:** no facility column in the 534 tables; MRN, encounter, clinic, ward and store names unique system-wide;
  `nphies_settings`, `einvoice_settings`, `bb_settings` are single-row; `user_privileges` has no site.
- **Then ("Update both"):** `ARCHITECTURE.md` (§14.3 rewritten as the multi-facility target; direction note, §2, §11a, §15) and phase
  57d in `IMPLEMENTATION_PLAN.md` (deferred → decided, not started; constructs recounted; parts 57d-1 … 57d-6). Status lines in
  `DATABASE.md` and `CLAUDE.md` follow. This supersedes the 57d deferral recorded in earlier sections.
- **Then (57d-1 rules):** 25 numbered rules for the database adapter in `IMPLEMENTATION_PLAN.md` → *Phase 57d-1*. 57d-1a (rules 1–15)
  needs no server and no dependency and can be built now; 57d-1b (16–25) needs `psycopg` and a PostgreSQL test server. Read
  findings F1–F7 there first.
- **Found, not fixed:** `critical.py` (raise) and `rad_safety.after_authorise` read `lastrowid` after `INSERT OR IGNORE`; when the alert
  already exists the audit row can name another record. Rule 9 corrects it.
- **Next:** 57d-1a when the user asks. Open: hosting, the test server, the module freeze; rules for stage E2 are not written yet.
- **Full suite (23 Dec, sections 95 + 96):** 466 passed, 1 failed in 1 h 26 min.
  `test_backup_db_copy_is_complete_and_restorable`: Windows refused the rename of the finished backup folder (`PermissionError`,
  WinError 5; most likely a virus scanner or indexer holding a new file). A real nightly backup could fail the same way.
- **Fixed:** `db.move_into_place` retries a refused rename for up to 5 seconds; used by `db.backup`, `dr.py` (bundles, manifest,
  pull, restore) and `offsite.py`. New test `test_backup_waits_for_a_file_windows_holds_for_a_moment` (468 tests). After the fix the
  14 backup / recovery / worker tests and the app-wide checks were run, not the full suite again.

---

## 97 · Database adapter on SQLite (57d-1a) – 23 Dec 2026 (Claude Code)

- **Branch:** `feat/57d-1a-database-adapter`, merged into `main` on the user's request. Sections 95 / 96 were merged before it.
- **Built (rules 1–15 in `IMPLEMENTATION_PLAN.md` → *Phase 57d-1*):** `hms/dbapi.py` is the only file that imports `sqlite3`: `connect`,
  `open_file`, `begin_write`, `savepoint`, `columns`, `table_exists`, `integrity_problem`, neutral errors, `check_engine`
  (`HMS_DATABASE_URL` must stay empty for now) and `to_postgres`. `pytest --sql-report` (`tests/conftest.py`, `tests/sql_report.py`).
- **Fixed:** the audit row of a second "raise" for an existing critical alert named another record (`critical.py`, `rad_safety.py`);
  refused HL7 / eligibility writes are undone on their own.
- **Two planned rules were wrong and corrected:** 7 (no savepoint around the view audit) and 11 (`IS NOT ?` → `IS DISTINCT FROM ?`).
- **Tests:** 15 new `test_dbapi_*` (483 in all). Full suite 482 passed, 1 failed in 1 h 12 min:
  `test_kiosk_two_identifiers_…` built "in 3 hours" with today's date, so it fails after 21:00. Test fixed and passed alone; no
  application code changed after the full run. Speed unchanged (58.4 s → 58.0 s on a fixed set).
- **Next:** 57d-1b needs a PostgreSQL test server and `psycopg` (user / IT). Work that needs neither: rewriting the 422 statements of the
  SQL report (57d-3) so that they run on both engines. Rules for stage E2 are not written yet.

---

## 98 · Date calculations for PostgreSQL (57d-3a) – 23 Dec 2026 (Claude Code)

- **Asked:** start rewriting the 422 statements, beginning with date calculations; commit, push, merge into `main` and delete the branch
  once the full suite is complete. Branch `feat/57d-3a-date-calculations` from `818a969`.
- **Decision:** the translator learned the date forms instead of rewriting each statement; rules 1–6 in `IMPLEMENTATION_PLAN.md` →
  *Phase 57d-3*. Only `rehab.py` (one end-time check) changed in the application.
- **Changed:** `hms/dbapi.py` (`_DATES`, `_SHIFT`, `dates()`, `trunc` for casts of a calculation), `tests/sql_report.py` (stand-in functions,
  `DATE_CASES`, `run_translated`), `tests/conftest.py` (`--sql-translated`).
- **Gap closed:** 57d-1a let `CAST(… AS INTEGER)` through; PostgreSQL would have rounded alert ages where SQLite cuts them.
- **Tests:** 2 new (485 in all). The full suite passed on the **translated** SQL (485 passed, 1 h 12 min). In normal mode only the adapter,
  rehabilitation and app-wide checks were run (80 passed).
- **Not proven:** nothing has run on PostgreSQL. `now_local`, `today_local`, `day_of`, `time_of`, `time_shift` and `julian_day` must
  still be written there (57d-2) and pass `DATE_CASES`.
- **Next:** 209 statements left, `LIKE` first (122). 57d-1b still needs a PostgreSQL test server and `psycopg` (user / IT).

## 99 · Text searches for PostgreSQL (57d-3b) – 24 Dec 2026 (Claude Code)

- **Asked:** start on the 122 text searches; commit, push, merge into `main` and delete the branch once the suite is complete. Branch
  `feat/57d-3b-text-searches` from `a29d31c`.
- **Decision:** the translator learned the search forms (`LIKE` → `ILIKE … ESCAPE ''`); rules 7–11 in `IMPLEMENTATION_PLAN.md` →
  *Phase 57d-3*. No application SQL changed.
- **Changed:** `hms/dbapi.py` (`LIKE` in `to_postgres`), `tests/sql_report.py` (`ilike` stand-in, fails on a number), `tests/test_app.py`.
- **Tests:** 2 new (487 in all). Full suite on the **translated** SQL: 486 passed, 1 failed (1 h 11 min). In normal mode only the adapter,
  search and app-wide checks were run (81 passed).
- **The failure:** `test_icu_apache_sofa_and_summary` ran at 00:04 and recorded an observation 30 minutes earlier, so on the previous
  day; the SOFA form of today rightly left it out. The test now uses the current time. Reproduced, corrected, and the ICU and adapter
  tests re-run in both modes (25 passed each). The full suite was not repeated: only this test and documents changed after it.
- **Not proven:** nothing has run on PostgreSQL. Its locale decides É / é and the sort order, and searches need trigram indexes (57d-2).
- **Next:** 87 statements left: `COLLATE` 38, `group_concat` 17, sum of a comparison 13, `round` 11, `max` / `min` 5, `IS` 2, numbered
  placeholder 1. 57d-1b still needs a PostgreSQL test server and `psycopg` (user / IT).

## 100 · Matching without regard to capitals for PostgreSQL (57d-3c) – 24 Dec 2026 (Claude Code)

- **Asked:** start on the 38 `COLLATE` statements; commit, push, merge into `main` and delete the branch. Branch
  `feat/57d-3c-collate` from `3961522`.
- **Changed:** `hms/dbapi.py` translates `column = ? COLLATE NOCASE` to `lower(column) = lower(?)` and refuses any other `COLLATE`. Two
  application statements were rewritten: the drug class list (`hms/allergies.py`) and a `COLLATE` without effect (`hms/microbiology.py`).
  `lower` stand-in in `tests/sql_report.py`. Rules 12–15 in `IMPLEMENTATION_PLAN.md` → *Phase 57d-3*.
- **Risk found for 57d-2 (rule 14):** 32 columns are declared `COLLATE NOCASE` and about 190 statements rely on it silently; plain `text`
  columns on PostgreSQL would accept duplicates in other capitals. Proposal `citext`, to be proven on the test server.
- **Tests:** 4 new (491 in all). Full suite on the **translated** SQL: 489 passed, 1 failed (1 h 12 min). In normal mode only the affected
  and app-wide tests were run (91 passed).
- **The failure:** `test_login_lockout_after_repeated_failures` expected "Try again in 15 minutes". When the locked sign-in falls in the
  same second as the last failure, the day arithmetic gives 15.0000004 for a third of all times, shown as 16. An older display error (the
  lock itself was right); corrected with `auth.whole_minutes` and a test. Sign-in and adapter tests re-run in both modes; the full suite was
  not repeated.
- **Not proven:** nothing has run on PostgreSQL.
- **Next:** 49 statements left: `group_concat` 17, sum of a comparison 13, `round` 11, `max` / `min` 5, `IS` 2, numbered placeholder 1.
  57d-1b still needs a PostgreSQL test server and `psycopg` (user / IT).

## 101 · The last 49 statements for PostgreSQL (57d-3d) – 24 Dec 2026 (Claude Code)

- **Asked:** start on the last 49 statements. Branch `feat/57d-3d-last-statements` from `0948fd9`.
- **Changed:** `hms/dbapi.py` translates `GROUP_CONCAT`, `SUM(condition)`, two-value `MAX` / `MIN` and `ROUND(x, n)`, and refuses `HAVING` with an
  alias and a subquery without a name. Rewritten by hand: `billing.py`, `cashier.py`, `clinpharm.py`, `cssd/process.py`, `doctors.py` (and its
  list template), `lab.py`, `merge.py`, `pharmacy.py`, `recycle.py`, `retention.py`, `vitals_master.py`. Stand-ins in `tests/sql_report.py`.
  Rules 16–21 in `IMPLEMENTATION_PLAN.md` → *Phase 57d-3*.
- **Rounding (rule 19):** PostgreSQL's `round(x::numeric, 2)` gives 3627.23 for 3627.225, the HIS gives 3627.22. `round_to` (57d-2) must round the
  exact stored value; that rule matched SQLite in about 1.1 million comparisons.
- **Error made and corrected:** the duplicate-ID search in `merge.py` was first rewritten with `COUNT(*)`; it must count different patients
  (`COUNT(DISTINCT d.patient_id)`). Covered by a test.
- **Tests:** 3 new (494 in all). Full suite on the **translated** SQL: 494 passed (1 h 12 min). Normal mode: only the affected and app-wide tests
  (150 passed). SQL report: 0 statements the adapter refuses, 824 for 57d-2.
- **Not proven:** nothing has run on PostgreSQL.
- **Next:** 57d-3 is not finished: loose `GROUP BY`, NULL order and numbers used as conditions are invisible to the adapter (listed in the
  plan) and can be started without a server. 57d-1b still needs a PostgreSQL test server and `psycopg` (user / IT).

## 102 · PostgreSQL test server, and the list of what it refuses – 24 Dec 2026 (Claude Code)

- **Asked:** full suite in normal mode, list the queries PostgreSQL would refuse, install PostgreSQL. No application code changed.
- **Tests:** full suite in **normal mode** 494 passed (1 h 14 min). This closes the gap left by 57d-3b / c / d.
- **Test server:** PostgreSQL 19.0 (EnterpriseDB installer, signature checked) in `D:\PostgreSQL\19`, service `postgresql-x64-19`, port 5432,
  `listen_addresses = localhost`. Database `hms_test`, role `hms_test_user` (no administrator rights), password only in the user's `pgpass.conf`
  (connect without giving one). `citext` 1.8 is installed in `hms_test`. Made-up data only. `psycopg` 3.3.11 is in `.venv`, not yet in
  `requirements.txt` (57d-1b, rule 16). `HMS_DATABASE_URL` stays empty.
- **List:** 30 statements refused, 122 with another order of blank values: `IMPLEMENTATION_PLAN.md` → end of *Phase 57d-3*. Method: all recorded
  statements plus those written in the code were prepared on the server against empty tables. Setup details, scripts and both lists (CSV) are in
  `postgresql-test/` (see its `README.md`); the check should become a `pytest` option when the fixes are built.
- **Not proven:** no screen has run on PostgreSQL; only reading and type checks.
- **Next:** fix the 30, add the NULL order to the adapter, then 57d-2 / 57d-1b.

## 103 · The statements PostgreSQL refused, corrected (57d-3e) – 24 Dec 2026 (Claude Code)

- **Asked:** fix the 30 statements and keep today's order for blank values, on a branch; then commit, push, merge and delete the branch.
- **Changed:** `hms/dbapi.py` (adds the `NULLS` order, casts a lone `? IS NULL`); grouping, sorting or one value type in 15 modules, no change of
  layout. Rules 22–26 and the small visible differences: `IMPLEMENTATION_PLAN.md` → *57d-3e*.
- **New:** `tests/pg_check.py`; `pytest --sql-report` asks the PostgreSQL test server when `HMS_TEST_DATABASE_URL` is set. Three new tests (497).
- **Tests:** full suite on the translated SQL 497 passed; affected and app-wide tests in normal mode 167 passed (not the full suite in normal
  mode since these changes). The server refuses 0 of the translated statements.
- **Errors met:** the new test first lacked its own visit and `purpose_id` (test data only).
- **Not proven:** no screen has run on PostgreSQL; run-time value types and speed are open (57d-1b, 57d-4).
- **Not in this commit:** `scripts/copy_to_c.py` (hourly copy of the project to `C:\My HIS`, Windows task *My HIS copy to C*) and the PostgreSQL installer.
- **Next:** 57d-2, then 57d-1b.

## 104 · PostgreSQL schema, functions and upgrades (57d-2) – 24 Dec 2026 (Claude Code)

- **Asked:** "Start 57d-2". Branch `feat/57d-2-postgres-schema`, merged into `main`. SQLite's `migrate()` and the running HIS are unchanged.
- **New:** `hms/pg/` (`schema.json` generated; `functions.sql`, `triggers.sql`, `upgrade()`), `scripts/make_pg_schema.py`, six tests `test_pg_*`,
  `postgresql-test/scripts/test_database.*`. `tests/pg_check.py` now uses the real tables.
- **Decided:** database locale `C.UTF-8` (built in, PostgreSQL 17+): sorts as SQLite; the clock comes from the setting `hms.time_zone`; dates stay text,
  amounts `double precision`; case-blind names `citext`.
- **Errors met:** dropping a schema of 536 tables at once needs more locks than the server has → tests drop in small steps; creating takes 10,413 locks →
  `upgrade()` checks first. SQLite accepts `JOIN` without `ON`, PostgreSQL doesn't (upgrade code only; 57d-1b).
- **Tests:** PostgreSQL, adapter, recovery and app-wide tests in normal mode 101 passed; PostgreSQL + adapter tests again on port 5433, 34 passed; the full suite (503) was not run, because no code the running
  HIS uses has changed.
- **Test server (evening):** the user could not enter the `postgres` password, so the tests use a second server on port **5433** with the locale
  `C.UTF-8` (`postgresql-test/scripts/local_server.py start | stop | status`, data in `.pytest_cache/pg`; start it after a PC restart). `hms_test` on
  5432 keeps English_India. On the right locale one more test ran in full and failed: two `pg_check.Server` objects shared a schema name → each has its own.
- **Next:** 57d-1b.

## 105 · The HIS runs on PostgreSQL (57d-1b) – 24 Dec 2026 (Claude Code)

- **Asked:** "Commit and merge into main, then start 57d-1b". 57d-2 merged (`6ca1773`); 57d-1b merged into `main` too.
  Production stays on SQLite; a PostgreSQL address is accepted only for a database whose name ends in `_test`.
- **New:** `hms/pg/connection.py`, `requirements-postgres.txt`, `tests/pg_suite.py` (`pytest --postgres`, `--unsorted-reversed`), eight tests
  `test_pg_connection_*`. **Changed:** `dbapi.py` (engine choice, `Savepoints`, `table_names`, `index_names`), `db.migrate()` split by engine,
  `fields.ensure_schema`, `security.drop_triggers` / `ensure_chain`, `create_app`; 17 grants now say `CROSS JOIN`.
- **Errors met:** the first suite run had 10 failures on PostgreSQL – 9 from SQLite wording in the tests (`last_insert_rowid()`, UTC time, dropped
  tables), 1 from a test that took the first bed of an unsorted list. The first skip rule was too wide (audit, e-invoice, HL7 tests): narrowed.
- **Decided:** see the *Built 24 Dec 2026* list under *Phase 57d-1* (values without type, failed commit raises, error texts without patient data, clock).
- **Tests:** PostgreSQL 420 passed, 90 skipped; the same with unsorted answers reversed; full SQLite suite in normal mode 510 of 510 (1:12:32).
- **Not proven:** many users at once and speed (57d-4), copying real data (57d-5), backup (57d-6); screens no test opens.
- **Next:** 57d-4.
- **25 Dec:** rules for 57d-4 written (no code changed). Defect found and reproduced: after `MRN…99999` every new patient gets the same number, so
  registration stops (rule 11). NPHIES and ZATCA are called while a save is open (rule 7).

## 106 · Every number configurable (number series) – 25 Dec 2026 (Claude Code)

- **Asked:** "MRNO, IP Number and other details like invoice number (every number should be configurable). Fix them according to existing systems (Saudi Market)".
- **Built** on branch `feat/number-series` (merged into `main`, `4a58fd7`, together with the 57d-4 rules): `hms/numbering.py`, table `number_series` (537 tables), menu Master → Number Series,
  two templates, Arabic texts; about 20 hand-made number functions now call it. Rules and decisions: `IMPLEMENTATION_PLAN.md` → *Number series*.
- **Fixed:** patient numbers repeated after 99,999 in a year; the other series after 999,999.
- **Tests changed:** fixed `MRN2026…` texts became the new eight-digit MRN (they would have failed from 1 January 2027). Ten new tests. Results (25 Dec): full suite on SQLite 520 passed (1:14:37); on PostgreSQL 19 429 passed, 91 skipped (0:18:04).
- **Existing databases** keep their formats; the MRN can be switched on the new page.
- **Next:** 57d-4a.

## 107 · Groundwork for many users saving at once (57d-4a) – 25 Dec 2026 (Claude Code)

- **Asked:** "Yes, start 57d-4a on a new branch". Branch `feat/57d-4a-groundwork`, merged into `main` and deleted (user, 25 Dec). Built notes and decisions: `IMPLEMENTATION_PLAN.md` → *Phase 57d-4*.
- **Changed for today's system (SQLite) too:** NPHIES and ZATCA are called with no save open (`nphies.send_message`, `resend`, `refuse_unanswered`,
  `einvoice.fatoora_submit`, `contracts.check_policy`); a busy database gives a clear 503 page (`errors.py`).
- **PostgreSQL only:** the gate (alone or shared), audit rows written by `commit()`, `hms/pg/pool.py`. No view is marked `parallel_save`, so saves still run one at a time.
- **Tests:** 13 new (`test_57d4a_*`, `test_pg_57d4a_*`), 533 in all; `tests/pg_suite.py` now uses the application's own pool. Full suites, 25 Dec: SQLite 532 of 533 passed (1:16:40);
  PostgreSQL 434 passed, 96 skipped, 1 failed, 2 errors (19:23). All were faults of the new tests, corrected and re-run (57 passed on SQLite
  with the connection tests, 25 passed / 8 skipped on PostgreSQL); application code unchanged since the full runs, which were not repeated:
  - `test_pg_57d4a_audit_chain_under_load`: `test_pg_tables_refuse_bad_data` leaves an audit row without a hash in the shared test tables → the
    test empties `audit_log` first.
  - `test_57d4a_busy_is_explained`: a pooled connection keeps the `lock_timeout` it was opened with (10 s) although the test sets 1 s, and the
    failed test kept its lock, so the next two tests met `Busy` → the pool is emptied before and after, the holder closed in `finally`.
- **Errors met:** only in test data (a pre-authorisation without a coded order fails the CHI check before it is sent).
- **Open:** nothing (the unreachable NPHIES is fixed, section 108).
- **Next:** 57d-4b.

## 108 · NPHIES: only a decision changes a record – 25 Dec 2026 (Claude Code)

- **Asked:** "Do 1 to 6 automatically" (NPHIES fix → 57d-4b → 57d-4c → 57d-5 → 57d-6 → multiple facilities). This is step 1, branch `fix/nphies-not-sent`.
- **Found while fixing:** besides the known *Rejected* / *Denied* when not reached, an empty answer, a gateway's HTML page or a poll without news **approved** the
  pre-authorisation, and a payment message without figures settled the claim in full. Only reachable once NPHIES is live (today: simulator).
- **Changed:** `hms/nphies.py` (`fate_of`, `DECISIONS`, `FATES`, `_never_connected`, `_need_decision`, `resend`), `hms/nphies_fhir.py` (an OperationOutcome that only
  informs is no error), `insurance/nphies_view.html`, `ar.json` (8 texts). Rules: `IMPLEMENTATION_PLAN.md` → *Phase 57d-4* → *NPHIES: only a decision …*.
- **Tests:** 5 new through the real HTTP transport (`nph_http`), 538 in all.
- **Next:** 57d-4b.

## 109 · Many users saving at once, speed, copying the data (57d-4b, 57d-4c, 57d-5) – 25 Dec 2026 (Claude Code)

- **Asked:** "Do 1 to 6 automatically"; the user agreed that each part is committed, pushed and merged once its tests pass. These are steps 2 to 4.
- **57d-4b:** `hms/holds.py` (`@saves_for`: the patient, and the stock taken, are held before anything is read), 40 marked screens, `dbapi.must_hold`, `_in_order` for number series,
  unique receipt numbers, stock never below zero. **57d-4c:** day indexes (`scripts/make_pg_schema.py` `DAYS`), faster `day_of`, no JIT / helper processes,
  `postgresql-test/scripts/speed.py`. **57d-5:** `hms/pg/data.py`, command `pg-copy [--check]`. Rules, decisions and figures: `IMPLEMENTATION_PLAN.md` → *Phase 57d-4* and *57d-5*.
- **Defect of today's system, corrected:** 11 columns missing in databases made before 21 December (dose recording, HR file, rehabilitation referral failed). They are added at the next start
  (`db.EXTRA_COLUMNS`, `_rebuild_for(rehab_lines)`); `db.missing_columns` logs such a gap at every start.
- **What failed on the way:** the first full SQLite run was started twice and stopped, because tests, measurements and builds share 4 cores – run one full suite on the newest commit and measure
  on a quiet PC. Three 57d-4a tests hold nothing on purpose and now switch the lock check off.
- **For a new parallel screen:** `@saves_for("visit" | "bill" | …)` directly under the route, add it to `PARALLEL`, and a `race(...)` test that fails with `locks=False`.
- **Results:** see section 110 (one run for sections 109 and 110).
- **Next:** 57d-6.

## 110 · Backup and recovery on PostgreSQL (57d-6) – 25 Dec 2026 (Claude Code)

- **Asked:** step 5 of "Do 1 to 6 automatically". Rules, decisions and figures: `IMPLEMENTATION_PLAN.md` → *Phase 57d-6*; for the hospital: `README.md` → *Moving to PostgreSQL*.
- **Built:** `hms/pg/data.py` `export` (called by `db.copy_database`), `HMS_POSTGRES_LIVE`, two servers in one address (`connection.settings`, `pool.take`), `postgresql-test/scripts/standby_drill.py`.
  The backup and recovery-bundle tests now also run under `--postgres`.
- **What failed on the way:** `test_parallel_check_in` failed once in a full PostgreSQL run: a reused connection still had the 1-second limit of `test_57d4a_busy_is_explained`; `race` now starts with an
  empty pool. The drill's first run was cut off by a time limit that was too short for a busy PC; don't stand in `.pytest_cache/drill` in a shell (Windows can't delete it then).
- **Results:** full suites on the commit of 57d-6 (25 Dec): SQLite 547 passed, 11 skipped, 1 failed (1:33:38, other work beside it); PostgreSQL 460 passed, 99 skipped (24:21). The failure was
  `test_pg_connection_no_backup_yet`, which still expected backups from PostgreSQL to be refused; replaced by `test_pg_backup_never_copies_the_old_sqlite_file` and re-run with the backup tests (3 passed). No application code
  changed after the full runs.
- **Open:** the live servers (hosting decision of the user).
- **Next:** multiple facilities: rules, then build.

## 111 · Several facilities in one system (E2) – 25 Dec 2026 (Claude Code)

- **Asked:** step 6 of "Do 1 to 6 automatically". Rules, what was tested first, decisions and what is left out: `IMPLEMENTATION_PLAN.md` → *Stage E2*. For the hospital: `README.md`, *Several hospitals in one system*.
- **Built:** ownership map and row protection (`hms/facility_map.py`, `hms/pg/`), working facility and privileges per facility, Facilities page (`hms/sites.py`), one patient's records of all
  facilities (`hms/groupchart.py`), linked identifiers, group-wide safety checks, numbers / seller / invoice counter / blood bank number / downtime sheet per facility, public pages, backup and restore of a group.
- **Off** unless PostgreSQL and `HMS_MULTI_FACILITY=yes`; with one facility nothing changes.
- **What failed on the way (keep in mind):**
  - The row filter switches function indexes off → `dbapi.with_day_ranges` adds a plain text range; indexes `ix_<table>_when` start with the facility.
  - A save begun inside `sites.everywhere` and undone later also undid the *end* of the wide view: the connection stayed open to other facilities. `rollback` now always sets it again.
  - A backup of two facilities broke on `UNIQUE` / `id = 1` rules of the SQLite file → `dbapi.keys_per_facility`.
  - The worker shares one connection with the downtime sheet: without `sites.one_facility` the sheet mixed the sites.
  - The error page itself failed after a refused statement on PostgreSQL (`errors.server_error` now rolls back first).
- **Tests:** 12 new (`test_facilities_*`, `test_every_table_has_an_owner`, `test_day_ranges_…`, `test_pg_facility_filter`, `test_linked_identifiers`), 571 in all. Most need `--postgres`.
- **Results:** full suites on commit `e97b117`: SQLite 532 passed, 39 skipped (1:23:16); PostgreSQL 466 passed, 100 skipped, 4 failed, 1 error (0:32:17). None was a fault of the HIS: one failure and the error came from another suite using the same test database at the same moment (both pass alone); two tests opened a second connection without a facility, which sees no rows (`second_connection` now names one, and `other_user_saves` checks that its row was really changed); `test_57d4c_day_lists_use_their_index` expected the `_day` indexes that E2-1 replaced by `_when` (it now checks that the day narrows the index behind the facility filter). Corrected in `3301a09`: 18 passed on PostgreSQL, 9 on SQLite. Only tests and documents changed after the full runs, so they were not repeated. Lesson: never run two suites on one test database.
- **Open:** single sign-on; ZATCA (invoicing units) and CHI (provider identity) before a second facility is used; mixed setup pages (E5); files of other facilities' results.
- **Speed with two facilities:** usual times as with one; the slowest 1 % of pages at 50–100 busy users take 3–7 s on this PC (figures: `IMPLEMENTATION_PLAN.md`, *Stage E2*). Measure again on the hosting before a second site.
- **Next:** E3, when hosting and the first two sites are decided.
- **Merged into `main` on 26 Dec** (57d-4b … 57d-6, then E2). After combining them the affected and app-wide tests ran again: SQLite 112 passed, 29 skipped; PostgreSQL 75 passed, 66 skipped. The full suites were not repeated:
  combining changed only this file.
- **Test server:** `local_server.py start` run from a worktree made a second server and replaced the saved password of the first; it now refuses while port 5433 is in use. The server was made new (made-up data only).

## 112 · MRN from 00000001, and a letter after the last number – 26 Dec 2026 (Claude Code)

- **Asked (user):** "Set MRNO series as 00000001 (starting). After 99999999 then A00000001".
- **Built** on branch `feat/mrn-letter-series`: `number_series.overflow` (Longer / Letter; schema, `EXTRA_COLUMNS`, `hms/pg/schema.json`), `numbering.parts` / `text` / `_free`, a choice on
  the setup page for every series, Arabic. `next_value` stays a plain count: 100000000 is written A00000001; after Z99999999 comes AA00000001.
- **Set on the user's HIS** (`instance/hms.sqlite`, audited): next MRN 00000001; the five patients keep MRN202600001 … 5. A **new** database still starts at 10000001 and needs the same setting
  on Master → Number Series.
- **Tests:** `test_numbers_go_on_with_a_letter`, 572 in all; numbers and app-wide checks: SQLite 96 passed, 4 skipped; PostgreSQL numbers 16 passed, 2 skipped. No full suite.
- **Know:** Excel drops leading zeros when it opens a CSV export directly.

## 113 · Masters common, per location or for several locations: SM-1 – 26 Dec 2026 (Claude Code)

- **Asked (user):** "All master should be able to create as common or for each location (All selection and site wise selection). If site wise master is there it will be applicable. Multy site selection
  also possible (For 1 to 3 location one specification 4 to 6 another)", then "Yes, start building part 1". Rules and decisions: `IMPLEMENTATION_PLAN.md` → *Stage SM*.
- **Built** on branch `feat/site-masters` (worktree `.pytest_cache/wt`, because the user's HIS runs from the main folder): `hms/site_masters.py`, 4 tables, `based_on_id` on price lists and contracts;
  services, doctor's fees, price lists, payer contracts; every place that read a service's price directly now asks `master_price`.
- **Off** with one facility: no screen changes. **Corrected for everyone:** copying a price list left out consultation fees, bed charges and package details.
- **Tests:** 9 new, 581 in all (`test_masters_*` need `--postgres`: seven facilities, three prices for one service). With the location condition switched off three of them fail.
- **Results of the full suites (26 Dec):** PostgreSQL 481 passed, 100 skipped (0:29:29). SQLite 536 passed, 44 skipped, 1 failed (1:24:09): `test_offsite_copies_to_nas_folder_and_s3_with_retry`, Windows had
  no free network port for a moment (WinError 10048, recorded in the test's `dr_copies`); not touched by this work, passed 4 of 4 times alone.
- **The user's HIS** still runs the version before this one: the main folder was left as it was, because new templates under a running HIS break pages. Update the folder (`git pull`), copy the
  database, then restart.
- **Next:** SM-2 (templates, consents, order sets, dropdown lists, departments), SM-3 (medicines, laboratory and the rest), SM-4 (mixed pages, new-hospital copy).

## 114 · Masters per location: SM-2 – 26 Dec 2026 (Claude Code)

- **Asked (user):** "Yes, update my HIS now, then start part 2". **The user's HIS** was updated to `042d86a` first (backup `D:\HIS-before-update-2`; database check clean, 543 → 547 tables, no row lost).
- **Built** on branch `feat/site-masters-2` (worktree `.pytest_cache/wt`): versions of note templates, scored assessments and order sets; consent texts, dose times and usual doses per location; dropdown
  values, complaints, visit types and departments for chosen locations. Decisions and what was found: `IMPLEMENTATION_PLAN.md` → *SM-2, built 26 Dec 2026*.
- **Tests:** 6 new (`test_masters_*`, `test_other_pickers_ask_for_the_location`); with `site_masters.current` switched off the template and order set tests fail.
- **Next:** SM-3 (medicines, items, vendors, laboratory and the rest), SM-4 (mixed pages, new-hospital copy).

## 115 · Master data and client data separated, `clear-client-data` – 26 Dec 2026 (Claude Code)

- **Asked (user):** "Need to seperate Master datas and Patient Datas (For easy implementation, … with one command implementation team should be able to clear the existing data)".
- **Built:** `hms/data_types.py` (every table in one group, the command), `dbapi.empty_tables` / `put_in_place`. Rules: `IMPLEMENTATION_PLAN.md` → *Data types and the clear command*; for the team: `README.md` → *New client*.
- **What failed on the way:** Python's `Connection.backup` waits for ever while another program is saving → the command first takes the write lock (5 s) and gives up after 30 s with nothing changed.
- **Tests:** 6 new, 593 in all, only on made-up databases. **It was never run on the user's HIS.**
- **Results of the full suites (26 Dec, SM-2 and this together):** PostgreSQL 491 passed, 102 skipped (0:30:27). SQLite 562 passed, 28 skipped, 3 failed (1:30:11): three `test_pg_*` checks were
  out of date (33 columns without regard to capitals since SM-1; a number is taken inside the application context since E2-4; the new database notes its own upgrade step). Only the tests were
  corrected; all 27 checks against the server pass. The SQLite suite was not repeated.
- **Lesson:** set `HMS_TEST_DATABASE_URL` for the SQLite suite too, else these checks are skipped (SM-1 missed them).

## 116 · `--keep-admin`, and the user's HIS cleared – 26 Dec 2026 (Claude Code)

- **Asked (user):** "Delete the patients and user details other than admin user", confirmed with the counts shown (5 patients, 2 doctor logins, 4 doctors, trial stock, old audit trail).
- **Built:** `clear-client-data --keep-admin` (the login `admin` keeps its password; refused with `--keep-staff` and `--to-file`), test `test_clear_keeps_only_the_admin_login`, 594 in all.
- **Done on the user's HIS** (`instance/hms.sqlite`) after a trial on a copy: 306 rows cleared, 1,780 kept, database check clean. Backup with its key: `instance/backups/hms-20261226-155148`.
- **PostgreSQL on this PC:** `pg-copy --check` found nothing in the way; the steps were rehearsed on the test server. Never set `HMS_DATABASE_URL` for the whole Windows account: `create_app` in the tests would use it.
