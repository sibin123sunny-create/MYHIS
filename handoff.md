# handoff.md — Session handoff

*Ḥayāh. Covers the whole project, 03 → 14 Dec 2026: plan phases 0–54, rebranded to Ḥayāh.*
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
  - Update the daily log only when asked.
  - Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## 02 · Current state

- `main` is clean and pushed. The last feature commit is phase 57c (HL7 v2 interface hand-off).
- **272 tests pass:** `.venv/Scripts/python -m pytest -q`, about 9–11 minutes, all in `tests/test_app.py`.
- **Run:** `.venv/Scripts/python -m flask --app hms run --port 5001 --debug` (dev database
  `instance/hms.sqlite`).
- **Backup:** `flask --app hms backup-db [--to <folder>] [--keep 14]`. **Standby server:** `dr-bundle` (main, hourly),
  `dr-pull --from <share>` / `dr-status` / `dr-restore --into <folder>` (standby); runbook in `README.md`.
  **Worker:** `flask --app hms worker` (hourly bundle + NAS / SAN / S3 copies, downtime sheet).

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
| **15 Dec** | **57a** Disaster recovery (`dr.py`): recovery bundles (code, database, uploads, key, SHA-256 manifest) on the main server; the standby pulls and verifies them (hashes, no planted files, integrity, audit chain with the bundled key, pinned key, chain continuity, suspect on sharp falls), keeps generations, restores the newest good one into a runnable folder; restore banner on every page until dismissed; User Management → Backup & Recovery. **57b** Background job worker (`jobs.py`, `flask worker`, Scheduled Jobs page) running the hourly bundle and downtime sheet; off-site copies (`offsite.py`) to NAS / SAN folders and S3-compatible cloud storage (stdlib SigV4, Object Lock, retries, never prunes uncopied bundles). **57c** HL7 v2 hand-off (`hl7.py`): ADT A28 / A31 / A04 / A01 / A02 / A03 / A11 and ORM^O01 into an outbox, sent by the worker over MLLP with ACKs, in order, with retries; User Management → Interfaces (HL7). 57d PostgreSQL: deferred (the DR setup meets the need; inventory kept). **55b-1/2** Arabic for messages and the front office: flash / RuleError / JSON error texts translated when shown (pattern entries with {0}, {1} … read from the code), script texts via `hmsT()`, front-office page bodies (patients, appointments, encounters, billing, dashboard) and their statuses / field labels in Arabic. Arabic digits typed by users are saved and searched as 0-9. **55b-3** ward and front line in Arabic (nursing, MAR, I/O, ER, EWS, pharmacy, indents, verbal orders, downtime); appointment / visit slips and the token screen bilingual. **55b-4a** EMR and diagnostics in Arabic (EMR chart and worklist, notes, order sets, critical results, laboratory, radiology / cardiology). **55b-4b** dental and operation theatre in Arabic (dental chart, perio, dental lab; OT request to charge, tariff). **55b-4c** IVF in Arabic (couples, cycles, embryology, cryo storage, IVF lab, donors, packages, consents). **55b-5a** inpatients in Arabic (ADT, IP chart, IP billing, Bed Master, housekeeping); admission slip and IP bill bilingual. **55b-5b** insurance, Reports & BI, incidents, infection control, KPIs, privacy and retention in Arabic. |

### Modules in the app today

Front Office · **Emergency** · **Quality & Safety** · **Operation Theatre** · ADT · IP Billing · **Insurance & Claims** · Housekeeping · Nursing · EMR · **IVF Management** · Service Management (Laboratory,
Radiology, Cardiology, **IVF Lab**, **Dental Lab**) · Pharmacy · Purchase & Inventory · Master · Personnel · **Reports & BI** ·
User Management. The full menu list is in the `README.md` modules table.

### Not built yet

- **Plan phases 12–13:** integration foundation, then real LIS / PACS interfaces (HL7, DICOM). Only when an
  integration is confirmed.
- **The full plan** is in `IMPLEMENTATION_PLAN.md` → *Future development plan*: pending decisions, planned phases
  49–57, national platforms, follow-ups (Track B), roadmap modules (Track C), recommended order.
- **Saudi readiness still open:** ZATCA stamp and Fatoora connection (49), live CHI sandbox tests for NPHIES (51),
  Arabic for the remaining page bodies and their messages (55b-3 onwards), the hospital's real retention periods (56b rules are off),
  platform / integration engine (57); Yaqeen, SCFHS, Wasfaty, SeHE,
  Sehhaty / SEHA, MOH reporting after agreements.
- **Roadmap gaps:** oncology, maternity / NICU / ICU, mortuary, CSSD, blood bank, finance / GL, HR / payroll, patient
  portal, telemedicine, SMS / WhatsApp reminders.
- **Known follow-ups from built phases:** dental lab charges to Payables and an X-ray viewer; price lists for
  consultation fees and bed charges; undoing a merge on screen; OT op-note print, histopathology orders, packages with
  stay days / several procedures / per room; MFA QR and recovery codes; off-site audit hash; LOINC panels, SNOMED CT,
  AR-DRG; a duplicate-patient list; insurer master with VAT numbers; NEWS2 SpO₂ Scale 2, a paediatric score (PEWS),
  maternity score (MEOWS), re-scoring when a diagnosis is added later; Arabic for the other modules' page bodies and messages
  (55b-3 onwards), dropdown-list values, other prints (lab report, admission slip, estimates), Hijri dates and Arabic
  plural forms; order sets with
  per-line choices (e.g. one of two antibiotics), nursing orders and specialty folders; device-days and device-associated
  infection rates (CLABSI per 1000 line-days), alert organisms from lab results, KPI targets and trends.
- **Access:** these menus are granted by hand; only admin has them today:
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
  templates/ (one folder per area) · static/ (style.css, logo.png, logo-mark.png, common.js, pages.js, api.js, emr_entry.js, emr_flow.js, orders.js, prescribe.js, notes.js, form_designer.js, registration.js, inv_lines.js, lab_scan.js)
tests/test_app.py     every test (the IVF / dental tests and their helpers are at the end)
docs                  CLAUDE.md, README.md, API.md, DATABASE.md, DESIGN.md, ARCHITECTURE.md, AGENTS.md, TESTING.md,
                      IMPLEMENTATION_PLAN.md, handoff.md, Daily Development/Daily Update.md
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
   - **55b next slices** (55b-1 messages / scripts, 55b-2 front office, 55b-3 ward and front line, 55b-4 clinical
     modules (EMR, diagnostics, dental, OT, IVF), 55b-5a inpatients, 55b-5b insurance / reports / quality / privacy are built):
     55b-5c setup screens (master, inventory, users, staff); the lab / imaging report prints are
     still single-language;
     IT pages stay English. Per slice: wrap the module's templates (scratch scripts wrap literal texts; sentences with
     values by hand as `tr("… %(x)s", x=…)`), add the module to `i18n.MESSAGE_MODULES`, show statuses with
     `tr(x.status)` and list the values in `i18n.variable_texts()`, then add Arabic until `i18n-missing` is empty.
     An `<option>` whose text is wrapped needs `value="English"` (the test checks the front-office forms). The
     catalogue is keyed by the English text, so a word with two meanings ("Open" status / button, "Order" noun / verb)
     shares one Arabic entry: reword the English where they clash. **For the hospital to decide:** the Arabic labels of
     the name parts follow the four-part Saudi name (Middle name = اسم الأب, Last name = اسم الجد); if clerks use
     "Last name" as the family name, change the labels, since it affects what is typed and the duplicate check.
     Scratch tools used for the slices (scratchpad, not committed): a wrapper for literal texts and attributes, one for
     literals inside `{{ … }}` results, and a list of leftover text glued to values; check `jinja_env.parse` after
     wrapping, and grep `{{[^}]*{{ tr(` for a wrapped `>` inside an expression, `(==|!=) \(?x or tr\(` for a
     translated comparison value, and `value="{{[^}]*tr(` for a translated posted value.
   - **49** (ZATCA stamp & Fatoora) and live CHI sandbox runs for **51** once ZATCA / CHI onboarding completes.
4. **Starting a phase:**
   1. Read `CLAUDE.md` and the closest existing feature; check the plan entry and write the phase up in full in
      `IMPLEMENTATION_PLAN.md` (replace the *Planned* row).
   2. Build it and its tests (unique helper names; grep first).
   3. Check the pages on the throwaway demo (never `instance/hms.sqlite`).
   4. Update `API.md` (a test requires every route), `DATABASE.md`, `CLAUDE.md`, `README.md`, `IMPLEMENTATION_PLAN.md`,
      this file (02, 06) and the test count in `GEMINI.md`.
   5. Run the full suite, then commit and push (the user asked for a push after each phase).
5. **At the end of the day:** if the user asks, add that day's entries to the daily log, and refresh this file's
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
