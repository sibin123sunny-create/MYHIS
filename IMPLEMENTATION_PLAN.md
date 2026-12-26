# Ḥayāh — Implementation plan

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

Plan for the remaining MVP work, derived from `CLAUDE.md` ("Not built yet"), the gaps recorded in
`ARCHITECTURE.md`, `DATABASE.md` §12 and `API.md`, and the rules in `AGENTS.md`. No new technologies: Flask,
SQLite, Jinja, plain JavaScript, pytest. Phases 0–58c and 59a–59d (plus the front-office outpatient flow) are written up below as built (12–13 wait for a confirmed LIS / PACS
vendor; 49 awaits ZATCA onboarding; 57d PostgreSQL is decided, not started); M1 (Obstetrics / ANC OPD) is built and written up below; **what comes next is in
[Future development plan](#future-development-plan-from-14-dec-2026)** at the end (pending decisions, planned phase
49, live CHI sandbox runs for 51, national platforms, follow-ups, roadmap modules, recommended order; see also
[`vision.md`](vision.md) for the Saudi-aligned enterprise module catalogue).

Every task below is meant to be one change: implemented, tested, documented and (on request) committed on its
own. Each phase lists its prerequisites; phases without a dependency between them may be swapped.

**Definition of done for every task** (from `AGENTS.md`):
- Code follows the existing pattern of the closest feature; no new dependency.
- Schema changes in `schema.sql` / `EXTRA_COLUMNS` / `migrate()` (idempotent, `had_<thing>` guards), with a
  migration test on an old-shape database.
- New menus in `MODULES`, granted to existing users in `migrate()`; routes protected by `@requires`.
- Workflow test through HTTP; both access tests still green (anonymous → login, no privilege → 403).
- UI checked on a throwaway instance (light / dark, 860 px, print where relevant).
- `CLAUDE.md` and the affected document (`DESIGN.md`, `DATABASE.md`, `API.md`, `ARCHITECTURE.md`) updated.
- Full suite passes: `.venv/Scripts/python -m pytest -q`.

---

## Overview

| Phase | Theme | Depends on |
|---|---|---|
| 0 | Operational foundations (backup, indexes, error conventions, admin password) | — |
| 1 | Restructure `ipd.py` into a package | — |
| 2 | Housekeeping (bed cleaning after discharge) | 1 |
| 3 | Transfer requests | 1 |
| 4 | IP nursing shift notes and handover | 1 |
| 5 | Medication administration record (MAR) | 1, 4 (nursing IP screens) |
| 6 | Discharge summary | 1, 5 (medications on discharge) |
| 7 | Lab sample barcode labels | — |
| 8 | Sample rejection statistics | 7 optional |
| 9 | Price lists per payer | 0 |
| 10 | Consignment stock | 0 |
| 11 | UI consistency and strict CSP | Best after 2–6 (fewer moving templates) |
| 12 | Integration foundation (API keys, interface log, outbox, worker) | 0; only when an integration is confirmed |
| 13 | LIS / PACS interfaces | 12 |
| 14 | Intake / output chart | 1, 4 |
| 15 | Verbal orders by nurses, verified by the doctor | 1, 5 |
| 16 | Patient indent (consumable billing, station sub-stores) | 1, 0 |
| 17 | Encounter types with fees per doctor | 0 |
| 18 | IVF couples and couple visits | 17 |
| 19 | IVF treatment cycles, embryology and cryo storage | 18 |
| 20 | IVF billing packages | 19 |
| 21 | IVF donor eggs and sperm | 19 |
| 22 | IVF consent forms | 19, 21 |
| 23 | Dental chart: teeth, diagnosis and treatment | 17 |
| 24 | Dental Lab orders and lab workflow | 23 |
| 25 | IVF Lab in Service Management | 19, 21, 22 |
| 26 | IVF: witness on freezing / thawing, procedure-room booking | 25 |
| 27 | IVF: donor-sperm quarantine and retest, expiry reminders | 21, 22 |
| 28 | IVF package prices per payer | 9, 20 |
| 29 | Periodontal chart | 23 |
| 30 | Dental images, external labs, lab costs | 23, 24 |
| 31 | ER: quick registration, ER board, bays | 17 |
| 32 | ER disposition, ER → admission | 31 |
| 33 | ER → IP: ADT acknowledgement, bed move, ER charges on the IP account | 32 |
| 34 | ER verbal orders, trauma / medico-legal flags, Code Blue log | 31, 15 |
| 35 | ADT: ward / room gender check | 1 |
| 36 | Merging patient records | 31 |
| 37 | OT: tariff, surgery request, estimate | 9 |
| 38 | OT: pre-anaesthesia check-up, consents | 37 |
| 39 | OT: scheduling, OT list, ward pre-op checklist | 38 |
| 40 | OT: WHO checklist, anaesthesia record, operation note, recovery | 39 |
| 41 | OT: final charge, implants and consumables, reports | 40 |
| 42 | Insurance & Claims: pre-authorisation (OT / IVF estimates), claim submission and reconciliation | 9, 28, 37 |
| 43 | Reports & BI: occupancy, ALOS, ER waiting times, revenue & collections, IVF outcomes | 1, 19, 31, 42 |
| 44 | Surgery packages per payer | 9, 41 |
| 45 | Patient identifiers (Saudi ID / Iqama matching) and practitioner licences | 36 |
| 46 | NCA ECC: tamper-evident audit trail, record-view logging, idle timeout, two-step sign-in | 0 |
| 47 | National code sets: SBS, SFDA, LOINC, ICD-10-AM | 9 |
| 48 | ZATCA e-invoices (generation): XML, counter / hash chain, QR, credit notes, VAT split | 45 |
| 49 | *Planned:* ZATCA completion (stamp, Fatoora clearance / reporting, QR image) | 48 + onboarding |
| 50 | NPHIES foundation (codes on bill lines, SBS on fees/beds, FHIR R4 builders, validation, message log) | 42, 45, 47 |
| 51 | NPHIES transactions (eligibility, prior auth dispatch/poll/communication, claims, `PaymentReconciliation` sync, denial resubmit; simulated via `MockTransport`, live CHI sandbox awaits onboarding) | 50 |
| 52 | Closed-loop medication administration (barcode MAR & five-rights check) | 5, 47 |
| 53a | Early warning: NEWS2 from vitals, escalation alerts, sepsis screen, deterioration board | 5, 31 |
| 53b | Order sets for CPOE (named bundles of services + medicines, applied from the EMR with the usual checks) | 15, 53a |
| 54a | Incident reporting (any staff, anonymous option, investigation, RCA for sentinel events, actions, closure) | 46 |
| 54b | Infection control (isolation precautions, HAI log) and quality KPIs for accreditation | 1, 43, 53a, 54a |
| 55 | Arabic / RTL: own translation layer, per-user language, mirrored layout, bilingual patient prints; 55b: messages, scripts and every module's pages (IT pages stay English) | 11 |
| 56 | PDPL consent / retention, downtime view (56a, 56b) | 46 |
| 57 | Platform: 57a disaster recovery (standby server), 57b job worker + hourly off-site backups, 57c HL7 v2 hand-off built; 57d PostgreSQL *decided 23 Dec 2026, not started* (first step of the multi-facility target, `vision.md` stage E1) | — |
| 58a | Blood Bank: ISBT product & questionnaire masters, blood bag store link, donor registration, e-questionnaire & manual fill, verification, permanent/temporary blocking, physical exam | 45, 56a |
| 58b | Blood Bank: collection (ISBT 128 DIN, bag use, labels), component separation with time limits, TTI / ABO testing (Laboratory Donor Tests or Blood Bank entry) with the reactive decision (block donor / repeat test), release by a second person, two-person manual release, blood stock, expiry and discard | 58a |
| 58c | Blood Bank: blood requests (EMR, OT), patient sample, group and antibody screen, compatibility rules, cross-match and reservation (58c-1); issue, bedside two-person check, transfusion monitoring, reactions, returns, charging (58c-2) | 58b, 37–41 |
| 59 | CSSD (user's 8-phase plan): 59a–59d built (complete) — sets, process, loads with CI / PCD / BI, implant quarantine, release, sterile store, issue to locations / for a surgery, use on the patient, recall; set versions, inspection and packing checklists, Bowie-Dick and machine QC; racks / bins, reservations, department requests, loaner sets, implant register; non-conformance / CAPA, recall workflow, dashboard, report and par levels | 37–41, 54a–54b |
| M1 | Obstetrics / ANC OPD: pregnancy episodes, ANC visits, antenatal record print | Front Office (patients), 17 |
| M2 | Maternity: risk assessment, antenatal test schedule and ordering, overdue visits | M1, EMR orders |
| M3 | Maternity: labour & partograph (M3-1), delivery, babies, birth registration (M3-2) | M2, ADT, patients |
| M4 | Postnatal care: mother's visits on the WHO contact schedule, newborn checks, screening, birth vaccines | M3 |
| N | Neonatal ICU: episode on the ADT admission, flowsheet with neonatal alerts (N1); growth, screening, discharge (N2) | M3, ADT |

---

## Phase 0 — Operational foundations

**Goal:** close the gaps the project documents already promise, before adding features that increase data
volume and risk.

### 0.1 Database backup command — done
- **Tasks:** `flask --app hms backup-db [--to <folder>]` using SQLite's online backup API; file name with
  timestamp; `PRAGMA integrity_check` on the copy; copies `instance/uploads/` alongside; keeps the last *N*
  backups (option). Document the nightly schedule and restore procedure in `README.md`.
- **Files:** `hms/db.py` (CLI registration), `README.md`, `ARCHITECTURE.md` §14.2, `DATABASE.md` §11.
- **DB / API:** none.
- **Tests:** backup of a test database opens, passes `integrity_check`, contains the same row counts; pruning
  keeps *N*; running while a connection is open works (WAL).
- **Done when:** one command produces a verified, restorable copy; restore steps written and tried once on a
  throwaway instance.

### 0.2 Missing foreign-key indexes — done
- **Tasks:** add the indexes listed in `DATABASE.md` §7.2 in `migrate()` (`CREATE INDEX IF NOT EXISTS`).
- **Files:** `hms/db.py`, `DATABASE.md` (move §7.2 entries into §7.1, regenerate dictionary).
- **Tests:** after `migrate()` each index exists (`PRAGMA index_list`); migrate twice is a no-op.
- **Done when:** all listed indexes exist on fresh and upgraded databases.

### 0.3 Initial admin password not written to disk
- **Tasks:** `init-db` without `HMS_ADMIN_PASSWORD` prompts for the password (hidden input, confirmation,
  minimum length) instead of writing a note file; non-interactive runs require the environment variable.
- **Files:** `hms/db.py`, `README.md`, `API.md` §12.
- **Tests:** CLI with the variable creates the admin; without it and without input it refuses; no file is
  written to `instance/`.
- **Done when:** no code path stores the admin password in a file (`CLAUDE.md` rule).

### 0.4 Error conventions for engines and JSON — done
- **Tasks:** a domain error type for rule refusals (`ARCHITECTURE.md` §12) that views turn into a flash +
  rollback; JSON endpoints return `{"ok": false, "error": …}` with 4xx instead of HTML error pages
  (`API.md` §7). Apply first to the 8 JSON helpers; engines adopt the error type as they are touched.
- **Files:** `hms/__init__.py` (handler), a small shared module or `hms/db.py`, the JSON views in
  `appointments.py`, `drugs.py`, `allergies.py`, `emr.py`, `orders.py`, `purchase.py`; `static/*.js` callers.
- **Tests:** each JSON helper returns JSON for 403 / 404; a refused engine action rolls back and flashes.
- **Done when:** no JSON endpoint returns HTML on error; pickers show the message.

### 0.5 Timestamp defaults (decision + change) — done
- **Tasks:** switch the UTC defaults listed in `DATABASE.md` §12 to local time for new rows; record the
  cut-over date; displays of older `audit_log` / `created_at` rows convert UTC → local.
- **Files:** `hms/schema.sql` (fresh installs), `hms/db.py` (table rebuild for defaults on existing DBs),
  templates showing those columns.
- **Tests:** new rows store local time; migration preserves data.
- **Done when:** every stored time is local; `DATABASE.md` §12 entry removed.

---

## Phase 1 — Split `ipd.py` into a package — done

**Goal:** `ipd.py` (~1,800 lines) exceeds the size rule in `ARCHITECTURE.md` §5; IPD phase 2 adds much more.

- **Tasks:** move to `hms/ipd/` — `__init__.py` (shared helpers: `loc_join`, `LOC_COLS`, `bed_state`,
  `bed_charges`, `census`), `setup.py` (Bed Master, `ipsetup`), `adt.py` (requests, admit, transfer, discharge,
  prints, dashboard, census views), `emr.py` (`ipemr`), `billing.py` (`ipbill`). Blueprint names, endpoints
  and URLs unchanged. No behaviour change.
- **Files:** `hms/ipd.py` → `hms/ipd/*`; imports in `hms/__init__.py`, `nursing.py`, `pharmacy.py`,
  `orders.py`, tests.
- **DB / API:** none (route catalogue identical).
- **Tests:** full suite unchanged and green; a test that the URL map before / after is identical (endpoint set).
- **Done when:** no file in `hms/ipd/` exceeds ~600 lines; nothing else changed.

---

## Phase 2 — Housekeeping (bed cleaning) — done

**Goal:** a discharged or transferred-from bed is not offered for admission until housekeeping marks it clean.

- **Tasks:**
  1. Schema + engine: on discharge / transfer out, open a cleaning job for the bed; bed state *Cleaning*
     (between *Occupied* and *Available*); `available_beds` excludes it.
  2. Housekeeping worklist: beds to clean by station, *Start* / *Done*, elapsed time; bed board legend and
     tile colour (`DESIGN.md` §7.14).
  3. Dashboard / census: count of beds in cleaning; census "available" excludes them.
- **Files:** `hms/ipd/adt_views.py`, `hms/ipd/__init__.py` (`bed_state`), `templates/ip/housekeeping.html`,
  `templates/ip/beds.html`, `templates/ip/dashboard.html`, `modules.py`, `style.css`.
- **DB:** new `bed_cleaning` (id, bed_id → ip_beds, admission_id → admissions, reason `Discharge` /
  `Transfer`, status `Pending` / `In progress` / `Done` CHECK, requested_at, started_at / by, done_at / by);
  index `(status, bed_id)`. Own module *Housekeeping*, menu `housekeeping` (view, edit) — first built as an ADT menu,
  moved so housekeeping staff don't open it through ADT.
- **API:** `GET /housekeeping/`, `POST /housekeeping/<id>/start`, `POST /housekeeping/<id>/done`.
- **Tests:** discharge → bed *Cleaning* and not admittable → done → *Available*; transfer creates a job for the
  old bed; permissions; census counts.
- **Done when:** no bed returns to *Available* without a recorded cleaning.

---

## Phase 3 — Transfer requests — done

*Built with three transfer types asked for during the work: Permanent (old bed to housekeeping), Hold (old bed
kept and charged beside the new one; return or release) and Temporary (OT / procedure bed, not charged; return).
The ward-side create privilege is the existing EMR consult / Nursing Vitals create; ADT gets the menu
`adt_transfers` (view, edit = reject) instead of a new `adt_inpatients` action.*

**Goal:** the ward (doctor or nurse) asks for a transfer; ADT approves by doing the transfer, keeping the
existing `adt.transfer` engine.

- **Tasks:**
  1. Request form on the IP chart / nursing IP list: target category or station, reason, priority.
  2. ADT list of open transfer requests (dashboard card + list); *Transfer* opens the existing transfer form
     pre-filled; completing it closes the request; *Reject* with reason; requester can cancel.
- **Files:** `hms/ipd/adt_views.py`, `hms/ipd/emr.py`, `hms/nursing.py`, `templates/ip/*`, `modules.py`.
- **DB:** new `transfer_requests` (id, admission_id, from_bed_id, to_category_id, to_station_id, reason,
  priority, status `Requested` / `Done` / `Rejected` / `Cancelled`, requested_at / by, decided_at / by,
  decision_note, bed_stay_id → bed_stays when done); index `(status, requested_at)`. Actions on
  `adt_inpatients` (`transfer`) and a create privilege for the ward side.
- **API:** `POST /emr/ip/admission/<aid>/transfer-request`, `GET /adt/transfers`,
  `POST /adt/transfers/<id>/reject`, `POST …/cancel`.
- **Tests:** request → transfer done closes it with the bed stay; reject / cancel; only one open request per
  admission; housekeeping job created by the transfer.
- **Done when:** every transfer can be traced to who asked, why and who did it.

---

## Phase 4 — IP nursing shift notes and handover — done

*Built to the requested design: a charge nurse assigns patients to staff nurses (Patient Assignment), a nurse's
assigned patients are her landing page (My Patients) with a shift note per patient and a handover to another nurse
(acknowledged); a station handover page prints. Shift notes are their own table (`nursing_shift_notes`: condition,
to watch next) rather than a form template, so one page can note every patient; shifts are the `nursing_shift`
dropdown list with times. Menus `nursing_my`, `nursing_assign`, `nursing_handover`.*

**Goal:** nurses document per shift with templates and hand over to the next shift.

- **Tasks:**
  1. Seed a "Nursing Shift Note" template (`template_type = nurse`, visit type IP); shift (Morning / Evening /
     Night, times configurable in `lookups`) recorded with the note.
  2. Handover view per nursing station: each admitted patient's latest shift note, vitals, due items, alerts
     (allergy, critical); printable.
- **Files:** `hms/clinical_notes.py`, `hms/form_templates.py` (seed), `hms/nursing.py`, `templates/notes/*`,
  `templates/ip/handover.html`.
- **DB:** `clinical_notes.shift` (EXTRA_COLUMNS); `lookups` category `nursing_shift`. Menu `nursing_handover`
  (view, print).
- **API:** `GET /nursing/handover?station_id=…`.
- **Tests:** note saved with shift; handover lists only the station's admitted patients and their latest note;
  print audited.
- **Done when:** the outgoing nurse can print / show one handover page per station.

---

## Phase 5 — Medication administration record (MAR) — done

*Built as planned, with: frequency kinds Scheduled / PRN / STAT and "every N days" (weekly) in `med_frequency_times`
(Master → Dose Times, menu `mar_times`); a dose is due from 2 h before its time and overdue 1 h after; doses start
at prescribing (30 min grace) and end at the duration, stop or discharge; dose / route stored for given doses only;
an allergy match needs a reason (kept on the dose, `allergy_note`); "not issued by the IP pharmacy" is a warning.*

**Goal:** nurses record each dose of active IP medications as given, held, refused or missed, against a
schedule derived from the prescription.

- **Prerequisites:** Phase 1; Phase 4's IP nursing screens.
- **Tasks:**
  1. Master: administration times per frequency (e.g. TDS → 08:00, 14:00, 20:00), editable.
  2. Engine: due doses for an admission and day computed from active medications (start, frequency,
     duration, stop) — not stored until acted on; STAT and PRN handled.
  3. MAR screen per patient (day grid) and per station (doses due in the next hours, overdue highlighted);
     record Given (time, dose, route), Held / Refused (reason), Missed.
  4. Safety: allergy banner and the existing `allergies.matches` re-check before *Given*; a stopped medication
     shows no further doses; dose given only if issued by the IP pharmacy (warning, not block).
  5. Print MAR for the day.
- **Files:** new `hms/mar.py` (blueprint, engine), `hms/nursing.py`, `templates/mar/*`, `static/mar.js` (only
  if needed), `modules.py`, `style.css`.
- **DB:** new `med_frequency_times` (frequency value unique, times text `HH:MM|HH:MM`, active); new
  `med_administrations` (id, medication_id → medications, admission_id, scheduled_at, status `Given` / `Held` /
  `Refused` / `Missed` CHECK, given_at, dose, route, reason, recorded_by / at, deleted flags via `recycle`);
  unique `(medication_id, scheduled_at)`; index `(admission_id, scheduled_at)`. Menu `nursing_mar` (view,
  create, print).
- **API:** `GET /nursing/mar/<aid>?date=`, `GET /nursing/mar?station_id=`, `POST /nursing/mar/<aid>/record`.
- **Tests:** schedule for TDS / BD / STAT / PRN; recording each status; stopped medication; duplicate dose
  refused; allergy re-check; permissions; print.
- **Done when:** every scheduled dose of an admitted patient has an outcome or shows as due / overdue.

---

## Phase 6 — Discharge summary — done

*Built with its own table `discharge_summaries` (fixed sections: diagnoses, reason / complaints, course, procedures,
key investigations, condition, medicines, advice, follow-up) instead of a form template and `admissions.summary_note_id`,
so the chart copies fill the sections directly; *Refresh from chart* re-copies them while a draft. Writing needs
`emr_patients:consult` (there is no `create` action), verifying `verify`, printing `print`. A verified summary can be
reopened with a reason until discharge.*

**Goal:** a doctor writes a discharge summary that is required before the patient is discharged and is
printed for the patient.

- **Prerequisites:** Phases 1 and 5 (medications at discharge).
- **Tasks:**
  1. Seed a "Discharge Summary" template (`template_type = discharge`).
  2. Draft pre-filled (read-only snapshots) with admission / discharge dates, diagnoses, procedures and
     orders, key results, medications on discharge, follow-up; doctor completes and verifies.
  3. Gate: *Discharged* needs a verified summary (ADT sees the status); *Discharge advised* opens the draft.
  4. Print (A4, `print_base.html`), audited.
- **Files:** `hms/ipd/emr.py`, `hms/ipd/adt_views.py`, `hms/clinical_notes.py`, `templates/ip/discharge_summary*.html`.
- **DB:** `admissions.summary_note_id` → clinical_notes (EXTRA_COLUMNS). Uses the existing note verification.
  Privilege: `emr_patients` actions (`create`, `verify`, `print`).
- **API:** `GET/POST /emr/ip/admission/<aid>/discharge-summary`, `GET …/print`.
- **Tests:** draft pre-fill; discharge blocked without a verified summary; snapshot unchanged when the chart
  changes later; print audited.
- **Done when:** no admission can reach *Discharged* without a verified, printable summary.

---

## Phase 7 — Lab sample barcode labels — done

*The existing label page (`/lab/labels`) gained the barcode, copies, label size and audit; `/lab/sample/<sid>/label`
reprints from the Sample Log and sample view. Label size is in Diagnostics Setup → Laboratory (50 × 25, 38 × 25 or
60 × 40 mm, one label per page). Added: a scan box on Sample Dispatch / Acceptance that ticks the scanned sample, and
a scanned number in the Sample Log opens that sample.*

**Goal:** each collected sample gets a printed label with its number as a barcode.

- **Tasks:** label print view (sample no. as Code 128 via `barcode.code128_svg`, MRN, name, age / sex, tests,
  sample type, collection time), label size from settings; *Print labels* after collection and reprint from
  the sample log; audited.
- **Files:** `hms/lab.py`, `templates/lab/label_print.html`, `diag_settings` handling in `diag_master.py`.
- **DB:** `diag_settings.label_size` (EXTRA_COLUMNS). Privilege `lab_collection:print`.
- **API:** `GET /lab/sample/<sid>/label?copies=`.
- **Tests:** barcode encodes the sample number; access; audit row.
- **Done when:** collection can print one label per sample.

## Phase 8 — Sample rejection statistics — done

*Built in `hms/lab_rejections.py` (routes on the `lab` blueprint) with `templates/diag/lab_rejections*.html`. The
period is by collection date, like the Sample Log, so the figures match it. Filters: reason, sample type, collector,
visit (OP / IP / ER), stage; breakdowns by each plus day (month over 62 days); CSV of the rejected list. Index
`lab_samples(collected_at)`.*

**Goal:** the lab sees rejection rates by reason, sample type, collector and period.

- **Tasks:** report page with date range and filters, counts and rates (rejected / collected), list of
  rejected samples, print.
- **Files:** `hms/lab.py`, `templates/lab/rejections.html`, `modules.py`.
- **DB:** none (from `lab_samples`, `lab_sample_tests`); index on `lab_samples(rejected_at)` if the query needs
  it. Menu `lab_rejections` (view, print).
- **API:** `GET /lab/rejections?from=&to=&reason=`.
- **Tests:** counts on a seeded set; date filter; access.
- **Done when:** figures match the sample log for the same period.

---

## Phase 9 — Price lists per payer — done

*Built in `hms/price_lists.py` with `templates/master/price_list*.html`. The resolver works per encounter and day
(the company's list first, then a general list for the payer type); orders keep `price_list_id`, bills record the list
in force when made. Not covered by lists: consultation fees (Doctor master) and bed charges (bed categories); CSV
import not built.*

**Goal:** services and items are charged at the price agreed with the encounter's payer (insurance /
corporate), falling back to the master price.

- **Tasks:**
  1. Master: price lists (payer type, insurance company, validity) with service and item prices; copy from
     another list; CSV import optional later.
  2. Engine: one function resolves the price for (encounter, service / item, date); used by `orders.place`,
     billing (New invoice), IP posting and pharmacy; snapshot as today.
  3. Show the list used on the bill.
- **Files:** new `hms/price_lists.py`, `hms/orders.py`, `hms/billing.py`, `hms/ipd/*`, `hms/pharmacy.py`,
  `templates/master/price_lists*.html`, `modules.py`.
- **DB:** `price_lists` (id, name unique, payer_type, insurance_company, valid_from, valid_to, active);
  `price_list_items` (list_id, service_id or item_id, price; unique per list + service / item);
  `bills.price_list_id` (EXTRA_COLUMNS). Menu `price_lists` (view, create, edit).
- **Tests:** insured encounter priced from its list; expired list falls back; existing bills unchanged; IP
  posting and pharmacy use the same rule.
- **Done when:** every charge path uses the single price resolver.

## Phase 10 — Consignment stock — done

**Goal:** vendor-owned stock held in the hospital is tracked separately and invoiced only when used.

- **Tasks:** consignment receipt (GRN type) creating batches flagged as consignment; issue / dispense as
  usual; consumption report per vendor and period; generate the purchase document / supplier invoice for
  consumed quantities; return unused stock.
- **Files:** `hms/receiving.py`, `hms/inventory.py`, `hms/payables.py`, `hms/stock.py`, `templates/inv/*`.
- **DB:** `grns.consignment`, `stock_batches.consignment` (EXTRA_COLUMNS); consumption derived from
  `stock_moves`; link `supplier_invoices` ↔ consumed moves (`stock_moves.invoice_id`).
- **Tests:** consignment batch excluded from owned-stock value; consumption → invoice quantities; return.
- **Done when:** consumed consignment stock can be invoiced exactly once.
- **Built:** `hms/consignment.py` (blueprint `consign` /payables/consignment, menu `inv_consignment` view / create,
  granted on upgrade to `inv_invoices` view / create holders). Use = Dispense, Dispense return and Adjustment moves
  on consignment batches (transfers and vendor returns are not use); the invoice stamps `stock_moves.invoice_id`,
  reject / cancel clears it. Also `supplier_invoices.consignment`, `purchase_returns.consignment`; consignment and
  owned stock never share a batch.

---

## Phase 11 — UI consistency and strict CSP — done

**Goal:** apply `DESIGN.md` fully and remove `'unsafe-inline'` from the Content-Security-Policy.

- **Tasks (one area per change):** move inline `<script>` blocks and `on…=` handlers in the 34 affected
  templates into `hms/static/<feature>.js` (event listeners, `data-` attributes); fold stray colours, radii and
  font sizes into the `DESIGN.md` tokens; add the missing behaviours listed in `DESIGN.md` (disable buttons
  while posting, unsaved-changes prompt, sticky patient banner, `/` to focus search, success flash fade).
  Last change: drop `'unsafe-inline'` for scripts.
- **Files:** `hms/templates/**`, `hms/static/*`, `hms/__init__.py` (CSP).
- **Tests:** a test that no template contains inline handlers / script bodies once complete; page smoke tests;
  browser check per area with the console clear of CSP errors.
- **Done when:** CSP `script-src 'self'` and no console violations on any page.
- **Done (09 Dec 2026):** all inline scripts and handlers moved to `static/common.js` (shared `data-` behaviours),
  `static/pages.js` (page parts) and `static/form_designer.js`; server values as `data-` attributes or JSON blocks;
  busy buttons, unsaved-changes prompt, sticky banner, `/` search, flash fade and reduced motion added; status colours
  folded into tokens. CSP `script-src 'self'`. Radii / font-size clean-up left in the `DESIGN.md` backlog.

---

## Phase 12 — Integration foundation (only with a confirmed integration)

**Goal:** the shared pieces `API.md` §8–10 require, built once before the first interface.

- **Tasks:** API clients (hashed keys, scopes, allowed addresses, expiry) with an admin screen; `/api/v1/`
  blueprint with key authentication, scope checks, error format, idempotency keys and per-key rate limit;
  interface message log; outbox table and a worker CLI (`flask --app hms worker`) with retries, backoff and
  *Failed / Retry* UI; webhook endpoint pattern with HMAC verification.
- **Files:** new `hms/integration/` package, `hms/modules.py`, `README.md`, `API.md`, `DATABASE.md`.
- **DB:** `api_clients`, `interface_messages`, `outbox`, `webhook_events`.
- **Tests:** key auth / scopes / expiry; idempotent create; outbox retry and give-up; signature and replay
  rejection.
- **Done when:** a dummy client can call a test endpoint, and a dummy provider message is sent with retries.

## Phase 13 — LIS and PACS interfaces

**Goal:** analysers receive orders and return results; imaging links to the hospital PACS.

- **Prerequisites:** Phase 12; a named vendor / device and its interface specification.
- **Tasks:** HL7 v2 (ORM out / ORU in) mapping to `service_orders` / `diag_results`; results arrive as
  drafts for authorisation (never auto-authorised); PACS accession and study link exchange.
- **Done when:** a test analyser message round-trips into a draft result that the lab authorises.

---

## Phase 14 — Intake / output chart — done

**Goal:** nurses keep the fluid balance of inpatients (roadmap: Nursing → Intake Output Chart).

- **Tasks:** record each measured intake (oral, IV fluids, feeds…) or output (urine, drains…) in mL at the time
  measured; totals per nursing shift and fluid day (from the first shift's start, 07:00) and the balance since
  admission; station list with today's balance; print; entries made in error soft-deleted.
- **Files:** `hms/intake_output.py` (blueprint `io` /nursing/io, menu `nursing_io` view / create / delete / print),
  `templates/io/*`, `hms/fields.py` (lists `io_intake`, `io_output`), links from My Patients and the Nursing IP list.
- **DB:** `io_entries`; upgrade grants `nursing_io` to `nursing_mar` holders.
- **Tests:** fluid day and shift totals (night after midnight belongs to the day it began); record rules (after
  arrival, not in the future, kind from the list, volume 0–10 000 mL, admitted only); delete; print audited; grant.
- **Done when:** a nurse charts a patient's fluids and sees shift, day and cumulative balances.

## Phase 15 — Verbal orders by nurses — done

**Goal:** a nurse places services and medicines a doctor ordered by phone or in person; the doctor verifies them.

- **Tasks:** nurse page per inpatient (services picker and prescribing form shared with the EMR; the doctor and
  "read back and confirmed" required); orders take effect at once (services onto the IP account and to the lab /
  imaging worklists, medicines to the Inpatient Panel, same allergy / interaction checks); the named doctor verifies
  them (EMR → Verbal Orders, overdue after 24 h); the IP chart shows how many wait.
- **Files:** `hms/verbal_orders.py` (blueprints `verbal` /nursing/verbal, menu `nursing_verbal` view / create;
  `verbalverify` /emr/verbal-orders, menu `emr_verbal` view / verify), `templates/verbal/*`; the EMR lookups
  (services, drug search, allergy check) accept either menu (`modules.SHARED_ENDPOINTS`, `can()` with a tuple).
- **DB:** `verbal_orders`; upgrade grants `nursing_verbal` to `nursing_mar` view / create holders and `emr_verbal`
  to `emr_patients` consult holders.
- **Tests:** doctor and read-back required; service order on the IP account, medicine pending for the IP pharmacy;
  only the named doctor verifies; overdue rule; not before arrival; grants.
- **Done when:** a verbal order is in effect at once and the doctor who gave it verifies it.

## Phase 16 — Patient indent — done

**Goal:** consumables used on inpatients are billed from the ward's own stock, and that stock is replaced.

- **Tasks:** each nursing station keeps a sub-store (Bed Master → nursing station; first filled from its main store by
  a transfer or store request); an indent issues items from it first expiry first onto the patient's IP account
  (`pharmacy.issue_line`; medicines excluded – they go through the IP pharmacy) and raises a Pending store request to
  the main store for the same items and quantities; indent view, slip print (audited); links from the Nursing IP list.
- **Files:** `hms/indents.py` (blueprint `indent` /nursing/indent, menu `nursing_indent` view / create / print),
  `templates/indent/*`, `hms/ipd/setup.py` (station sub-store), the item picker API allows `nursing_indent`.
- **DB:** `ip_stations.store_id`, `patient_indents`, `patient_indent_lines`; upgrade grants `nursing_indent` to
  `nursing_mar` holders.
- **Tests:** station needs a sub-store; stock check; medicines refused; IP account line, stock out, replacement
  request lines; the main store's issue refills the sub-store; print audited; not before arrival; grant.
- **Done when:** an indent charges the patient and the main store gets the matching replacement request.

## Phase 17 — Encounter types with fees per doctor — done

**Goal:** the front office opens Normal, Emergency, Follow Up, Dental, Ophthalmology, … visits, and each doctor's
fee depends on the type.

- **Tasks:** Master → Encounter Types (name, runs as OP / ER, follow-up flag, order, active; starter list); the doctor
  form ticks the types the doctor sees with a fee for each (replaces the single consultation fee); the encounter form
  offers the chosen doctor's types with fees (follow-up type first when the patient saw the doctor in the last
  14 days); the consultation bill line is "Consultation (type) – doctor" at that fee; editing keeps OP / ER (the
  number carries it); type names on encounter, EMR, patient and dashboard lists. Older clients sending
  encounter_type OP / ER and visit_type New / Follow-up still work (the doctor's first matching type).
- **Files:** `hms/encounter_types.py` (blueprint `enctypes` /master/encounter-types, menu `encounter_types` view /
  create / edit), `hms/doctors.py`, `hms/encounters.py`, `hms/billing.py` (`consultation_line`), `static/pages.js`.
- **DB:** `encounter_types`, `doctor_fees`, `encounters.encounter_type_id` / `encounter_type_name`; upgrade maps every
  doctor to Normal / Emergency / Follow Up at the old consultation fee, gives existing visits their type and grants
  `encounter_types` to `clinics` holders.
- **Tests:** master add / duplicate / OP-ER lock; doctor needs a type; only the doctor's types offered and accepted;
  fee and description on the bill; edit follows the fee and keeps OP / ER; ER numbering; inactive type hidden; upgrade.
- **Done when:** a visit's type and fee come from the doctor's mapping.

---

## Phase 18 — IVF couples and couple visits — done

**Goal:** husband and wife are registered separately, linked as a couple, and an IVF visit is recorded against both.
Modelled on fertility systems: each partner keeps their own MRN and record (her hormone tests, his semen analysis),
a couple record links them, and the clinic sees one visit for the couple.

- **Tasks:** Front Office → IVF Couples (list, link with partner search by name / phone / MRN, female + male only,
  one active couple per patient, marriage date and notes, unlink with a reason, relink later); patient page shows
  the couple or *Link partner*; encounter types get a *Couple visit* flag (starter type "IVF", OP only, locked once
  used); opening a couple-visit encounter for either partner opens one for each (same doctor, type, token; the
  partner uses their own insurance or self pay); the consultation fee is billed once, on the female partner;
  editing the doctor / type moves both, a couple visit stays a couple visit; cancelling one cancels both (checks
  started services and paid bills on both); couple box on the encounter view and print, partner link on the EMR
  chart, 👫 badge on the EMR worklist and encounter list; couple page lists its visits.
- **Files:** `hms/ivf.py` (blueprint `ivf` /ivf, menu `ivf_couples` view / create / edit), `hms/encounters.py`
  (`create_encounter(bill=)`, edit, cancel), `hms/encounter_types.py`, templates `ivf/`, `static/pages.js`.
- **DB:** `ivf_couples`, `encounter_types.couple_visit`, `encounters.couple_id` / `partner_encounter_id`; upgrade
  adds the IVF type (or marks an existing "IVF") and grants `ivf_couples` view / create / edit to `patients` holders.
- **Tests:** gender and duplicate checks, link / search, couple visit opens both with one bill, unlinked patient
  refused, edit lock and doctor change on both, unlink waits for open visit, cancel both, relink, upgrade.
- **Done when:** one IVF visit gives each partner their own encounter under the couple.
- **Next:** phase 19.

---

## Phase 19 — IVF treatment cycles, embryology and cryo storage — done

**Goal:** run a couple's treatment from stimulation to outcome, with every embryo traceable.

- **Tasks:** new module *IVF Management* (Couples moved here; Treatment Cycles; Embryology & Cryo). Cycle types IVF,
  ICSI, IVF + ICSI, FET, IUI; one open cycle per couple; plan (doctor, protocol list `ivf_protocol`, LMP, start);
  monitoring visits (hormones, endometrium, follicle sizes → count, lead, ≥17 mm; stimulation day computed; remove in
  error); trigger; egg retrieval (egg maturity counts checked against the total, sperm source / count / motility);
  embryology (add embryos up to the eggs, ICSI up to MII; Day 1 / 3 / 5 grades; freeze to device / tank / canister /
  position, discard with reason, arrested); FET thaws the couple's frozen embryos; transfer of 1–3 culture embryos
  (IUI: insemination, no embryos); outcome (beta hCG, clinical pregnancy, sacs) and completion only when no embryo is
  left in culture; close without transfer (freeze-all) or cancel before retrieval; A4 summary (audited); cryo
  storage list with days stored; couple page lists cycles; unlinking waits for an open cycle.
- **Files:** `hms/ivf_cycles.py` (blueprints `ivfcycle` /ivf/cycles, menu `ivf_cycles` view / create / edit / cancel /
  print; `embryology` /ivf/embryology, menu `ivf_embryology` view / edit), templates `ivf/cycle*.html`, `ivf/cryo.html`.
- **DB:** `ivf_cycles`, `ivf_scans`, `ivf_embryos`. Privileges are granted by hand (User Management).
- **Tests:** full IVF + ICSI cycle with limits and refusals, freezing and storage list, FET thaw and transfer, IUI,
  cancel rules, unlink guard, embryology privileges.
- **Done when:** a cycle runs to an outcome and every embryo ends transferred, frozen (with location), discarded or
  arrested.

---

## Phase 20 — IVF billing packages — done

**Goal:** bill a treatment cycle the way fertility centres do: a package per cycle type charged in stages.

- **Tasks:** IVF Management → Packages (name, cycle type, amount per stage: Start, Retrieval, Transfer, Freezing,
  Thaw; Freezing / Thaw once or per embryo; active); package chosen when the cycle starts or later on the cycle page
  (must match the cycle type; locked once charged); each cycle step posts its due charges on the cycle's IVF bill
  (bill_type IVF, IVB numbers, female partner, self pay) exactly once; Billing lists / collects / cancels it like any
  bill; cancelling it frees the charges, which the next step (or setting the package again) posts on a new bill; the
  cycle page shows package, stages charged and the bill.
- **Files:** `hms/ivf_billing.py` (blueprint `ivfpkg` /ivf/packages, menu `ivf_packages` view / create / edit),
  `hms/ivf_cycles.py` (`_charge` after retrieval, freeze, thaw, transfer; `/package`), `hms/billing.py` (type IVF).
- **DB:** `ivf_packages`, `ivf_package_items`, `ivf_charges`, `ivf_cycles.package_id` / `bill_id`.
- **Tests:** validation, type match, start / retrieval / per-embryo freezing / transfer charges, totals, lock once
  charged, cancel bill and repost on a new bill.
- **Done when:** a cycle's package charges reach one bill, each once.

---

## Phase 21 — IVF donor eggs and sperm — done

**Goal:** couples can be treated with donor eggs and / or donor sperm, donors stay anonymous and every use is traced.

- **Tasks:** IVF Management → Donors (egg / sperm; DNR code; confidential identity shown only on the Donors menu;
  non-identifying traits for matching; age 18–55; use limit per donor). Screening tests from the `ivf_donor_test`
  list; Eligible only when every test is normal within 180 days (validity stored), an abnormal result makes the donor
  not eligible. Sperm donors' frozen vials (tank / canister / position, count, motility; discard with reason). A cycle
  (not FET; IUI only sperm) picks donors when started or before retrieval; only eligible, unexpired, under-limit donors
  (sperm: with vials) are accepted. Retrieval / IUI with donor sperm needs the vial thawed, which becomes Used. Donor
  codes on the cycle page, print and cryo list (DE / DS badges); recipient cycles listed on the donor.
- **Files:** `hms/ivf_donors.py` (blueprint `ivfdonor` /ivf/donors, menu `ivf_donors` view / create / edit),
  `hms/ivf_cycles.py` (`donor_choice`, `/donors`, retrieval / IUI vial), templates `ivf/donor*.html`.
- **DB:** `ivf_donors`, `ivf_donor_tests`, `ivf_donor_samples`, `ivf_cycles.egg_donor_id` / `sperm_donor_id` /
  `sperm_sample_id`.
- **Tests:** age check, eligibility rules and validity, abnormal result, vials only for sperm donors, donor cycle
  without names, use limit, IUI egg donor refused, vial required and used at retrieval, expired screening, privacy.
- **Done when:** every donor gamete used is traceable from cycle to donor and vial, without exposing the donor.

---

## Phase 22 — IVF consent forms — done

**Goal:** no IVF step without the written, informed consent of the people it concerns.

- **Tasks:** IVF Management → Consent Forms: one editable template per kind (treatment, retrieval, transfer, cryo,
  donor use, IUI, FET, donor) with placeholders, required / active, version raised on change. On the cycle page (kinds
  that apply to its type and donors) and the donor page: prepare (text copied with names, cycle, donors filled in;
  transfer asks the maximum embryos, cryo the storage years), print with signature lines (audited), record as signed
  (date, every required signer, witness, counselling doctor, optional PDF / image scan), withdraw with a reason, prepare
  again after withdrawal. Gates: retrieval (treatment, retrieval, donor use), IUI (iui, donor use), thaw (fet),
  transfer (transfer, at most the agreed embryos), freezing (cryo), donor eligible (donor); optional forms don't gate.
- **Files:** `hms/ivf_consents.py` (blueprints `ivfconsent` /ivf/consents – checked against ivf_cycles / ivf_donors –
  and `ivfconsentforms` /ivf/consent-forms, menu `ivf_consent_forms` view / edit), `ivf/_consents.html`,
  `ivf/consent_print.html`, `ivf/consent_forms.html`; gates in `ivf_cycles.py`, `ivf_donors.py`.
- **DB:** `ivf_consent_templates` (seeded per kind on start), `ivf_consents`.
- **Tests:** retrieval refused without consents, names in the copied text, print, all signers required, scan upload,
  freezing / transfer gates, embryo limit, withdrawal blocks again, edited form versioned and made optional; earlier IVF
  tests sign their consents.
- **Done when:** every gated step has a signed, unwithdrawn consent on record.

---

## Phase 23 — Dental chart: teeth, diagnosis and treatment — done

**Goal:** the dentist charts the mouth tooth by tooth and plans, does and bills treatment per tooth.

- **Before:** only an encounter type "Dental"; no tooth chart, dental diagnoses or treatments.
- **Tasks:** EMR rail 🦷 (dental visits, or patients with dental entries) opens the dental chart: FDI odontogram
  (permanent 11–48, primary 51–85) with quick selections (full mouth, upper / lower arch, quadrants, clear) and single
  / multiple teeth; surfaces; diagnosis and / or treatment from Master → Dental Setup (seeded, with a Service Master
  category Dental). Treatments are planned (estimate from the visit's price list; plan total; printable plan) and done
  on an editable visit, which orders the service (qty = teeth for per-tooth treatments; the same service may repeat in
  a visit) for front-office billing (IP: IP account). Diagnoses resolve, plans cancel with a reason; markers per tooth
  (diagnosis, planned, done, missing after extraction).
- **Files:** `hms/dental.py` (blueprints `dental` /dental on menu `emr_patients`, `dentalmaster` /master/dental menu
  `dental_master`), `orders.place_services(repeat=)`, templates `dental/`, `static/pages.js` (quick selections).
- **DB:** `dental_diagnoses`, `dental_treatments`, `dental_entries`; `dental_master` granted to Service Master holders.
- **Tests:** chart, validation, diagnosis + treatment, full-mouth scope, estimates, done → orders with qty and teeth,
  repeat service, missing tooth, cancel / resolve, billing list, plan print, master.
- **Done when:** a dental visit's treatments are charted per tooth and reach the bill.

---

## Phase 24 — Dental Lab orders and lab workflow — done

**Goal:** crowns, bridges, dentures… go from the dentist's prescription to the lab and back to the chair, tracked.

- **Workflow (as dental labs run cases):** the dentist sends a lab prescription with the impression / scan / models
  → the lab *receives* it (items checked, missing ones noted) or *returns* it (impression unusable; the dentist sends
  it again) → *acknowledges* with a promised date → *assigns* tasks to one or more technicians (model & die, design,
  framework, ceramic, finishing, QC) → *try-ins* to the dentist (approve / adjust / remake; remakes counted) →
  *dispatches* the finished work (only with every task done and the last try-in approved) → the dentist records it
  *fitted* (closes) or sends it back. The dentist cancels before work starts. Every step is in the case timeline.
- **Screens:** dental chart → Dental lab orders (new order from a lab-work treatment or typed teeth; tracking, try-in
  result, fitted / send back, resend, cancel); Service Management → *Dental Lab*: Lab Cases (status tabs, urgent /
  promised date order, technicians), case page with next step; My Lab Work for technicians; prescription print.
- **Files:** `hms/dental_lab.py` (blueprints `dlab` /service/dental-lab, menus `dlab_orders` view / edit and
  `dlab_work` view / edit; `dlabdoc` /dental/lab on `emr_patients`), templates `dental/lab_*.html`, `dental/_lab.html`.
- **DB:** `dental_lab_orders`, `dental_lab_assignments`, `dental_lab_tryins`, `dental_lab_events`; dropdown lists
  `dental_lab_work`, `dental_lab_material`, `dental_lab_task`. Lab menus are granted by hand.
- **Tests:** full case with two technicians, adjust and approved try-ins, dispatch rules, technician privileges,
  fitted, timeline, print; returned → resent → cancelled.
- **Done when:** the dentist can see where every lab case is and the lab can't send unfinished or unapproved work.

---

## Phase 25 — IVF Lab in Service Management — done

**Goal:** the embryology lab works from its own worklist, with every gamete / embryo step double-witnessed.

- **Workflow (as IVF labs run it):** sperm collection – received (fresh / partner frozen / surgical / donor vial thawed),
  analysed (volume, concentration, motility, normal forms) and prepared (density gradient / swim-up / wash) → egg
  collection in a procedure room (~36 h after the trigger; eggs and maturity) → insemination ("mixing": conventional
  IVF and / or ICSI, ICSI ≤ MII eggs, from a prepared sample; each egg an embryo record, fertilisation check due at
  ~17 h) → fertilisation check, culture, grading and freezing (cycle embryology) → embryo transfer / IUI in a
  procedure room. Each lab step names a witness other than the embryologist doing it.
- **Screens:** Service Management → *IVF Lab*: worklist board (collections due with time and lateness, sperm samples to
  prepare, eggs to inseminate, embryos in culture by day with the next step) and a lab sheet per cycle; link from the
  cycle page. Egg collection and transfer reuse the cycle rules (consents, donor vials, billing package charges).
- **Files:** `hms/ivf_lab.py` (blueprint `ivflab` /service/ivf-lab, menu `ivflab` view / edit), `ivf_cycles.py`
  (`record_retrieval`, `record_transfer`, `make_embryos` shared), templates `ivf/lab_worklist.html`, `ivf/lab_sheet.html`.
- **DB:** `ivf_sperm_samples`, `ivf_inseminations`, `ivf_embryos.insemination_id`, `ivf_cycles.opu_room` /
  `opu_embryologist_id` / `opu_witness_id` / `et_room` / `et_embryologist_id` / `et_witness_id`; dropdown list
  `ivf_procedure_room`. The IVF Lab menu is granted by hand.
- **Tests:** board sections, witness required and not self, sample, room required, collection, insemination limits,
  embryos per method, transfer with room and witness, view-only user.
- **Done when:** every lab step of a cycle shows who did it, who witnessed it and where.

---

## Phase 26 — IVF: witness on freezing / thawing, procedure-room booking — done

**Goal:** close the last unwitnessed embryo steps and let the lab plan its procedure rooms.

- **Tasks:** freezing an embryo and thawing embryos (FET) need a witness who is not the user (`ivf_lab.witness`);
  `frozen_by` / `frozen_witness_id`, `thawed_by` / `thaw_witness_id` shown on the embryo card. Procedure-room bookings on
  the IVF Lab sheet (egg collection, embryo transfer or IUI by cycle type; room, start, 10–240 min; no past booking, no
  overlap in a room, one open booking per step; cancel with a reason); room schedule per day; today's bookings on the
  board. Booking is not a gate: recording the step prefills the booked room and marks the booking Done.
- **Files:** `hms/ivf_cycles.py` (freeze / thaw witness), `hms/ivf_lab.py` (bookings, `/rooms`), templates
  `ivf/cycle.html`, `ivf/lab_sheet.html`, `ivf/lab_worklist.html`, `ivf/lab_rooms.html`.
- **DB:** `ivf_room_bookings`; `ivf_embryos.frozen_by`, `frozen_witness_id`, `thawed_by`, `thaw_witness_id`.
- **Tests:** booking rules (kind, past, overlap across couples, duplicate), schedule, prefill and Done on record,
  cancel; freezing without / with self / with another witness. Earlier IVF tests send a witness login (`ivf_witness`).
- **Done when:** every embryo move names a witness and the rooms can't be double-booked.

---

## Phase 27 — IVF: donor-sperm quarantine and retest, expiry reminders — done

**Goal:** donor sperm is used only after a negative retest, and nothing lapses unnoticed.

- **Tasks:** new donor vials are quarantined for 180 days (`quarantine_until`); *Release vials after retest* releases
  those whose quarantine is over and whose every screening test was repeated, normal, after it; only released vials
  are offered, thawed (`use_sample`) or make a sperm donor usable. Consent forms get a validity (days, or none);
  signing sets `valid_until` (cryo: storage years); an expired consent counts as unsigned (its step is refused, the
  message names the expiry) and a new one can be prepared. IVF → Treatment Cycles → *Expiry reminders* (count on the
  button): consents ending (only while they matter), donor screening ending, vials due for retest, within N days.
- **Upgrade:** vials stored before the rule are released, with a note (existing behaviour kept).
- **Files:** `hms/ivf_donors.py` (`QUARANTINE_DAYS`, `release_problems`, `/release`), `hms/ivf_consents.py`
  (`valid_until`, `signed(include_expired=)`), `hms/ivf_cycles.py` (`expiring`, `/expiring`), templates.
- **DB:** `ivf_donor_samples.quarantine_until` / `released_at` / `released_by` / `release_note`,
  `ivf_consent_templates.valid_days`, `ivf_consents.valid_until`.
- **Tests:** quarantine blocks offer and release, old tests not enough, retest releases, reminders list; consent
  validity and storage years, expired blocks retrieval, renewed consent allows it; upgrade releases old vials.
- **Done when:** no quarantined vial can be used and every ending consent or screening shows up in advance.

---

## Phase 28 — IVF package prices per payer — done

**Goal:** insurers and corporates can have their own IVF package prices, through the existing price lists.

- **Tasks:** a cycle has a payer (Self pay / Insurance with the female partner's valid policy / Corporate; default
  Self pay; changeable until something is charged). Price lists get an *IVF packages* tab with a price per package
  stage (empty = the package amount); `price_lists.resolve` picks the list for the cycle's payer, `package_price`
  prices each charge; the IVF bill records payer, policy and price list; the cycle page shows the payer's price per
  stage beside the package amount. Copying a list (± %) copies package prices. Posted charges never change.
- **Files:** `hms/ivf_billing.py` (`cycle_price_list`, `read_payer`, `default_payer`), `hms/price_lists.py`
  (`package_price`, packages tab, copy), `hms/ivf_cycles.py` (`/payer`), templates.
- **DB:** `price_list_packages` (a child table: `price_list_items` has a CHECK for service-or-item);
  `ivf_cycles.payer_type` / `insurance_id`.
- **Tests:** list price for a stage, insurance needs a policy, bill payer / list / amount, page shows both prices,
  payer locked once charged, copy with −10 %.
- **Done when:** the same package bills each payer at its own price.

---

## Phase 29 — Periodontal chart — done

**Goal:** record and follow gum health tooth by tooth.

- **Tasks:** dental chart → *Periodontal chart*: a new exam on an editable visit records, per permanent tooth, probing
  depth and gingival margin at six sites (MB, B, DB / DL, L, ML; mesial towards the midline in the layout), bleeding on
  probing and plaque per site, mobility and furcation (0–3); teeth missing on the dental chart are greyed out and not
  saved; a digit typed moves to the next site. Exams are kept with a summary (teeth / sites, mean PD, mean CAL,
  bleeding %, plaque %, sites ≥ 4 and ≥ 6 mm, mobile / furcation teeth) and the shown exam is compared with the one
  before; read-only chart highlights deep pockets and bleeding.
- **Files:** `hms/dental.py` (`perio`, `perio_summary`, `SITES`), `templates/dental/perio.html`, `static/pages.js`
  (`#perioForm`), `MAX_FORM_PARTS` 2000 (a full chart posts ~900 fields).
- **DB:** `perio_exams`, `perio_teeth` (six columns per measure, flags as 6-character strings).
- **Tests:** missing tooth excluded, validation, stored sites / flags, summary figures, comparison with the previous exam.
- **Done when:** a periodontal exam can be recorded in one pass and compared over time.

---

## Phase 30 — Dental images, external labs, lab costs — done

**Goal:** keep X-rays with the dental chart, and run lab work through outside labs with known costs.

- **Tasks:** *X-rays and photos* on the dental chart: upload JPG / PNG / WEBP / PDF with type (list `dental_image_type`),
  teeth and date on an editable visit; gallery; remove = soft delete (Deleted Records). Dental Lab *Rate card*:
  in-house or an external lab (Vendor Master) per work type and material, per unit or per case. Acknowledging a case
  chooses who makes it and sets units and the expected cost. External cases skip technicians: *Send to lab* →
  try-ins from the lab (same doctor approval) → *Received back* with the lab's charge → dispatch to the doctor →
  fitted. In-house cases may enter the actual cost at dispatch. *Lab costs*: per lab, expected vs actual, for cases
  sent in a period. Lab invoices are not posted to Payables (no supplier-invoice wiring).
- **Files:** `hms/dental.py` (images), `hms/dental_lab.py` (`expected_cost`, `send_out`, `receive_back`, `rates`,
  `costs`), templates `dental/chart.html`, `dental/lab_case.html`, `dental/lab_rates.html`, `dental/lab_costs.html`.
- **DB:** `dental_images`, `dental_lab_rates`; `dental_lab_orders` lab_type, vendor_id, units, expected / actual cost,
  sent_out_*, received_back_*.
- **Tests:** image type / file checks, serve, soft delete; rate card uniqueness; expected cost per tooth; external
  flow (no technicians, must be received back) and in-house actual cost; cost report totals.
- **Done when:** a case can go to an outside lab and the lab spend per lab is visible.

---

## Phase 31 — ER: quick registration, ER board, bays — done

**Goal:** an emergency patient is registered and on the board in seconds, even unknown.

- **Tasks:** new module *Emergency* (menu `er_board`: view / register / edit). *Quick registration*: names optional
  (empty = unknown patient, placeholder "Unknown Male ~30", `patients.unidentified`), gender, estimated age (date of
  birth 1 July of that year, `estimated_age`) or date of birth, mobile (name + mobile duplicate check), ER doctor
  (doctors with an ER-based encounter type), arrival mode, bay, brought by, complaint; creates the patient (normal MRN)
  and the ER visit through `create_encounter` (self pay, consultation bill). *ER board*: open ER visits, not triaged
  first, then triage level (latest `vitals.triage_level`), then arrival; waiting time, red when over the level's limit
  (2: 10, 3: 30, 4: 60, 5: 120 min) until the EMR is completed; counts per level; bay changed in place (list `er_bay`,
  one open visit per bay); links to triage / vitals (back to the board), the chart and *Identify*; reloads every minute
  unless a field has focus. *Identify* fills in the real name, gender, date of birth and mobile (MRN and records kept;
  merging records is not built). Patient page: *Unidentified* badge.
- **Upgrade:** `er_board` granted to users with encounters view / create / edit (create → register) and view to users
  with Vitals view.
- **Files:** `hms/er.py`, `templates/er/*.html`, `static/pages.js` (`#erBoard`), `static/style.css`.
- **DB:** `patients.unidentified`, `estimated_age`; `encounters.er_bay`, `er_arrival_mode`; dropdown list `er_bay`.
- **Tests:** validation, unknown patient + visit + bill, bay clash and move, board order / late / counts, identify,
  menu needed, upgrade grant.
- **Done when:** the ER sees every patient by urgency and waiting time.

---

## Phase 32 — ER disposition, ER → admission — done

**Goal:** every ER visit ends with a recorded disposition; admission flows from the ER to ADT.

- **Tasks:** *Disposition* from the board: Discharged, Transferred out, LAMA, Absconded, Deceased, each with a
  required note; closes the visit through `encounters.close` (frees the bay; the reopen-until-23:59 rule applies);
  Deceased also sets `patients.patient_status` Deceased. Admission: the chart's *Request admission* defaults to
  priority Emergency on an ER visit; while the request waits the board shows *Admission requested* and other
  dispositions are refused; ADT admitting the request (`er.admitted_from_request`) records Admitted and closes the ER
  visit. (Phase 33: cancelling that admission before arrival reopens the ER visit.) Board: *Left the ER today* with
  disposition and note.
- **Files:** `hms/er.py` (`DISPOSITIONS`, `set_disposition`, `admitted_from_request`), `hms/ipd/adt_views.py`,
  `templates/er/disposition.html`, `templates/er/board.html`, `templates/ip/_chart_panel.html`.
- **DB:** `encounters.er_disposition`, `er_disposition_note`, `er_disposition_at`, `er_disposition_by`.
- **Tests:** validation, LAMA closes and frees the bay, no second disposition, Deceased status, Emergency priority
  preselected, waiting request blocks, ADT admit records Admitted and empties the board.
- **Done when:** nobody leaves the ER without a disposition.

---

## Phase 33 — ER → IP: ADT acknowledgement, bed move, ER charges on the IP account — done

**Goal:** an ER admission reaches ADT as a notification, the patient moves from the bay to the bed, and the ER charges
continue on the IP account.

- **Tasks:** *Acknowledgement* (information only, never a gate): admission requests from an ER visit show a red header
  badge "🚑 n ER admissions to acknowledge" to users with Admission Requests (`er.unacknowledged_count`); *Acknowledge*
  on the request list (action `adt_requests:acknowledge`, granted on upgrade with view) records who and when; admitting
  acknowledges too. ER board: "ADT acknowledged 14:05 · name" or "Waiting for ADT · n min". *Bed move*: after ADT
  admits, the ER visit is closed (Admitted) but its bay stays held, listed under *Admitted, waiting to move to the
  ward* with the bed, until the ward nurse marks the patient arrived in the bed. *Charges* (`er.transfer_charges`, in
  the admit transaction): unbilled ER orders are posted to the IP account; ER bills with nothing paid and no discount
  move there line by line (`bill_items.from_bill_id`, `er_encounter_id`, "from ER" on the account), the old bill is
  Cancelled "Transferred to IP account IPB…" (`transferred_to_bill_id`; orders and medicines repointed; dispense
  batches stay with their lines); paid / part-paid / discounted ER bills stay as issued, are listed on the IP account
  and their balance counts in billing clearance. *Cancel admission* (`er.admission_cancelled`): the lines go back,
  bills are restored, posted orders are unbilled again; before arrival the ER visit reopens in its bay. An admitted ER
  visit is not editable any more, and the OP pharmacy refuses to dispense on it (Inpatient Panel instead).
- **Files:** `hms/er.py`, `hms/ipd/adt_views.py`, `hms/ipd/__init__.py` (`open_account` `er_bills`, `REQ_SQL`),
  `hms/encounters.py` (`editable`), `hms/pharmacy.py`, templates `base.html`, `ip/requests.html`, `ip/account.html`,
  `ip/_account_lines.html`, `er/board.html`.
- **DB:** `admission_requests.acknowledged_at` / `acknowledged_by`, `bills.transferred_to_bill_id`,
  `bill_items.from_bill_id` / `er_encounter_id`.
- **Tests:** badge and acknowledgement, admit moves 3 bills and posts 1 order with the paid bill kept, IP total =
  ER charges, account labels, bay held, admitted visit not editable, cancel restores bills and reopens the visit,
  arrival frees the bay.
- **Done when:** an ER patient is admitted without re-billing anything and ADT knows they are coming.

---

## Phase 34 — ER verbal orders, trauma / medico-legal flags, Code Blue log — done

**Goal:** finish the ER module's working tools.

- **Tasks:** *ER verbal orders* (`/nursing/verbal/er/<eid>`, from the board): the verbal-order engine split into
  `_place_services` / `_add_medicine`; on an open, editable ER visit services stay on the visit unbilled (front office,
  or the IP account at admission) and medicines go Pending to the Outpatient Panel; `verbal_orders.admission_id` is
  NULL; same read-back, allergy / interaction checks and doctor's verification queue; refused once the visit is
  closed or admitted. *Flags* (`er.details`): trauma; medico-legal case with MLC number and the police intimation
  (required; an MLC can't be unmarked); badges on the board. *Code Blue* (`er_code_blue`): called from the visit's
  page (time and bay logged, one running at a time), ended with outcome (ROSC / stabilised, death, to ICU / OT,
  false alarm), team leader, team and notes; a red banner on the board while running and *Code Blue today*.
  Also from the phase 33 review: the OP pharmacy list hides ER visits admitted to IP; tests for the dispensing guard
  and automatic acknowledgement on admit.
- **Files:** `hms/verbal_orders.py`, `hms/er.py`, templates `verbal/patient.html`, `er/details.html`, `er/board.html`.
- **DB:** `verbal_orders.admission_id` nullable (table rebuilt on upgrade); `encounters.er_trauma`, `er_mlc`,
  `er_mlc_no`, `er_mlc_note`; `er_code_blue`.
- **Tests:** ER verbal service / medicine, read-back, MLC rules, Code Blue start / duplicate / end validation / board,
  verbal order carried to the IP account at admission, no ER verbal orders after admission.
- **Done when:** the ER works its patients without leaving the module.

---

## Phase 35 — ADT: ward / room gender check — done

**Goal:** a patient is never put in a ward or shared room of the other gender.

- **Tasks:** Bed Master: units / wards and rooms take *Any*, *Male only* or *Female only* patients (`gender`;
  refused while a patient of the other gender is admitted there). `ipd.gender_problem` (hard rule) refuses a bed
  when its unit / room is set to the other gender; patients recorded as neither male nor female aren't refused.
  A shared room set to Any only *prefers* one gender (`ipd.gender_note`): a bed there next to a patient of the other
  gender is listed after the others, marked "Other gender in the room – only if no other bed", and can still be
  chosen; admitting (also from the ER) or transferring into it shows a note to move the patient later. Admission and
  transfer check on the server; the pickers (`ipd.beds_for`) list preferred beds first, noted ones next and disable
  the refused ones with the reason.
- **Upgrade:** units named "Female / Women…" become Female, "Male / Men…" Male; the rest Any. The demo seed sets
  Male Ward / Female Ward.
- **Files:** `hms/ipd/__init__.py`, `hms/ipd/adt_views.py`, `hms/ipd/setup.py`, templates `ip/admit.html`,
  `ip/admission.html`, `ip/setup.html`. Tests: `admit_for_test` puts a woman in F-01.
- **Done when:** ADT can't admit or transfer across genders by mistake.

---

## Phase 36 — Merging patient records — done

**Goal:** fold a duplicate record (typically an unknown ER patient later found to be registered) into the real one.

- **Tasks:** Front Office → *Merge Records* (menu `patient_merge` view / merge, granted by hand): compare two records by
  MRN with the rows each holds; the merge needs a reason and a confirmation. Every column pointing at a patient is
  listed in `merge.MOVE` (visits, appointments, bills, orders, samples, results, notes, diagnoses, medicines, vitals,
  allergies and overrides, admissions and requests, verbal orders, indents, dental, IVF couples / cycles, documents,
  insurance, photos) and its rows move to the kept record; copied text is not rewritten. The kept record's empty fields
  are filled from the duplicate (never the placeholder name; estimated date of birth with its flag), VIP / priority
  combined, Deceased kept, NKA cleared if allergies came over. The duplicate is soft-deleted with `merged_into_id`:
  its page redirects, its MRN finds the kept record in the patient search, Deleted Records won't restore it.
  `patient_merges` logs the row ids moved. Refused: the same record, a merged / deleted one, the unknown record as the
  one kept, different genders, both with a current admission, both with a waiting admission request, both in an
  active IVF couple. An open ER visit is no obstacle (the usual case). After the merge the moved active medicines are
  checked against the kept patient's allergies (warning), and a moved current admission reminds to reprint the
  wristband. Entry points: patient page *Merge duplicate…*, and *Identify* on the ER board when the details match a
  registered patient.
- **Files:** `hms/merge.py`, `templates/patients/merge.html`, `hms/patients.py` (redirect, search), `hms/recycle.py`,
  `hms/er.py` / `templates/er/identify.html`.
- **DB:** `patient_merges`; `patients.merged_into_id`, `merged_at`, `merged_by`, `merge_reason`.
- **Tests:** a live-database scan fails when a patient column isn't in `merge.MOVE` / `NOT_MOVED`; merging an unknown
  ER patient (open visit, vitals, order, medicine, document) into a registered one leaves no row on the duplicate,
  fills the phone, warns about the allergy, redirects, finds by old MRN, refuses restore; refusals; menu needed.
- **Done when:** one patient has one record, whatever happened at the door.

---

## Phase 37 — OT: tariff, surgery request, estimate — done

**Goal:** a surgery's price follows the procedure, anaesthesia, time, team and room – estimated at the request.

- **Plan (phases 37–41):** 37 tariff + request + estimate; 38 pre-anaesthesia check-up and consents; 39 theatre
  scheduling, OT list, ward pre-op checklist; 40 WHO checklist, anaesthesia record, operation note, recovery; 41 final
  charge from the operation record, OT store items, reports. Until 41, surgery services are still ordered and billed
  as before (nothing goes unbilled between phases); 41 switches surgery billing to the final charge.
- **Tasks:** Master → *OT Tariff* (`ot_tariff`, granted on upgrade to Service Master users): rules (assistant %,
  bilateral %, 2nd / further procedure %, emergency %, ASA III+ % on anaesthesia, recovery rate, which parts the room
  and emergency % apply to), room-category % (`ip_bed_categories.surgery_pct`, seeded semi-private 10 %, private 20 %),
  anaesthesia types (fixed or % of the surgeon fee; seeded GA 40 %, spinal 30 %, block 25 %, local + sedation 15 %,
  local 0), theatres (first hour + each started 30 min; OT 1 / OT 2 / Minor OT), procedure grade and usual duration.
  The surgeon fee is the Surgery service's price, a payer price list overriding it. `ot_tariff.compute` (shared by
  the estimate and, in phase 41, the final charge): bilateral, rank by fee 100 / 50 / 25, assistant and % anaesthesia
  on the reduced surgeon total, ASA extra, OT time, recovery, then room and emergency as separate lines; each line
  states its arithmetic; the values used are returned as a snapshot. EMR chart → *Request surgery* (`otdoc`, consult):
  up to five procedures with side and primary, diagnosis, surgeon / assistant, urgency (Emergency preset from an ER
  visit), planned date / minutes, planned anaesthesia, theatre, expected room (from the current admission), blood,
  implants, equipment; the estimate (lines + snapshot) is saved on the request, recalculated only on request; A4
  estimate print; edit / cancel while planned. New module *Operation Theatre* → *Surgery Requests* (`ot_requests`,
  granted by hand). Merge moves `ot_requests`.
- **Files:** `hms/ot_tariff.py`, `hms/ot.py`, templates `ot/*.html`, `emr/chart.html`.
- **DB:** `ot_tariff`, `ot_theatres`, `ot_anaesthesia_types`, `ot_requests` (every status of phases 38–41 in its CHECK),
  `ot_request_procedures`; `services.surgery_grade` / `surgery_minutes`, `ip_bed_categories.surgery_pct`.
- **Tests:** a hand-calculated example (216,870) and a local-anaesthesia day case; request validation, estimate,
  nothing billed, tariff change kept until recalculated, edit with a second procedure and assistant, list, print,
  cancel.
- **Done when:** the surgeon can tell the patient what the operation will cost, with the working shown.

---

## Phase 38 — OT: pre-anaesthesia check-up, consents — done

**Goal:** no operation is scheduled before the anaesthetist has passed the patient and the consents are signed.

- **Tasks:** Operation Theatre → *Pre-anaesthesia Check* (`ot_pac` view / create, blueprint `otpac`, granted by hand):
  requests to assess (none yet / deferred) and assessed; the check-up records the anaesthetist, conditions, history,
  current medicines, airway (Mallampati required), vitals, investigations reviewed, ASA 1–6 (+ E), the decision and
  plan. Fit / Fit with high risk (reason) → request *PAC done* with the planned anaesthesia and ASA, estimate
  recalculated (ASA III+ extra); Deferred (reason) → stays Requested; Unfit (reason) → Postponed. Every check-up is
  kept; the latest counts. Consents (`ot_pac.py`): surgery always, anaesthesia unless the planned type doesn't need
  one (`ot_anaesthesia_types.consent_needed`, local anaesthesia off), blood transfusion when blood is arranged;
  prepared (text copied from `ot_consent_templates`), printed (A4, audited), recorded signed (signer, relation,
  witness, doctor, date) or withdrawn (reason). The surgeon handles surgery / blood consents on the request, the
  anaesthetist the anaesthesia consent on the check-up. `ot_pac.readiness()` lists what is missing; the request and
  the OT list show it ("Ready to schedule"); phase 39 will require it to book the theatre.
- **Files:** `hms/ot_pac.py`, `hms/ot.py`, templates `ot/pac_list.html`, `ot/pac.html`, `ot/_consents.html`,
  `ot/consent_print.html`, `ot/request.html`, `ot/list.html`, `ot/tariff.html`.
- **DB:** `ot_pac`, `ot_consent_templates` (seeded), `ot_consents`; `ot_requests.asa`, `ot_anaesthesia_types.consent_needed`.
- **Tests:** validation, deferred / high risk (estimate with ASA III) / unfit, consent preparation and duplicates,
  who may record which consent, withdraw, print, readiness; local anaesthesia needs no anaesthesia consent.
- **Done when:** the request says plainly what is still missing before it can go on the theatre list.

---

## Phase 39 — OT: scheduling, OT list, ward pre-op checklist — done

**Goal:** operations are booked into theatres without clashes, and the ward sends the patient ready.

- **Tasks:** Operation Theatre → *OT Schedule* (`ot_schedule` view / edit, blueprint `otsched`, granted by hand): the
  day's list per theatre (time, patient, operation, surgeon / assistant, anaesthetist, scrub nurse, ward pre-op
  status, emergency bookings) and the requests waiting with their readiness. *Book* a ready request (check-up fit,
  consents signed) into a theatre at a start time for its duration with the anaesthetist and team → Scheduled;
  refused when the theatre or the surgeon is busy then, or the IVF Lab has booked a room of the same name; an
  Emergency that isn't ready may be booked with the reason recorded (`schedule_override`). Reschedule while
  Scheduled; *Postpone* with a reason clears the booking (and an unsent checklist). Nursing → *Pre-op Checklist*
  (`ot_preop` view / edit, blueprint `otpreop`, granted by hand): scheduled operations of the day and the next; eight
  checks (identity band, site marked, fasting, jewellery / dentures, investigations, premedication, bladder, gown),
  pre-op vitals and note, with the consents, fasting order and premedication shown from the records; *Send to OT*
  needs every check, vitals and signed consents (an emergency booking may go with a note of what is missing).
  Consent texts are editable in the OT Tariff (version raised on change).
- **Files:** `hms/ot_schedule.py`, templates `ot/schedule.html`, `ot/book.html`, `ot/preop_list.html`, `ot/preop.html`,
  `ot/tariff.html`, `ot/request.html`.
- **DB:** booking columns on `ot_requests`; `ot_preop`.
- **Tests:** not ready refused, booking, surgeon clash in another theatre, theatre clash, IVF room clash, schedule
  page, emergency booking with reason, checklist save / missing items / send / already sent / emergency note,
  postpone.
- **Done when:** the OT list for tomorrow is clash-free and every patient arrives checked.

---

## Phase 40 — OT: WHO checklist, anaesthesia record, operation note, recovery — done

**Goal:** the operation itself is recorded step by step, safely, with the times the charge will use.

- **Tasks:** Operation Theatre → *Theatre Cases* (`ot_case` view / edit, blueprint `otcase`, granted by hand): list of
  booked / in-theatre / recovery / today's completed operations; one page per operation with five steps in order –
  *Sign in* (WHO: identity, site, machine and drugs, oximeter, allergies, airway, blood-loss risk; needs the ward to
  have sent the patient, or an emergency booking) → request *In OT*; *Time out* (team, confirmation, critical events,
  imaging, antibiotic given with detail or not applicable, incision time); *Anaesthesia record* (type actually given,
  airway, agents and drugs, start / end, crystalloid, colloid, blood, blood loss, urine) and a timed vitals chart
  (BP, pulse, SpO2, EtCO2); *Operation note* (the procedures actually done with side – used by the final charge –
  findings, details, complications, implants, specimens, drains, end of surgery); *Sign out* (procedure recorded,
  specimens, equipment, recovery concerns, counts correct or the discrepancy, time out of theatre) → *Recovery*;
  *Recovery* (vitals with pain and Aldrete, discharge to ward / ICU / home / day-care ward, Aldrete ≥ 9 except ICU)
  → *Completed*. Times may be charted afterwards but must follow each other; minutes in theatre = out − in.
- **Files:** `hms/ot_case.py`, templates `ot/cases.html`, `ot/case.html`; Jinja filter `fromjson`.
- **DB:** `ot_cases`, `ot_case_procedures`, `ot_case_vitals`.
- **Tests:** ward first, every step in order with its checks, antibiotic, anaesthesia record, intra-op vitals, times in
  order, procedures done differing from the plan, counts, recovery Aldrete gate, statuses In OT → Recovery → Completed.
- **Done when:** every operation has a complete WHO checklist, anaesthesia record and operation note.

---

## Phase 41 — OT: final charge, implants and consumables, reports — done

**Goal:** the surgery is charged from what actually happened, once, on the right bill.

- **Tasks:** Operation Theatre → *OT Charges* (`ot_billing` view / edit, blueprint `otbill`, granted by hand): operations
  signed out, to charge and charged. The charge runs `ot_tariff.compute` with the procedures done, the anaesthesia
  given, the booked theatre and the minutes in theatre, the assistant, ASA, urgency Emergency, and the bed category of
  a current admission, under the payer's price list; the page shows each line with the tariff amount and the estimate
  given. Billing may change amounts (reason required when anything differs) and posts once (`ot_charges`, request
  unique): onto the running IP account when admitted (refused after the final bill) or onto a new day-case Services bill
  of the request's visit; lines `service = 'surgery'`. Implants and consumables are then issued from a chosen store
  onto the same bill (`pharmacy.issue_line`, first expiry first, payer's item price; `ot_charge_items`). Cancelling
  that bill (`billing.cancel`) returns the implants to stock and releases the charge, so the operation can be charged
  again. *OT Reports*
  (`ot_reports`): by theatre and surgeon (cases, emergencies, minutes, average, charged), postponed / cancelled with
  reasons. Surgery services are no longer plain orders: `orders.service_lines` refuses the Surgery category, the
  pickers (`search_services`, `categories_list(active_only=True)`) leave it out – existing surgery orders stay as
  they were.
- **Files:** `hms/ot_billing.py`, `hms/orders.py`, `hms/services.py`, templates `ot/charges.html`, `ot/charge.html`,
  `ot/reports.html`.
- **DB:** `ot_charges`, `ot_charge_items`.
- **Tests:** not before the sign out; day-case charge from the record (102,500) with a changed line and reason, bill
  type / net / visit, no second posting, implant short / issued and stock, report; an inpatient's charge on the IP
  account with the room-category line; plain surgery orders refused and hidden from the picker.
- **Done when:** a surgery's bill follows its operation record, not a fixed price.

---

## Phase 42 — Insurance & Claims — done

**Goal:** insurers approve planned high-value care (OT surgery, IVF cycles, admissions) before treatment, and
insurance bills are submitted in claims and reconciled to final settlement.

- **Tasks:** new module *Insurance & Claims* (`hms/insurance.py`, blueprints `preauth` /insurance/preauth, menu
  `ins_preauth` view / create / edit / approve / cancel; `claims` /insurance/claims, menu `ins_claims` view / create /
  edit / approve / cancel / print).
  1. *Pre-authorisation* (`insurance_preauths`, `PA…`): created from an OT surgery request (pulls `estimate_total` and
     `estimate_json` lines), an IVF cycle (pulls `ivf_billing.package_estimate` under the cycle's payer price list), an
     admission, an encounter, or manually; Draft → Submitted → Approved / Partly approved / Info requested / Rejected /
     Cancelled; approval records `approval_no`, `approved_amount` and validity dates; OT request, IVF cycle and IP account
     link directly to pre-auth.
  2. *Claims* (`insurance_claims`, `insurance_claim_bills`, `CLM…`): groups one or more unpaid / partly paid Insurance
     bills of a patient and policy (IP bills only after the final bill is prepared; a bill cannot sit on two active
     claims; `billing.cancel_bill_view` refuses cancelling a claimed bill), optionally linked to an approved pre-auth;
     ICD-10 diagnoses auto-filled from the bills' encounters; Draft → Submitted → Partly settled / Settled / Denied /
     Cancelled; A4 printable claim statement (`print`).
  3. *Reconciliation* (`insurance_remittances`, `insurance_remittance_lines`): records insurer remittances (mode,
     reference, date, per-bill paid and disallowed amounts with denial reason); each paid line posts a real row in
     `payments` and runs `billing.recalc` so bill totals and statuses stay exact; disallowed balances can be written off
     onto `bills.discount` (`writeoff`) or left for patient / appeal; payer reconciliation and ageing report
     (`0–30`, `31–60`, `61–90`, `90+` days) per insurance company.
- **Upgrade:** `ins_preauth` and `ins_claims` granted to existing `billing` / `ip_billing` holders; `merge.MOVE` moves
  `insurance_preauths` and `insurance_claims`.
- **Files:** `hms/insurance.py`, `templates/insurance/*.html`, `hms/ivf_billing.py`, `hms/billing.py`, `hms/merge.py`,
  `hms/modules.py`, `hms/inventory.py`, `hms/schema.sql`, `hms/db.py`, `hms/__init__.py`.
- **Tests:** OT estimate → pre-auth → submit → partly approve; IVF cycle package estimate → pre-auth; claim creation,
  double-claim guard, IP unfinalised guard, bill cancel guard; remittance posts real payments + recalc + bill
  invariants, partial settlement + write-off, denied claim releases bills, reconciliation ageing, patient merge, access
  and upgrade grants.
- **Done when:** pre-authorisation uses OT / IVF estimates, and claims reconcile insurer remittances directly into
  the hospital's bill ledger.

---

## Phase 43 — Reports & BI — done

**Goal:** hospital leadership and department managers see operational, clinical and financial KPIs in one module.

- **Tasks:** new module *Reports & BI* (`hms/reports.py`, blueprint `reports` /reports, five menus granted by hand:
  `bi_overview` Executive Summary, `bi_occupancy` Bed Occupancy & ALOS, `bi_er` ER Waiting Times, `bi_revenue`
  Revenue & Collections, `bi_ivf` IVF Outcomes; each with `view` and `print`, plus CSV download).
  1. *Executive Summary* (`/reports/`): period KPIs across OP / ER / IP activity, bed occupancy %, ALOS, ER wait to
     doctor, revenue billed vs collected, insurance claims, OT cases and IVF pregnancy rate.
  2. *Occupancy & ALOS* (`/reports/occupancy`): patient-days vs available bed-days from `bed_stays` (excluding Held /
     Temporary stays) by nursing station and bed category, daily / monthly trend, ALOS on discharges, 30-day
     readmission rate and in-hospital mortality rate.
  3. *ER Waiting Times* (`/reports/er`): wait to triage, wait to doctor / EMR completion and total ER stay by triage
     level against `er.WAIT_WARN_MIN` targets, disposition split, trauma / MLC / Code Blue counts.
  4. *Revenue & Collections* (`/reports/revenue`): bills by bill type, payer type, insurance company and department;
     actual cash collected and refunds by payment mode from `payments`; insurance claim activity.
  5. *IVF Outcomes* (`/reports/ivf`): cycles by type and female age group (`< 30`, `30–34`, `35–37`, `38–40`, `> 40`),
     transfers, positive beta hCG rate, clinical pregnancy rate, freeze-all, donor use and embryology yield.
- **Files:** `hms/reports.py`, `templates/reports/*.html`, `hms/modules.py`, `hms/__init__.py`.
- **Tests:** occupancy / ALOS / 30-day readmission / mortality math; ER wait times and target compliance; revenue
  totals by type / payer / payment mode; IVF outcome rates by cycle type and age group; CSV exports, print audit, and
  access control.
- **Done when:** all five BI reports compute accurate metrics from live clinical/billing data and export/print cleanly.

---

## Phase 44 — Surgery packages per payer — done

**Goal:** an insurer or corporate client that pays a flat price per operation is billed that price, not the itemised
tariff.

- **Tasks:** Master → *Price Lists* → tab *Surgery packages*: a package price per Surgery service in the payer's list
  (empty = no package; other services are ignored; copying a list with ± % copies them). `ot_tariff.compute` – so the
  estimate, recalculation, insurance pre-authorisation and the final charge alike – uses the package when the payer's
  list in force has one for the procedure and the operation is that single procedure, Left / Right / not sided: one
  line *Surgery package – …* that replaces the surgeon, assistant, anaesthesia, OT time, recovery and room / emergency
  surcharges, whatever the minutes, ASA or urgency. With several procedures or bilateral, the itemised tariff applies and
  the estimate / charge page shows why (`package_note`). The snapshot keeps the itemised lines and total for
  comparison. Implants, consumables, medicines, investigations and bed charges stay extra; billing can still change
  the line with a reason; a later change of the package doesn't touch posted charges.
- **Not covered:** packages that include days of stay (bed charges come from the IP account), multi-procedure or
  bilateral package prices, a package per room category.
- **Files:** `hms/ot_tariff.py` (`package_for`), `hms/price_lists.py` (`surgery_package`, tab, copy),
  templates `master/price_list_view.html`, `ot/_estimate_table.html`, `ot/charge.html`.
- **DB:** `price_list_surgery_packages`.
- **Tests:** tab and save (Surgery services only), Corporate estimate = package with the itemised comparison, final
  charge = package after 170 min, implant on top, price change after posting, copy + 10 %; two procedures and
  bilateral fall back with the reason, a sided package applies.
- **Done when:** a Corporate appendectomy is estimated and billed at the agreed package.

---

## Phase 45 — Patient identifiers and practitioner licences — done

**Goal:** one record per person, matched on national identifiers (Saudi requirements: MPI, NPHIES / Yaqeen
readiness), and no patient booked with a practitioner whose licence has lapsed (MOH / SCFHS).

- **Patient identifiers** (`hms/identity.py`): document types *Saudi National ID* (10 digits, starts with 1, Luhn check
  digit), *Iqama* (starts with 2, check digit), *Border Number* (digits only) and *GCC ID* added to the Document type
  list; generic types (National ID, Passport, Aadhaar…) keep no format rule, so other countries' setups are unaffected.
  Saudi-type numbers are stored normalised and unique: registration, edit and ER *Identify* (new optional ID fields)
  refuse a number already on another patient, naming the MRN and pointing to Merge Records; other types ask for
  'Register anyway'. Unchanged rows aren't checked again (old data stays editable); an expired document is a warning.
- **Practitioner licences**: `practitioner_licences` on employees (SCFHS / MOH, number, classification, specialty,
  validity, recorded by; renewals keep the history; remove = entered in error). `identity.licence_problem(db,
  doctor_id, day)` refuses, for the doctor's login, a licence expired (or not yet valid) on the appointment / visit /
  admission day: `encounters.create_encounter` (walk-in, check-in, ER, IVF), appointment booking, ADT admit. A missing
  licence is allowed unless *Licence required for doctors* is set (`compliance_settings`). Personnel → Employees →
  *Licences*: expired, missing, expiring within the warning days (60); the employee page shows the licence and a note
  when its specialty differs from the doctor's specialization.
- **Not covered:** checking numbers against Yaqeen / Absher or licences against SCFHS (external services); a
  merge-candidates list for duplicates already on file; secondment limits, medical director roles.
- **Files:** `hms/identity.py`, `hms/patients.py`, `hms/er.py`, `hms/encounters.py`, `hms/appointments.py`,
  `hms/ipd/adt_views.py`, `hms/employees.py`, `hms/fields.py`; templates `employees/form.html`,
  `employees/licences.html`, `employees/index.html`, `er/identify.html`.
- **DB:** `practitioner_licences`, `compliance_settings`.
- **Tests:** check digit vectors, format errors, normalised storage, Saudi duplicate refused even with confirm,
  passport confirm, own numbers on edit, someone else's Iqama refused, old bad number editable, expired warning,
  deleted patient's number free, ER Identify; licence expired refuses check-in / booking / admission, renewal, booking
  after expiry, list statuses, duplicate licence number, licence-required setting.
- **Done when:** a second registration with the same Iqama is impossible and a doctor with a lapsed licence can't be
  booked.

---

## Phase 46 — NCA ECC: audit trail, record views, idle timeout, two-step sign-in — done

**Goal:** the Essential Cybersecurity Controls a Saudi hospital is audited on: who did and saw what (unalterable),
sessions that end when unattended, and a second sign-in factor.

- **Audit trail** (`hms/security.py`): `audit()` now writes the client address, an optional detail and an HMAC-SHA256
  hash chained to the previous row (key derived from SECRET_KEY, fingerprint kept); a GET takes the write lock itself
  so concurrent requests can't fork the chain. Triggers refuse UPDATE / DELETE; rows written before the chain (or
  reset by the one-time UTC→local migration) are hashed at start. `verify(db)` – User Management → *Audit Trail*
  (*Verify chain*, menu `audit_trail` view / edit, granted by hand) and `flask --app hms verify-audit` (prints the
  last hash to keep outside the database) – reports the first changed or removed row.
- **Record views:** the record pages in `security.VIEW_LOG` (patient record, EMR / dental charts, results and files,
  visits, admissions, MAR / I-O, bills, notes, IVF, OT, claims, lab / imaging reports) log `view` for the user, once per
  record within 10 minutes; lists and dashboards are not logged. The Audit Trail page filters by record.
- **Idle timeout:** `session["last_seen"]`, checked in `auth.load_user`; after `compliance_settings.idle_minutes`
  (default 30, 5–240) without activity the session ends (audited `idle_logout`). `common.js` reloads an unattended
  page as an automatic refresh (`?auto=1`, not activity) once the time has passed, and pings `auth.keepalive` while the
  user types. The ER board's reload is automatic too, so it signs out like any page.
- **Two-step sign-in:** TOTP (RFC 6238, standard library), enrolment from My account or – when the policy
  (`mfa_policy` Off / Administrators / Everyone) requires it – during sign-in; the key is shown for manual entry (no
  QR code); a used step is refused; wrong codes count towards the lockout; the key is part of the session stamp
  (enrolling or an admin reset ends other sessions); `users.mfa_reset` for a lost phone.
- **Not covered:** QR enrolment, recovery codes (an administrator resets instead), encrypting the database file (hosting:
  disk encryption), sending the chain's last hash off-site automatically.
- **Files:** `hms/security.py`, `hms/auth.py`, `hms/db.py`, `hms/users.py`, `hms/__init__.py`, `hms/modules.py`,
  `static/common.js`, `static/pages.js`, templates `mfa.html`, `mfa_setup.html`, `account.html`, `admin/audit.html`,
  `users/form.html`, `base.html`.
- **DB:** columns on `audit_log`, `users`, `compliance_settings`; triggers on `audit_log`.
- **Tests:** chain intact / CLI / page, triggers refuse, changed row and removed row found; views logged once, lists and
  404 not, every VIEW_LOG endpoint exists; idle sign-out, `?auto=1` not activity, keep-alive, shorter limit; RFC vectors,
  enrol, password → code, wrong code counted, next-step code, replay refused, pending expiry; policy enrolment at
  sign-in, can't turn off when required, admin reset ends the session; the UTC migration rebuilds the chain.
- **Done when:** an edited or deleted audit row is reported, an idle screen signs out and an administrator can require a
  second factor.

---

## Phase 47 — National code sets: SBS, SFDA, LOINC, ICD-10-AM — done

**Goal:** the codes NPHIES claims and data exchange need are on the masters, checked against the licensed lists.

- **Tasks:** Master → *Code Sets* (`hms/codesets.py`, menu `code_sets` view / create / edit, granted on upgrade to
  holders of ICD-10 Codes / Service Master): import the SBS, SFDA and LOINC lists (`code_catalogue`; CSV or tab, header
  picks the columns, update / retire options, up to 64 MB); codes on the Service Master (`sbs_code`), Item Master
  (`sfda_code`) and lab parameters (`loinc_code`), checked against the imported list (accepted unchecked while it is
  empty); coverage per list (coded / total, those without a code, codes not in the list). Diagnoses: `icd10_codes`
  gains `code_system` (rebuilt to unique per system and code, ids kept); the ICD-10 import and form pick the system;
  `compliance_settings.diagnosis_code_system` limits the EMR picker (switching to ICD-10-AM needs its codes);
  `encounter_diagnoses.code_system` is copied at save.
- **Not covered (NPHIES phase):** copying codes onto bill lines for claims; SBS codes for consultation fees and bed
  charges (no service row); LOINC on whole lab tests / panels; SNOMED CT; AR-DRG grouping.
- **Files:** `hms/codesets.py`, `hms/clinical_master.py`, `hms/services.py`, `hms/drugs.py`, `hms/diag_master.py`,
  templates `master/code_sets.html`, `master/icd10.html`, `master/services.html`, `master/drug_items.html`,
  `diag/master_lab_test.html`.
- **DB:** `code_catalogue`; columns above; `icd10_codes` rebuild (`_rebuild_for` needle `UNIQUE (code_system, code)`).
- **Tests:** unverified code before import, header detection (also `LOINC_NUM`), duplicates, update, retire, unknown code
  refused, coverage, SFDA / LOINC on their forms; ICD-10-AM: switch refused without codes, AM import beside WHO codes,
  picker per system, diagnosis keeps its system, old table rebuilt with ids and links kept.
- **Done when:** a service, medicine and lab result can carry its national code and the doctor codes in ICD-10-AM.

---

## Phase 48 — ZATCA e-invoices (generation side) — done

**Goal:** bills become ZATCA Phase 2 tax invoices – the part that doesn't need ZATCA onboarding.

- **Tasks:** Master → *E-invoicing (ZATCA)* (`hms/einvoice.py`, menu `einvoicing` view / edit, granted by hand): seller
  name EN / AR, VAT number (15 digits, 3…3), CR, national address, VAT rate, on / off (off by default). Prices stay
  VAT-inclusive: the invoice splits VAT out of the bill's net; totals never change. *Issue tax invoice* on a bill
  (Simplified to the patient, or Standard to a buyer with a VAT number); automatic at IP billing clearance for self-pay
  patients (after the final bill and any discount). Refused for a running bill (IP before clearance, IVF bill of an
  open cycle). Each document: UBL 2.1 XML (ProfileID reporting:1.0, InvoiceTypeCode 388 / 381 with name 0200000 /
  0100000, ICV, PIH, seller / buyer, VAT subtotals, totals with PayableRoundingAmount, lines), counter without gaps,
  previous hash (first = ZATCA's published value), own hash (SHA-256 base64 of the canonical XML without QR), QR TLV
  (seller, VAT number, time, total, VAT, hash). VAT: medicines Z `VATEX-SA-35`; a Saudi citizen (nationality Saudi +
  Saudi National ID, named as buyer) Z `VATEX-SA-HEA` – refused without the ID; else S 15 %; the bill discount is split
  per category. Once invoiced, `billing.recalc` refuses any change of gross / discount / net (payments still post);
  cancelling the bill or reopening the IP final bill issues a full credit note (381) referencing the invoice; an
  invoiced ER bill stays on ER→IP. Bill print: Arabic / English tax-invoice block; XML download; chain check.
- **Not covered (needs ZATCA onboarding or a decision):** cryptographic stamp (ECDSA, CSID certificate; QR tags 7–9),
  clearance / reporting to Fatoora, hash validation with ZATCA's SDK (Python canonicalises C14N 2.0, ZATCA specifies
  1.1), QR image (needs a QR library), VAT-exclusive pricing, partial credit / debit notes, deposit invoices; the
  zero-rating rules must be confirmed by the hospital's tax adviser.
- **Files:** `hms/einvoice.py`, `hms/billing.py`, `hms/ipd/billing.py`, `hms/er.py`, templates `master/einvoicing.html`,
  `billing/view.html`, `billing/print.html`.
- **DB:** `einvoice_settings`, `einvoices` (+ triggers).
- **Tests:** off by default; settings validation; issue → ICV 1 / first PIH / UUID, totals = net, XML parses, QR decodes;
  lock (discount refused, payment posts); second invoice chains, standard invoice needs a valid buyer VAT number;
  triggers; XML download; cancel → credit note referencing the invoice; Arabic print; chain check; citizen without /
  with ID (Z HEA, buyer NAT); medicine Z 35 + service S with the discount split; IP: refused before clearance, discount
  then clearance issues it, reopen credits it, re-clearance re-issues.
- **Done when:** a paid bill can be printed as a Simplified tax invoice whose XML, hash chain and QR data follow ZATCA's
  structure.

---

## Phase 50 — NPHIES foundation — done

**Goal:** prepare every clinical and financial record for CHI/NPHIES FHIR R4 messaging before sandbox onboarding, using a local mock transport so builders and validation can be exercised end-to-end offline.

- **Tasks:**
  1. SBS code mapping on Master → *Encounter Types* (`encounter_types.sbs_code`) and Master → *Bed Master → Bed Categories* (`ip_bed_categories.sbs_code`), checked with `codesets.check(db, "SBS", ...)` and surfaced in Master → *Code Sets*.
  2. Snapshot `bill_items.code_system` (`SBS` / `SFDA`) and `bill_items.item_code` across all billing entry points: consultations (`billing.consultation_code`), ordered services (`billing.new`, `ipd.post_orders`, `er.transfer_charges`), bed charges (`ipd.bed_charges`, `ipbilling.finalise`), medicines (`pharmacy.issue_line`), and OT surgery lines (`ot_tariff`, `ot_billing`); display code badges on `billing/_lines.html`.
  3. Master → *NPHIES* (`hms/nphies.py`, menu `nphies_setup`, granted on upgrade to `code_sets` holders): `nphies_settings` (provider NPHIES licence, CHI ID, mode `Mock` / `Sandbox` / `Production`, endpoint URL, timeout) and `nphies_payers` (insurance company → NPHIES payer ID and VAT number).
  4. Pure-Python FHIR R4 Bundle builders & CHI profile validator (`hms/nphies_fhir.py`): `MessageHeader`, provider/payer `Organization`, `Patient` (MRN + Saudi ID / Iqama / Border / GCC / Passport), `Practitioner` (SCFHS licence), `Coverage`, `Encounter`, `CoverageEligibilityRequest`, `Claim` (`use="preauthorization"` and `"claim"`), `Communication`, and `validate_bundle()` + `parse_response()`.
  5. Insurance & Claims → *NPHIES Messages* (`nphies_msg` /insurance/nphies, menu `nphies_messages`, granted on upgrade to `ins_claims` / `ins_preauth` holders; view logged in `security.VIEW_LOG`; `merge.MOVE` updated): `nphies_messages` log (`NPH…`), *Build & validate NPHIES bundle* on pre-authorisations and claims, JSON download, and pluggable dispatch (`MockTransport` simulator for offline/tests + `HttpTransport` via stdlib `urllib.request` for CHI Sandbox/Production).
- **Files:** `hms/nphies_fhir.py`, `hms/nphies.py`, `hms/encounter_types.py`, `hms/ipd/setup.py`, `hms/ipd/__init__.py`, `hms/ipd/billing.py`, `hms/billing.py`, `hms/er.py`, `hms/pharmacy.py`, `hms/ot_tariff.py`, `hms/ot_billing.py`, `hms/codesets.py`, `hms/insurance.py`, `hms/merge.py`, `hms/modules.py`, `hms/security.py`, `hms/inventory.py`, `hms/static/style.css`, templates `master/nphies.html`, `insurance/nphies_messages.html`, `insurance/nphies_view.html`, `billing/_lines.html`, `insurance/preauth_view.html`, `insurance/claim_view.html`, `master/encounter_types.html`, `ip/setup.html`, `master/code_sets.html`.
- **DB:** `nphies_settings`, `nphies_payers`, `nphies_messages` (+ indexes); `EXTRA_COLUMNS`: `encounter_types.sbs_code`, `ip_bed_categories.sbs_code`, `bill_items.code_system`, `bill_items.item_code`.
- **Tests:** `test_nphies_sbs_mappings_and_bill_line_snapshots`, `test_nphies_setup_payers_fhir_validation_and_mock_transport`, `test_nphies_migration_old_db`.
- **Done when:** bills snapshot SBS/SFDA codes, NPHIES payers and provider settings save cleanly, FHIR Bundles build and CHI-validate for pre-authorisations, claims, and eligibility, and `MockTransport` returns parsed `ClaimResponse` / `CoverageEligibilityResponse` payloads.

---

## Phase 51 — NPHIES transactions — done

**Goal:** connect daily registration, encounter, pre-authorisation, claim, and remittance workflows to NPHIES FHIR messaging (tested end-to-end against `MockTransport` until CHI sandbox credentials are onboarded).

- **Tasks:**
  1. Eligibility (`hms/nphies.py`, blueprint `elig` `/insurance/eligibility`, menu `ins_eligibility` view / create, granted on upgrade to `ins_preauth` and `encounters` holders; `insurance_eligibilities` `ELG…` in `merge.MOVE`): `check_eligibility` builds `CoverageEligibilityRequest`, sends via active transport (`MockTransport` evaluates policy expiry for `inforce`), stores outcome/benefits, and surfaces inline checks on Patient profile (`patients/view.html`) and Insurance encounters (`encounters/view.html`).
  2. Prior authorisation (`preauth_view.html`): `send_preauth` dispatches FHIR `Claim(use=preauthorization)` and applies `ClaimResponse` (`Approved` / `Partly approved` / `Info requested` / `Rejected` + `approval_no` / `approved_amount`), `poll_preauth` sends `Task(poll)` for deferred responses, and `communicate_preauth` sends `Communication` carrying clinical follow-up plus attached encounter clinical notes and authorised diagnostic results.
  3. Claims & reconciliation (`claim_view.html`, `claim_new.html`, `insurance.py`): `send_claim` submits FHIR `Claim(use=claim)`, `sync_claim_remittance` polls `PaymentReconciliation` / `ClaimResponse` and posts settlements/disallowances via shared `insurance.apply_remittance` (`payments` + `billing.recalc`) or marks `Denied` with CHI `denial_code`, and *Correct & resubmit* (`claims.new?resubmit_of=<cid>`) pre-fills denied claims and links `resubmitted_from_id`.
- **Files:** `hms/nphies_fhir.py`, `hms/nphies.py`, `hms/insurance.py`, `hms/patients.py`, `hms/encounters.py`, `hms/__init__.py`, `hms/modules.py`, `hms/db.py`, `hms/schema.sql`, `hms/merge.py`, `hms/inventory.py`, templates `insurance/eligibility.html`, `patients/view.html`, `encounters/view.html`, `insurance/preauth_view.html`, `insurance/claim_view.html`, `insurance/claim_new.html`.
- **DB:** `insurance_eligibilities`; `EXTRA_COLUMNS`: `insurance_preauths.nphies_status`, `insurance_preauths.nphies_msg_id`, `insurance_claims.nphies_status`, `insurance_claims.nphies_msg_id`, `insurance_claims.resubmitted_from_id`, `insurance_claim_bills.denial_code`.
- **Tests:** `test_nphies_eligibility_patient_encounter_and_expired`, `test_nphies_preauth_send_communication_and_poll`, `test_nphies_claim_send_remittance_sync_and_denial_resubmit`, `test_nphies_transactions_migration_old_db`.
- **Done when:** eligibility checks, prior auth dispatch/poll/communication, claim dispatch, remittance reconciliation into `payments`, and denial resubmission all work cleanly via UI and `MockTransport`.

---

## Phase 52 — Closed-loop medication administration (barcode MAR) — done

**Goal:** verify the Five Rights (Right Patient, Right Drug, Right Dose, Right Route, Right Time) at bedside by scanning the ADT patient wristband (MRN barcode) and the medicine package (Item Master barcode / GS1 GTIN), blocking mismatches and logging every warning and override.

- **Tasks:**
  1. Item Master barcodes (`hms/drugs.py`, `templates/master/drug_items.html`): add `barcode` (EAN-13, GTIN-14, or item barcode) with uniqueness (`uq_drug_items_barcode` including leading-zero GTIN-14 / EAN-13 normalisation), barcode search, and shared `parse_barcode()` extracting `(01)` GTIN-14, `(17)` expiry date, and `(10)` batch/lot from GS1 DataMatrix / GS1-128 labels.
  2. Closed-loop MAR five-rights check & logging (`hms/mar.py`): `five_rights_check()` evaluates Right Patient (wristband MRN), Right Drug (prescribed `item_id` / pharmacy dispensed `bill_items.item_id` / `dose_id` / `generic_id` and GS1 expiry), Right Dose, Right Route, and Right Time (grace / overdue windows); `POST /nursing/mar/<int:aid>/scan-check` verifies wristband and medicine scans interactively and logs every scan/warning/block in `mar_scan_logs`.
  3. Administration gating & audit (`hms/mar.py`, `templates/mar/patient.html`, `templates/mar/_dose.html`, `templates/mar/print.html`, `hms/static/mar_scan.js`): wrong patient wristband scans are hard-blocked even with an override reason; medicine, dose, route, or time warnings require an override reason recorded onto `med_administrations` and `mar_scan_logs` (`audit` actions `mar_scan_block`, `mar_scan_warn`, `mar_override`). Patient MAR shows the barcode verification panel, live Five-Rights pills, auto-opened matching dose form, verification badges, and the Barcode Scan & Warning Log.
- **Files:** `hms/drugs.py`, `hms/mar.py`, `hms/db.py`, `hms/schema.sql`, `hms/merge.py`, `hms/static/mar_scan.js`, `hms/static/style.css`, `hms/templates/master/drug_items.html`, `hms/templates/mar/patient.html`, `hms/templates/mar/_dose.html`, `hms/templates/mar/print.html`.
- **DB:** `mar_scan_logs` (+ `merge.MOVE`); `EXTRA_COLUMNS`: `drug_items.barcode`, `med_administrations.patient_scanned`, `med_administrations.patient_scan_code`, `med_administrations.med_scanned`, `med_administrations.med_scan_code`, `med_administrations.scanned_item_id`, `med_administrations.five_rights`, `med_administrations.barcode_warnings`, `med_administrations.override_reason`; unique index `uq_drug_items_barcode`.
- **Tests:** `test_item_master_barcode_and_gs1_parsing`, `test_closed_loop_mar_barcode_and_five_rights`, `test_closed_loop_mar_migration_old_db`.
- **Done when:** scanning a patient wristband and medicine barcode / GS1 GTIN verifies the Five Rights in the MAR, wrong-patient scans are blocked, warnings and overrides are logged and visible on the MAR and audit trail, and all existing non-scan MAR workflows stay working.

---

## Phase 53a — Early warning: NEWS2, escalation alerts, sepsis screen — done

**Goal:** score every adult vital-sign set with the National Early Warning Score 2 (Royal College of Physicians, 2017)
when it is saved, alert the doctor when the score calls for a response, screen for sepsis, and give nurses a board of
deteriorating patients per ward and in the ER (HIMSS EMRAM 5–6 clinical decision support, CBAHI recognition of the
deteriorating patient).

- **Scoring** (`hms/ews.py`, pure functions): NEWS2 Scale 1 –
  respiration rate (≤8 → 3, 9–11 → 1, 12–20 → 0, 21–24 → 2, ≥25 → 3), SpO₂ (≤91 → 3, 92–93 → 2, 94–95 → 1, ≥96 → 0),
  air or oxygen (oxygen → 2), systolic BP (≤90 → 3, 91–100 → 2, 101–110 → 1, 111–219 → 0, ≥220 → 3), pulse (≤40 → 3,
  41–50 → 1, 51–90 → 0, 91–110 → 1, 111–130 → 2, ≥131 → 3), consciousness (Alert → 0; new confusion, voice, pain,
  unresponsive → 3), temperature (≤35.0 → 3, 35.1–36.0 → 1, 36.1–38.0 → 0, 38.1–39.0 → 1, ≥39.1 → 2).
  Risk: 0–4 *Low*; a single parameter scoring 3 (total < 5) *Low-medium*; 5–6 *Medium*; ≥ 7 *High*. A set missing any
  of the seven inputs is *Incomplete* (no partial score); patients under 16 are *Not scored* (NEWS2 is not validated
  for children; no paediatric score in this phase). Observation interval shown from the risk: Low 0 → 12 h, Low 1–4 →
  4 h, Low-medium / Medium → 1 h, High → 15 min (continuous monitoring); a later set than that is *overdue*.
- **Sepsis screen:** positive when NEWS2 ≥ 5 and either the temperature is abnormal (≤ 36.0 or ≥ 38.1 °C) or the visit
  has an infection diagnosis (ICD-10 A00–B99, G00–G04, J09–J22, K65, L03, N10, N30, N39.0, T81.4). Computed when the
  set is saved.
- **New built-in vitals:** *Consciousness (ACVPU)* (select: Alert | New confusion | Voice | Pain | Unresponsive) and
  *Air or oxygen* (select: Air | Oxygen). Fresh databases seed them; existing ones get them in `migrate()` (insert by
  code if missing) and they are added to every category that already records respiration rate and SpO₂.
- **Stored with the set** (snapshot, never recomputed): `vitals.ews_score`, `ews_risk`, `ews_sepsis`, `ews_detail`
  (JSON: points per parameter, missing inputs), in `nursing.record` – the only place vitals are written.
- **Alerts** (`ews_alerts`, one per alerting set): raised for Low-medium, Medium, High or a positive sepsis screen,
  for the visit's doctor. Open → Acknowledged (doctor, action taken required). A newer alerting set of the same visit
  supersedes older open alerts (*Superseded*) and its summary names an earlier unacknowledged higher risk or sepsis flag; a non-alerting newer set leaves them open. A deleted set hides its alert
  (joined on `vitals.deleted = 0`) and re-opens the alerts it superseded.
- **Screens:** Nursing → *Early Warning* (`ews.board`, menu `nursing_ews`): the chosen station's inpatients or the open
  ER visits, highest risk first, with the latest score, parameter points, sepsis flag, next observations due / overdue
  and open alerts. EMR → *Early Warning Alerts* (`ews.doctor_list`, `ews.acknowledge`, menu `emr_ews` view /
  acknowledge; a doctor sees their own visits). Header badge for users who acknowledge; chart banner; the score in
  every vitals line, card and history table (`nursing/_vitals.html`) and on the ER board.
- **Access:** on upgrade `nursing_ews` view goes to `nursing_triage` view holders; `emr_ews` view / acknowledge to
  `emr_patients` view / consult holders.
- **Files:** `hms/ews.py` (new), `hms/nursing.py`, `hms/db.py`, `hms/schema.sql`, `hms/modules.py`, `hms/merge.py`,
  `hms/__init__.py`, `hms/emr.py`, `hms/er.py`, templates `ews/` (new), `nursing/_vitals.html`, `base.html`,
  `emr/chart.html`, `er/board.html`, `hms/static/style.css`.
- **DB:** `ews_alerts` (+ `merge.MOVE`); `EXTRA_COLUMNS` `vitals.ews_score`, `ews_risk`, `ews_sepsis`, `ews_detail`;
  built-in vitals `consciousness`, `oxygen`.
- **Tests:** score bands and boundaries, incomplete set, under 16, alert raise / supersede / acknowledge / delete,
  sepsis rule, board and access, migration of an old database.
- **Done when:** saving a complete adult set stores its NEWS2 score and risk, alerting sets reach the doctor (header,
  chart, list) until acknowledged, the board ranks deteriorating patients, and all existing vitals workflows still work.
- **Not in this phase:** SpO₂ Scale 2 (hypercapnic patients, needs a doctor-set flag), a paediatric score (PEWS),
  pregnancy (MEOWS), re-scoring a set when a diagnosis is added later, order sets (53b).

---

## Phase 53b — Order sets (CPOE) — done

**Goal:** let a doctor order a standard bundle – e.g. *Community-acquired pneumonia*, *Chest pain workup*, *Post-op
day 1* – in one step, with every service and medicine going through exactly the same rules as ordering it by hand
(HIMSS EMRAM 5–6 CPOE with order sets).

- **Master → Order Sets** (`order_sets.py`, blueprint `ordersets` /master/order-sets, menu `order_sets` view / create /
  edit): name (unique), description, optional department, optional diagnosis codes (ICD-10 prefixes, comma separated,
  e.g. `J18, J15` – used to suggest the set), active. Lines: services from the Service Master (qty, priority, note;
  surgery refused, as in ordering) and medicines from the drug masters (generic → recommended dose → optional brand, or
  typed) with dose, route, frequency, duration, instructions. Lines can be removed; a set used on visits is
  deactivated, never deleted.
- **Using a set** (blueprint `ordersetuse` /emr/order-sets on menu `emr_patients`, consult): *Use an order set* on the
  chart's Orders and Medications steps → the active sets, those matching the visit's diagnoses first (then the visit's
  department) → the set's lines, all ticked; the doctor unticks what isn't wanted and may change a service's priority.
  Applying:
  - services ticked go through `orders.service_lines` / `orders.place_services` as **one requisition**; a service
    already ordered in the visit or no longer available is skipped and named (the others are still placed); IP visits
    need `ipd.can_order` and post to the IP account (`ipd.post_orders`), as in `orders.place`;
  - each medicine goes through `emr.check_prescription`; a medicine that raises an allergy or interaction alert is
    **not** prescribed from the set – it is named so the doctor prescribes it from the Medications form and records the
    reason; the others are added like `emr.add_medication` (Pending for the pharmacy / Inpatient Panel);
  - the visit must be editable (open, or closed today and reopened); `service_orders.order_set_id` and
    `medications.order_set_id` record the set used (audit `apply_order_set`).
- **Access:** on upgrade `order_sets` view / create / edit go to holders of the same `form_templates` actions; the
  set master uses the shared service and drug pickers (`modules.PICKER_MENUS` = `ORDER_LOOKUP_MENUS` + `order_sets`; the
  patient allergy check stays on `ORDER_LOOKUP_MENUS`).
- **Files:** `hms/order_sets.py` (new), `hms/emr.py` (`insert_medication` helper shared with `add_medication`),
  `hms/modules.py`, `hms/db.py`, `hms/schema.sql`, `hms/__init__.py`, templates `order_sets/` (new),
  `emr/_orders.html`, `emr/chart.html`, `emr/_rx_form.html` (no patient check without `rx_pid`).
- **DB:** `order_sets`, `order_set_lines`; `EXTRA_COLUMNS` `service_orders.order_set_id`, `medications.order_set_id`.
- **Tests:** master create / lines / surgery refused / deactivate; applying on an OP visit (one requisition, medicines
  pending, set recorded), skipped duplicates, allergy / interaction medicine left out, unticked lines, closed visit
  refused, IP visit posting to the IP account, suggestion by diagnosis, privileges and upgrade grant.
- **Done when:** a doctor applies a set and gets the same orders and prescriptions, with the same prices, checks and
  billing, as ordering each line by hand, and nothing that needs a reason is ordered without one.

---

## Phase 54a — Incident reporting (CBAHI / JCI patient safety) — done

**Goal:** every member of staff can report an incident, near miss or unsafe condition in a minute, anonymously if they
choose, and the quality team investigates, analyses the root cause of sentinel events, tracks corrective / preventive
actions and closes each report with its lessons (CBAHI patient-safety standards, JCI IPSG / QPS).

- **Reporting** (`incidents.py`, blueprint `incidents` /quality/incidents; `incidents.report` and `incidents.mine` are
  `SIGNED_IN_ENDPOINTS`, linked from the user menu): kind (Incident / Near miss / Unsafe condition), category
  (dropdown list `incident_category`: medication, fall, patient identification, pressure injury, …), date / time
  occurred (not in the future), department and exact location, optional patient (MRN) and their open visit, harm
  (No harm / Mild / Moderate / Severe / Death), what happened (required), immediate action, people involved,
  *Report anonymously*. Number INC<year><seq>. An anonymous report stores no reporter and its audit row carries no
  user or address (`audit(..., anonymous=True)`); *My reports* lists the user's named reports with their status
  and closure summary (never the investigation).
- **Quality & Safety → Incidents** (menu `incidents` view / investigate / close, granted by hand): list with filters
  (status, category, harm, kind, sentinel, text) and counts; Reported → Under investigation (investigator, harm and
  category confirmed, *sentinel event* flag – set automatically for Severe / Death; RCA due 45 days after the report)
  → Closed (closure summary and lessons required; a sentinel or Moderate+ event needs contributing factors and the
  root cause; every action Done or Cancelled) or Rejected (not an incident / duplicate, reason). Actions
  (`incident_actions`: corrective / preventive, owner, due date, Open → Done / Cancelled with note), overdue when
  past due. Viewing a report is logged (`security.VIEW_LOG`). Printable report (audited).
- **DB:** `incidents` (+ `merge.MOVE` for `patient_id`), `incident_actions`; lookup `incident_category`.
- **Tests:** report (named, anonymous, validation, patient by MRN), audit without the user for anonymous, my reports,
  workflow and closing rules, sentinel RCA due / overdue, actions, reject, privileges.
- **Done when:** any user can report (also anonymously, untraceable), and the quality team can take every report
  through investigation to a closure that meets the CBAHI evidence (RCA for sentinel events, actions followed up).

## Phase 54b — Infection control and quality KPIs — done

**Goal:** flag and display isolation precautions wherever the patient appears, log hospital-acquired infections
(HAI) with rates per 1000 patient-days, and give the quality team one page of accreditation KPIs computed from
the data the system already holds.

- **Isolation precautions** (`infection.py`, blueprint `infection` /quality/infection; menu `infection_control`
  view / isolate / hai, granted by hand; starting / ending isolation also allowed to doctors with EMR consult and nurses
  with Vitals create – `SELF_CHECKED_ENDPOINTS`): `patient_isolations` – type (Contact / Droplet / Airborne /
  Contact + Droplet / Protective), reason or organism (e.g. MRSA, suspected TB), started / ended (reason); one active
  per patient and type. Shown as a banner on the chart, a badge on the Nursing IP list, ADT bed board tile, ER board
  and Early Warning board; discharging or transferring an isolated patient marks the bed's cleaning job *terminal
  clean* (`bed_cleaning.terminal`, shown in Housekeeping).
- **HAI log** (`hai_cases`): patient, admission, type (CLABSI, CAUTI, VAP, SSI, C. difficile, MRSA bacteraemia,
  Other), organism, onset date (a warning when before hospital day 3: present on admission), device, ward at onset
  (copied), Suspected → Confirmed / Ruled out; list per period and ward.
- **Quality KPIs** (`kpis.py`, menu `quality_kpis` view / print, granted by hand): for a period – incidents reported
  (near-miss share, by harm), sentinel events and RCA closed within 45 days, overdue actions, falls and medication
  incidents per 1000 patient-days, confirmed HAI per 1000 patient-days (by type), isolation days, critical results
  acknowledged within the escalation time, early warning alerts acknowledged within 60 min, 30-day readmissions and
  ER door-to-triage (from Reports & BI); each with its formula. Patient-days from `bed_stays` (Reports & BI rule).
- **DB:** `patient_isolations`, `hai_cases` (+ `merge.MOVE`); `EXTRA_COLUMNS` `bed_cleaning.terminal`.
- **Done when:** isolation is visible everywhere the patient is cared for, HAIs are logged with rates, and the KPI
  page gives the quality team its accreditation evidence for any period.

## Phase 58a — Blood Bank: masters, donor registration, e-questionnaire, blocking & physical exam — done

**Goal:** build the donor-screening foundation of the Blood Bank module (`hms/blood_bank/`), linking empty blood bags to a Blood Bank sub-store, supporting ISBT 128 products and conditional sub-questionnaires (both shareable e-Questionnaire links and manual staff entry), enforcing permanent/temporary deferrals, and running MOH/CBAHI physical-exam eligibility checks.

- **Masters (`hms/blood_bank/masters.py`, blueprint `bbmaster` `/master/blood-bank`, menu `bb_master` view / create / edit, granted on upgrade to `services` / `diag_setup` holders):**
  - *ISBT Product Master* (`bb_isbt_products`): `product_code` (e.g. `E0312` Whole Blood, `E0154` PRBC, `E0664` FFP, `E0758` Platelets, `E0956` Cryoprecipitate), EN/AR name, category, `is_whole_blood`, shelf life (days/hours), storage temp range, default volume, optional linked `service_id`, active flag.
  - *Donor Questionnaire & Sub-Questions* (`bb_questions`): per ISBT product, main questions and conditional sub-questions (`parent_question_id`, `trigger_answer`), EN/AR wording, answer type (`Yes/No`, `Text`, `Choice`), and automatic deferral rules (`None`, `Temporary` with days, `Permanent`) with reason.
  - *Blood Bag Master* (`bb_bag_types`): bag system (`Single`, `Double`, `Triple`, `Quadruple`, `Apheresis`), linked empty bag `drug_items` row (`item_type = 'Blood bag'` from a `is_blood_bank = 1` sub-store in Master → Stores & Taxes), whole-blood ISBT product, default volume, anticoagulant.
- **Donor registration, screening & blocking (`hms/blood_bank/donors.py`, blueprint `bbdonor` `/blood-bank/donors`, menu `bb_donors` view / create / edit / verify, granted by hand):**
  - *Donor Registration* (`bb_donors`, `BBD<year><seq>`): National ID / Iqama validation (`identity`), optional `patient_id` (`merge.MOVE` updated, patient-profile shortcut in `patients/view.html` pre-filling demographics and matching `patient_documents`, and PDPL `retention` blocking / PII anonymisation), demographics, blood group, donor type, 56-day inter-donation interval check, permanent/temporary deferral status, and manual block/unblock (`bb_donor_blocks`).
  - *e-Questionnaire & Manual Filling* (`bb_questionnaire_links`, `bb_questionnaires`, `bb_questionnaire_answers`, public blueprint `bbeq` `/blood-bank/eq/<token>`): expiring single-use public token URL (EN/AR toggle + PDPL consent + dynamic sub-questions via `static/bb_questionnaire.js`, no donor PII exposed; invalid/expired/used/cancelled tokens return 404) or staff-assisted manual entry (`Yes/No` and `Choice` answers validated against configured options).
  - *Questionnaire Verification, Screening Cancel & Physical Exam* (`bb_physical_exams`): staff verification evaluates flagged deferral triggers (applying Temporary days or Permanent block onto `bb_donors` and `bb_donor_blocks` while refusing `pass` or `Temporary` downgrade on `Permanent` flags); `bbdonor.cancel_donation` cancels open screening episodes before collection/deferral with `cancel_reason`; status pills mapped in `inventory.STATUS_CLASS`; physical exam enforces weight ≥ 50 kg, Hb ≥ 12.5 g/dL (Female) / ≥ 13.0 g/dL (Male), BP, pulse, temperature ≤ 37.5 °C, and clear arm inspection, auto-deferring on failure.
- **DB:** `inv_stores.is_blood_bank`; `bb_isbt_products`, `bb_questions`, `bb_bag_types`, `bb_donors`, `bb_donor_blocks`, `bb_donations`, `bb_questionnaire_links`, `bb_questionnaires`, `bb_questionnaire_answers`, `bb_physical_exams`.
- **Tests:** ISBT product / questionnaire / bag masters, store item type + Blood Bank sub-store flag, donor registration & Saudi ID validation (incl. patient shortcut + document pre-fill), e-Questionnaire public token security (404 on bad/used/expired/cancelled token, no PII) & conditional sub-questions, strict Yes/No & Choice answer validation (main + sub-questions on public & manual forms), screening cancellation & `STATUS_CLASS` badges, permanent & temporary deferral blocking (HIV permanent, Yellow Fever 90 days) with refusal of permanent-to-temporary downgrade on verification, physical exam Hb/vital thresholds, PDPL retention blocking/anonymisation for linked `bb_donors`, Arabic rendering, and old-DB migration.
- **Done when:** masters configure products/questions/bags, donors register and complete e-Questionnaires or manual screening, verification applies permanent/temporary blocks, and physical exams gate donation eligibility.

---

## Phase 58b — Blood Bank: collection, component processing, testing, release and stock — done

**Goal:** a donor who passed screening (58a) gives blood; the donation is numbered with an ISBT 128 Donation
Identification Number (DIN), separated into components, tested (ABO / Rh and transfusion-transmitted infections),
released by a second person and held as blood stock until 58c issues it. Built in two parts, each pushed after a full
test run.

- **No change to `bb_donations` statuses** (its CHECK list ends at `Collected`): everything after screening lives in
  new tables, so existing databases need no table rebuild.
- **58b-1 – collection (built)** (`hms/blood_bank/collection.py`, blueprint `bbcollect` `/blood-bank/collection`, menu
  `bb_collection` view / create / print, granted by hand; test
  `test_blood_bank_58b_collection_din_bag_use_labels_and_interval`, helper `bb58_passed_donation`):
  - `bb_settings` (one row): the facility identification number (FIN). Seeded with the placeholder `W0000`, shown
    with a warning until the hospital enters the number ICCBBA assigns. Edited on Master → Blood Bank Setup.
  - DIN = FIN (5) + year (2) + sequence (6), allocated at collection (not at screening, so deferrals use no numbers);
    eye-readable `W0000 26 000 001` style with the ISO/IEC 7064 Mod 37-2 check character boxed; Code 128 barcode of
    `=` + DIN + `00` flags (`barcode.code128_svg`). Test: the published example `G123498654321` → check `H`.
  - Gate: donation `Exam passed` with today's Fit exam, `eligibility_problems()` re-run, one empty bag of the bag
    type's item taken first expiry first from a chosen Blood Bank sub-store (`inventory.issue_fefo`, kind
    `Blood collection`, ref = DIN); no bag in stock → refused.
  - `bb_collections` (one per donation): DIN, bag type, store, bag batch, start / end time, volume, outcome
    (Complete / Incomplete / Failed), donor reaction (None / Mild / Moderate / Severe + note), phlebotomist.
    Sets the donation `Collected` and `bb_donors.last_donation_at` (the 56-day rule), also for incomplete
    collections. A Complete or Incomplete collection creates the first unit (`bb_units`, the bag type's whole-blood
    product) in **Quarantine**; a Failed one creates none.
  - Bag / sample labels (privilege `bb_collection:print`, each print audited), one per page, LTR.
- **58b-2 – processing and stock (built)** (`hms/blood_bank/processing.py` blueprint `bbproc` `/blood-bank/processing`
  menu `bb_processing` view / edit / release / override, and `hms/blood_bank/units.py` blueprint `bbstock`
  `/blood-bank/stock` menu `bb_stock` view / discard / print, granted by hand; test
  `test_blood_bank_58b_processing_reactive_decision_release_manual_and_stock`, helper `bb58_collected`):
  - `bb_units`: DIN + product code, parent unit, volume, ABO / Rh, expiry (collection time + the product's shelf life
    in days and hours – platelets count from collection, not separation), status Quarantine / Available / Processed /
    Discarded (58c adds reservation and issue).
  - Separation: whole blood → components (count ≤ the bag system's bags, no whole-blood product among them, not from
    an Incomplete collection); the parent unit becomes Processed; components start in Quarantine.
  - `bb_tti_tests` master (seeded: HIV Ag/Ab, HBsAg, anti-HBc, anti-HCV, syphilis, HTLV-I/II, NAT HIV/HBV/HCV;
    editable list on Blood Bank Setup → Infection Tests) and `bb_donation_tests` (one row per test and attempt, never
    edited: Non-reactive / Reactive / Indeterminate, who entered it; the latest attempt counts). ABO / Rh on
    `bb_collections`.
  - Reactive / Indeterminate (user, 15 Dec): confirmed by a tick; the blood stays in quarantine and the result waits
    for a **decision** in the Blood Bank: *Block the donor* (permanent, or temporary for a number of days; every unit
    of the donation discarded, donor blocked with source `TTI reactive`, no separation afterwards) or *Repeat the
    test* (the result stays on record, a new attempt is entered).
  - Release: every active test Non-reactive and ABO / Rh confirmed, by a user who entered none of the results; a group
    that differs from the donor's recorded group holds the release; the units' group comes only from the confirmed
    test. Expired units can't be released.
  - Manual release (user, 15 Dec): quarantine ends only when every test is non-reactive, or when an authorised user
    asks to release it manually and a **second** authorised user verifies (`bb_manual_releases`, privilege
    `override`); allowed only while results are missing (never with a reactive / indeterminate latest result, a
    blocked donor or no ABO / Rh group); units become Available marked `untested` (label: UNTESTED); complete
    non-reactive results and the normal release clear the mark; a later block discards them.
  - Blood stock: Available units by product and group, quarantine, expiring soon (72 h), expired (shown as expired
    when read, no background job), discard with reason; unit label print.
- **58b-3 – lab entry and separation limit (built, user 15 Dec)**: results "may be from Service Management – Lab";
  chosen: a **Donor Tests** worklist in Service Management → Laboratory (`hms/blood_bank/lab_tests.py`, blueprint
  `bblab` `/service/lab/donor-tests`, menu `lab_donor_tests` view / edit / authorise, granted by hand). Donors are not
  patients, and the patient lab engine (orders, bills, samples with NOT NULL `patient_id`) can't hold them without a
  table rebuild, so donor tests have their own flow: receive the tube (tick or scan the DIN) → enter ABO / Rh and
  results (Entered) → a different user authorises, or returns with a note (Returned; a new attempt is entered). Only
  authorised results count in the Blood Bank; the reactive decision, release and manual release stay there.
  Setting *Results entered in* (Laboratory / Blood Bank) on Blood Bank Setup → Settings. Separation time limit per
  product (`separation_hours`, starter 8 h for FFP and platelets): separating later is refused (the form shows the
  deadline). Test `test_blood_bank_58b_lab_donor_tests_and_separation_limit`.
  - In passing: `modules.ACTIONS` lacked 11 actions used by menus (incidents, infection control, privacy, retention,
    recovery, jobs, HL7), so User Management couldn't grant them; added, with test
    `test_every_menu_action_has_a_privilege_column`.
- **Done when:** a passed donor is collected with a valid DIN and label, the bag leaves the store, components are
  separated, tested, released by a second person and listed as stock; reactive and expired units can't be released.

---

## Phase 58c — Blood Bank: requests, cross-match, issue and transfusion — done

**Goal:** a doctor asks for blood for a patient (from the EMR chart or the surgery request); the patient's sample is
grouped and screened, compatible released units are cross-matched and reserved, issued to the ward, checked at the
bedside by two people and transfused with monitoring; reactions are reported and investigated. Built in two parts,
each pushed after a full test run.

- **Who enters patient tests (user, 15 Dec):** the same setting as donor tests (`bb_settings.result_source`):
  *Laboratory* → the patient sample's group / antibody screen and the cross-matches go to a Laboratory worklist
  (enter, a second user authorises or returns); *Blood Bank* → entered on the request page (saved as authorised).
  Only authorised results count.
- **Compatibility (`blood_bank.compatible`, one function, exhaustive test; defaults for the hospital to confirm):**
  red cells / whole blood O ← O, A ← A / O, B ← B / O, AB ← any, RhD-negative patients get RhD-negative red cells
  (whole blood ABO-identical); plasma the reverse (O ← any, A ← A / AB, B ← B / AB, AB ← AB); platelets and
  cryoprecipitate allowed, a warning when not ABO-identical. The patient's group comes only from authorised samples,
  never from the registration field.
- **Patient group safety:** a sample whose group differs from the patient's earlier authorised group is refused
  (wrong-blood-in-tube check). **Two-sample rule** (setting, on by default – hospital decision): until two separately
  taken samples agree, only group O red cells and group AB plasma are offered. Sample valid for a set time (setting,
  72 h from when it was taken); an expired sample frees its reservations. Positive antibody screen → only units with
  an IAT (antiglobulin) cross-match.
- **58c-1 – requests to reservation (built; tests `test_blood_bank_58c_compatibility_rules`,
  `test_blood_bank_58c_requests_sample_two_sample_rule_crossmatch_and_reservation`, helper `bb58c_stock`):** `bb_requests` (BRQ number, patient, encounter, optional `ot_request_id`,
  doctor, priority Routine / Urgent / Emergency, indication, Hb, required by, consent confirmed, status Open /
  Completed / Cancelled) + `bb_request_items` (product category, units); EMR chart panel and *Request blood* on the
  surgery request (prefilled from its blood units; the OT pre-op facts show units reserved). `bb_patient_samples`
  (sample number with a printed label, taken at / by, received, ABO, Rh, antibody screen, Entered / Authorised /
  Returned). `bb_crossmatches` (unit, method Immediate spin / IAT / Electronic, Compatible / Incompatible, Entered /
  Authorised / Returned): a compatible cross-match reserves the unit (guarded `UPDATE … WHERE status = 'Available'`,
  so two users can't take the same unit); returned or incompatible → back to stock. Blood Bank menu *Blood Requests*
  (`bb_requests` view / edit / issue / override, granted by hand); Laboratory menu *Cross-match* (`lab_crossmatch`
  view / edit / authorise, granted by hand).
- **58c-2 – issue to transfusion (built; test `test_blood_bank_58c_issue_bedside_check_transfusion_reaction_return_recall`,
  helpers `bb58c_ready_request`, `bb58c_reserve`):** issue reserved units (sample valid, cross-match authorised, unit not expired;
  units released untested need an explicit acknowledgement) with the receiver's name and an issue slip; charge on
  issue via the product's linked service (`orders.place_services`, IP → `post_orders`; a billing refusal never
  blocks an emergency issue – flagged *not charged*), refunded on a timely return. Emergency issue without
  cross-match (Emergency priority, `override`, reason): group O red cells / AB plasma, cross-match afterwards.
  Nursing menu *Blood Transfusion* (bedside: scan wristband MRN and the unit's DIN + product, a second nurse,
  wrong patient blocked and logged), start with pre-vitals, 15-minute and end vitals, volume, completion within a set
  time from issue (setting, 4 h). Reactions (`bb_reactions`): stop, type / severity / symptoms / actions, reported to
  the blood bank, investigation and outcome. Returns within a set time (setting, 30 min) go back to stock, later ones
  are discarded. Fixes to 58b paths: blocking a donor also discards Reserved units (cross-match cancelled) and flags
  Issued / Transfused units for recall; the stock *Expired* tab and discard cover Reserved units.
- **Done when:** blood is requested, grouped (with the historical and two-sample checks), cross-matched, reserved,
  issued, checked at the bedside, transfused with vitals, and reactions / returns are recorded; incompatible or
  wrong-patient blood can't get through.

---

## Front-office outpatient flow (16 Dec, user's workflow review) — built

The user's flow: appointment → registration → encounter (token) → nurse (calls the token, vitals, allergies, personal
history) → doctor (calls the patient, EMR, diagnosis, orders, medicines, admission or follow-up) → front office (bill
services or print the order details, book the follow-up) → pharmacy (dispense or print the prescription) / admission
office. Gaps closed:
- **Nurse token call** (`nursing.call_token`, `nursing_triage:create`; shared `encounters.call_token`).
- **Nurse intake** on the vitals page: allergies / NKA through the EMR allergy engine (`allergies.save_allergy` /
  `save_nka`), structured personal & social history `nursing_intake` (one per visit: marital status, occupation,
  smoking / alcohol / substance use, activity, notes), shown to the doctor on the chart and on the visit page. Past
  medical / surgical / family history stay in the doctor's consultation template (not duplicated).
- **Doctor's structured follow-up** on the consultation (`encounters.follow_up` Yes / No, interval, advice).
- **Front office "Doctor completed"** stage filter and column; *After the doctor* actions on the visit: bill services,
  print order details (`encounters.print_orders`, cancelled orders left out), print prescription (only with medicines),
  book follow-up (only when recommended; date = visit date + interval), admit (only when the doctor requested it –
  opens that request).
- **Pharmacy prescription print** on both panels; **mobile numbers** digits only (`pattern`, message "Enter the
  mobile number in digits, e.g. 05XXXXXXXX").

## M1 — Obstetrics / antenatal care OPD (17 Dec, user approved) — built

**Goal:** give an antenatal clinic a pregnancy episode with its history and the visits of that pregnancy, before
the later M2–M8 maternity phases (partograph, delivery, birth registration, postpartum and NICU).

- **Scope (approved):** one Active pregnancy episode per patient (`ob_pregnancies`), with LMP / EDD (EDD = LMP +
  280 days when left blank), gravida / para / abortus / living and notes; episodes can be edited, closed with a reason
  (no reopen in M1) and printed. `ob_anc_visits` records the visit date, gestational age (weeks / days derived from
  LMP when omitted), weight, BP, fundal height, fetal heart, complaints, plan and next visit; visits can be edited
  only while the episode is Active. Patient search is by name / MRN / phone through the Patient Index.
- **Saudi-market choice recorded per the standing instruction:** keep the first slice at OPD assessment level and
  use CBAHI / MOH antenatal-care expectations without introducing a second patient identity or a parallel visit
  record; clinical diagnosis, investigations and delivery remain in their owning modules / later phases.
- **Files:** `hms/obstetrics.py` (blueprint `obstetrics`, /obstetrics), nine templates in
  `hms/templates/obstetrics/`, two tables plus four indexes in `hms/schema.sql`, `anc` menu in `hms/modules.py`,
  `had_anc` upgrade grant in `hms/db.py`, 66 Arabic entries in `hms/translations/ar.json`, three tests in
  `tests/test_app.py`, ten routes in `API.md`.
- **Privilege decision (conservative default):** existing holders of `emr_patients` view / consult / print get
  `anc` view / create / edit / print on migration; everyone else, including admin on a fresh install, is granted by
  hand. No explicit grant preference was recorded with the approval, so the narrowest group that already consults
  patients was used.
- **Tests:** workflow through HTTP (create → derive EDD and gestational age → duplicate Active refused → visit →
  edit → print → close → closed episode refuses a visit → new episode allowed), access (anonymous → login,
  no privilege → 403, view-only write → 403, invalid input re-rendered with entered values) and old-shape
  migration (tables restored, grants four actions, idempotent). `i18n-missing` prints nothing.
- **Done when:** full suite passes; API route catalogue and every-route-classified tests stay green; print uses
  `print_base.html` and the `print` privilege. M2–M8 are not part of this phase.

## M2 — Maternity: high-risk pregnancy, antenatal investigations, overdue visits (20 Dec, user: "Start M2 Maternity")

**Goal:** the antenatal clinic sees which pregnancies are high risk, which antenatal tests are due / ordered /
resulted, and which women missed their next visit.

- **Risk assessment:** a fixed list of recorded risk factors (`obstetrics.RISK_FACTORS`, each High or Moderate –
  pre-existing diabetes, chronic hypertension, pre-eclampsia, cardiac / renal disease, sickle cell disease, multiple
  pregnancy, placenta praevia, previous stillbirth / neonatal death, Rh isoimmunisation, fetal growth restriction;
  previous caesarean, previous preterm birth, previous pre-eclampsia, gestational diabetes, recurrent miscarriage,
  previous postpartum haemorrhage, thyroid disease, epilepsy, anaemia, BMI ≥ 35, HBV / HIV / syphilis positive)
  saved as assessments (`ob_risk_assessments`: factors JSON, other, note, by / at; the latest counts, history kept).
  **Derived flags are computed, never stored:** maternal age < 18 or ≥ 35 (≥ 40 High) from the date of birth, para
  ≥ 5, BP ≥ 140 / 90 at the latest visit (High), 41 weeks or more. Level = High if any High factor, else Moderate if
  any, else Low; badge on the ANC list, patient page, pregnancy and print; list filter *High risk*.
- **Investigations reuse the order engine (decision recorded, per the standing instruction):** a configurable
  antenatal test schedule (`ob_anc_tests`: name, Service Master service, from / to week; seeded with the MOH /
  WHO booking tests – CBC, blood group & Rh, antibody screen, HBsAg, HIV, syphilis, rubella IgG, urine, fasting
  glucose / HbA1c –, dating scan 11–14 w, anomaly scan 18–22 w, OGTT 24–28 w, repeat CBC 28 w, growth scan 32–36 w,
  GBS 35–37 w; services mapped by the hospital) on *ANC Test Schedule*. The pregnancy page lists each test as Not due /
  Due / Overdue / Ordered (order no., progress) / Result ready, from `service_orders` + authorised `diag_results`.
  Ordering places the ticked mapped services on the patient's **open, editable visit** with `orders.place_services`
  (same guards as `orders.place`: `editable`, `ipd.can_order`; IP → `post_orders`) and links them in
  `ob_investigations` (pregnancy, test, service order, gestational week). Lab, imaging, billing, HL7 O01 and results
  work unchanged; no second result entry. Ordering needs `anc:create` **and** `emr_patients:consult` (ordering is a
  doctor act); no open visit → "check the patient in first".
- **Overdue visits (computed, no job):** an Active pregnancy whose latest visit's next-visit date is before today
  and has no later visit; list tab *Overdue visits* with a count.
- **Merge:** `ob_risk_assessments` / `ob_investigations` hang off the pregnancy (not in `merge.MOVE`).
- **Done when:** full suite passes, `i18n-missing` prints nothing, routes in `API.md`.

## M3 — Maternity: labour & delivery (20 Dec, user: "Start M3 labour and delivery")

Built in two pushed parts (each with its full suite, handover section and push):

- **M3-1 Labour and partograph.** Menu `labour` (*Labour & Delivery*, view / create / edit / print; granted on upgrade
  to `anc` holders, `had_labour`), `hms/labour.py` (blueprint `labour`, /obstetrics/labour). `ob_labours` hangs off the
  pregnancy (one open per pregnancy; status In labour → Delivered (M3-2) / Transferred / Cancelled with a reason),
  onset, membranes / rupture time, companion, notes, and the mother's current admission (`ipd.current_admission`) or
  open ER visit when there is one (nullable: a delivery in the ER is still recorded). An unbooked mother is started
  through *Start pregnancy episode* first. `ob_partograph_entries`: time (in order, not in the future), dilatation,
  descent (fifths), contractions / 10 min and duration, FHR, liquor, moulding, pulse, BP, temperature, urine,
  oxytocin, medicine, note.
  **Model (chosen per the standing instruction): the WHO Labour Care Guide (2020)**, WHO's current recommendation
  replacing the modified partograph's 1 cm/h alert line: active first stage from 5 cm; progress alert when dilatation
  has not advanced for 5 cm ≥ 6 h, 6 cm ≥ 5 h, 7 cm ≥ 3 h, 8 cm ≥ 2.5 h, 9 cm ≥ 2 h; second stage ≥ 3 h (nulliparous) /
  ≥ 2 h (parous); FHR < 110 or ≥ 160; contractions ≤ 2 or > 5 per 10 min; maternal pulse < 60 or ≥ 120, systolic
  < 80 or ≥ 140, diastolic ≥ 90, temperature < 35.0 or ≥ 37.5 °C; meconium (thick) or blood-stained liquor; moulding
  +++. Alerts are computed, never stored. The cervicograph is server-side SVG (CSP, `dir="ltr"`).
- **M3-2 Delivery, babies, birth registration.** `ob_deliveries` (one per labour: time, mode – spontaneous vaginal,
  vacuum, forceps, vaginal breech, elective / emergency caesarean –, indication, placenta, blood loss, perineum,
  third stage, complications, by / assisted by; caesareans stay in OT – optional `ot_request_id`). Recording it sets
  the labour Delivered and **closes the pregnancy** (`status = 'Closed'`, `closed_reason = 'Delivered'`; the CHECK list
  is not extended). `ob_babies` (twins: order, time, sex from the `gender` list, weight, length, head circumference,
  APGAR 1 / 5 / 10 from the five components, resuscitation, outcome Live birth / Stillbirth / Neonatal death).
  A live birth creates the baby's patient record like `er.quick` (`next_mrn`, audit, HL7 A28; "Baby of <mother>";
  `ob_babies.baby_patient_id` → `merge.MOVE`); a stillbirth creates none. Flags computed: PPH (≥ 500 mL vaginal /
  ≥ 1000 mL caesarean), APGAR < 7 at 5 min, weight < 2500 g or ≥ 4000 g.
  **Fetal and neonatal death (user asked, 20 Dec):** stillbirths are recorded Fresh / Macerated; a live-born baby's
  death within 28 days is recorded afterwards with time and cause and classed early (first 7 days) or late (7–27 days). Bilingual birth notification and partograph
  prints (the hospital's notification, not the national form – e-notification is a later integration).
- **Merge:** `ob_labours` / `ob_partograph_entries` / `ob_deliveries` follow the pregnancy (not in MOVE).

## M3-3 — Early pregnancy loss and MTP (20 Dec, user: "Yes, build MTP and early pregnancy loss") — built

- **Structured pregnancy outcome** (`ob_pregnancies` via `EXTRA_COLUMNS`: `outcome`, `outcome_date`, `end_gest_weeks`,
  `management`): closing an episode picks Complete / Incomplete / Missed miscarriage, Ectopic pregnancy, Molar
  pregnancy, Transferred care or Other (reason still required), with management Expectant / Medical / Surgical
  (evacuation) / Surgical (laparoscopy / laparotomy). *Delivered* is set only by a delivery (M3-2) and *Termination
  (MTP)* only by a performed, approved MTP. Molar pregnancy shows a reminder for hCG follow-up.
- **MTP follows Saudi law** (MOH, *Law of Practicing Healthcare Professions*, Art. 22 and its implementing regulation
  22-1 / 22-2; checked online): `ob_mtp_requests` Requested → Approved / Rejected → Performed (or Cancelled). Gestation in
  days (from LMP / EDD, or entered from ultrasound). Allowed indications by gestation: ≤ 40 days – a legitimate reason
  (any of the listed indications); 41–120 days – a serious threat to the mother's health or life; > 120 days – only
  to save the mother's life. **Every MTP needs the committee decision** (conservative choice per the standing
  instruction, also for ≤ 40 days): at least three members named with their specialty, decision date, authenticated
  by the hospital director (or designee), recorded by a user with the new `anc:approve` action (granted by hand) who
  is not the requester. Before *Performed*: the woman's consent and the husband's / guardian's (name, relation) are
  recorded, and the gestation at performance still fits the approved band. Performing closes the pregnancy
  (`outcome = 'Termination (MTP)'`, method Medical / Surgical). A printable committee report with signature lines.

## M4 — Postnatal care (20 Dec, user: "Start M4 postnatal care") — built

**Goal:** after a delivery, the mother and each live-born baby are followed through the postnatal period (42 days),
with the contacts that are due or missed and the danger signs flagged.

- **Menu `postnatal`** (*Postnatal Care*, view / create / edit / print in the Obstetrics module; granted on upgrade to
  `labour` holders, `had_postnatal`), `hms/postnatal.py` (blueprint `postnatal`, /obstetrics/postnatal).
- **Contact schedule (WHO 2022 postnatal-care recommendations, chosen per the standing instruction):** at least four
  contacts – within 24 hours, day 3 (48–72 h), days 7–14 and 6 weeks; each shows Done / Due now / Missed / Upcoming from
  the mother's visits (computed). The list shows mothers delivered within the last 49 days with the next contact due
  or missed.
- **Mother's visit** (`ob_postnatal_visits`, per delivery): BP, pulse, temperature, uterus, lochia, wound / perineum,
  breastfeeding (exclusive / mixed / formula) and breast problems, Edinburgh Postnatal Depression Scale score (0–30),
  contraception counselled / method, notes, next visit. **Danger signs (computed):** BP ≥ 140 / 90, temperature
  ≥ 38.0 °C, pulse ≥ 120, heavy or offensive lochia, uterus not involuting / tender, infected wound or breakdown,
  EPDS ≥ 13 (probable depression; 10–12 possible – noted).
- **Newborn check** (`ob_newborn_checks`, per live-born baby that has not died): weight (change from birth weight;
  loss > 10 % flagged), temperature (< 35.5 or ≥ 37.5 °C flagged), feeding, jaundice (significant flagged), cord
  (red / discharging flagged), Saudi newborn screening – metabolic / endocrine heel-prick (sample, normal, abnormal –
  abnormal flagged), hearing (refer flagged), critical congenital heart disease pulse oximetry (fail flagged) –, and the
  birth vaccines (BCG, hepatitis B) ticked when given.
- **Print:** the postnatal record (mother's visits, each baby's checks, screening and vaccines), audited.
- **Merge:** both tables hang off the delivery / baby (not in `merge.MOVE`).

## N — Neonatal ICU (20 Dec, user: "Start NICU") — built (N1 + N2)

Two pushed parts (testing rule of 20 Dec: module tests + app-wide checks per part; the full suite before the second
push closes the group).

- **N1 Episode and flowsheet.** New module *Neonatal ICU* (`hms/nicu.py`, blueprint `nicu` /nicu, menu `nicu` view /
  create / edit / print, **granted by hand** – NICU staff are a separate team). A NICU episode (`nicu_episodes`) is the
  clinical layer on the baby's **ADT admission** (bed, IP billing and the infant-size wristband `adt.patient_band
  ?size=infant` stay in ADT; no second admission): one Active per baby; started from the baby's MRN once admitted
  (else a link to ADT admit); birth gestation and weight copied from the delivery (`ob_babies` → pregnancy LMP / EDD)
  or entered; ended Discharged / Transferred / Died (note). `nicu_obs` flowsheet entries: temperature, heart rate,
  respiratory rate, SpO2, mean BP, glucose, respiratory support (Room air / Oxygen / High-flow / CPAP / Ventilator)
  with FiO2, PEEP, PIP, rate; feed type and volume, IV fluids, urine, stool, phototherapy, bilirubin. **Alerts
  (computed):** temperature < 36.5 or > 37.5 °C, heart rate < 100 or > 180, respiratory rate < 30 or > 60, SpO2 < 90 %,
  SpO2 > 95 % on oxygen in a baby born before 32 weeks (ROP risk), FiO2 > 40 %, glucose < 2.6 mmol/L, mean BP below the
  gestational age in weeks. `nicu_episodes.patient_id` → `merge.MOVE`.
- **N2 Growth, screening, discharge.** Weight / length / head circumference entries with corrected gestational age, a
  server-side weight chart and days to regain birth weight; screening due from the birth gestation / weight –
  retinopathy of prematurity (born < 32 weeks or < 1500 g: first exam at 31 weeks corrected or 4 weeks of age,
  whichever is later), cranial ultrasound (born < 32 weeks: days 3–7 and again at 36 weeks corrected), hearing before
  discharge – with the result recorded; a NICU discharge summary print.

## HD — Dialysis & Nephrology (21 Dec – built)

Aligned with **CBAHI** haemodialysis infection-control and AAMI water-quality standards:
- **Tables (`hms/schema.sql`):** `dialysis_chairs` (6 seeded chairs: 4 General, Hep B & Hep C isolation), `dialysis_patients` (serology, dry weight, prescription), `dialysis_access` (AV fistula/graft/catheters), `dialysis_sessions` (schedule, dialyser lot/consumables, pre/post vitals, UF, Kt/V, URR %), `dialysis_obs` (hourly flowsheet), `dialysis_water_qc` (RO water QC).
- **Code & UI:** `hms/dialysis.py` (blueprint `dialysis` `/dialysis`, module *Dialysis & Nephrology*, menu `dialysis` view / create / edit / print, granted by hand); 7 templates in `hms/templates/dialysis/`; `merge.MOVE` entries for `dialysis_patients`, `dialysis_access`, `dialysis_sessions`; Arabic translations in `hms/translations/ar.json`.
- **Safety rules:** `chair_problem()` hard-blocks serology zone mismatches (Hep B/C/HIV positive patients must use matching isolation chair; Negative/Unknown cannot use isolation chairs). No chair double-booking per date & shift. `evaluate_water_qc()` auto-fails hardness > 17 ppm, chlorine > 0.1 ppm, endotoxin ≥ 0.25 EU/mL, or bacteria ≥ 100 CFU/mL (requires corrective action). Auto target UF from pre-weight minus dry weight; Kt/V < 1.2 flagged.
- **Tests:** `test_dialysis_isolation_sessions_water_qc`, `test_dialysis_pages_in_arabic` in `tests/test_app.py`.


**HD fixes (21 Dec, user: "check the dialysis module also" → "finish Dietary first then the dialysis module"):**
checked against the MOH / GDIPC *Guidelines for Infection Prevention and Control in Dialysis Settings* (hepatitis B
results known before dialysis, otherwise the unknown-viral-status machine; HBV-susceptible HBsAg monthly, anti-HBs
yearly for vaccine responders, anti-HCV-negative ALT monthly and anti-HCV 6-monthly; HBV-positive strictly
segregated), KDOQI (spKt/V ≥ 1.2 by Daugirdas II; URR) and AAMI / ISO 23500 dialysis water (action level 50 % of the
maximum: bacteria 50 CFU/mL, endotoxin 0.125 EU/mL). Built: unknown-viral-status chair and rules, serology record with
the test schedule (patient page, board count, flash at booking), nephrologist-signed prescription (blood flow,
dialysate; required before a session starts), one session per patient per shift, Kt/V / URR calculated from urea,
completed sessions charged (service HD01 on the day's open visit through the ordering engine, so payer contracts /
prior approval apply; *Post charge* later when the patient wasn't checked in), EPO / iron prescribed on the visit and
recorded as given in the session, water action-level warnings and tests due. Not built: HCV RNA / anti-HBc tracking
per test result (dates only), monthly lab panel (Hb, ferritin, PTH) dashboards, home / peritoneal dialysis.

**HD D1–D3 (21 Dec, user: "plan dialysis (ordering from emr, section wise billing, appointment booking) … build"; "section
wise billing" confirmed as *both*: one charge per session and itemised sections).** Researched HIS dialysis workflows
(standing chronic-HD order signed by the prescriber, outpatient recurring visits, chair scheduling, automatic capture of
the session and consumables for billing); no published CHI tariff or SBS code for an HD session was found – prices stay
in the Service Master / price lists / payer contracts and the SBS codes of HD01–HD04 are left for the hospital.
- **D1 ordering from the EMR** (`dialysis_orders.py`, blueprint `dialysisdoc` /emr/dialysis on `emr_patients`, chart bar
  *Dialysis order*): modality (IP adds SLED), sessions per week = ticked weekdays (Saudi week Sat–Thu), shift, flows,
  dialyser, dialysate, anticoagulation, dry weight, validity; signed with `emr_patients:consult`; a new order supersedes
  the active one (history kept, standing medicines carried over) and updates the enrolment's prescription at once; a
  patient not enrolled waits in *New orders* (`dialysis.orders` → `accept`: serology, usual chair). The unit's old
  *Sign prescription* form now writes an order too. Standing session medicines (`dialysis_order_meds`, prescription
  checks) are copied onto the session visit when due (given from unit stock: not sent to the pharmacy).
- **D3 booking**: series from the order's weekdays for 1–12 weeks (`book_series`; each slot = `slot_problems`: active
  patient and chair, serology chair, chair free, one session per patient per shift; clashes skipped and listed), move with
  a reason (`reschedule`), Missed / Cancelled need a reason, missed-sessions report (7 / 30 / 90 days), cancel from a date;
  stopping the order or the patient leaving (Transplanted / Transferred / Deceased) cancels booked sessions. Bookings stay
  in `dialysis_sessions` (the appointments table needs a doctor and a unique doctor slot).
- **D2 billing** (`dialysis_billing.py`): check-in (`dialysis.arrive`, from *Today's dialysis patients* – front office
  `encounters:create` or the unit) opens a visit per session on the seeded *Dialysis* encounter type (no consultation
  fee, the ordering nephrologist, the order visit's payer while the policy is valid) unless the patient is admitted (IP
  account) or already has today's front-office visit. **Decision:** one visit per session (NPHIES claims per encounter;
  no front-office dependency). Insured + contract rule *Approval required* → the session needs the insurer's block
  approval (`dialysis_approvals`, Dialysis → Insurance approvals: number, sessions, validity, amount per session; each
  session uses one) or self pay (fail open without a rule). Bill type *Dialysis* (DLB) per session with sections: session
  (HD01 HD / HD02 HDF / HD03 acute / HD04 SLED at the approved amount, order marked Approved with the number), consumables
  (kit per modality or single items from the seeded *Dialysis Sub-Store*, FEFO), medicines given from unit stock, lab
  tests ordered on the session visit; bilingual bill print. Tests:
  `test_dialysis_emr_order_series_checkin_approval_and_sectioned_bill`.
## DIET — Dietary & Nutrition (21 Dec – built)

Aligned with **CBAHI** inpatient nutritional screening (within 24 hours of admission) and therapeutic diet safety:
- **Tables (`hms/schema.sql`):** `diet_types` (14 seeded regular, texture-modified, therapeutic, fluid, NPO, and enteral diets), `diet_orders` (one Active order per admission; snapshots `diet_name`), `nutrition_screens` (MST / NRS-2002 style: BMI, weight loss, poor intake, acute illness, computed score/risk, auto `needs_dietitian`, assessment & plan), and `diet_trays` (unique per admission/date/slot, `DTY<year><6 digits>`, allergen & restriction snapshots, delivery/intake % tracking).
- **Code & UI:** `hms/dietary.py` (blueprint `dietary` `/dietary`, module *Dietary & Nutrition*, menu `dietary` view / create / edit / print, granted by hand); 6 templates in `hms/templates/dietary/`; `merge.MOVE` entries for `diet_orders`, `nutrition_screens`, `diet_trays`; Arabic translations in `hms/translations/ar.json`.
- **Safety rules:** Active `Food` allergies from `allergies.patient_allergies()` are shown as a non-dismissible banner on the patient dietary chart, required to be confirmed in `allergen_override` when placing non-NPO diet orders, snapshotted onto generated meal trays, and highlighted on printable kitchen production sheets and Code 128 barcode tray cards. Switching an active diet to `NPO` auto-cancels today's `Planned` trays.
- **Tests:** `test_dietary_orders_screening_trays_and_allergies`, `test_dietary_pages_in_arabic` in `tests/test_app.py`.


**DIET fixes (21 Dec, user: review findings "fix them", then "extra food order to kitchen and food order for
bystander, by provider or nurse", "nurse can order diet (requested by admitting provider or any other provider) will
go to dietitian; dietitian should take confirmation before changing the existing diet"):** checked against CBAHI
(diet is a physician order; nutrition screening within 24 h), ESPEN (NRS-2002 for hospital inpatients, re-screen
weekly when not at risk), the verbal-order practice already in the HIS (nurse records the doctor's order, then it is
verified) and SFDA / Codex major allergens. Built: doctor diet orders on the EMR chart and in admission orders (started
by ADT); nurse diet orders for a named doctor → dietitian accepts / rejects; dietitian changes of an existing diet →
doctor confirms on the EMR or by phone with read-back (a first diet under protocol starts at once, naming the
responsible doctor); NRS-2002 replacing the in-house score (old rows kept); allergen-group matching with required
exclusions carried to trays; ward list shows the diet; outpatient nutrition counselling with a printed advice sheet;
extra food (follows the diet, not while NPO) and companion meals (name, chargeable flag) by doctor or nurse on the
kitchen sheet. Not built: charging companion meals to the bill (flag only), diet orders for outpatients / day cases,
menu planning and recipes.
## SEC — Security hardening and audit (21 Dec, user: "API calls hidden?", "run a full security check … think like a hacker … ransomware")

Checked against OWASP ASVS 4.0.3 (3.1.1 no session token in URLs, 3.3.1 sign-out invalidates, 3.4 cookie flags), the
OWASP CSRF Prevention Cheat Sheet (custom header for script calls, Fetch Metadata / Origin), the OWASP API Security
Top 10 2023 (object / property level authorisation, resource consumption) and NCA ECC. Built: token header on every
JSON call, cross-site POST refusal, per-user rate limit, `__Host-` cookie, purchase prices only for buyers (section
65); upload content checks and safe serving, server-side session register, CSV formula neutralising, NPHIES endpoint
SSRF check, login timing, no-store on JSON / CSV, Permissions-Policy, COOP (section 66). Attack run: SQL / script
injection in 27 parameters on all 592 GET routes – nothing found. Rejected: putting a session number in URLs
(ASVS 3.1.1); encrypting / hiding API calls in the page (the key would be in the page). Ransomware and disk
encryption are operational (README checklist). Per-tab sign-in guard and sign-out when the browser closes: built (user: "Per-tab guard + close",
section 67).

## LQC — Laboratory quality control (21 Dec, user: "lab quality control" – built)

Checked: CLSI C24 / Westgard multirules (1-2s warning; 1-3s, 2-2s, R-4s, 4-1s, 10x reject), CBAHI / CAP require daily
internal QC before patient results are released, documented corrective action, participation in external quality
assessment (proficiency testing) with investigation of unacceptable results, and turnaround monitoring. Built in one
part: control lots per parameter and level, QC runs judged by the rules, Levey-Jennings chart, corrective action
before a new run; **gate** in `diagnostics.authorise_result` (Laboratory): a parameter with active lots needs an
accepted / warning run within the validity (24 h) – a QC supervisor overrides with a reason (audited); parameters
without lots are not checked (fail open); EQA results with SDI / range outcome and investigation; turnaround report
(sample accepted → authorised: median, 90th percentile, % within STAT / routine targets). Not built: analyser
interface (QC values typed), Sigma metrics, peer-group comparison.

## HR — Human resources and payroll (21 Dec, user: "Continue with HR and payroll (personnel module already available Check before build)")

Checked first: Personnel → Employees are `users` rows (type, employee number, designation, phone, email) with
practitioner licences (`identity.py`) and nursing shifts / assignments (`nursing_shift.py`); HR builds on them (one HR
record per employee), never a second staff list. Checked online (Saudi Labour Law, GOSI, HRSD / Mudad): GOSI on basic +
housing (floor SAR 1,500 – occupational hazards SAR 400 –, ceiling SAR 45,000); Saudis: annuities 9 % + 9 % (first
registered before 3 July 2024) or 10 % + 10 % (new track, July 2026 – June 2027, rising to 11 % in 2028), SANED 0.75 % +
0.75 %, occupational hazards 2 % employer – employee 9.75 % / 10.75 %, employer 11.75 % / 12.75 %; non-Saudis: 2 % employer
only. WPS (Mudad, via the bank): per employee ID / Iqama (10 digits), IBAN, basic, housing, other earnings, deductions,
net = basic + housing + other − deductions. Leave (Labour Law): annual 21 days, 30 after 5 years (Art. 109); sick 30 days
full pay, 60 at 75 %, 30 unpaid a year (Art. 117); maternity 12 weeks full pay; paternity 3, marriage 5, bereavement 5
days (Art. 113); Hajj up to 10 days once after 2 years (Art. 114); widow's iddah. End of service (Art. 84 / 85): half a
month's wage per year for the first 5 years, a month per year after; resignation: none under 2 years, one third 2–5,
two thirds 5–10, full after 10. Recommended options, in parts:
User (21 Dec, during HR1): "Look for a full HR & Payroll module like department wise budgeting, Interview, Approvals,
Leaves etc. (check online for a full module workflow)". Checked (Saudi HRMS products, HRSD / Qiwa / Nitaqat guides,
Labour Law as amended 19 Feb 2025): employee lifecycle vacancy → candidates → interviews → offer → onboarding checklist
(Qiwa contract, GOSI, medical insurance, licence) → probation (≤ 180 days, written in the contract; ended without award
during probation, Art. 53 / 80) → transfers / promotions / salary revisions → appraisals → resignation / termination
with clearance and exit interview; notice ≥ 60 days employer / 30 days employee on indefinite monthly contracts
(Art. 75); working time 8 h / 48 h a week, Ramadan 6 h / 36 h for Muslims, overtime +50 % (150 %); Nitaqat counts
Saudis on Qiwa contracts, a Saudi below SAR 4,000 counts half. Full module, in parts (each with Arabic, tests, docs):
- **HR1 Staff file, approvals and leave (built 21 Dec)**: `hr_profiles` per employee (Personnel → Employees stays the staff list):
  nationality / Saudi, ID or Iqama + expiry, passport, birth date, gender, join date, probation end, department, cost
  centre, line manager, contract type / end, GOSI number and track, IBAN, status; salary history (`hr_salaries`); a
  reusable approvals engine (`hr_approvals`: kind, record, level, role Line manager / HR / Finance / Medical director,
  status) – leave goes to the line manager (*My team*) then HR; leave types (Labour Law defaults, editable), self-service
  *My leave*, annual balance 21 / 30 days, adjustments; documents / contracts / probation ending within 60 days.
- **HR2 Workforce plan and budget (built 21 Dec)**: positions per department (job title, grade, budgeted FTE, Saudi-required flag,
  monthly cost), department salary budget per year, budget vs actual (salaries in force, then payroll), vacancies;
  Nitaqat view (Saudi ratio with the half-count rule) by department.
- **HR3 Recruitment (built 21 Dec)**: requisition for a vacant / new position (approvals: line manager → HR → Finance budget check),
  candidates (source, CV), interviews (panel, date, scorecard per criterion, recommendation), offer (salary within the
  grade, approvals, accepted / declined), onboarding checklist (Qiwa contract, GOSI, medical insurance, SCFHS licence,
  IT access, orientation) → creates the employee (Personnel user + HR file + salary, probation end).
- **HR4 Payroll (built 21 Dec)**: monthly run (Draft → Approved by another user → Paid): salary in force, unpaid leave and sick-leave
  tiers (daily wage = monthly / 30), overtime (hourly wage × 1.5), loans / advances in instalments, other earnings /
  deductions; GOSI employee / employer by the rules above; bilingual payslip; WPS file; ledger posting via the GL2
  sweep (salaries and employer GOSI → accrued; paid → bank); cost by department against the HR2 budget.
- **HR5 Performance and development (built 21 Dec)**: appraisal cycles (goals, competencies, ratings, manager and employee comments,
  approvals), probation review before probation ends, training / CME records (linked to practitioner licences),
  disciplinary actions (warning levels with acknowledgement), employee letters (salary certificate, experience letter).
- **HR6 Separation (built 21 Dec; approval by HR – line managers see leavers on My team)**: resignation / termination (notice by Art. 75, approvals), clearance checklist by department,
  exit interview, end-of-service award (Art. 84 / 85) and final settlement (unpaid days, leave encashment, loans).

## GL — Finance & General Ledger (21 Dec, automatic building)

Checked online: SOCPA-endorsed IFRS (full IFRS for listed / public-interest entities; IFRS for SMEs the default for
private entities since 2018, Sharia / zakat disclosures added); a Saudi chart of accounts uses Assets 1xxx, Liabilities
2xxx, Equity 3xxx, Revenue 4xxx, Expenses 5xxx with VAT output / input / settlement accounts kept apart; books in Arabic
double entry; the ZATCA VAT return has 16 boxes (1 standard-rated sales, 2 private healthcare / education to citizens –
the state bears the VAT, 3 zero-rated domestic sales such as qualifying medicines, 4 exports, 5 exempt, 6 total; 7–12
purchases; 13 VAT due, 14 corrections, 15 credit carried forward, 16 net). Recommended options, in parts:
- **GL1 Ledger core (built 21 Dec)**: chart of accounts (hospital starter chart, Arabic names, account type, parent, postable,
  active), cost centres (seeded from departments), fiscal periods (monthly, Open / Closed – posting refused in a closed
  period), manual journal vouchers (JV…: lines debit / credit with account, cost centre, narration; balanced; Draft →
  Posted by a different user (approve); posted entries never edited – reversed by a reversing entry), account ledger
  with running balance, trial balance for a date range. New menus in Finance.
- **GL2 Automatic postings (built 21 Dec)** – a **sweep, never inline hooks** (a ledger setup problem must never block a cashier, a dispense or `billing.recalc`; fail open like every finance part): a *Post pending documents* action on a Finance page plus a `jobs.JOBS` worker job; idempotent on `gl_postings(source, source_id)` UNIQUE; a document dated in a closed period posts to the first open period with a note naming the original date; an unmapped category leaves the document unposted on an exceptions list (no error). From the documents already in the system: bills
  (revenue by category, VAT output, receivable by payer), payments / refunds / advances / company and insurer receipts
  (cash / card / bank), discounts and write-offs, supplier invoices and payments (payables, input VAT), stock issues
  (cost of goods), petty cash replenishment; a posting rules screen maps categories to accounts.
- **GL3 Close (built 21 Dec – stock cost of goods, consignment to cost, petty top-up from bank, bank reconciliation, close checklist; receivables ageing stays on the billing / corporate / claims screens)**: bank reconciliation of ledger bank accounts against the FA4 deposits / settlements, receivables
  ageing from the ledger, period close checklist and lock.
- **GL4 Statements (built 21 Dec)**: income statement (by cost centre), balance sheet, cash summary, and the VAT return figures by box
  (from the bills' VAT categories – citizen healthcare in box 2 – and supplier invoices' input VAT); zakat base worksheet
  left to the accountant.

## FA — Finance front-end before the General Ledger (21 Dec, user: "Continue building (don't stop) automatically plan next phases, check how existing systems are working based on Saudi Market and standards")

Checked online: a Saudi hospital's patient billing & payments policy (Al-Sobh Hospital: refunds authorised by the
finance manager, original deposit receipt required and stamped at refund, refunds above SAR 5,000 by cheque / bank
transfer, not cash; cash patient admitted on an advance, company letter within 48 h converts to charge and the advance is
refunded), ZATCA e-invoicing guideline (an advance against a taxable supply needs a prepayment invoice 386, adjusted in
the final 388 – not built: e-invoicing completion is phase 49). Recommended options, built in parts:
- **FA1 Receipts and discount authority (built 21 Dec).** Every patient payment gets a receipt number (`RCT` + year + sequence) and
  every refund a refund voucher (`RFV…`), printable (bilingual patient print, reprint marked COPY, audited). Discount
  authority per user (`discount_authority`: maximum % and maximum SAR per bill; `billing:approve` unlimited); a user
  without a row keeps today's behaviour (fail open) unless `compliance_settings.discount_authority_required` is on;
  discounts above the authority are refused with the limit named; every discount needs a reason (`bills.discount_reason`).
  Refunds above `compliance_settings.cash_refund_limit` (default SAR 5,000) can't be paid in cash.
- **FA2 Patient advances (deposits on account) (built 21 Dec)** for outpatients: deposit receipt, applied to bills (allocation), unused
  balance refunded with approval; IP deposits stay on the IP account.
- **FA3 Corporate credit accounts (built 21 Dec)**: companies (not insurers) billed on credit with a credit limit, monthly statement,
  receipts against the statement.
- **FA4 Card and bank reconciliation (built 21 Dec)**: mada / card terminal settlement batches matched to card payments of the shifts;
  cash hand-over → bank deposit slip.
- **FA5 Petty cash (built 21 Dec)**: imprest float per custodian, vouchers with receipts, replenishment.
- Then **Finance & General Ledger** in parts (chart of accounts, cost centres, periods, journals; automatic postings;
  receivables / bank reconciliation / close; statements and VAT return).

## BC / CS — Line cancellation and refund, cashier shifts and hand-over to finance — built (21 Dec, user: "Yes, build line-level cancellation and refund"; "submit the collection to cashier or finance workflow (with collection and refund details)"; "Authorized user can change the payment method"; "Check other possibilities before building Finance & General Ledger")

- **BC Line cancellation** (`bill_cancel.py`): one line of an outpatient Services / Consultation / Pharmacy bill is
  cancelled with a reason from the `bill_cancel_reason` list (Ordered in error, Patient declined, Duplicate, Service not
  available, Not done – sample / procedure, Price correction, Other – note); the line is removed (kept in
  `bill_line_cancellations`), the excess paid is refunded (negative payment, refund mode), the order is cancelled or the
  medicine's stock returns to its batches, the patient share is recalculated; an issued ZATCA invoice is credited (381)
  and the remaining lines reissued (388). Refused when work started, the bill is on an active claim, it's the only line
  or a consultation fee. **Approval:** above `compliance_settings.refund_approval_limit` (default SAR 500) or on a bill of
  an earlier day → a supervisor (`billing:approve`, new action) or the request waits (Pending → approved / rejected with
  a reason; not by the requester). Billing → *Cancellations & refunds*: pending requests, report by period (line and
  whole-bill cancellations, refunds, reasons; CSV).
- **CS Cashier shifts** (`cashier.py`, menu `cashier_shifts` view / create / edit / approve in Front Office, granted on
  upgrade: view + create to `billing:create` holders, edit / approve by hand): open (float) → payments and refunds of the
  cashier stamped `payments.shift_id` (in `billing.recalc`) → close: totals per mode (collected, refunded, net), cash
  counted vs expected (float + cash net; variance needs a note) → *Submitted* → finance receives (not the cashier) or
  returns with a reason; shift report (Z-report) print. `compliance_settings.require_cashier_shift` (off by default)
  refuses collecting without an open shift.
- **Payment-method change** (`cashier.change_mode`, `cashier_shifts:edit`): cash ↔ card etc. with a reason, kept in
  `payment_mode_changes`; refused once finance received the shift, and for insurer remittances.
- **Other possibilities reviewed before the General Ledger** (to plan after BC / CS): payment receipt numbers (a receipt
  per payment, printable); discount approval limits per user role (today any `billing:edit` user discounts);
  patient advances / deposits on account for OP (IP deposits exist) with refunds of unused balance; corporate credit
  accounts (company billing with credit limits and monthly statements); card terminal (mada) settlement and bank deposit
  reconciliation of the cashier hand-over; petty cash. Then Finance & GL posts these documents.

## PS — Patient share (deductible / co-payment) — built (21 Dec, user: "Start patient share after oncology push")

Checked online: CHI unified policy *Health Benefits Schedule* – co-payment by type of care: primary-care clinic visit
0–5 % up to SAR 25; specialist visit with a referral from primary care or ER 0–10 % up to SAR 75; specialist without a
referral 0–50 % up to SAR 500; outpatient medicines 20 % up to SAR 30 per visit (all prescriptions of the visit together,
generics / no generic alternative); emergency treatment carries no co-payment. NPHIES claims carry the item-level
`patientShare` (Claim extension) and the ClaimResponse adjudication `patientShare` / `copay`. Recommended options:
- **Share rules per payer contract** (`payer_contract_shares`: care type, %, maximum per visit), with a *Fill CHI
  maximums* button; a rule above the CHI ceiling for its care type is refused. **Fail open:** no rule = no share (old
  behaviour). Emergency is always exempt.
- **Care type of a visit** (`encounters.share_category`): Primary care / Specialist (referred) / Specialist (not referred),
  chosen on the visit form for insured visits (default Specialist (referred)); ER visits exempt; IP admissions use the
  contract's *Inpatient* rule if any; pharmacy bills of an OP visit use *Outpatient medicines*.
- **Computed on every insurance bill** (`billing.recalc` → `contracts.apply_share`): share = % × bill net, capped by the
  visit's maximum less the share already on the visit's other bills of the same care type → `bills.patient_share`.
  The cashier collects it as a normal payment (`payments.payer` Patient / Insurer – remittances post Insurer); the bill
  shows patient share due and insurer share. Claims claim only the insurer share (net − patient share − insurer
  payments); the NPHIES claim lines carry `patientShare`.
- **Not built:** annual out-of-pocket ceilings, separate ZATCA tax invoice for the patient share, plan-class tables
  imported from insurers (entered by hand per contract).

## ONC — Oncology — built (21 Dec, user: "After HP2 … build plan Oncology automatically (medicine protocols, oral chemo, chemotherapy sections ect... check online and build)")

Checked online: CBAHI *National Standards for Oncology Centers* (licence to provide chemotherapy; CBAHI accreditation),
CBAHI hospital standards MM.28 (hazardous drugs list per NIOSH, segregated storage, spill kits, SFDA waste rules) and
MM.31.7 (independent double check before dispensing high-alert medicines), ASCO–ONS Antineoplastic Therapy
Administration Safety Standards (2016/2024: regimen-based orders, height / weight / BSA, organ-function labs before each
cycle, cumulative-dose tracking for drugs with cumulative toxicity, independent verification at order, preparation and
administration – the fourth verification at the bedside by two licensed staff with two patient identifiers; oral
chemotherapy education and adherence), ISMP (vincristine never intrathecal – minibag + "for IV use only, fatal if given
by other routes"), CTCAE v5 toxicity grading, RECIST 1.1 response. Recommended options (all from the Saudi / CBAHI angle):
- **ONC1 Oncology episode and staging** (`onc_episodes`): one per cancer (link to the HP2 cancer case / ICD-O-3 when
  there is one), primary site, histology, TNM (AJCC 8th clinical / pathological) and stage group, ECOG, intent
  (Curative / Adjuvant / Neoadjuvant / Palliative), MDT (tumour board) decision, status (Active / Surveillance /
  Completed / Deceased). Menu *Oncology* (new module), granted by hand.
- **ONC2 Regimen library** (`onc_regimens` + `onc_regimen_drugs`): code, name, cancer type, cycle length, cycles,
  emetogenic risk, pre-treatment criteria (ANC, platelets, creatinine clearance, bilirubin), and per drug: generic, dose
  and basis (mg/m², mg/kg, AUC – Calvert, flat), route (IV / PO / SC / IM / IT), cycle days, infusion minutes, diluent,
  maximum single dose (vincristine 2 mg), lifetime cumulative limit (doxorubicin 450 mg/m², epirubicin 900 mg/m²,
  bleomycin 400 units), supportive / premedication lines; seeded common regimens (AC, paclitaxel weekly, FOLFOX,
  CAPOX with oral capecitabine, carboplatin–paclitaxel, R-CHOP, imatinib oral, capecitabine oral); editable, versioned
  by an Active flag.
- **ONC3 Treatment plan and cycle orders**: assign a regimen to an episode; each cycle is ordered on the patient's open
  visit or admission with height / weight → BSA (Mosteller), CrCl (Cockcroft–Gault) → carboplatin dose by Calvert, doses
  rounded, dose modification % with a reason, single-dose cap, cumulative-dose check (refused past the limit unless
  overridden with a reason by the oncologist); *ready to treat* gate: labs within 72 h meeting the regimen's criteria
  (else delay or override with reason), weight within 7 days, chemotherapy consent signed. Each drug becomes a
  medication order (pharmacist verification / dispensing / billing through the existing pharmacy) flagged hazardous.
  Pharmacist's **independent double check**: the pharmacist re-enters BSA and dose; more than 5 % apart is refused.
- **ONC4 Administration (day care / ward)**: per drug line, two nurses (second one another user) confirm two patient
  identifiers, drug, dose, route, rate, expiry (fourth verification); vesicant extravasation check; intrathecal lines
  need a separate confirmation and vinca alkaloids can never be IT; reactions recorded. Chair / bed booking for day care.
- **ONC5 Oral chemotherapy**: dispensing limited to the cycle's days, patient education checklist (handling, missed
  dose, side effects, safe disposal), adherence check at each visit (doses missed, reason), hazardous handling label.
- **ONC6 Toxicity, response and follow-up**: CTCAE v5 grade 1–5 for common adverse events (neutropenia, febrile
  neutropenia, anaemia, thrombocytopenia, nausea, vomiting, diarrhoea, mucositis, peripheral neuropathy, fatigue,
  hand–foot syndrome, infusion reaction); grade ≥ 3 suggests delay / reduction; RECIST response (CR / PR / SD / PD);
  follow-up schedule and survival status; treatment summary print.
- **Hazardous drugs**: `drug_generics.hazardous` (NIOSH list) shown on orders, labels and the MAR (CBAHI MM.28).
- **Not built**: radiotherapy planning (needs a treatment-planning system), electronic Saudi Cancer Registry submission,
  day-care chair / bed booking (use appointments), limiting oral dispensing to the cycle's days at the pharmacy (the
  order carries the days; the pharmacist dispenses), showing the hazardous flag on pharmacy labels and the MAR (the
  order text says HAZARDOUS; chemotherapy is left off the MAR), a structured extravasation record (reaction text only),
  survival tracking.

## HP2 — Histopathology reporting to Saudi / CAP practice — built (20–21 Dec, user: "Build HP2 after 23:01")

Checked online: Saudi Cancer Registry (MOH decree 1992 – notification of every cancer diagnosis is mandatory for all
hospitals, clinics and laboratories; registrars find cases mainly from pathology reports; ICD-O-3 topography /
morphology coding; CBAHI requires a cancer-case database where cancer is treated). CAP cancer protocols: organ-specific
case summaries with *core* (always) and *conditional* elements in "Element: Response" synoptic format, audited in ≥ 90 %
of definitive resections; routine surgical pathology turnaround ≥ 90 % within 2 days. ADASP / CAP quality practice:
second-pathologist review of selected cases, critical / unexpected findings communicated and documented.
Recommended options:
- **Synoptic templates per organ** (`path_templates` + `path_template_fields`: field, required / conditional / optional,
  allowed answers) seeded for breast (incl. ER, PR, HER2, Ki-67), colorectal, prostate, lung, thyroid, endometrium,
  plus a generic one; editable. Sign-out refused while a required element is empty ("Cannot be determined" allowed).
- **ICD-O-3 coding** on sign-out of a malignant case (topography C-code, morphology code with behaviour /3), a cancer
  case log (`path_cancer_cases`) for the registry, export (CSV) and a *registry notification* status.
- **Second-pathologist review** (`path_reviews`): required for malignant diagnoses (configurable) – the case can be
  signed out only after a different pathologist agrees / disagrees with a note; intra-departmental QA list.
- **Critical / unexpected findings call** (like microbiology): unexpected malignancy, frozen-section discordance with
  the final diagnosis (logged automatically for QA), infection in a transplant / immunosuppressed patient; read-back.
- **Turnaround targets** per case type (biopsy 2 working days, resection 3, cytology 2; editable) with an *overdue*
  list and a monthly % within target.
- **Images** (gross / microscopy photos) attached to the case and the printed report.
- **Tumour board** list: malignant cases flagged for multidisciplinary discussion with the decision recorded.

## MB2 — Microbiology workflow over days, panels and cascade, stewardship link — built (20 Dec, user: "Yes, build MB2")

Practice checked online: ASM Cumitech 1C (blood cultures: daily "no growth so far" updates, a preliminary at detection
with days to detection, bottle type and source, a positive blood culture is a critical value with read-back recorded,
a negative final states the days incubated), Saudi tertiary labs (continuous-monitoring bottles, 5-day incubation,
automated ID / AST with expert rules), CLSI M100 tiers and cascade reporting used by Saudi stewardship programmes (MOH
national AMR action plan). Recommended options taken:
- **MB2-1 Reports over days.** Every report is a numbered version (`micro_reports`: Interim / Preliminary / Final /
  Amended, text, reason); the EMR result shows the latest with the earlier versions listed under it. *No growth so far*
  interim ("No growth at N hours – incubation continuing"). Daily reading log (`micro_readings`). Blood culture bottles
  (`micro_bottles`: aerobic / anaerobic / paediatric, site, loaded, flagged positive → time to positivity in hours, or
  no growth at the end). Incubation per specimen type (`micro_incubation`, seeded: blood 5 days, urine 48 h, CSF 72 h,
  stool 72 h, others 48 h; editable) → an *Incubation due* tab and a no-growth final refused before incubation is complete;
  the final states the hours / days incubated. Critical call log (`micro_calls`: called by, to whom, read back, time) –
  a positive blood / CSF preliminary needs a read-back call. Amending a final report needs a reason; the next final is
  issued as *Amended*.
- **MB2-2 Panels, expert rules, stewardship.** Organism groups (Enterobacterales, Pseudomonas, Acinetobacter,
  Staphylococci, Enterococci, Streptococci, Yeasts; `micro_organisms.group_name`), a panel per group (`micro_panels`:
  antibiotic, tier, intrinsic resistance) – the susceptibility form shows the group's panel and pre-fills intrinsic R;
  cascade rules (`micro_cascade`: report antibiotic Y only if X is R) applied when results are saved, with a per-line
  *always report* override. Each antibiotic links to a pharmacy generic (`micro_antibiotics.generic_id`, matched by name
  at seed, editable); *bug–drug mismatch* = an active medication whose generic tested R on a reported isolate of the last
  30 days – shown on the stewardship queue and the case.
- **Not built:** breakpoint tables (licensed – S / I / R stays manual), analyser / blood culture instrument interfaces
  (vendor), push alerts to the doctor on each interim version (the version history is on the EMR result).

## PC — Payer contracts, eligibility and prior approval for all patients — built (20 Dec, user: "Upon registration … check the
eligibility with existing contract … Only the services needed approval will send for approval … For IP Patients pre
approval … Implement it for all types of patients and services going forward")

Saudi workflow (NPHIES Healthcare Financial Services IG: CoverageEligibilityRequest at reception, prior authorisation
per item – institutional / professional / pharmacy / dental / vision –, ClaimResponse adjudicating each item's quantity
and amount; CHI unified policy: services on the payer's approval list need prior authorisation, emergencies are treated
first and notified, elective admissions need pre-approval). Recommended options taken:
- **Fail open:** no contract (or a contract without rules) = today's behaviour exactly; existing flows and tests are
  unchanged. Only a contract's rules hold anything.
- **PC1 – Payer contracts + eligibility.** `payer_contracts` (insurance company, optional plan / class, validity, price
  list, notes, active; resolved like `price_lists.resolve`: company + plan, then company, then none) and
  `payer_contract_rules` (scope service / sub-category / category / every medicine, optional amount threshold, applies
  to OP / IP / ER, *approval required* or *not covered*). Master → *Payer Contracts* (menu `payer_contracts`, granted on
  upgrade to `price_lists` holders). Eligibility is checked when a policy is added or changed (after the save, never
  inside the write transaction; NPHIES `check_eligibility` when switched on, otherwise a local check: policy dates +
  an active contract) and its latest result is stored on the policy (`patient_insurance.eligibility_status / _at /
  _note`); the visit form shows it. **Ineligible → the visit defaults to Self pay; Insurance can still be chosen with a
  recorded reason** (never blocks registration, like privacy consents).
- **PC2 – Approval only for contract-flagged services, every charge path.** One rule function
  `contracts.approval_needed(db, e, service / item, qty, amount)` used by `orders.place_services` (EMR, order sets,
  admission orders, verbal, dental, blood bank, rehab) and medicine dispensing (`clinpharm.dispense_problem` pattern).
  Consultation and bed charges never need approval. OT and IVF keep their own pre-auth links (the contract only decides
  whether they are required). Per-item approval: `insurance_preauth_items` (order / rehab line, requested qty / amount,
  approved qty / amount, status) + `service_orders.approval_status` / `preauth_id`. **OP:** a held order is not billed
  to the insurer until approved – the front office sees *Waiting for approval* in New invoice with *Request approval*
  (pre-auth from the held orders) or *Bill as cash*; approved items bill at the approved amount, rejected ones are paid
  by the patient or cancelled. **ER:** exempt; a notification pre-auth is created automatically. **IP:** care is not
  delayed: the order is posted and flagged *awaiting approval* and added to the admission's pre-auth (extension).
  Rehab's own *Awaiting* path is replaced by these rules (its approvals page becomes a view of the per-item pre-auth).
  The approval number is carried onto the claim.
- **PC3 – Inpatient pre-approval.** ADT admit of an insured patient whose contract requires admission approval needs an
  approved *Admission* pre-auth (elective); an ER-originated admission is allowed and a notification is due within
  24 hours (listed on the approvals desk).
- **Response time (CHI beneficiary rights, unified policy):** the insurer answers a prior-approval request within 60 minutes;
  no answer = deemed approved within the policy benefits. The approvals desk shows the minutes waiting and lets staff
  record *Deemed approved (no reply in 60 minutes)*. Emergencies: treat at once, notify within 24 hours. The draft
  unified provider contract (consultation until 22 Dec 2026) would exempt OP services under SAR 500 – not hard-coded;
  a contract rule's amount threshold covers it.
- **Not in PC:** patient share (deductible / co-pay %) – it changes `billing.recalc`, claims, remittance and ZATCA VAT
  lines; a separate part if wanted.

## RH — Rehabilitation (20 Dec, user: "Rehabilitation (physiotherapy, occupational and speech therapy)"; session-wise
ordering, billed / done / pending sessions, appointments against a service or a room) — built; insured OP lines
wait for the insurer's approved sessions (payer amount); to be folded into the payer-contract approval rules (phase PC)

Recommended options taken (common practice of therapy systems: a plan of care with a set number of visits, visits capped
by what is authorised / paid with the remaining count always visible, series booking against therapist and room, room
capacity for shared gyms; WHO ICF-oriented goals; Barthel Index for ADL, FOIS for swallowing):
- **Referral (doctor, EMR):** `rehabdoc` /emr/rehab on `emr_patients`: discipline (Physiotherapy / Occupational therapy /
  Speech therapy), reason, precautions, urgency and **service lines** – a service of that discipline's sub-category,
  units per session and number of sessions. Each line is ordered on the open visit as **qty = units × sessions** (e.g. 2 ×
  3 = 6) with `orders.place_services(repeat=True)`; inpatients go straight onto the IP account, outpatients are billed at
  the front office like any OPD order. Starter sub-categories (under OP Procedures) and services are added when free.
- **Sessions billed / done / pending** per line: billed sessions = sessions when the order is billed (OP: on a bill that is
  not cancelled; IP: posted), done = sessions recorded against the line, pending = billed − done. A session can't be
  recorded for a line with no billed session left (the patient is sent to the front office).
- **Therapist (menu `rehab` view / create / edit / print in a new *Rehabilitation* module, granted by hand):** worklist by
  discipline, accept the referral (therapist), initial / discharge assessment (pain 0–10, Barthel Index computed from its
  ten items, FOIS 1–7 for swallowing, findings, plan), goals (target date, Not met / Partly met / Met), sessions (time,
  minutes, lines delivered, interventions, pain before / after, response; attended or did not attend), discharge with a
  summary and home programme; printable rehabilitation summary.
- **Appointments** (`rehab_appointments`): against a service line and / or a room (`rehab_rooms` with capacity – a gym
  takes several patients at once), with the therapist; a series (every N days, count) is booked at once; refused when the
  room is full, the therapist is busy, or more sessions would be booked than remain ordered. Arrived / Done (opens the
  session) / Did not attend / Cancelled. Day board per room.

## MR — Medical records (20 Dec, user: "Start Medical records") — built

Recommended options taken (CBAHI medical records chapter: records completed within a set time after discharge,
abbreviation / signature rules, release of information with authorisation; AHIMA / Joint Commission record-completion
practice – a chart incomplete 30 days after discharge is *delinquent*; Saudi PDPL – a data subject's access request
answered within 30 days, disclosure to a third party needs consent or a legal basis):
- **Module *Medical Records*** (menu `medical_records` view / edit / create / approve / release, granted by hand; the
  doctor side `mrdoc` /emr/my-records on `emr_patients`).
- **Chart deficiencies (computed, nothing stored):** closed OP / ER visit without a diagnosis; note pending
  verification; admission with discharge advised and no verified discharge summary; discharged admission without a
  diagnosis on its visit; verbal order not verified; registered death not certified. Grouped by the responsible
  doctor, age in days, *delinquent* after 30 days. Doctors see their own list (users.doctor_id) and the coders'
  queries addressed to them.
- **Coding:** queue of discharged admissions and closed OP / ER visits (last 90 days) not yet coded. The coder records
  the coded abstract (`mr_coding`: principal and secondary ICD-10 codes checked against the code master – the
  clinician's diagnoses stay untouched –, procedures, note) or sends a query to the doctor (`mr_queries`: Open →
  Answered by the doctor → Closed by the coder); a visit with an open query can't be marked coded.
- **Release of information** (`mr_roi_requests`): requester (patient, guardian / next of kin, insurer, court / police,
  another hospital, other), purpose, items, the patient's signed authorisation reference (not needed for the patient
  himself or a court / police order – the order reference instead), due 30 days after receipt; Received → Approved /
  Rejected (reason) → Released (delivery, pages); a deceased patient's records go to the next of kin with proof of
  relation. Overdue requests flagged.

## MO — Mortuary (20 Dec, user: "Start Mortuary") — built

Until now a death was noted separately in the ER disposition (the only place that marked the patient Deceased), the IP
discharge type *Death*, the neonatal death on the labour page and the ICU / NICU episode ending *Died*. Recommended
options taken (WHO international form of the medical certificate of cause of death, MOH death notification practice –
the official death certificate is issued by Civil Affairs from the hospital's notification –, CBAHI patient
identification and medico-legal requirements):
- **One death record per patient** (`mort_deaths`, menu *Deaths & Mortuary* `mortuary` view / create / verify / release
  / print in a new *Mortuary* module, granted by hand). *Deaths to register* is computed from the five sources above
  (patients without a record); registering links the visit / admission, sets `patients.patient_status = 'Deceased'`
  and audits. Brought-in-dead deaths are registered by MRN.
- **Medical certificate of cause of death** (WHO form): Part I a–d (each cause with interval and an ICD-10 code checked
  against the code master), Part II contributing conditions, manner (natural / accident / suicide / homicide / pending
  investigation / undetermined), pregnancy status for women 10–54, certified by a doctor (`mortuary:verify`); a
  certificate can be corrected only with a reason (kept). Bilingual print (patient print).
- **Medico-legal:** a non-natural or undetermined manner, or a ticked medico-legal case, needs the police report number
  and places a police hold; autopsy Not required / Requested / Done (findings).
- **Body tracking:** `mort_slots` (fridge compartments, seeded F1-1 … F1-4, editable), `mort_bodies` (tag number,
  received, identified by, belongings, slot – one body per slot, moves audited, washing / preparation note); an
  identification tag print (Code 128 of the tag). Release to the family / funeral service / police / another facility
  with the receiver's name, relation, ID and phone, refused while a police hold or a requested autopsy is open or
  (natural deaths) before the certificate. Bodies held more than 72 hours are flagged.
- **Report:** deaths in a period by place, manner and underlying cause (Part I lowest line), fridge occupancy, CSV.

## MB — Microbiology and antibiogram (20 Dec, user: "Microbiology and Antibiogram (Lab)") — built

Until now cultures (L013 urine, L014 blood) were ordinary lab tests with a text result. Recommended options taken
(CLSI M39 for the cumulative antibiogram, CBAHI laboratory and infection-control standards, MOH HESN notifiable /
alert organisms):
- **Which orders:** billed lab services of the *Microbiology* sub-category (starter wound / sputum / stool culture added
  when their codes are free). Menu *Microbiology* (`microbiology` view / create / authorise / print in Service
  Management → Laboratory; view + create granted on upgrade to Result Entry holders, authorise by hand). The ordinary
  result entry refuses an order that has a microbiology case.
- **Case:** `micro_cases` (MB number, specimen and source, received, Gram stain, culture status Received → Incubating →
  Preliminary → Final, no-growth hours); `micro_isolates` (organism from `micro_organisms`, colony count, significance,
  resistance markers ESBL / MRSA / VRE / carbapenemase → *alert organism*); `micro_ast` (antibiotic from
  `micro_antibiotics`, method disk / MIC, value, S / I / R entered by the microbiologist – CLSI / EUCAST breakpoint
  tables are licensed, so no automatic interpretation; *report to clinician* tick for cascade / selective reporting).
  Organism and antibiotic lists seeded and editable on the setup page.
- **Reports:** a preliminary report (Gram stain, positive blood culture – the phone call to the clinician is recorded
  as the critical communication) and the final report write the order's `diag_results` (Authorised, one level; the
  final replaces the preliminary) so the EMR shows them; only antibiotics ticked *report* are shown to clinicians.
- **Infection control:** final isolates with an alert marker are listed on an *Alert organisms* page (shared with the
  Infection Control menu) for isolation follow-up.
- **Cumulative antibiogram:** % susceptible per organism × antibiotic for a period, first isolate per patient per
  organism (CLSI M39), optionally inpatients / outpatients or one specimen type; organisms with fewer than 30 isolates
  flagged; CSV export; shared with Infection Control.

## HP — Histopathology and cytology (20 Dec, user: "build histopathology and cytology") — built

Until now a biopsy was an ordinary lab service with a free-text report. Recommended options taken (CAP / ADASP practice,
CBAHI laboratory standards: specimen identification, block / slide traceability, report sign-out by a pathologist,
amended reports kept, retention):
- **Which orders:** billed lab services whose sub-category is *Histopathology* or *Cytology* (a *Cytology* sub-category
  and starter services – large biopsy, Pap smear, FNA, body fluid – are added at upgrade when their codes are free).
  New menu *Histopathology & Cytology* (`histopathology` view / create / authorise / print, in Service Management →
  Laboratory; view + create granted on upgrade to Result Entry holders, authorise = pathologist sign-out by hand). The
  ordinary lab result entry refuses these orders once a case exists ("reported in Histopathology & Cytology").
- **HP1 Accessioning and bench.** `path_cases` (case number S26-000001 surgical / C26-000001 cytology, from the order;
  clinical history; optional link to the OT case whose specimen it is), `path_specimens` (parts A, B …: site,
  description, container, fixative, fixation start – formalin time is shown), `path_blocks` (A1, A2 … per part, with the
  archive location), `path_slides` (routine H&E, special stain, immunohistochemistry, recut, Pap / Giemsa for cytology;
  Requested → Ready). Status Received → Grossed (gross description) → Processing → Slides ready → Reported. Frozen
  section (`path_frozen`: requested / reported with the intra-operative diagnosis and the minutes taken).
- **HP2 Reporting, sign-out, addenda, archive.** Microscopy, final diagnosis, synoptic cancer fields (site, histologic
  type, grade, size, margins, lymphovascular invasion, nodes, pT / pN, as key–value lines), cytology adequacy and
  category (Bethesda for cervical cytology: NILM, ASC-US, LSIL, ASC-H, HSIL, SCC, AGC; thyroid Bethesda I–VI). Sign-out by
  a pathologist (`histopathology:authorise`) writes the report into the order's `diag_results` (Authorised, one level) so the EMR, critical-result and
  report paths work unchanged. After sign-out only addenda / amended reports (`path_addenda`, reason required; the EMR
  report is updated with the addendum appended). Block / slide loans (`path_loans`) and turnaround (received → signed
  out, working days not counted separately) on the list.

## CP — Clinical pharmacy (20 Dec, user: "Start clinical pharmacy") — built (CP1–CP5)

User asked for: pharmacist verification, a patient's-own-medication (POM) workflow (doctor records on admission,
pharmacist verifies), IV preparation and verification, TPN preparation, protocols such as PCA, and anything else that
belongs. Saudi basis: CBAHI MM standards (pharmacist review of every inpatient order before the first dose except
emergencies, high-alert / LASA safeguards, independent double-check, controlled-drug accountability, medication
reconciliation), SFDA controlled-substance rules and Saudi Vigilance (ADR), MOH antimicrobial stewardship.
Recommended options taken:
- **CP1 Pharmacist verification and interventions.** `medications.verify_status` (NULL = waiting, Verified,
  Clarification needed, Rejected) + by / at / note – a new column, so the many `dispense_status` filters don't change;
  medicines ordered before CP1 are marked Verified at upgrade. Queue *Medication Verification* (menu `pharmacy_verify`
  view / verify / edit, view + verify granted on upgrade to Inpatient Panel holders): inpatient orders first, waiting
  time, STAT flagged, allergies / interaction overrides already on record, active medicines, weight and the latest
  creatinine shown as information (no dose engine). Verify / ask for clarification / reject with a note and an optional
  **intervention** (`pharm_interventions`: type, recommendation, prescriber response, outcome). **Gate behind a setting**
  (`compliance_settings.require_rx_verification`, off by default – the hospital switches it on): when on, the OP / IP
  panels dispense only verified lines; a rejected line is never dispensed; the MAR records a dose of an unverified
  medicine only with a reason (emergency / STAT first dose, retrospective review – not a hard block), logged. The EMR
  medication list shows the verification state. High-alert and LASA flags on the Generic Master (`drug_generics.high_alert`,
  `lasa`), shown on verification, dispensing, the MAR and the EMR list.
- **CP2 Patient's own medication and admission reconciliation.** On the IP chart the doctor records each medicine the
  patient brought (drug, strength, form, quantity, expiry, condition) with a decision Continue / Hold / Stop (= admission
  medication reconciliation). The pharmacist verifies (identity, in date, fit to use, counted, storage bag / locker) or
  rejects (pharmacy supplies instead). *Continue* + verified creates an IP medication with supply *Patient's own*: on the
  MAR, never dispensed or charged. At discharge: returned to the patient or destroyed (witness). New tables in
  `merge.MOVE`.
- **CP3 Controlled drugs and high-alert double-check.** Controlled class on the Generic Master (Narcotic / Psychotropic
  / Controlled); register derived from the `stock_moves` ledger (no parallel balance); witnessed wastage, two-signature
  shift counts with discrepancy notes, a witness pharmacist at dispensing. MAR: a high-alert dose needs an independent
  double-check by a second nurse (the transfusion second-nurse pattern).
- **CP4 IV admixture and TPN.** Compounding queue: order → verified → prepared (ingredient lots issued from stock) →
  checked by another pharmacist → released, with a label and beyond-use date. TPN order (weight, fluid, amino acid,
  dextrose, lipid, electrolytes) with computed kcal, glucose infusion rate, osmolarity (peripheral > 900 mOsm/L flagged)
  and calcium-phosphate warning – tested against hand-worked examples. Ingredients charged to the IP account as now.
- **CP5 Protocols and stewardship.** PCA order (drug, concentration, bolus, lockout, basal, 1 h / 4 h limit) and nursing
  PCA monitoring (pain, sedation, RR, SpO2, attempts vs delivered, cumulative dose, alerts). Insulin / heparin infusions
  as order-set protocol templates, not a titration engine. Antimicrobial stewardship: restricted antibiotics need
  approval, 72-hour review flag. ADR report (Saudi Vigilance fields) from the patient's chart.

## I — Adult ICU (20 Dec, user: "Start ICU") — built (I1 + I2)

Built like NICU: the bed, IP account and wristband stay in ADT; an ICU episode is the clinical layer on the patient's
current admission. New module *Critical Care*, menu `icu` view / create / edit / print, granted by hand. Choices (Saudi
setting – MOH / CBAHI critical-care standards ask for regular documented assessment, a severity score on admission,
daily review and device-associated infection surveillance; recommended options taken):
- **I1 Episode, flowsheet, devices.** `icu_episodes` (one Active per patient, on the current admission; source ER /
  Ward / OT / Other hospital; weight for urine-output rates; ended Transferred to ward / Discharged / Died / Transferred
  to another hospital with a note). Flowsheet `icu_obs`: vitals (MAP computed from SBP / DBP when blank), GCS
  (E / V / M), RASS, CPOT pain, respiratory support (Room air … Invasive ventilation) with mode, FiO2, PEEP, tidal volume,
  set rate, plateau pressure; ABG (pH, PaO2, PaCO2, HCO3, lactate; P/F ratio computed), vasopressors (drug + dose
  µg/kg/min), glucose, intake and urine per entry. Alerts computed, never stored (Surviving Sepsis 2021 / ARDS / NICE-SUGAR
  ranges): MAP < 65, HR < 40 or > 130, RR > 30, SpO2 < 90, temperature < 36 or > 38.3, GCS fall ≥ 2 from the previous
  entry, RASS ≥ +2 or ≤ −4, lactate > 2, P/F < 300 (< 100 severe), plateau > 30, glucose < 4 or > 10, urine < 0.5 mL/kg/h
  (from the previous entry's interval and the weight). Devices `icu_devices` (central line, arterial line, endotracheal
  tube, tracheostomy, urinary catheter, dialysis catheter, PICC, nasogastric tube; site, inserted / removed): device days
  computed – the denominators infection control uses for CLABSI / VAP / CAUTI rates.
- **I2 Scores and summary.** APACHE II on admission (`icu_apache`: worst values of the first 24 h entered by the doctor,
  prefilled from the flowsheet; age and chronic-health points; score computed – no predicted mortality, which needs the
  diagnostic category weights) and daily SOFA (`icu_sofa`, one per day: P/F with ventilation, platelets, bilirubin, MAP /
  vasopressors, GCS, creatinine / urine output; score and change from the previous day computed). ICU discharge summary
  print (course, ventilator / device days, scores, outcome).

## Rooming-in cradle and newborn band (20 Dec, user request)

The user asked for a temporary automatic admission of each newborn in a cradle bed at the mother's bed (no fee or bed
charge, shown for nurses' data entry, removed at the mother's discharge, normal ADT / NICU when needed). **Built as a
rooming-in record, not an ADT admission** (decision recorded per the standing instruction): a second open stay on the
mother's bed would show her bed twice on the bed board and inflate the census / occupancy (several hard-coded stay
filters), an admission would block the normal ADT / NICU admission ("already admitted"), create an IP encounter, bill
and HL7 A01, and refuse a male newborn in a female unit. `ob_rooming_in` (baby, mother's admission) is created when a
live birth is registered and the mother is admitted; **active is computed**: the mother's admission is current, the
baby is alive and has no admission of its own – so it follows the mother's transfers, disappears at her discharge /
cancellation, and a normal ADT admission of the baby takes over (NICU then starts on it). Shown as a 👶 cradle line under
the mother on the bed board and the Nursing IP list (link to the newborn check); never counted in beds, census,
occupancy or charges. Nurses' newborn entries are the Postnatal newborn checks (no encounter needed). The **newborn
band** prints from the delivery (`labour.baby_band`): baby MRN barcode, birth date / time, sex, mother's name and MRN
(CBAHI two identifiers + mother link), infant 152 × 19 mm, 1–4 copies, audited.

## Newborn referral to Neonatal / Pediatrics (20 Dec) — built

- User: no admission for a well newborn; nurses / doctors need the baby's file, documentation and basic services (ABO
  grouping, vaccinations) with billing. First built as an OPD referral, then changed by the user: "IP referral will be
  better; if any orders are there, bill for baby generated separately; covered by the mother's insurance → insurance,
  else cash; if not covered or cash, … billing should be done same as OPD before proceeding; doctors and nurses should
  get validation".
- **Saudi rule** (asked by the user, checked online – Insurance Authority FAQ, ia.gov.sa): a newborn's treatment is
  covered under the mother's policy for up to 30 days from birth, up to the policy maximum, until the baby is added to
  a policy of its own (retroactively from birth).
- **Built:** *Refer to Neonatal / Pediatrics* on the baby's row (labour:create) opens a visit for the baby with a
  Neonatal / Pediatrics doctor (department names Neonat / Pediatr / Paediatr first) via `create_encounter(bill=False)` –
  no consultation charge, no admission (an IP encounter without an admission can't order: `ipd.can_order` /
  `post_orders` need the admission) – and an `nb_referrals` row. With the mother's valid policy and the baby ≤ 30 days
  old, a **dependent policy** is copied onto the baby (valid until the earlier of her policy end and birth + 30 days), so
  price lists, claims and eligibility work unchanged.
- **Billing per order** (`newborn_billing.route_orders`, called after `place_services` in `orders.place` and the
  order-set apply only): a service is covered when the baby is in cover and the insurer's price list in force (if any)
  has a price for it → posted onto the baby's **insurance account** (a running Services bill under the dependent policy,
  priced from the insurer's list; created at the first covered order; the lab / imaging see it at once). A cash baby or
  an uncovered service stays unbilled → **front office, same as OPD** (Billing → New invoice; the visit is Self pay) and
  doesn't start until billed. Nothing is billed when nothing is ordered. Cancelling a posted order before work starts
  removes its line (`newborn_billing.unpost`).
- **Validation for doctors / nurses:** a coverage notice on the EMR chart and the nursing vitals page
  (`labour/_newborn_cover.html`, Jinja `newborn_cover(eid)`) – covered until <date>, or cash; the services waiting for
  front-office payment; ordering flashes what went to the insurance and what must be paid first. Deposits were
  considered and dropped by the user ("billing same as OPD").
- Not done: NPHIES newborn-specific claim fields; a per-service benefit table (the price list stands in for it).

## Phase 59 — CSSD (central sterile services) — 59a–59d built (complete)

**Goal:** every reusable instrument set is tracked from dirty return to sterile use on a patient, with the
sterilization records Saudi MOH / CBAHI require, and a failed load can be recalled to the patients it reached.
Sources (chosen without asking, per the user's standing instruction): MOH General Directorate of Infection Prevention
and Control (GDIPC) *Guidelines for Central Sterile Processing* (2021) and *Approved CSSD Supplies, Equipment, Design
and Civil Requirements* (2021); CBAHI hospital standards chapter *Central Sterile Service Department (CSS)*;
AAMI ST79 / ISO 17665 (steam), ISO 11140 (chemical indicators), ISO 11138 (biological indicators).

- **Rules taken from the sources:** Bowie-Dick test every day a dynamic-air-removal steam sterilizer is used, before
  the first load; a failed test stops the sterilizer. Physical parameters (time, temperature, pressure) checked and
  initialled at the end of every cycle – a load with wrong parameters is not released. Chemical indicator in every
  pack (internal) and on it (external); process challenge device per load. Biological indicator daily for each steam
  sterilizer (weekly at least) and in **every load containing implants** – an implant load stays in quarantine until
  the BI is negative (documented early release only in an emergency, by the supervisor, with a reason). A positive BI
  recalls every load of that sterilizer since the last negative BI. Washer-disinfector soil test, ultrasonic foil
  test, sealer seal check weekly. Records kept at least one year; a computerised tracking and tracing system with
  recall. Packs: event-related sterility with a shelf-life date per packaging type (setting).
- **59a – sets and process** (`hms/cssd/`, menus in a new *CSSD* module, granted by hand; Master → *CSSD Setup*
  granted on upgrade to `bb_master` / `services` holders): masters – instrument sets / trays (items and counts,
  department, implant flag), sterilizers and washers (type Steam / ETO / Plasma / Washer-disinfector / Ultrasonic,
  programs), packaging types (shelf life days). Each physical set copy (`cssd_set_copies`, barcode) moves through:
  Received dirty (from OT / ward, count checked, missing / damaged noted) → Washed (washer cycle) → Packed (count,
  inspector, CI inside, pack label with Code 128, expiry) → Loaded on a sterilization load (`cssd_loads`: sterilizer,
  program, cycle number, operator) → load result (physical parameters OK, external / internal CI, PCD, BI if any) →
  Released (sterile store) / Quarantined (implant or BI pending) / Failed (back to packing) → Issued to OT / ward →
  Used on a patient (OT case or ward) → back to Received dirty. Two-person release of a load (operator ≠ releaser).
- **59b – QC, traceability, recall:** QC log per machine (Bowie-Dick, leak test, BI with incubation read-out, washer
  soil test, ultrasonic foil test, sealer check) gating use (no Bowie-Dick today → no steam load); BI result on the
  load; a positive BI or failed physical result recalls the loads since the last negative BI with the patients who
  received their packs (OT case usage), an incident and a notification list; expired packs back to reprocessing;
  reports (loads per sterilizer, BI / Bowie-Dick failures, turnaround, packs per department).
- **Done when:** a set goes dirty → washed → packed → sterilized → released → issued → used on a patient → back, the
  sterilizer cannot run without today's Bowie-Dick, implant loads wait for the BI, and a failed BI lists every pack and
  patient to recall.

- **59a as built (user, 16 Dec):** besides the cycle above – CSSD **sub-store link** (`inv_stores.is_cssd`, seeded
  *CSSD Sub-Store* under the General Main Store; packaging items per pack and the BI per load are taken first expiry
  first, refused without stock; set items may carry an Item Master code `[CODE]`; item types *Instrument*, *CSSD
  consumable*), **sets mapped to surgery / procedure / dental services** (`cssd_service_sets`), **locations**
  (`cssd_locations`: OT theatres, OPD clinics, procedure rooms, wards, ER, dental – seeded from the theatre, clinic and
  station masters), **issue for a surgery** (`ot_request_id`) **or a procedure order** (`service_order_id`): pick list
  of the mapped sets with sterile counts, the pack carries patient and visit, the theatre's location preselected;
  the theatre nurse confirms packs opened on the patient on the OT case (`otcase.cssd_use`, `ot_case_id`), the ward
  pre-op checklist shows "n of m sets issued by CSSD"; events stored as fixed keys (`cssd.EVENTS`); the pack keeps its
  own wash cycle (`cssd_copies.last_wash_id`).

- **59b-1 built:** composition versions (`cssd_set_versions`, new version only when the instruments change, reason
  kept; packs keep the version they were checked against), receipts (CSR…, per location / department, duplicate scans
  ignored, an already-dirty set refused), inspection per instrument against the current version with the
  inspection checklist (clean / dry / function), discrepancy → pack labelled INCOMPLETE with the shortfall, packing
  only after inspection and the full packing checklist (Checklists in CSSD Setup), issue for an OP procedure order.
- **59b-2 built:** machine QC log (`cssd_qc_tests`): Bowie-Dick every day per steam sterilizer – no steam load without
  today's latest test passed, a failure takes it out of use until a later pass –, leak / washer soil / ultrasonic foil /
  sealer tests weekly (due or failed shown on Sterile Processing); instrument repairs (`cssd_repairs`) opened by
  inspection damage or shortfall and followed to Repaired / Replaced / Condemned / Found. **Moved to 59c:** SFDA
  registration and GTIN / UDI on instrument and implant items (with the loaner implant sets).

- **59c plan (user, 16 Dec: "Start CSSD 59c"; three parts, each with its own full run and push):**
  - **59c-1 storage and reservations (P5) – built:** `cssd_bins` (code, rack, shelf, bin; Master → CSSD Setup → Storage bins);
    `cssd_packs.bin_id`; put-away by scanning the bin then the packs, moves between bins (events *Put away*, *Moved*);
    the Sterile store tab shows each pack's bin and counts packs not put away (acceptance: every released pack located);
    issue, receive, expiry and recall clear the bin. **Reservations** as columns on the pack (`reserved_ot_request_id`,
    `reserved_at`, `reserved_by` – no new status, the CHECK lists can't change on existing databases): a Reservations
    page lists the scheduled surgeries with the sets their services need (`case_target` need), reserved / free sterile
    counts, *Reserve* picks free packs first expiry first that are still valid at the surgery's start; issuing refuses a
    pack reserved for another case and preselects the case's reserved packs; reservations are released on page load
    when the surgery is Cancelled / Completed / Postponed or its start passed more than 24 h ago, and by expiry, recall
    and receive (events *Reserved*, *Reservation released*).
  - **59c-2 department requests (P6) – built:** `cssd_requests` (CRQ…) + lines (set, qty, issued qty): a ward / OPD / OT user
    asks for sets for a location (menu `cssd_requests` view / create / receive, granted on upgrade to `nursing_indent`
    and `ot_preop` holders); CSSD approves or rejects (reason), allocates free packs first expiry first (reserved packs
    skipped) and issues through the same issue code; the destination acknowledges receipt by scan (`cssd_packs.ack_at`
    / `ack_by`); a returned unused pack is checked for integrity – intact goes back to the sterile store (keeps its
    expiry, needs put-away), not intact is reprocessed. Par levels per location move to 59d (shortfall report).
  - **59c-3 loaner sets and implant UDI (SFDA) – built:** loaner (vendor) sets received for a surgery (`cssd_loaners`, LN…,
    vendor from `vendors`, items and implants with GTIN / lot): a temporary set + copy runs the normal cycle (implant
    BI quarantine included) before use and is reprocessed before going back to the vendor (count checked); implants
    used on the OT case recorded by GS1 scan (`drugs.parse_barcode`: GTIN, lot, expiry; serial) next to the OT charge
    line, linked to the patient (`merge.MOVE`). Loaner implant billing (consignment) stays outside 59c.
    Built as `ot_implant_uses` (search *Implant register*); Item Master `sfda_code` is checked against the SFDA drug list
    only for medicines – a device keeps its MDNR registration (SFDA medical device registration) as typed.

- **59d plan (user, 16 Dec: "Start CSSD 59d"; two parts, each with its own full run and push):**
  - **59d-1 non-conformance and recall (P7) – built (licence check included):** `cssd_nonconformances` (NC…; kind Wet pack / Torn or damaged packaging /
    Indicator not changed / Failed load / Positive BI / Missing or wrong instrument / Soiled after cleaning / Expired
    pack issued / Other; load, pack, copy, recall) – raising one also opens a Quality **incident** (category
    *Sterilization / CSSD*, added to the `incident_category` list; the patient when a used pack is involved) so the
    investigation, corrective / preventive actions and closure use the incidents module (phase 54a, CBAHI CAPA).
    **Recall workflow** (`cssd_recalls` RC… one per load + `cssd_recall_notices`): opened automatically when a released
    load is recalled (positive BI) or by hand (`override`, reason) for a released load; the page lists every pack –
    used ones with patient, surgery and surgeon become notices to the treating doctor plus one to infection control,
    unused ones must come back –, the other loads of the same sterilizer released since its last negative BI (MOH GDIPC:
    recall back to the last negative BI) with *Recall these loads too*; closure (`override`) needs every notice
    recorded (who was told, when), no recalled pack still out, and a closure note; a recall also raises a
    non-conformance (and so an incident).
  - **59d-2 dashboard, reports, par levels (P8 / P5) – built (licence check went into 59d-1):** CSSD dashboard (sets by stage, loads running /
    quarantined, overdue BI, packs expiring within 7 days, open requests / recalls / non-conformances / repairs, QC
    due); MIS for a date range (received, washed, packed, loads per sterilizer with failures, BI / Bowie-Dick failure
    rates, turnaround dirty → sterile, packs issued per location, consumables taken from the CSSD sub-store; CSV,
    print); **par levels** (`cssd_par_levels`: location × set × qty) with a shortfall report (packs at the location
    vs par) and *Request the shortfall* (a CSSD request); **staff licence** – `compliance_settings.require_cssd_licence`:
    releasing a load (also early release) and closing a recall need the user's current practitioner licence (SCFHS
    sterilization, CBAHI CSS chapter).

### CSSD roadmap – the user's 8-phase plan (16 Dec) mapped onto 59a–59d

The user's phase plan (masters → receiving → packing → sterilization → sterile inventory → distribution → traceability
→ reports / go-live) is kept as the checklist; what 59a already covers is marked, the rest is scheduled. Key design
rule kept from it: the **standard composition** of a set (master, versioned) is separate from the **actual
instruments** found in a physical set (operational check at inspection / packing).

| User phase | Built in 59a | Planned |
|---|---|---|
| P1 Master configuration | Set master (code, name, department, packaging, implant flag), composition with standard quantities, physical set copies with barcodes, machines with programs, packaging with shelf life, locations, service mapping | **59b:** instrument category master and instrument master (Item Master items of type *Instrument*, SFDA device registration / GTIN – UDI for implants), **set version control** (`cssd_set_versions`: a revision keeps the old composition; each physical copy and pack records the version it was checked against), checklist master (inspection / packing items per set type) |
| P2 Receiving & processing | Receive dirty from a department / location (scan), wash / ultrasonic cycle Pass / Fail with machine and cycle | **59b:** receipt number per batch received (`cssd_receipts`, CSR…), cleaning method and operator (manual / ultrasonic / washer), **inspection against the set's composition version** per instrument (present / missing / damaged → discrepancy record and the instrument repair / replacement log), drying confirmation |
| P3 Packing | Pack with a second person checking the count, packaging from the CSSD store, pack number, Code 128 label | **59b:** packing queue of inspection-approved sets only, per-instrument quantity verification (expected vs actual, from the version), mandatory configurable packing checklist (cannot pack until every item is ticked), missing / damaged recorded on the pack |
| P4 Sterilization | Load with sterilizer / program / cycle, physical parameters, external / internal CI, PCD, BI (required with implants), failure → reprocess, implant quarantine until a negative BI, release by another person, early release with override + reason, positive BI → recall | **59b:** daily **Bowie-Dick** / leak test per steam sterilizer gating the first load (MOH GDIPC), BI incubation read-out time, load compatibility (steam vs low-temperature packaging), machine QC log (washer soil test, ultrasonic foil test, sealer seal check weekly) |
| P5 Sterile inventory | Sterile store list with expiry, expired packs back to reprocessing | **59c:** rack / shelf / bin hierarchy (`cssd_bins`), put-away by scan, transfers between bins, **reservations** for a booked surgery (auto-suggest from the OT schedule and the service mapping), stock movement history, par levels per location |
| P6 Distribution & return | Issue to a location (scan / tick), issue for a surgery / procedure order with the patient, use confirmed on the OT case or by MRN, return dirty → reprocess, returned unused recorded | **59c:** **department requests** (`cssd_requests`: ward / OPD / OT asks for sets, approve / reject, allocate eligible packs FEFO), acknowledgement of receipt at the destination (scan), return inspection (used / unused, pack integrity), loaner (vendor) sets for implants with receipt / return to the vendor |
| P7 Traceability & quality | Per-copy history (`cssd_events`), pack → load → patient, load recall listing patients the packs were used on | **59d:** pack lifecycle report (search by pack, set, load, patient), quarantine screen, **non-conformance** records with corrective / preventive action (linked to the Quality incidents module, phase 54a), recall workflow with notification list (doctors, infection control) and closure, audit report by user |
| P8 Reports & go-live | Audit rows on every step (NCA ECC chain) | **59d:** CSSD dashboard (by stage, overdue BI, expiring packs, loads per sterilizer), MIS (receiving, processing turnaround, sterilization failures, BI / Bowie-Dick failure rates, packs per department), consumables usage from the CSSD sub-store, sterilizer / washer data import (printout file or machine interface – vendor-dependent), roles, UAT checklist |

**Saudi requirements applied across 59b–59d** (chosen per the standing instruction):
- **MOH GDIPC** *Guidelines for Central Sterile Processing* (2021): daily Bowie-Dick before the first load; physical
  parameters checked and initialled every cycle; BI daily per steam sterilizer and in every implant load; no release
  with wrong parameters; computerised tracking and tracing with recall; sterilization records kept **at least one
  year** (implant traceability for the life of the patient record – no CSSD rows deleted; `retention` never purges
  them).
- **CBAHI** CSS chapter: CSSD supervisor licensed by **SCFHS** in medical sterilization, 20–50 % of staff licensed
  (59d: staff licence check through `practitioner_licences` for release / supervisor actions); PPE and immunisation
  are policies outside the system; unloading checks (packs intact, dry, indicators changed) on the load result.
- **SFDA**: instruments and implants registered (MDNR); implant GTIN / UDI captured on the pack and on the OT case
  (59b instrument master, 59c loaner sets) so a field safety notice can find the patients.
- **HIMSS EMRAM**: closed-loop traceability – scan at every step, pack linked to the patient's encounter (built for
  OT / procedure issue in 59a).
- **NCA ECC / SDAIA PDPL**: every step audited in the hash-chained log; pack labels carry no patient identifiers
  (the link lives in the database only).
- **Acceptance criteria** (user's table) used as the done-when of each part: composition versions preserved (59b);
  receive with discrepancy tracking (59b); no packing without the checklist (59b); no release of a failed or
  unapproved load (59a ✓); every released pack located by rack / shelf / bin (59c); issue and return by Pack ID
  (59a ✓); a Pack ID traced from processing to its destination and back (59a ✓, report 59d); reports reconcile
  with the transactions (59d).

---

## Phase 57d — PostgreSQL — decided, not started (`vision.md` stage E1)

**Decided (23 Dec 2026, by the user):** Ḥayāh becomes one shared system for many facilities of one hospital group
(`vision.md`, `ARCHITECTURE.md` §14.3). Many sites writing at once and automatic switch-over need PostgreSQL, so it
**replaces** SQLite in production instead of being an option beside it.

**History:** deferred on 15 Dec 2026, agreed with the user, because 57a–57c met the backup and recovery need of one hospital
(standby restore, hourly verified off-site copies; switch-over by a person in about 15–30 minutes). It was to be taken up when
scale, automatic switch-over or hosting policy required it; the multi-facility direction now does.

**Goal:** PostgreSQL with streaming replication to a standby and automatic switch-over, sized for all facilities. Proposed
targets are in `vision.md` §5.

**Needed before coding**

| Item | Who |
|---|---|
| Hosting in the Kingdom, and the second data centre | Group / IT |
| A PostgreSQL server for development and tests (none on the development machine) | IT |
| PostgreSQL version, and `psycopg` as a new dependency (written reason, licence, maintenance – `ARCHITECTURE.md` §2) | Project |
| A freeze on new departmental modules while the SQL is ported (safety and defect fixes continue) | User |

**What the port touches** (`hms` Python files + `schema.sql`; 23 Dec is a text count over all sub-packages, 15 Dec was approximate
and may have counted fewer files):

| SQLite construct | 15 Dec | 23 Dec | PostgreSQL |
|---|---|---|---|
| `.execute(` calls (all `?` placeholders) | ~2,200 | 5,268 | adapter converts `?` → `%s` |
| `datetime('now', 'localtime')` / `date('now', …)` | ~226 / ~27 | 624 / 76 | a `now_local()` SQL function (hospital time zone), `CURRENT_DATE` |
| `INSERT OR IGNORE` | ~93 | 153 | `INSERT … ON CONFLICT DO NOTHING` |
| `cursor.lastrowid` | ~144 | 390 | `RETURNING id` |
| `INTEGER PRIMARY KEY AUTOINCREMENT` | ~178 | 503 | `GENERATED BY DEFAULT AS IDENTITY` |
| `PRAGMA` / `sqlite_master` (migrations, checks) | ~35 / ~43 | 41 / 59 | `information_schema` / `pg_catalog` |
| `strftime(` (also Python) / `julianday(` / `group_concat` | ~103 / 8 / 7 | 229 / 20 / 6 | `to_char`, date arithmetic, `string_agg` |
| `BEGIN IMMEDIATE` (write lock before read) | 4 | 5 | `SERIALIZABLE` transactions or advisory / row locks |
| Triggers with `RAISE(ABORT …)` (audit chain, e-invoices) | 4 | 4 | PL/pgSQL trigger functions |
| `executescript(schema.sql)`, `EXTRA_COLUMNS` / `_rebuild_for` migrations | – | – | a PostgreSQL migration runner |
| Text comparison (`LIKE` is case-insensitive in SQLite) | many | many | `ILIKE` / `lower()` |
| Money and quantities stored as `REAL` | many | many | `numeric` (`DATABASE.md`) |

**Proposed parts** (numbered rules are written before each part is built)

1. **57d-1 Adapter:** one module for all database access, chosen by `HMS_DATABASE_URL`. 57d-1a on SQLite, behaviour unchanged;
   57d-1b adds the PostgreSQL connection. Rules below. **Both are built.**
2. **57d-2 Schema:** PostgreSQL schema, functions, triggers and migration runner. Rules below. **Built.**
3. **57d-3 SQL port:** construct by construct, with the existing tests run on both engines. Rules below. **57d-3a (dates), 57d-3b (text searches), 57d-3c (`COLLATE`), 57d-3d (the last 49) and 57d-3e (what a real server refused) are built;** what the adapter can't see is listed at the end of the rules.
4. **57d-4 Concurrency:** every read-then-write path that relied on the single SQLite writer (stock, number series, beds, cashier,
   audit chain) gets explicit locks and a test with parallel requests. **Rules written 25 Dec, see below; not started.**
5. **57d-5 Data copy:** a one-off SQLite → PostgreSQL tool with row counts, money totals and the audit-chain check.
6. **57d-6 Operation** (backup, restore and drill built 25 Dec; live servers open)**:** streaming standby, automatic switch-over, backups, adapted recovery bundles, load test and a recovery drill.

**Done when:** the full suite passes on PostgreSQL, copied data reconciles, and the recovery targets are met in a drill. The
facility structure (stage E2) is planned separately and starts after this phase.

**Until then:** SQLite with hourly bundles (57a / 57b) stays in production use, for one hospital per installation.

### Phase 57d-1 — Database adapter: rules (57d-1a built 23 Dec, 57d-1b built 24 Dec 2026)

**Goal:** all database access goes through one module, `hms/dbapi.py`, so that the engine can change without touching the 177
files that use the database. After 57d-1 the application still runs on SQLite exactly as before.

**Two steps.** 57d-1a needs no PostgreSQL server and no new dependency. 57d-1b needs both, and is not started before the items
under *Needed before coding* exist.

**Found in the code (23 Dec 2026)** – about 5,325 `execute` / `executemany` calls, 617 of them f-strings; 390 uses of `lastrowid`; 57
`executemany`; 8 places outside `db.py` that read `PRAGMA table_info` or `sqlite_master`. These need more than a text translation:

| # | Finding | Where | Why it matters |
|---|---|---|---|
| F1 | `db.in_transaction` means "a **write** is open" in SQLite; in PostgreSQL a plain SELECT normally opens a transaction too | `security.chain_insert`, `security.log_view`, `dr.make_bundle` | View audits would be skipped, or audit rows never committed, without any error |
| F2 | After a database error PostgreSQL refuses every statement until a rollback; SQLite carries on | Errors swallowed in `hl7.emit`, `contracts.check_policy`, `security.log_view` | A failed HL7 insert would make the registration it belongs to fail; a failed eligibility check would lose its result |
| F3 | Every POST takes the single write lock before its first read | `db.get_db` | Document numbers, stock, beds and the audit chain rely on it |
| F4 | `INSERT OR IGNORE` followed by `lastrowid`: when the row already exists SQLite gives the id of an **earlier** insert | `critical.py` (raise), `rad_safety.after_authorise` | The audit row can name the wrong alert – possible today, on SQLite |
| F5 | `SELECT last_insert_rowid()` | `obstetrics.py` (ANC visit) | SQLite only |
| F6 | `sqlite3.IntegrityError` caught by name | `appointments.py` (2) | Another engine raises another class |
| F7 | `IS ?` (5) and `IS NOT ?` (2) compare with NULL allowed | 7 uses in 5 files | Not valid in PostgreSQL |

**Decisions**

- D1. No ORM and no SQL builder: the SQL stays as written, with `?` placeholders. New code keeps writing it that way.
- D2. PostgreSQL first reproduces SQLite's single writer with one global lock. It is safe but **not faster**; more simultaneous
  writers come only with 57d-4.
- D3. Dates and times stay text (`YYYY-MM-DD HH:MM:SS`, hospital local time) in the first PostgreSQL version, because the code
  compares and cuts them as text. Real timestamp types are a later change.
- D4. Decimal values are read as Python `float`, as today, so calculations, templates and JSON don't change.
- D5. Left to 57d-2 / 57d-3: SQL that needs rewriting (`group_concat`, `strftime`, `julianday`, date arithmetic, `LIKE` /
  `COLLATE NOCASE`, sums of comparisons, loose `GROUP BY`), triggers and migrations.

#### 57d-1a – one door to the database (SQLite only)

1. **One module.** `hms/dbapi.py` is the only file in `hms/` that imports `sqlite3`. `db.py`, `dr.py` and `appointments.py` use it.
2. **Same connection.** On SQLite, `dbapi.connect()` returns a subclass of `sqlite3.Connection` (`factory=`) with the same row type,
   10-second wait, foreign keys and commit behaviour. Existing calls such as `db.execute(...)` don't change.
3. **Engine choice.** `HMS_DATABASE_URL` (environment) or `DATABASE_URL` (app config). Empty = SQLite at `DATABASE`. Anything else
   stops the start with a clear message; a PostgreSQL address answers "not available yet". It never falls back to SQLite
   silently.
4. **The URL is a secret.** It is never logged, flashed, shown on a page, written to the audit trail or put in a recovery bundle.
   Error messages repeat no part of it: a badly written URL can carry the password in its host or scheme.
5. **Write transaction.** `db.begin_write()` replaces every literal `BEGIN IMMEDIATE` in `hms/`. `get_db()` still calls it for each
   POST before the first read (F3).
6. **Meaning of `in_transaction`.** Documented as "this connection holds an open write", and tested: False after a SELECT, True
   after an INSERT, False after commit and rollback (F1).
7. **Savepoints.** `with db.savepoint():` undoes only its own block when it fails, then passes the error on; `try / except` goes
   around it, never inside. Without an open transaction it starts one and leaves it for the caller to commit. Used where a
   database error is swallowed and the work goes on: `hl7.emit` (the insert), `contracts.check_policy` (a database error undoes
   the check; a payer problem keeps its message log, as before) and the document loop in `gl_post`. The block must not commit.
   **Not** in `security.log_view`: a savepoint would make `chain_insert` believe a write is already open and read the last hash
   without the lock. There a failure rolls back the half-written audit row.
8. **Errors.** `dbapi.IntegrityError`, `dbapi.OperationalError` and `dbapi.Error` are the only names caught outside `dbapi.py` (F6).
   After an `IntegrityError` the code rolls back or is inside a savepoint before its next statement.
9. **New row id.** `.lastrowid` stays and is used only on a single-row INSERT that always inserts. It is refused by a source check
   on `INSERT OR IGNORE` / `ON CONFLICT`; those callers check `rowcount`, then read the id by the unique key. `critical.py` and
   `rad_safety.py` are corrected: an existing alert is found, and no second "raise" is audited (F4). `obstetrics.py` uses
   `.lastrowid` (F5).
10. **Looking at the schema.** `dbapi.table_exists(db, name)`, `dbapi.columns(db, table)` and `dbapi.integrity_problem(db)` replace
    `PRAGMA table_info`, `sqlite_master` and `PRAGMA integrity_check` outside `db.py` and `dbapi.py`. Table names are checked against
    `[a-z_][a-z0-9_]*`. The stored-SQL check in `assets.py` moves into `db.migrate()`.
11. **NULL-safe comparison.** The 5 `IS ?` become `IS NOT DISTINCT FROM ?`, and the 2 `IS NOT ?` (rehabilitation clash check) become
   `IS DISTINCT FROM ?`. Both engines accept them (SQLite 3.39 or later). The start stops with a message on an older SQLite
   library.
12. **Translator.** `dbapi.to_postgres(sql)` is a pure function, tested on text and not used on SQLite:
    - `?` → `%s`, but never inside quotes, quoted names or comments; every literal `%` → `%%`;
    - `INSERT OR IGNORE INTO …` → `INSERT INTO … ON CONFLICT DO NOTHING`;
    - `datetime('now', 'localtime')` and `date('now', 'localtime')` without further modifiers → `now_local()` and `today_local()`
      (created in 57d-2, in the hospital's time zone, never the database server's);
    - what would silently change its meaning is refused too: `LIKE` (translated since 57d-3b), `COLLATE`, `IS` with a value, `max` / `min` / `round` with two
      values, `CAST AS REAL`;
    - anything it knows it can't translate raises `UntranslatedSQL` naming the construct. It never passes such SQL on unchanged.
13. **Statement list for 57d-3.** `pytest --sql-report` writes every distinct SQL text the application runs during the suite, with file
   and line, to `.pytest_cache/sql_report.txt` (`tests/sql_report.py`). Texts only, never parameter values. It counts how many the
   translator accepts and groups the rest by construct; this is the work list for 57d-3.
14. **No new coupling.** A source test fails on `import sqlite3`, `BEGIN IMMEDIATE` or `last_insert_rowid` in any `hms/` file other than
   `dbapi.py`, and on `PRAGMA` / `sqlite_master` in any file other than `dbapi.py` and `db.py` (whose migration code is 57d-2).
   Comments and docstrings are ignored.
15. **No change for users.** No screen, route, privilege, table or message changes, except the audit correction in rule 9.

**Tests (one per rule, names `test_dbapi_<rule>_*`):** SQLite connection settings and rows; engine choice and refusal; URL never in a
log or error page; `in_transaction`; a registration that survives a failing HL7 insert, and an eligibility error that is still stored on the policy; savepoint
undo; double booking still refused; a second authorisation of a critical result audits once with the right alert; schema helpers
refuse a bad table name; NULL-safe comparison; translator cases (quotes, comments, `%`, a `?` inside text, multi-line, f-string
results, already with `ON CONFLICT`); source check. Existing tests that open the file with `sqlite3` may stay: they check the SQLite
file itself.

**Done when:** the **full** suite passes on SQLite, the statement report exists, and a fixed set of tests, timed several times on
the old and the new code, is not more than 5 % slower. Built 23 Dec: timing 58.4 s before, 58.0 s after (average of three).
Full suite 23 Dec: 482 of 483 passed; the failure was a kiosk test that breaks after 21:00 (fixed, passed alone). SQL report: 5,799
distinct texts, 4,573 translated, 1,226 refused – 624 schema statements and 180 `PRAGMA` / `sqlite_master` (57d-2), **422 for 57d-3**
(mostly date arithmetic and `LIKE`). Two compare columns with `IS` (`billing.py` return events, `cssd/process.py`), one uses `?1`
(`merge.py`). A translated text can still behave differently (list above): only PostgreSQL itself can confirm it.

#### 57d-1b – PostgreSQL connection (needs the test server and `psycopg`)

16. **Dependency.** `psycopg` 3 is added with its reason, licence and maintenance in `ARCHITECTURE.md` §2. It is imported only when the
    engine is PostgreSQL, so a SQLite installation doesn't need it.
17. **Same transaction behaviour.** The connection runs in autocommit; the adapter sends `BEGIN` itself on `begin_write()` or before
    the first writing statement (also a `WITH` that writes). A page that only reads holds no transaction, and `in_transaction` keeps
    the meaning of rule 6.
18. **Single writer (D2).** Starting a write takes one transaction-level advisory lock, waits at most 10 seconds and then gives the
    same "try again" outcome as SQLite. The lock ends with commit or rollback, also when the connection drops.
19. **Same rows.** Rows work by position, by name (any letter case), with `keys()`, `len()`, iteration and `dict(row)`, and have no
    `.get`, so a mistake shows on both engines.
20. **Same values.** Text dates stay `str`, decimals become `float`, whole numbers `int`. The audit-chain hash of the same row is
    identical on both engines.
21. **Row ids.** For an INSERT into a table with an `id` column the adapter adds `RETURNING id` and fills `.lastrowid`. Which tables
    have one is read once from the database.
22. **Percent signs.** Statements with and without parameters take the same path, so `LIKE 'A%'` works in both.
23. **Secure connection.** Except on localhost, TLS with certificate check is required. The application's database user can't create
    roles or databases, and isn't a superuser.
24. **Backup and recovery.** `backup-db` and the recovery bundles refuse on PostgreSQL with a clear message until 57d-6. PostgreSQL
    can't be used in production before then.
25. **Tests.** The `dbapi` tests run on both engines when `HMS_TEST_DATABASE_URL` is set; without it the PostgreSQL ones are reported
    as skipped. Each test uses its own schema, removed afterwards. They refuse a database whose name doesn't end in `_test`.

**Done when:** the adapter tests pass on both engines, including two simultaneous writers that must not interleave, and the SQLite
suite still passes.

**Built 24 Dec 2026** (`hms/pg/connection.py`; `requirements-postgres.txt`). How it differs from, or adds to, rules 16–25:

- **Values travel without a type**, so the column decides, as in SQLite; 2.5 into a whole-number column is refused, not rounded.
  `SUM` / `AVG` of whole numbers come back as `int` / `float`, true / false as 1 / 0.
- **Commit after a failed statement** raises "nothing was saved": PostgreSQL itself would undo everything and report success.
- **Errors** are raised as the `sqlite3` classes and name table, column and constraint only. PostgreSQL's text repeats the row
  (patient data) and never reaches the log.
- **Clock:** each connection gets this computer's current offset, so `now_local()` equals Python's `datetime.now()`; there is no
  setting. The start stops when the two clocks differ by more than 10 seconds.
- **Rule 24 is enforced:** the database name must end in `_test`; `copy_database()` refuses, so no recovery bundle can hold an old
  SQLite file by mistake.
- **`migrate()`** runs on both engines: the upgrades of old SQLite files are skipped on PostgreSQL, which uses `hms.pg.upgrade()`;
  starter data and grants are shared. All 1,640 starter rows in 536 tables were compared: same rows, only internal numbers differ.
- **Tests on PostgreSQL:** `pytest --postgres` runs the application's own tests there (`tests/pg_suite.py`): one database per run, the
  tables a test wrote to are put back before the next. Result: 420 passed, 90 skipped (SQLite file, upgrades from old versions,
  backups, and the tests that check the adapter itself on both engines). With `--unsorted-reversed` every answer without `ORDER BY`
  is turned round: also 420 passed, so no tested screen relies on an order PostgreSQL doesn't promise.

**Rule for new SQL:** no whole number divided by a `SUM` / `COUNT` in SQL (SQLite drops the decimals, PostgreSQL keeps them).

**For 57d-4:** opening a connection takes about 125 ms on Windows and every request opens one → connection pool. **For 57d-6:** the
application's user owns the tables and could switch the audit triggers off (as anyone with the SQLite file can) → a separate owner.

**For 57d-3, not visible to the translator:** PostgreSQL sorts NULL last in `ORDER BY` where SQLite sorts it first; `INSERT OR IGNORE`
also swallows NOT NULL and CHECK errors, `ON CONFLICT DO NOTHING` doesn't; whole numbers used as a condition; a loose `GROUP BY`.

**Not in 57d-1:** the PostgreSQL schema (57d-2), rewriting SQL (57d-3), finer locks and connection pooling (57d-4), and `facility_id`
(stage E2).

### Phase 57d-3 — SQL port: the 422 statements (57d-3a dates built 23 Dec, 57d-3b text searches, 57d-3c `COLLATE`, 57d-3d the last 49 and 57d-3e the statements a real server refused built 24 Dec 2026)

**Approach (changed from "rewrite each statement"):** where a construct follows a few fixed forms, the translator learns the form and
the application's SQL stays as it is. A statement is rewritten only when no form fits. SQLite therefore keeps running the same text.

**57d-3a – date and time calculations (built)**

1. `date(x)`, `datetime(x)`, `julianday(x)` become `day_of(x)`, `time_of(x)`, `julian_day(x)`; each shift (`'-7 days'`, `?`, or a
   joined text) becomes `time_shift(x, shift)`, applied left to right. `'now', 'localtime'` becomes `now_local()` / `today_local()`.
2. Refused, not guessed: `'now'` without `'localtime'` (UTC), and any fixed modifier other than a number of seconds, minutes, hours,
   days, months or years (`'localtime'` on a column, `'start of month'`). A modifier given as `?` can't be checked before it runs.
3. `CAST(a calculation AS INTEGER)` gets `trunc()`: SQLite cuts decimals off, PostgreSQL rounds (an alert age of 29.6 minutes would show
   30). A cast of a plain column or function is refused, except digits taken from a text with `replace` / `substr`.
4. The four functions answer exactly as SQLite does for every form in `sql_report.DATE_CASES` (`tests/sql_report.py`): month ends,
   leap years, 30 February, blank, NULL and unreadable values. **57d-2 writes them in PostgreSQL and must pass the same cases.**
   Not covered by the cases: `julianday('now', 'localtime')` carries fractions of a second, `now_local()` whole seconds, so an alert age
   or a sign-in lockout can differ by one minute at an exact minute boundary. 57d-2 decides whether `now_local()` needs a finer form.
5. One statement was rewritten: `rehab.py` end time, `strftime('%Y-%m-%d %H:%M', …)` → `substr(datetime(…), 1, 16)`.
6. `pytest --sql-translated` runs the whole application on the translated text, executed by SQLite with stand-ins for the PostgreSQL
   functions. It finds translation mistakes; it can't show how PostgreSQL itself behaves (types, NULL order, collation, locks).
   Statements that can't be translated yet run as they are.

Tests: `test_dbapi_translator_to_postgres`, `test_dbapi_translated_dates_answer_like_sqlite`, `test_dbapi_rehab_end_time_compares_like_before`.
Result 23 Dec: full suite with `--sql-translated` 485 passed in 1 h 12 min. SQL report: 5,799 texts, 4,763 translated, 827 for
57d-2 (upgrade code in `db.py` now counts there), **209 left for 57d-3**.

**57d-3b – text searches (built)**

7. `x LIKE ?` and `x LIKE 'fixed text'` (also `NOT LIKE`) become `x ILIKE … ESCAPE ''`. Searches stay blind to letter case, and
   `ESCAPE ''` keeps a typed backslash an ordinary character (PostgreSQL would treat it as an escape). `%` and `_` typed by a user act as
   wildcards, as today. No application SQL changed.
8. Refused: a pattern joined with `||`, a column as the pattern, `LIKE … ESCAPE` and `LIKE … COLLATE`. Build the pattern in Python and
   pass it as `?`.
9. `LIKE` only on text columns; PostgreSQL has no `ILIKE` for numbers. Checked by `test_dbapi_searched_columns_hold_text`, and by
   the stand-in in `--sql-translated`, which fails on a number.
10. For 57d-2: the database's locale decides whether É and é match (SQLite: no), and also the order of `ORDER BY` and text comparisons.
    Choose it once for both. `ILIKE '%…%'` can't use an ordinary index: plan trigram indexes for the patient, item and ICD-10 searches.
11. For the `COLLATE` group: use `lower(x)`, not a non-deterministic collation on the column, unless the PostgreSQL version chosen is
    shown to accept `ILIKE` on such columns.

Tests: `test_dbapi_translated_searches_find_the_same` (texts × patterns, with Arabic, wildcards and backslashes),
`test_dbapi_searched_columns_hold_text`, translator cases.
Result 24 Dec: full suite with `--sql-translated` 486 of 487 passed in 1 h 11 min; the one failure was a test that booked an ICU
observation "30 minutes ago" just after midnight (test corrected, re-run in both modes). SQL report: 5,797 texts, 4,886 translated,
824 for 57d-2, **87 left for 57d-3**.

**57d-3c – matching without regard to capitals (built)**

12. `column = ? COLLATE NOCASE` (also `!=`) becomes `lower(column) = lower(?)`, on text columns only. Every other `COLLATE` is refused.
    `test_dbapi_every_collate_is_translated` checks the form of each one in the code, also where no test runs the statement.
13. Two statements were rewritten: the drug class list (`DISTINCT` with `ORDER BY lower(…)` is refused by PostgreSQL → `GROUP BY`), and
    a `COLLATE` after `LIKE` that had no effect.
14. **For 57d-2, not visible to the translator:** 32 columns in 30 tables are *declared* `COLLATE NOCASE` (names and codes of masters:
    `drug_generics.name`, `drug_items.code`, `services.code`, `icd10_codes.code`, `amb_vehicles.code`, `assets.asset_tag` …), so their
    plain `=`, `IN`, `ORDER BY`, `UNIQUE`, `ON CONFLICT` and `INSERT OR IGNORE` ignore capitals without saying so. A text search of the code
    finds about 190 such statements (about 70 comparisons, 17 inserts, 100 sorts). With plain `text` columns PostgreSQL would accept
    "PARACETAMOL" beside "Paracetamol" and miss matches, without an error. Proposal: make these columns `citext` (an extension delivered with
    PostgreSQL; check that the chosen host allows it) and prove it on the test server with duplicates in other capitals.
    Check there too what a comparison or join of such a column with a plain `text` column does: it may become case-sensitive.
    **For 57d-1b, not visible to the translator:** `? IS NULL` (`dietary.py`, `dialysis.py` and others; search for it) – PostgreSQL may refuse
    a value whose type it can't tell. Test each with None.
15. For 57d-2: `lower(column)` can't use an ordinary index: add indexes on `lower(…)` for `patients.mrn`, `lab_samples.sample_no` and the
    unique `drug_items.barcode`. `lower()` follows the locale chosen under rule 10 (É / é).

Tests: `test_dbapi_translated_case_blind_matches`, `test_dbapi_every_collate_is_translated`, `test_dbapi_drug_class_list_keeps_its_order`,
translator cases.
Result 24 Dec: full suite with `--sql-translated` 489 of 490 passed in 1 h 12 min; 91 affected and app-wide tests passed in normal mode.
The one failure was an older rounding error of the sign-in lock message (16 instead of 15 minutes), not the translation; corrected and
re-run in both modes. SQL report: 5,799 texts, 4,926 translated, 824 for 57d-2, **49 left for 57d-3**.

**57d-3d – the last 49 statements (built)**

16. `GROUP_CONCAT(x, sep)` becomes `string_agg` (`','` when no separator is given). Text only: cast a number to text first. When the order
    matters it comes from a sorted subquery (doctors' fees, results of a vital template).
17. `SUM(condition)` becomes `SUM(CAST((condition) AS INTEGER))`; NULL stays NULL.
18. `MAX(a, b)` / `MIN(a, b)` become `GREATEST` / `LEAST`. No argument may be NULL (SQLite answers NULL, PostgreSQL leaves it out): use
    `COALESCE`. The stand-ins refuse NULL.
19. `ROUND(x, n)` becomes our function `round_to(x, n)`, to be written in 57d-2: it rounds the **exact stored value**, half away from zero
    (from the bits of `float8send(x)`). PostgreSQL's `round(CAST(x AS numeric), n)` must not be used: it cuts to 15 digits first and makes
    3627.225 into 3627.23 where the HIS gives 3627.22, which would change price list and ledger amounts by a halala. Check it against
    `ROUND_CASES` in `tests/sql_report.py`.
20. `HAVING` never uses a name given with `AS`, and a subquery in `FROM` / `JOIN` always has a name; the adapter refuses both.
21. Rewritten by hand: doctors' fees (`printf`, now joined in Python), `IS` between columns (`IS NOT DISTINCT FROM`), `?1`, deleted vitals
    (text beside a number), five `HAVING`, three subqueries without a name.

Tests: `test_dbapi_translated_totals_answer_like_sqlite`, `test_dbapi_every_statement_in_the_code_translates`,
`test_dbapi_rewritten_lists_show_the_same`, translator cases.

Result (24 Dec): full suite on the translated SQL 494 passed; affected and app-wide tests in normal mode 150 passed. SQL report: 5,801
statements, 4,977 translated, 824 for 57d-2, **0 the adapter refuses**. Not run on PostgreSQL.

**What a real server refused – listed 24 Dec 2026, corrected in 57d-3e below:** PostgreSQL 19.0 *prepared* (read and type-checked, not ran)
5,222 translated statements against empty tables: 5,187 accepted, 35 refused. Five of the 35 are not faults (pieces of statements, a generated
column missing from the test tables). The other 30:
- **Loose grouping, 16 statements in 12 places:** `pharmacy.py` (both panels), `lab.py` (reports), `lab_rejections.py`, `privacy.py`, `consignment.py`,
  `contracts.py` (desk), `lab_qc.py`, `dialysis_orders.py` (missed), `gl_extras.py` (budget), `merge.py`, `blood_bank/units.py`. Most only need the
  joined table's `id` in `GROUP BY`; `merge.py` and `privacy.py` pick a value from any row and need a decision which one.
- **`DISTINCT` sorted by something not selected, 2 places:** `insurance.py`, `nphies.py` (diagnoses of a claim).
- **A value whose type PostgreSQL can't tell, 10 places** (`? IS NULL OR …`, `CASE WHEN ? IS NULL`) and **1** wrong type (`cssd/requests.py`
  `received_by`): build the condition in Python, or cast.
- **A whole number as a condition, 1 place:** `price_lists.py` `CASE WHEN i.per_embryo`.

**Accepted, but answered differently – not among the 30:** `ORDER BY` on a value that can be NULL, 122 statements in 86 places, 41 of them with
`LIMIT` (another row could be picked). Proposal: the adapter adds `NULLS FIRST` (ascending) / `NULLS LAST` (descending); check index use in 57d-4.
**Not visible to this check:** the types of values given at run time (a number for a text column is refused), and pieces no test assembles.

**Proven on the test server (57d-2 / rule 14):** `citext` refuses "PARACETAMOL" beside "Paracetamol", also with `ON CONFLICT`. A `citext` column
compared with a plain `text` column **is** case-sensitive: those joins need care. The Windows server's time zone was Asia/Calcutta: the
application must set the time zone itself (Asia/Riyadh).

**57d-3e – the statements a real server refused, and the order of blank values (built)**

22. A grouped list names in `GROUP BY` the `id` of every joined table it shows columns of. A value that may differ within the group is
    chosen on purpose (`MIN` / `MAX`), never taken from any row.
23. The adapter adds `NULLS FIRST` to every ascending and `NULLS LAST` to every descending `ORDER BY` item, so blank values stay where SQLite
    puts them. Exception: an `id` whose table isn't `LEFT`-joined is never blank and stays plain, because with the addition PostgreSQL can't
    use the primary key's index. Written by hand, `NULLS FIRST` / `NULLS LAST` is refused.
24. `? IS NULL` becomes `CAST(%s AS TEXT) IS NULL`: PostgreSQL can't tell the type of a lone value.
25. `DISTINCT` sorted by something not selected becomes `GROUP BY` with a sorted `MAX` / `MIN`; a whole number is compared (`= 1`) in a condition.
26. The server check is permanent: with `HMS_TEST_DATABASE_URL` set, `pytest --sql-report` also has the server read every translated statement
    against empty tables in a throwaway schema (`tests/pg_check.py`; only a database whose name ends in `_test`).

What users can notice: a diagnosis recorded twice, once as primary, counts as primary on the claim and comes first; the duplicate search names
the alphabetically first document type when one ID number was saved under two; blood stock lists a product once per name its units carry;
privacy consents recorded in the same second with another method or giver are separate lines.

Tests: `test_dbapi_blank_values_keep_their_place`, `test_dbapi_postgres_server_answers_like_sqlite` (skipped without a server),
`test_dbapi_regrouped_lists_show_the_same`, translator cases.
Result (24 Dec): full suite on the translated SQL 497 passed (1 h 13 min); affected and app-wide tests in normal mode 167 passed. SQL report: 5,801
statements, 4,977 translated, 824 for 57d-2, **0 refused by the PostgreSQL 19 server**.

**Still open after 57d-3:** the types of values given at run time (a number for a text column is refused) show only when screens run on
PostgreSQL (57d-1b). For 57d-4: lists sorted by an indexed date may need indexes declared with the same `NULLS` order.

### Phase 57d-2 — PostgreSQL schema, functions and upgrades: rules (built 24 Dec 2026)

**Goal:** an empty PostgreSQL database gets the same tables, keys, checks and answers as SQLite. SQLite's own `migrate()` stays as it is; the
starter data (seeds) and the application's connection come with 57d-1b.

1. **One source.** Nobody writes a second schema. `scripts/make_pg_schema.py` reads the finished structure of a freshly migrated SQLite database
   (`schema.sql`, `EXTRA_COLUMNS`, `EXTRA_INDEXES`, patient fields, soft-delete columns) and writes `hms/pg/schema.json`. A test makes it again
   and fails when the committed file is out of date.
2. **Types:** `TEXT` → `text`, `INTEGER` → `bigint`, `REAL` → `double precision` (decided in 57d-1: dates stay text, amounts stay as they are);
   the columns declared `COLLATE NOCASE` → `citext`. `AUTOINCREMENT` ids become identity columns; one-row settings tables (`id = 1`) don't.
3. **Everything that protects data comes along:** NOT NULL, defaults, CHECK, UNIQUE, partial and expression indexes, foreign keys with their
   `ON DELETE`. Foreign keys are added after all tables.
4. **Sorting and letter case (decides 57d-3b rule 10).** The database is created with the built-in locale `C.UTF-8` (PostgreSQL 17 or later): text sorts
   exactly as in SQLite, on every operating system. Installing refuses a database that sorts or folds letters differently. É and é count as
   the same letter in searches and in the `citext` columns (SQLite: only A–Z): the data copy (57d-5) must look for such pairs first.
5. **Case-blind indexes (57d-3c rule 15):** unique `lower(barcode)` on `drug_items`; `lower(mrn)` and `lower(sample_no)`. Trigram indexes: 57d-4.
6. **Time.** `now_local()` / `today_local()` use the setting `hms.time_zone`, which the application must set on each connection
   (57d-1b); without it they fail, they never fall back to the server's zone. The moment is that of the statement, not of the transaction, in
   whole seconds.
7. **Functions** `time_of`, `day_of`, `time_shift`, `julian_day` and `round_to` (57d-3a rule 4, 57d-3d rule 19) answer like SQLite for
   `DATE_CASES`, `ROUND_CASES` and random amounts; unreadable dates give NULL, never an error.
8. **Protected records.** Audit rows and issued e-invoices can't be changed or deleted, nor the tables emptied with `TRUNCATE`; the error is an
   integrity error, as today.
9. **Upgrades** (`hms/pg`, `upgrade()`): one transaction under a lock, safe to repeat. Missing tables, columns, indexes and constraints are
   added; a CHECK that changed is replaced. Any other change (type, NOT NULL, default, data) needs a numbered step in `hms/pg` `STEPS`, recorded in
   `upgrade_steps`; a type or NOT NULL that still differs stops the upgrade.
10. **Proof on the server:** its catalogue is compared with SQLite's own description (not with the generator's), the rules are tried with bad
    data, and the statement check (`pytest --sql-report`) uses these tables.
11. **Server setting:** creating everything in one transaction took 10,413 locks. `max_locks_per_transaction` = 256 on the live server; `upgrade()`
    refuses with that advice when there is too little room.

Tests (`-k test_pg_`): `test_pg_schema_file_is_up_to_date` (needs no server), `test_pg_catalogue_matches_sqlite`,
`test_pg_functions_answer_like_sqlite`, `test_pg_tables_refuse_bad_data`, `test_pg_upgrade_adds_what_is_missing`,
`test_pg_database_sorts_like_sqlite`.
Result (24 Dec, PostgreSQL 19): 536 tables created in about 10 s, a repeat changes nothing; the catalogue equals SQLite's; 585 date answers and 22,060
rounded amounts equal SQLite's. All statements recorded before 57d-3e were read again on the real tables: nothing new refused.

**For 57d-1b:** (a) set `hms.time_zone` on every connection and compare it with the clock Python uses (`datetime.now()`); (b) `migrate()` must be split:
the seeds also run on PostgreSQL, the SQLite upgrades don't; (c) `INSERT … SELECT … JOIN (…) a WHERE` without `ON` is refused – 18 grants in `db.py`, two of
them in the step `grant_hr_attendance_kiosk`, which also runs on a new database; (d) `security.drop_triggers` / `ensure_chain` use SQLite's
trigger SQL. **For 57d-5:** set the identity counters after the copy; look for names that differ only in É / é.

### Phase 57d-4 — Many users saving at once: rules (written 25 Dec 2026; 57d-4a built the same day, 57d-4b and 4c not started)

**Goal:** on PostgreSQL, saves that don't touch the same things run at the same time; nothing that one writer at a time protects today is lost.
SQLite keeps its single writer and its behaviour.

**What the code relies on (counted 25 Dec):** 820 POST routes, of which 699 write to the audit chain directly; 72 commit more than once; 371 `UPDATE … SET status`
don't check the old status (60 do); about 90 document numbers are "highest + 1"; beds have no database rule against two patients.

**Decided against:** removing the lock everywhere and repairing what breaks (820 routes can't be proven at once); PostgreSQL's `SERIALIZABLE` level (it needs
automatic repeats, and a repeated view would send messages or files twice).

#### 57d-4a — Foundation (no route runs in parallel yet)

1. **The lock becomes a gate.** Lock 5701 is taken *exclusive* by default, *shared* by a route marked as converted. A converted route therefore only meets
   other converted routes; everything else keeps working alone, as now. Jobs, commands and upgrades stay exclusive.
2. **One marker**, `@parallel_save`, read in `get_db()` before the first statement. It holds for every transaction of the request. A shared lock is never raised to
   exclusive within a transaction (two requests would wait for each other for ever).
3. **Audit rows are written last.** On PostgreSQL `audit()` keeps user, address, time and text; `commit()` takes the chain lock, reads the last hash, inserts the
   rows and commits. Otherwise the 699 routes would still queue behind each other for the whole save. `rollback()` drops the waiting rows, a savepoint
   rolled back drops its own; if a row can't be written, nothing is saved. SQLite is unchanged. (`verify` follows the hashes, so gaps in the ids are harmless.)
4. **One helper for locks**, `dbapi`-level: `db.lock("series", key)` for things and `db.lock_row(table, id)` for rows (`FOR NO KEY UPDATE`, which still lets
   others add child rows). It opens the write transaction itself – outside one, PostgreSQL would release the lock at once. On SQLite it does nothing more
   than that.
5. **Fixed order**, checked by the helper in the tests: patient → visit / admission → bill or other document → bed, room or slot → stock → number series →
   e-invoice → audit. Several of one kind in ascending id. Taking them out of order is an error in tests.
6. **Lock first, then read.** A row read before its lock is out of date and is read again.
7. **No outside call during a save.** Today `nphies.send_message` and the ZATCA call (20 s limit) run inside the open save, while others give up after 10 s –
   on SQLite too. Save "sending" and commit → call → store the answer in a new transaction. A message left at "sending" is shown and can be checked
   or sent again; it is never repeated automatically.
8. **Busy is explained.** Waiting longer than 10 s or a deadlock (40P01) gives "Busy: nothing was saved. Please try again." as page or JSON, with
   the form's text kept where the browser keeps it, and is logged without patient data. No automatic repeat.
9. **Connection pool** (a connection costs about 0.12 s here): one per process, as many as the web server's threads plus two. A returned connection is rolled
   back; a broken one is thrown away; the clock setting is renewed when the PC's offset changes. Written in-house (small) unless `psycopg_pool` proves
   better; the reason goes in `ARCHITECTURE.md` §2. Prepared statements stay off until `pytest --postgres` passes with them on.

**Built 25 Dec 2026 (57d-4a), as written, with these decisions:**

- **Outside calls (rule 7):** only NPHIES and ZATCA were called with a save open; HL7, off-site copies and jobs already committed first. `dbapi.outside_call(db)` before
  every call refuses an open save (a test finds a call without it). A message on its way has the existing status *Sent*, a ZATCA attempt *Sending*. A second
  message of the same kind is refused while one has no answer; the user sends the same message again (same bundle id) from its page, and its answer is then
  applied. The answer is saved by itself; then the record is read again: if someone changed it meanwhile, the answer is kept but not applied.
- **Busy (rule 8):** status 503, no automatic repeat. The browser may not keep the form's text, because patient pages must not be stored (`no-store`).
- **Pool (rule 9), `hms/pg/pool.py`:** limits only the *unused* connections (8, `HMS_DATABASE_POOL`); the web server's threads limit the used ones. An object
  given back can't reach the connection any more. Server-side prepared statements are off.
- **Gate, audit queue, locks (rules 1–6):** `db.parallel_save`, `Connection.audit_later` / `commit`, `db.lock`, `db.lock_row`, `dbapi.LOCK_ORDER`. No view is marked yet.
  The lock order is checked only in marked views, and only in tests.
- **NPHIES: only a decision changes a record (fixed 25 Dec 2026).** Before, every failed call counted as the payer's answer: not reached → *Rejected* / *Denied*, an
  empty answer or a gateway's HTML page → *Approved* for the full amount, a poll without news → *Approved*, a payment message without figures → claim paid in
  full. Now `nphies.fate_of` looks for the resource that holds the decision (`DECISIONS`: ClaimResponse, PaymentReconciliation, CoverageEligibilityResponse).
  Without it the record stays as it is and `nphies_messages.outcome_code` says why: `not_sent` (no address, refused connection, certificate, 429),
  `refused` (NPHIES didn't accept the message, the payer never saw it), `no_answer` (time-out, 408, 5xx, unreadable: the message stays *Sent*, the same one is sent
  again), `nothing_new` (poll without news). A time-out while connecting counts as `no_answer`, the careful choice. An unsent message sent again from its page
  is applied, unless a newer one replaced it. "Amount 0 = paid in full" holds only for the simulator. Eligibility without an answer is *Error*, not *Ineligible*.
- Rule 27's run with every route marked belongs to 57d-4b: before the shared areas are locked it can only fail.

#### 57d-4b — The shared areas, then the busiest routes

10. **Numbers:** done by *Number series* (25 Dec): one row per series, updated first, so it is locked until the commit. Still to lock: queue tokens per
    doctor and day, and the blood donation number.
11. **Numbers don't run out.** The highest is found by length, then text. **Defect today, on SQLite too:** after `MRN…99999` the next patient gets `MRN…100000`, and
    every later one the same number, so registration stops for the rest of the year (reproduced 25 Dec). The six-digit series have the
    same limit at 999,999. **Fixed 25 Dec** with *Number series*.
12. **The database is the last guard:** unique indexes for `payments.receipt_no` and token per doctor and day, after a check that existing data has no pairs (if
    it has, the upgrade says so and goes on without the index).
13. **Stock:** lock store + item, for all lines of a document in ascending order, before looking for batches; also for receipts, returns, transfers and cancelled bills.
    `issue_fefo` must refuse when `stock_out` says no (today it ignores the answer). A batch can't go below zero: a condition in the UPDATE, checked by `rowcount`.
14. **Bills and money:** lock the bill before reading it in `recalc`, payments, discounts, refunds and line cancellation; the patient for advances; the company
    for its credit limit; the cashier shift before closing it (a payment can't slip into a closed shift).
15. **Beds:** lock the bed, then read its state again, for admission, transfer, return and cleaning; the room as well where the rule on men and women applies. A unique
    index "one open stay per bed" is added only if held and temporary stays allow it – checked first.
16. **Slots and rooms:** lock doctor + day (appointments, tokens), theatre + day and surgeon + day, dialysis chair + day, IVF and rehabilitation rooms. Time overlaps can't be
    stopped by a simple unique index.
17. **Changes of status:** each converted route locks the document or names the old status in the UPDATE and checks `rowcount`. The second user gets "already done by
    someone else", not a second result. Medicines given, blood issued, results authorised and approvals come first.
18. **E-invoices:** lock before reading the last counter and hash, held until the commit: no gap and no double (ZATCA).
19. **More than one commit:** a converted route has one, or each part is complete by itself and takes its locks again. The 72 are listed in the test, so a new one is noticed.
20. **Order of conversion:** patient registration and check-in; appointments; vital signs, notes and MAR; EMR orders and prescriptions; dispensing; laboratory steps;
    payments; admission and transfer. Each group is merged on its own. The rest may stay exclusive for good: rarely used screens gain nothing.

#### 57d-4c — Speed

21. **Indexes for sorted lists:** the generator declares indexes on dates with `NULLS FIRST`, so one index serves both directions of today's order. Search on names, MRN and phone:
    trigram indexes (`pg_trgm`), only where the plan shows they are used.
22. **Measured, not assumed:** made-up data in the size of one busy hospital year. For 1, 10, 50 and 100 users: saves per second, median and slowest 1 %, before and after. The
    figures go in this plan. Target: common screens under 2 seconds (vision).

#### Tests

23. **Real parallel saves:** two or more connections start together at a barrier; one test per area of rules 10–18, on PostgreSQL.
24. **A test must be able to fail:** each is also run with the lock helper switched off and must then show the fault. Otherwise it proves nothing.
25. **They really overlap:** one test shows two unrelated converted saves open at the same moment, another that an unconverted one waits.
26. **The audit chain** is verified after every parallel test, and once after 50 saves at once.
27. The full suite on SQLite, `pytest --postgres` with the pool on, and once with every route marked as converted (finds hidden reliance on order).

**Done when:** the parallel tests pass and fail without their locks, both suites pass, and the figures of rule 22 are recorded. **Not in 57d-4:** several
application servers (sign-in limits kept in memory and uploads on disk: 57d-6), copying data (57d-5), facilities (E2).

#### 57d-4b and 57d-4c: built 25 Dec 2026

**Chosen:** *one patient, one save at a time* (`hms/holds.py`, `@saves_for`). Every visit, order, medicine, result, dose and bill belongs to one patient; whoever holds
the patient can check and change all of them. That replaces the separate bill, order and admission locks of rules 14 and 17. Shared things are held as well: a doctor's
day (tokens, slots), a company (credit limit), identity document and phone number (duplicate registration), referral, appointment, store + item (stock), number series.

- **40 screens save in parallel** (list: `PARALLEL` in the test `test_parallel_views_are_the_listed_ones`): registration, check-in, booking, vital signs, intake, MAR, intake /
  output, EMR notes, orders, prescriptions, allergies, dispensing and returns, sample collection, result entry and authorisation, new invoice, payment, discount.
- **Alone on purpose** (rare, or they touch what many share): admission, transfer, discharge and beds (rule 15), e-invoices (18), closing a cashier shift, bill and line
  cancellation, goods receipt, stock adjustment and transfer, merging, visit edit / cancel, masters. The gate keeps them apart from everything else, so they need no locks.
- **Checked by the tests** (`CHECK_LOCK_ORDER`): bill totals, orders, prescriptions and stock moves refuse a marked view that doesn't hold the patient or the item; any write
  after the first commit of a marked view fails (rule 19; it found one: prescribing with *Save & complete EMR*).
- Rule 12: unique index on `payments.receipt_no`; none on tokens (the two visits of an IVF couple share one). Rule 13: a batch can't go below zero, and an issue that finds
  less than it picked saves nothing. Rule 27: not run with every route marked – unmarked routes never run in parallel, so it would prove nothing.
- Rule 21: lists of one day needed an index on the day (`make_pg_schema.DAYS`) and a faster `day_of`; two more for open work. No trigram index: a name search over 60,000
  patients takes 0.14 s. PostgreSQL's helper processes and JIT are off for the HIS.

**Measured** (`postgresql-test/scripts/speed.py`; 60,000 patients, 200,000 visits, 300,000 orders, 1.5 million audit rows; users, server and database on one PC with 4 cores):

| Screen alone | Before | After |
|---|---|---|
| Visits, vital signs, pharmacy, billing of the day | 7–11 s | 0.1–0.3 s |
| Revenue report | 15 s | 0.3 s |
| Doctor's list, all doctors' 550 visits | 11 s | 0.6 s |

| At once, one action every 5 s | Saves/s | Save: median / slowest 1 % | Page: median / slowest 1 % |
|---|---|---|---|
| 1 user | 0.1 | 0.03 s / 0.03 s | 0.15 s / 0.15 s |
| 10 users | 1.2 | 0.02 s / 0.07 s | 0.14 s / 0.30 s |
| 50 users, 4 processes | 5.2 | 0.03 s / 0.23 s | 0.15 s / 0.29 s |
| 100 users, 4 processes | 9.9 | 0.03 s / 1.4 s | 0.22 s / 3.4 s |
| 100 users, 4 processes, one action every 15 s | 4.1 | 0.03 s / 0.29 s | 0.14 s / 0.19 s |
| 100 users as the first line, every save alone | 9.5 | 0.04 s / 1.5 s | 0.25 s / 3.3 s |

So on one PC the processor is the limit, not the gate: parallel saving changes little at this load (its gain: no refused saves when a save is slow, and no queue on a real
server with more cores). These figures come from one short run each on a PC that is not a server; repeat them on the chosen hosting (57d-6).

### Phase 57d-5 — Copying the data (built 25 Dec 2026)

1. `flask --app hms pg-copy` copies from a consistent snapshot of the SQLite file, which is only read, into the **empty** database `HMS_COPY_DATABASE_URL`. The snapshot is deleted afterwards.
2. `pg-copy --check` lists first what PostgreSQL would refuse (text in number columns, zero characters, names that differ only in É / é, references to missing rows, missing
   tables or columns) by table, column and row id, never with a value.
3. A database that holds any table is refused.
4. One transaction: everything or nothing.
5. **Every value is compared** (row count and a checksum per table that doesn't depend on the order), then totals of bills, payments, stock and ledger.
6. The audit trail keeps its ids and hashes; the copy's chain must give the same answer as the original's. One new row (`pg_copy`) records the copy.
7. New rows go on after the highest number ever used, also of deleted rows.
8. References, unique names, checks and triggers are active and checked at the end.
9. If someone used the HIS during the copy, the command says the copy is out of date.
10. The uploads folder and the secret key are not in the database: the new system needs the same ones.

**Found by the check on the development database:** 11 columns (`med_administrations.allergy_note`, `hr_profiles.manager_id` / `probation_end`, eight of `rehab_lines`) were in
`schema.sql` but not in the upgrade, so older databases never got them: recording a dose, saving an HR file and a rehabilitation referral failed there. Corrected; the start now logs any such gap.

### Phase 57d-6 — Backup and recovery on PostgreSQL (built 25 Dec 2026; the live copy needs the hosting)

1. **A backup from PostgreSQL is a SQLite file** of one moment (`REPEATABLE READ`), made while the HIS is used; every value is read back and compared. Chosen over `pg_dump`: the recovery
   bundles, off-site copies, the standby's checks (hashes, rows, audit chain continuing the last bundle) and the restore work unchanged, no PostgreSQL program is needed to
   check one, and it is the way back to SQLite.
2. Highest numbers, audit chain and triggers are in the file; `pg-copy` puts it into an empty database (tested there and back).
3. A table this version doesn't know stops the backup: a backup that silently leaves something out is worse than none.
4. A database for real use needs `HMS_POSTGRES_LIVE=yes`; without it the name must end in `_test`.
5. Main server and standby may both be in the address: the HIS uses the one that accepts saves, and drops waiting connections to one that no longer does.
6. **Drill** (`standby_drill.py`, one PC, main server killed while the HIS's connection saves without a pause): saving went on 1.5 s after the decision to switch; 0 of 3,435 (asynchronous)
   and 0 of 2,813 (synchronous) confirmed saves lost. Asynchronous copying can lose the last moments on a slow line; only the synchronous kind promises none.
7. **Size:** the made-up hospital year (4.6 million rows, 648 MB) took 198 s, with the test suite running beside it.

**Still open, needs the hosting decision:** the live copy, archived WAL and automatic switch-over on the real servers, a shared uploads folder, load test and recovery drill there.

## Stage E2 — Several facilities in one system (rules, 25 Dec 2026)

Target: `vision.md` §3 and `ARCHITECTURE.md` §14.3. **This stage builds the foundation only.** The two-site pilot (E3), shared hubs and group finance (E4) and
facility support inside every remaining module (E5) come later. Single sign-on needs the group's identity provider and waits for it.

### The mechanism, and what was tested first

- **PostgreSQL row-level security** hides other facilities' rows. The policies are generated from one classification of all tables; views and engines are not edited one by one.
- **SQLite keeps exactly one facility.** Today's HIS doesn't change; a second facility is refused there with the reason.
- **Spike (25 Dec, 200,000 visits):** the row filter alone undoes the day indexes of 57d-4c (list of one day 1 ms → 1,180 ms), because PostgreSQL doesn't let a function of ours
  touch rows before the filter. With a plain text range beside the date condition (`encounter_at >= day AND encounter_at < day || '~'`) and an index on
  (`facility_id`, column) it took 14 ms, also joined and grouped. The adapter adds the range (rule 5).
- **Not chosen:** a filter written by hand in every statement (one forgotten place shows another site's patients); one schema or database per facility (no single chart);
  views over the tables (`GROUP BY e.id` with `e.*` no longer works on a view); marking `day_of` leak-proof (needs a server administrator, often refused by managed services).

### Decisions taken (the hospital group can change them before the second facility is added)

| Question | Choice | Reason |
|---|---|---|
| Patient number | One MRN for the group; numbers of earlier systems are kept as linked identifiers and are searchable | One person, one chart |
| Working facility | A user works in one facility at a time and switches in the header | Every new record belongs to a clear place |
| Other sites' records | One patient's chart is readable for the care team; others give a reason (8 hours, audited) | Safety first, privacy by audit |
| Worklists, bills, stock, shifts | Only the working facility | |
| Document numbers | Unique in the whole group: each facility has a short code in its number series | A number on paper leads to one record |
| Seller, VAT number, invoice counter | Per legal entity | The VAT number belongs to the entity; to confirm with ZATCA (branches, VAT group) |
| NPHIES identity, blood bank number | Per facility | To confirm with CHI |

### E2-1 — Structure and row protection

1. `org_groups` (one) → `legal_entities` → `facilities` (code, names in both languages, type, licence, address, contact, active). The upgrade makes one of each, and every
   existing row belongs to that facility. Until a second one is added no screen looks different.
2. **Every table is classified** in one file (`hms/facility_map.py`): *shared*, *owned*, or *default with local override*. A test fails for a table that isn't listed. A child of an
   owned table is itself owned and carries `facility_id`: child rows are also read by their own id.
3. `facility_id` is filled by the database from the connection's facility. Without one the save fails; it is never guessed. On SQLite it is always the single facility.
4. Policies are forced also for the tables' owner. No facility set = no rows. Writing a row of another facility **fails with an error**; changing or deleting one by its id is
   answered as *not found*, never as *saved*.
5. The adapter adds the text range to date conditions, and day indexes start with `facility_id`. `speed.py pages` stays within its figures of 57d-4c.
6. **Whole-group scope** only by an explicit call, for: upgrades and starter data, the worker's jobs, ledger sweep, `pg-copy`, backup, audit check, retention, merge. A test makes
   each of them run with two facilities: a backup that leaves out a site and still reports success is the worst failure of all.
7. Unique rules that are per facility (bed, station, theatre, store codes, single-row settings) get the facility in the key. Database uniqueness ignores the row filter, so an
   error message must not reveal another site's record.

### E2-2 — Access

8. Privileges are per user, menu, action **and facility**. The upgrade gives today's privileges at the default facility. `can()` reads those of the working facility.
9. The working facility is kept in the server-side session record, checked at every request against the user's facilities, shown in the header and changed by a POST (audited).
   A page opened under another facility can't be saved under the new one.
10. Without a signed-in user (portal, kiosk, donor link, monitor feed) the facility comes from the record or the device, never from the browser.
11. Audit rows name the facility. Existing hashes stay valid: the new content applies only to new rows.

### E2-3 — One chart

12. Shared: patient identity, allergies, policies, privacy consents, isolation. Clinical rows (visits, notes, diagnoses, orders, results, medicines, vitals, reports) of **one**
    patient are readable from everywhere after the access check, read-only, each with its facility's name.
13. **Safety checks always look at the whole group:** interactions, duplicate therapy, blood group history, pregnancy, isolation, critical results. When something exists that the
    user may not open, the screen says that it exists and where.
14. `restricted_gate` and break-the-glass (FO-5) also cover patients of another facility; the access report shows both.
15. Linked identifiers (`patient_identifiers`), search by them, a queue of possible duplicates across sites; merging stays with *Merge Records*.

### E2-4 — Numbers, identities, settings

16. Number series per facility with its code; the MRN series belongs to the group. Two facilities can't have the same pattern.
17. E-invoice seller, counter and hash chain per legal entity; NPHIES sender and blood bank facility number per facility. Single-row settings become one row per facility with the
    group's value as default. Print headers show the visit's facility.
18. Shared masters (medicines, services, code sets) are edited with a group privilege; prices, order sets and templates may have a local version.

### E2-5 — Proof

19. **The acceptance test is written first:** two facilities, marked records at B, a user of A only. Every GET route is opened with B's ids, every list is read and POSTs are tried:
    no marker may appear and nothing at B may change. Each protection is switched off once to see the test fail.
20. A user of both sees one chart and two separate worklists; the reading is audited.
21. Downtime sheets per facility; `speed.py` with two facilities and 100 users.
22. `vision.md` counts a module as *multi-site ready* only when its own screens were tried at two facilities, not because its tables are protected.

**Built in this order**, each part tested and merged before the next. A second facility can be added only when 19 to 21 pass.

### Built (25 Dec 2026) and the decisions taken on the way

- **Where:** `hms/facility_map.py` (ownership of every table, keys per facility), `hms/sites.py` (working facility, whole group, one facility, public pages, the
  Facilities page), `hms/groupchart.py` (records at other facilities), `hms/pg/` (policies, `reading`), `numbering.row_key`.
- **Off by default:** a second facility needs PostgreSQL **and** `HMS_MULTI_FACILITY=yes`. With one facility nothing looks or works differently.
- **Four policies per owned table** (read, add, change, remove): reading can be widened for one patient's record (`sites.everywhere`), changing never.
- **Rule 6:** pages that act for the whole group are listed in `sites.WHOLE_GROUP` (merge, retention, privacy export, ledger sweep, bundle, run a job).
- **Rule 13:** interactions, duplicate therapy and blood group read every facility and name it. Critical results, admission and an active pregnancy elsewhere are announced on
  the chart. A doctor's time booked at one facility is taken at the others.
- **Rule 15:** the duplicate queue is the existing one on *Merge Records*: patients are shared, so it already covers all sites.
- **Rule 16:** the first facility keeps its numbers; every further one starts with its code before each prefix (`BOP2026000001`). MRN, HR, ledger, vendor and contract
  numbers have one series for the group.
- **Rule 17, changed:** the invoice counter and hash chain run **per facility**, as each facility is its own invoicing unit; the VAT number must be that of its legal
  entity. *To confirm with ZATCA* (units, branches, VAT group) before a second facility issues invoices.
- **Rule 18, simplified:** no local versions yet (planned as *Stage SM*). Shared masters (`modules.GROUP_MENUS`) are read everywhere and changed only by administrators and logins with
  *May change what all facilities share*. Pages that mix shared lists with local rooms (Bed Master is local; Diagnostics Setup, Stores & Taxes, OT Tariff, CSSD and Blood Bank Setup
  are mixed) need the group right too, until E5 splits them.
- **Rule 19:** `test_facilities_nothing_leaks` puts a marked row into every owned table of B, opens every GET page at A with B's ids and as the shared patient, and tries every POST
  twice. Control: the same pages show the mark at B and the same POSTs change B. With the read or the change policy switched off it fails. One exception on purpose: the patient's data export
  (privacy request, own privilege) covers the group.
- **A backup of several facilities** needs keys per facility in the SQLite file too (`dbapi.keys_per_facility`); the first try stopped with an error. Such a file can't be used as
  the HIS's own database: it goes back with `pg-copy`.
- **Not in this stage:** single sign-on (needs the identity provider), files (scans, images) of another facility's results on the shared page (the page shows values and text),
  transfer as one linked journey (E3), books per legal entity (E4), HR per facility, local versions of masters (E5).
- **Speed with two facilities** (`speed.py data --facilities 2`; 25 Dec; the same PC as in 57d-4c, each facility with the full year of 200,000 visits, 60,000 shared patients, users spread over
  both; no request failed). Screens alone: visits, vital signs, pharmacy, laboratory worklists 0.03–0.08 s, name search 0.15 s, billing 0.43 s, laboratory reports 0.46 s, doctor's list 0.41 s,
  revenue report 0.75 s (one facility: 0.3 s; read behind the facility filter among twice the rows).

  | At once, one action every 5 s | Saves/s | Save: median / slowest 1 % | Page: median / slowest 1 % |
  |---|---|---|---|
  | 1 user | 0.1 | 0.03 s / 0.17 s | 0.13 s / 0.16 s |
  | 10 users | 1.0 | 0.03 s / 0.34 s | 0.14 s / 0.63 s |
  | 50 users, 4 processes | 5.1 | 0.03 s / 0.48 s | 0.15 s / 2.9 s |
  | 100 users, 4 processes | 8.8 | 0.04 s / 2.9 s | 0.24 s / 6.8 s |
  | 100 users, 4 processes, one action every 15 s | 4.1 | 0.04 s / 0.70 s | 0.15 s / 0.18 s |

  The usual times are those of one facility; the slowest 1 % at 50 and 100 busy users are up to ten times longer (pages at 50 users 2.9 s instead of 0.29 s) and miss the vision's 2 seconds. One short run each on a
  PC where users, server and database share 4 cores: the cause was not looked for. Repeat it on the chosen hosting, and look at the slow pages there before a second site goes live.

## Stage SM — Masters common, per location or for several locations (rules, 26 Dec 2026)

**Asked (user, 26 Dec):** every master can be common or made for chosen locations; one, several or all locations can be selected; where a location has its own version, that one
applies (example: one specification for locations 1 to 3, another for 4 to 6). Replaces rule 18 of E2 (*no local versions yet*). Works where several facilities work (PostgreSQL,
`HMS_MULTI_FACILITY=yes`); with one location no screen changes.

**What the code holds today:** 85 master tables, read in about 1107 places, about 254 of them pickers (`active = 1`).

### How it works for the user

1. Every master form has **Applies to:** *All locations* (as today) or *Selected locations* with tick boxes, *Select all / none*, and saved **location groups** (e.g. "Branches 1–3")
   that tick several at once. A group is a shortcut: the ticked locations are stored.
2. **Make a version for other locations** on a common record copies it with everything below it (lines, questions, prices) and asks which locations it is for. Example: common price 100;
   version for 1, 2, 3: 120; version for 4, 5, 6: 90; location 7 keeps 100.
3. **The location's version wins; without one the common record applies.** Two versions of one record can't both hold the same location: refused, naming the other version.
4. *All locations* includes hospitals added later. *Selected* doesn't: the Facilities page lists such records for a new hospital and can copy the choices of an existing one.
5. The list of every master shows a *Locations* column and filters: all, common only, one location *as its staff see it*.
6. A selected-only record without a common one is allowed (a service offered only at 2 and 5); elsewhere it isn't offered.

### Rules for the engine

7. `master_sites` (table, row, facility): no row = all locations. `based_on_id` on the B tables links a version to its common record.
8. **Four kinds**, each table in exactly one (checked by a test, like `facility_map`):

| Kind | Tables | Which |
|---|---|---|
| **A – one record, values per location** | 29 | `services`, `service_categories`, `service_subcategories`, `departments`, `doctors`, `encounter_types`, `lab_parameters`, `drug_generics`, `drug_items`, `vendors`, `waste_contractors`, `corporate_accounts`, `ip_bed_categories`, `ot_anaesthesia_types`, `vital_params`, `vital_categories`, `chief_complaints`, `lookups`, `dental_diagnoses`, `dental_treatments`, `diet_types`, `micro_organisms`, `micro_antibiotics`, `linen_items`, `cssd_sets`, `cssd_packaging`, `bb_bag_types`, `drug_doses`, `med_frequency_times` |
| **B – a version of its own per location** | 23 | `price_lists`, `payer_contracts`, `vendor_contracts`, `vendor_prices`, `ivf_packages`, `dental_lab_rates`, `form_templates`, `order_sets`, `vital_templates`, `path_templates`, `path_tat_targets`, `onc_regimens`, `ivf_consent_templates`, `ot_consent_templates`, `consent_versions`, `ob_anc_tests`, `micro_panels`, `micro_incubation`, `rad_drl`, `cssd_checklist_items`, `hc_bag_items`, `amb_checklist_items`, `bi_reports` |
| **C – common always applies, a location can only add** | 4 | `drug_interactions`, `bb_questions`, `bb_tti_tests`, `micro_cascade` |
| **D – common only** | 9 | `code_catalogue`, `icd10_codes`, `tax_groups`, `micro_intrinsic`, `bb_isbt_products`, `nphies_payers`, `acc_standards`, `practitioner_licences`, `discount_authority` |
| **Child rows, follow their parent** | 22 | `form_headings`, `vital_template_answers`, `tax_components`, `vital_category_params`, `vital_template_questions`, `vital_template_bands`, `order_set_lines`, `path_template_fields`, `onc_regimen_drugs`, `cssd_set_items`, `cssd_set_versions`, `cssd_service_sets`, `payer_contract_rules`, `payer_contract_shares`, `price_list_items`, `price_list_beds`, `price_list_consultations`, `price_list_packages`, `price_list_surgery_packages`, `ivf_package_items`, `doctor_fees`, `vendor_evaluations` |

9. **Kind A keeps one identity.** A medicine, service or doctor stays one record, because stock, allergies, interactions, results and history hang on it. What may differ is stored per set
   of locations (`master_values`): offered or not, price, minutes, reorder level, reference range and critical limits, doctor's fee. A second record for the same medicine would split its stock and hide duplicate therapy.
10. **Kind B** versions are full records with their own lines. Reports for the group count a version with its common record.
11. **Kind C:** a location can add an interaction or a donor question, never switch a common one off. **Kind D** is fixed by law or a standard, or belongs to a person.
12. **Price:** one list is chosen, first match: the insurer's list for the location → the insurer's common list → the payer type's list for the location → the payer type's common list.
    A service the list doesn't name, or no list at all: the service's price at the location, else its common price. One function decides (`price_lists.resolve`), as today.
13. **Pickers and searches** offer only what applies here; joins that show old records never filter, so nothing disappears from history. A test reads the code: a picker of a scoped master
    without the location condition fails.
14. **The server checks again on saving** (order, prescription, bill, booking, template): a record that doesn't apply here is refused, also when its id is sent by hand.
15. A change applies to new records only: names, prices and texts are copied into the record when it is saved, as today. A visit uses its own facility, not the user's.
16. **Who may change:** common records and versions covering locations outside the user's own need *May change what all facilities share*; a version for the user's own locations needs the
    menu's normal right there. Every change is audited with the locations before and after.
17. Mixed pages (Diagnostics Setup, Stores & Taxes, OT Tariff, CSSD and Blood Bank Setup) are split: local rooms and stores need only the local right.
18. Names and codes stay unique in the whole group: a version of a price list gets its own name (e.g. "Cash – Branches 1-3"). Kind A has no second record, so its code stays one.
19. Records already there stay *All locations*. Backup, `pg-copy`, retention and the audit check cover the new tables.

### Order of building, each part tested on both databases

| Part | Content | Proof |
|---|---|---|
| **SM-1** | Selection box, location groups, `master_sites`, `master_values`, `based_on_id`; services, doctor's fees, price lists and payer contracts | Six locations: 1–3, 4–6 and a seventh get three different prices for one service, on order, bill and claim |
| **SM-2** | Templates, vital templates, consents, order sets, doses and dose times, dropdown lists, chief complaints, encounter types, departments | The doctor of each location sees its own version; an old note still shows its old one |
| **SM-3** | Medicines, items, vendors, laboratory, radiology, microbiology, pathology, blood bank, CSSD, OT, dental, IVF, oncology, dietary, ambulance, home care | Stock and safety checks stay whole across locations |
| **SM-4** | Split of the mixed pages, new-hospital copy, lists per location, the acceptance test over **every** master of kinds A to C | Switched off once, the test fails |

### SM-1, built 26 Dec 2026: decisions on the way

- `hms/site_masters.py`; pages *Location groups* (Facilities), *Prices per location* (services), *Fees per location* (doctors), *Version for other locations* (price lists, payer contracts);
  *Applies to* and the location filter on services, price lists and contracts.
- One row per location in `master_values`, so the key itself refuses two amounts for one location; the pages show equal amounts together.
- Doctor's fees hang on doctor and encounter type, not on the `doctor_fees` row, which every save replaces. Without the group right the common fees are read-only.
- Two versions clash by payer (and plan), dates and a shared location, not by the record they came from: a list for 2027 may stand beside the one of 2026. Common contracts keep the old rule (the newest applies).
- *Selected* with nothing ticked is refused: it would otherwise mean *everywhere*.
- A version copies everything: rules **and** patient shares of a contract (a missing rule would let orders through unchecked), all five kinds of price of a list.
- Whoever makes a version needs the menu's right at every location it covers; a common record, or one reaching further, is read-only for them.
- **Found:** *Copy prices from* on a new price list left out consultation fees, bed charges and what a surgery package covers. Corrected, also for one hospital.
- **Limits (SM-1):** bed charges and IVF packages differ per location through a price list only; whether a doctor works somewhere follows from the sessions, not from this stage.

### SM-2, built 26 Dec 2026: decisions on the way

- **Three kinds changed after reading the code:** headings follow their template; a recommended dose and a dose-time frequency are *one record with values per location* (A), not versions: brands, orders and
  charts hang on a dose, a second one would have no brands. Their values are stored together per location (`master_texts`), so that they never mix with the common ones.
- **Replace or add:** a version of a template, assessment or order set *replaces* the common one at its locations (`site_masters.current`); a dropdown value, complaint, visit type or department for a
  location comes *beside* the common ones. To take a common one away somewhere, set it to *Selected locations*.
- An inactive version lets the common one come back; switching it on again is checked for a clash like a new one. *All locations* and a version's locations count as one family (`based_on_id`).
- Consent texts keep one common row per kind (the starter texts are found by it); a location's text is a row of `consent_versions`. A consent keeps the words it was prepared with.
- The MAR follows the location of the **admission**, not of the user. *Copy previous note* finds a note written with another version.
- **The same everywhere** (`fields.COMMON_LISTS`): gender, patient status, document type, relation, insurer names, policy order, blood group, payer type, payment mode, IVF donor tests. The code, the shared
  patient record or a safety rule relies on them.
- A shared patient keeps a value that only another location offers; the doctor form always lists every visit type, because saving replaces all fees.
- **Found:** the answers of scored assessments were kept per facility while their questions are shared: a second hospital would have seen questions without answers. Corrected, also for existing databases.

## Data types and the clear command for a new client (built 26 Dec 2026)

**Asked (user):** "Need to seperate Master datas and Patient Datas (… with one command implementation team should be able to clear the existing data)".

1. Every table is in exactly one group: master, setup (kept); patient, staff, business, system (cleared). A table nobody entered counts as patient data. Test over the whole schema.
2. One command, `clear-client-data`; it shows both sides first and asks for `CLEAR <hospital name>`.
3. Never inside the database in use: checked backup → a copy is cleared → kept tables must hold the same number of rows, nothing may point at a cleared row, integrity check → put in place at once.
4. The file is rewritten afterwards: no word of a cleared record stays in its free space (test with a marked row in every table).
5. Kept rows forget who made them; where a user is required it is the new `admin`. Numbers start again, their look stays. The audit trail starts again with the clearing as its first entry; a new
   client gets a new secret key, the old one stays with the backup.
   Kept rows that were made for one cleared record go too (`MADE_BY`): a loaner's instrument set, a vehicle's stock – else the new client's first loaner would meet a used number.
6. Uploaded files go, except those a kept record names in any column (vendor contracts; with `--keep-staff` licences and HR letters). Refused while the HIS was used in the last 5 minutes.
7. `--keep-staff` for go-live after training; `--to-file` makes a template and changes nothing. PostgreSQL: only `--to-file`, then `pg-copy` into an empty database.
8. **Decided:** things that belong to one hospital go too: stock, assets, vehicles, instrument copies, bank accounts, ledger entries. Wards, beds, stores, chart of accounts and settings stay.

## Number series — every document number configurable (built 25 Dec 2026)

**Asked:** MRN, IP number, invoice number and every other number configurable, in line with systems used in Saudi Arabia. **Also fixes** 57d-4 rule 11:
after `MRN…99999` every later patient got the same number.

1. One engine (`hms/numbering.py`) makes all 97 numbers; nothing else counts "highest + 1" (a test searches the code).
2. Master → *Number Series* (menu `number_series` view / edit, granted by hand): prefix, year or month, separator, digits, restart (never / yearly / monthly),
   next number (to continue from an older system), preview; every change is audited old → new.
3. A change applies to new numbers only. The count goes on in the new format unless a next number is typed; it can only be raised.
4. A number never repeats and never runs out: beyond its digits it gets longer or, when the series is set so (26 Dec), gets a letter in front and counts again
   (99999999 → A00000001 … Z99999999 → AA00000001); a number already present (copied or typed in) is stepped over.
5. Refused: a yearly restart without the year, a monthly one without the month, a prefix used by another series of the same column, more than 20 characters
   (bar codes), signs other than A–Z, 0–9.
6. The number is taken inside the save: a failed save uses none. On PostgreSQL the series' row is locked, so two users can't get one number (test
   `test_pg_two_users_never_get_one_number`, which fails without the lock). This replaces the advisory lock of 57d-4 rule 10.
7. **MRN:** a new hospital starts with eight digits from 10000001, no year, never restarted (one number for life; no leading zero that Excel drops). A hospital that
   already has patients keeps its format until someone changes it. This is the common practice we know of; no official Saudi format was found.
   **User, 26 Dec:** this hospital's MRN starts at 00000001 and goes on with A00000001 after 99999999. Leading zeros: Excel drops them when a CSV file is opened
   directly (import the column as text).
8. **Tax invoices / credit notes:** ZATCA asks for a unique number in sequence and prescribes no format (Detailed Guidelines for E-Invoicing, 2.14; VAT Implementing
   Regulations art. 53). After the first one the next number can't be typed. The counter value (ICV) and hash are not configurable.
9. Fixed by standard: blood donation number (ISBT 128). Not series: queue token per doctor and day, copies of a CSSD set, codes typed by staff (items, assets of
   a vendor …); the vendor code is only suggested.

**Later:** with several facilities (E2) each facility gets its own rows for visits, bills and stock, and one shared MRN series.

## Phase 57c — HL7 v2 interface hand-off to an integration engine — done

**Goal:** other systems (LIS, RIS / PACS, ERP, national platforms through an engine such as Mirth Connect) learn about
registrations, visits, admissions, transfers, discharges and orders as they happen, reliably and in order.

- **Outbox** (`hl7.py`, `hl7_messages`): `emit(db, event, …)` builds an HL7 v2.5.1 message at the time of the event
  (MSH, EVN, PID with MRN, PV1 with class / location / attending / visit number / times, ORC + OBR per service) for
  every channel taking its family and stores it Pending with a unique control id. Events: ADT^A28 registered
  (`patients`, ER quick registration), A31 details changed, A04 OP / ER visit (`create_encounter`), A01 admitted,
  A02 transferred, A03 discharged, A11 admission cancelled (ADT), ORM^O01 per order number (`orders.place_services`).
  Queued inside the caller's transaction (rolled back with it); an interface problem never stops the clinical action.
- **Channels** on the server only: `HMS_HL7_CHANNELS` (JSON: name, host, port, events ADT / ORM, receiving app /
  facility, timeout), `HMS_HL7_FACILITY` (MSH-4).
- **Sending** (`send_pending`, worker job `hl7_send` every minute; runs with nothing to send leave no `job_runs` row,
  runs kept 90 days): MLLP over a socket, ACK MSA-1 / MSA-2 (control id must match): AA / CA → Sent; AE / CE /
  no answer → Error, retried with backoff (2^n min, max 60) and the channel waits behind it; AR / CR or 10 attempts →
  Failed (no longer holds the channel).
- **Interfaces (HL7)** (User Management, blueprint `hl7` /admin/hl7, menu `hl7` view / resend, granted by hand):
  channels with counts per status, messages by status / channel, a message's segments (audited `view`), *Send
  again*, *Skip* with a reason (audited). `merge.MOVE` moves the messages; anonymising clears their payloads.
- **Not in this phase:** inbound messages (ORU results, SIU) and DICOM – they come with the LIS / PACS vendor
  (phases 12–13), through the same engine.

## Phase 57b — Background job worker and hourly off-site backups (NAS, SAN, cloud) — done

**Goal:** a backup is made every hour without anyone running it, and copied off the server: to a NAS or SAN and / or
to S3-compatible cloud storage, so a lost or encrypted server can be rebuilt from a copy elsewhere.

- **Job worker** (`jobs.py`, `flask --app hms worker [--once] [--poll 30]`; User Management → *Scheduled Jobs*,
  blueprint `jobs` /admin/jobs, menu `jobs` view / run / edit, granted by hand): `scheduled_jobs` (one row per
  `jobs.JOBS` entry, seeded on: interval, next run, lease), claimed with a lease in one UPDATE (two workers never run
  the same job), every run a `job_runs` row, failures retried after 15 min (or the interval when shorter), heartbeat
  `job_worker` (pages warn after 5 min). Jobs: `dr_bundle` (bundle + off-site copies, every
  `HMS_DR_INTERVAL_HOURS`) and `downtime_export` (hourly). The retention job is never scheduled (destructive).
  *Run now* runs a job under its lease; interval 5 min – 7 days, on / off (audited `jobs_settings`).
- **Off-site targets** (`offsite.py`), set on the server only (environment / config, never a web page – a page could
  send the database elsewhere): `HMS_BACKUP_FOLDERS` (NAS UNC paths / SAN drives, `;`) and `HMS_BACKUP_S3_*`
  (endpoint, bucket, region, keys, prefix, SSE, Object Lock mode / days, path or virtual addressing).
  Folder copies: `.partial` → `dr.verify_bundle` → rename. S3: every file PUT with AWS Signature V4 (stdlib;
  `sigv4_headers` matches AWS's published example), payload SHA-256 from the manifest, `Content-MD5`,
  `x-amz-server-side-encryption`, Object Lock headers, ETag checked, `manifest.json` last as the completion marker,
  read back with HEAD; 5 GB single-PUT limit (refused, no multipart yet).
- **Copies:** `dr_copies` (bundle, target, ok, error, bytes) per attempt; `copy_pending` retries every bundle still
  missing on a target; such bundles are never pruned from the bundle folder (`make_bundle(protect=…)`); the run fails
  when a copy fails. *Backup & Recovery* shows each target (last copy, bundles waiting, last error) and the worker
  state; `flask --app hms dr-copy`; `dr-bundle` copies unless `--no-copy`. Bundle folder `HMS_DR_DIR`.
- **Ransomware:** the main server can write to these targets, so they rely on the storage: S3 key PutObject only,
  versioning + Object Lock, lifecycle expiry (the app never deletes cloud copies); NAS snapshots. The standby's pull
  stays the copy the main server can't reach. No client-side encryption (needs `cryptography`); provider and region
  are the hospital's data-residency decision.
- **Restore from the cloud:** download a bundle folder with the provider's tool, `dr-restore --bundle <folder>`.
- **DB:** `dr_copies`, `scheduled_jobs`, `job_runs`, `job_worker`. Tests: `S3Stub` (local S3 server checking
  signature, payload hash and Content-MD5).

## Phase 57a — Disaster recovery: standby server from verified recovery bundles — done

**Goal:** if the main server crashes or is hit by malware / ransomware, a separate standby server can run the HIS
(code, database, files) from the last good backup, and the standby's copies can't be destroyed from the main server.

- **Recovery bundle** (`dr.py`, `flask --app hms dr-bundle [--to] [--keep 12]`, or *Create bundle now* on User
  Management → *Backup & Recovery*, blueprint `dr` /admin/recovery, menu `dr_backup` view / run / edit, granted by
  hand): `hms-dr-YYYYMMDD-HHMMSS/` with `app/` (the `hms` package: back end, templates, static files =
  front end; `requirements.txt`), `data/hms.sqlite` (online copy, integrity-checked, `db.copy_database`),
  `data/uploads/`, `data/secret_key` (left out when the key comes from `HMS_SECRET_KEY`) and `manifest.json`
  (SHA-256 and size of every file, rows per table, git commit, key fingerprint, audit-chain length and last hash).
  Written in a `.partial` folder and renamed at the end. Every run is a `dr_bundles` row (audited `dr_bundle` /
  `dr_bundle_failed`); the page warns when the newest bundle is older than twice `HMS_DR_INTERVAL_HOURS` (1).
- **Pull, never push** (`flask --app hms dr-pull --from <folder> [--store] [--keep 48] [--days 30] [--repin]` on the
  standby): the main server shares its bundle folder read-only and holds no credentials for the standby; the pull
  never deletes at the source. `verify_bundle` accepts a bundle only if every file's hash matches, there is no file
  outside the manifest (nothing added or changed after the bundle was written), the database passes `PRAGMA integrity_check` with the manifest's rows,
  the audit chain verifies with the bundled key (`security.verify(db, key)`), the key matches the one pinned on the
  first good pull, and the audit chain continues the previous accepted bundle (never shorter, contains its last
  hash). Failures go to `rejected/` and the command exits 1; a fall of more than 20 % in patients / encounters /
  bills / admissions (from ≥ 50 rows), or code that changed without a new git commit (malware editing `hms/` would be
  bundled with valid hashes), marks a bundle *suspect* (kept, never the default restore). The pull also fails as
  *STALE* when the newest good bundle is older than `--max-age` (default 2 × the interval): the main server stopped
  making bundles. A changed `requirements.txt` is reported (update the standby's environment). Restore checks the
  pinned key too. Store ledger
  `index.json`; generations: the newest `keep` good bundles plus the newest of each of the last `days` days, never
  fewer than `keep`. `flask --app hms dr-status [--store]`.
- **Restore** (`flask --app hms dr-restore --into <folder> [--bundle] [--store] [--force]`): verifies again (default
  the newest good bundle), moves a non-empty target aside (`--force`), lays out `hms/`, `requirements.txt`,
  `instance/` (database, uploads, key) and `instance/dr_restored.json`. The first start writes the `dr_restore` audit
  row (`dr.log_restore` in `db.migrate`); every page shows "running from the backup of …" (`dr_banner()`, base
  template) until an administrator dismisses it on the page (edit, audited).
- **Runbook** in `README.md` (*Going to production → Disaster recovery*): hourly bundle and pull in Task Scheduler,
  standby set up once with everything installed (requirements + waitress; no download at takeover), taking over
  (old main server off the network first, never restarted on its old database; `--repin` once for a rebuilt main
  server; schedule bundles on the new live server), disk sizing (12 bundles on the main server, ~80 on the standby).
  Rehearsed: a restored folder imports its own `hms`, starts, signs in, shows the banner, one `dr_restore` row,
  `verify-audit` intact.
- **Limits:** with SQLite the data-loss window is the bundle interval (live replication comes with the PostgreSQL
  option); bundles are not encrypted (no encryption library yet) – both folders on encrypted volumes.
- **DB:** `dr_bundles`. Config `DR_DIR`, `DR_STORE`, `DR_MARKER`, `DR_INTERVAL_HOURS` (tests set the paths to tmp).

## Phase 56b — Data retention and the downtime view — done

**Goal:** personal data is not kept longer than the hospital's schedule says, and the wards can keep working from a
copy of the essentials when the system is down.

- **Retention schedule** (`retention.py`, blueprint `retention` /privacy/retention, menu `privacy_retention` view /
  edit / run, granted by hand): `retention_rules` – one rule per kind of data the job handles: inactive **patients**
  (anonymise), **NPHIES message** bodies (clear), **sign-in attempts** (delete), **downtime snapshots** (delete).
  Every rule starts **off** with a placeholder period (10 years / 10 years / 365 days / 7 days); switching one on
  needs the basis (regulation or policy). **The real periods are the hospital's to set.**
- **Anonymising a patient** (no visit, appointment, bill or registration change for the period): every text column
  of `patients` not in `retention.KEEP` cleared (names, contact, address, next of kin, IDs, notes), `full_name`
  "Anonymised patient", date of birth → year only; identification documents and photos removed, insurance member /
  policy numbers cleared, guardian names on privacy consents and the patient's NPHIES message bodies cleared. The
  clinical record stays under the MRN (gender, blood group, allergies kept). Never anonymised: a retention hold
  (`patients.retention_hold`, placed / released on the page with a reason), an open visit, an admission, an unpaid
  bill, an open claim, an active IVF couple, frozen embryos, an active isolation; merged duplicates are skipped.
- **Running:** the page is a dry run (what is due, which patients are kept and why); *Apply retention now* (run,
  confirmed) and `flask --app hms retention-run [--apply]` (for a scheduled task) apply the rules switched on;
  `retention_runs` keeps each run; audited `retention_run` and `anonymise` per patient.
- **Also cleared:** booking guest name / phone, policy / member numbers on eligibility checks, pre-authorisations
  and claims. **Never changed:** the audit trail and e-invoices (buyer name in the XML; both refuse changes by
  design), signed consent records (OT signer / witness, IVF signers, consent text naming the patient – evidence of
  consent), free text written by staff (notes, discharge summaries, incident descriptions). A merge refuses an
  anonymised record and never copies the anonymised stamp; a retention hold carries over to the kept record.
- **Downtime View** (`downtime.py`, blueprint `downtime` /downtime, menu `downtime` view / print in Nursing, granted
  on upgrade to Vitals and EMR users): every inpatient (by station) and open ER visit with location, allergies
  (reactions), isolation, active medicines, the visit's diagnoses (there is no separate problem list), last vitals
  and authorised results of 72 h (flagged values first). *Print* and *Download snapshot* (one self-contained HTML
  file, no scripts) are audited.
- **Scheduled snapshot:** `flask --app hms downtime-export [--to <folder>]` writes `downtime-YYYYMMDD-HHMM.html`
  (default `DOWNTIME_DIR` / `instance/downtime`, cleaned by the `downtime_files` rule; a `--to` folder is not); run
  it hourly and copy the folder to a ward PC. The file holds patient data. Opening the Downtime View is audited
  (`view`, entity downtime).
- **DB:** `retention_rules`, `retention_runs`; `EXTRA_COLUMNS` `patients.anonymised_at` / `_by`, `retention_hold` /
  `_by` / `_at`.

## Phase 56a — Patient privacy notice, consents and data export (PDPL) — done

**Goal:** every patient is told what the hospital does with their data, their choices for optional uses are recorded
and can be withdrawn, and a patient's own data can be handed over on request.

- **Privacy notice** (`privacy.py`, blueprint `privacy` /privacy; module *Privacy (PDPL)*, menu `privacy_notice`
  view / edit): `privacy_notices` – title, English and Arabic text, versioned (publishing changed text makes a new
  version in use; patients informed under an older one show as *needs updating*). Seeded with a **draft** text the
  hospital must review with its data protection officer.
- **Purposes** (`privacy_purposes`): what data is used for and on what legal basis (Healthcare provision, Legal
  obligation, Contract, Consent). Seeded: care, insurance / NPHIES, reporting required by law (informed, no choice);
  SMS / WhatsApp reminders, research with de-identified data, marketing (basis Consent = optional).
  `privacy.consented(db, pid, code)` is what a later reminder / research feature must check.
- **Consent record** (menu `privacy_consents` view / record / print / export; view / record / print granted on upgrade
  to whoever registers patients – `patients:create`): `patient_privacy_consents`, one row per purpose (Informed /
  Given / Declined, method Signed form / Verbal / Electronic, patient or guardian, notice version copied); recording
  again supersedes the rows in force (`superseded_at`); a Given optional consent can be withdrawn with how it was asked
  (`withdrawn_at` / `_by` / `withdraw_reason`). Registration is **not** blocked (ER, unknown patients): the patient
  record shows *Privacy notice not recorded* / *needs updating* / what was declined (`privacy/_banner.html`). The form
  prints bilingual (`patient_print`) with the choices on record. Audited `privacy_record`, `privacy_withdraw`.
- **Data export** (`export` action, granted by hand): `privacy.export_data` – the patient row plus every table in
  `merge.MOVE` (kept complete by a test), soft-deleted rows left out, incident reports left out (quality-review
  records naming staff) – as a JSON download; audited `privacy_export`. Hand it over only after checking identity.
- **Merge:** `patient_privacy_consents` is in `merge.MOVE`.

## Phase 55b — Arabic for messages, scripts and page bodies — done (slices 55b-1 to 55b-5c)

**Goal:** an Arabic user works in Arabic beyond the shell: messages, script texts and module pages, a slice of
modules at a time (2,900 page texts and ~1,150 messages in all; IT pages such as Backup & Recovery, Scheduled Jobs and
Interfaces stay English).

- **55b-1 Messages and scripts (done).** Messages stay English in the code and are translated when shown
  (`i18n.message`, Jinja `msg()`): flash messages (base.html), the error page, JSON errors (`errors.json_error`, so
  `hmsJSON()` callers get Arabic). An exact catalogue entry, else a *pattern* entry: `f"Encounter {no} closed."` is the
  key "Encounter {0} closed."; the Arabic places `{0}`, `{1}` … where Arabic needs them, and a value that is itself a
  catalogue text (a status) is translated too. `i18n.python_messages()` reads the keys from the code with `ast`
  (flash / RuleError / abort / json_error; literals, f-strings, `+`, `or`, `if … else`) for the modules in
  `MESSAGE_MODULES`; the coverage test requires them. Script texts: `hmsT('…')` (common.js) reads the dictionary that
  base.html embeds (`<script type="application/json" id="hmsI18n">`, only the texts the scripts use, empty in English).
  `lang()` is English outside a request (CLI, worker), so engine code never fails there.
- **55b-2 Front office (done).** Page bodies of patients (registration form, record, merge, print), appointments,
  encounters (incl. token screen and slips), billing (list, bill, new invoice) and the dashboard; registration field
  labels, statuses, payer / bill / encounter types, gender shown through `tr()` with their values in
  `i18n.variable_texts()`; the messages of auth, users, patients, appointments, encounters, billing, fields.
- **55b-3 Ward and front line (done).** Page bodies and messages of nursing (vitals, templates, assignment, my
  patients, handover), MAR, intake / output, ER (board, quick registration, identify, disposition, flags / Code Blue),
  early warning, OP / IP pharmacy, patient indents, verbal orders and the downtime view; triage levels, MAR outcomes,
  arrival modes, dispositions, NEWS2 risks and responses, priorities through `tr()`. The appointment slip, visit /
  token slip and token screen are now bilingual and fixed like the other patient handouts (`patient_print`, `bi()`).
- **55b-4a EMR and diagnostics (done).** EMR worklist and chart (rail, consultation steps, orders, medicines,
  allergies, reports, visits), clinical notes, order sets, critical results, laboratory (collection, dispatch,
  acceptance, result entry, authorisation, sample log, labels, rejection statistics), radiology / cardiology worklists
  and reports, Diagnostics Setup; their messages, steps, statuses, flags, severities and reactions. Short labels glued
  to values ("Arrived 10:06", "Level 1 of 2") are wrapped as fragments. The lab and imaging report prints follow the
  printing user's language (not yet bilingual like the other patient handouts).
- **55b-4b Dental and operation theatre (done).** Dental chart, periodontal chart, treatment plan, dental lab
  (doctor's prescription, lab worklist, cases, rate card, costs), Dental Setup; OT requests and estimates, pre-
  anaesthesia check-up and consents, scheduling, ward pre-op checklist, theatre case (WHO checklist, anaesthesia record,
  operation note, recovery), charges, reports, OT Tariff; their messages, statuses, decisions, checklist items,
  airways, sides, grades. Dropdowns that had no value now send the English value.
- **55b-4c IVF (done).** Couples, treatment cycles (monitoring, trigger, retrieval, embryology, transfer, outcome),
  cryo storage, IVF lab (worklist, lab sheet, procedure rooms), donors and vials, packages, consents and consent
  forms, expiry reminders; their messages, cycle types, statuses, sperm sources, Day 1 findings, stages and signers.
  IVF dropdowns send English values. Also fixed in this part: three comparisons that the expression wrapper had
  translated (`x == (value or tr('Default'))`, so the default wasn't selected in Arabic) and a hidden field on the
  IVF lab sheet that would have posted the Arabic sperm source.
- **55b-5a Inpatients (done).** ADT (dashboard, requests, admit, admission, transfers, census, bed board), IP chart
  panel and discharge summary, IP billing (account, final bill, clearance), Bed Master and housekeeping; their
  messages, admission / discharge / transfer types, priorities, bed states, occupancy. The admission slip and the IP
  bill / statement are now bilingual and fixed like the other patient handouts (the wristband already was).
- **55b-5b Insurance, reports, quality, privacy (done).** Pre-authorisation, claims, reconciliation, eligibility,
  NPHIES messages, Reports & BI (screens and prints), incidents, infection control, quality KPIs, privacy notice and
  consents, retention; their messages, statuses, kinds, harms, isolation and HAI types, consent methods. The patient's
  privacy form was already bilingual. Report pages use fragment translations around figures (a draft).
- **55b-5c Setup screens (done).** Master data (departments, clinics, services and categories, price lists, drugs,
  interactions, vitals, templates, ICD-10, code sets, encounter types, NPHIES setup, e-invoicing), Purchase & Inventory
  (the generic list / form / document screens translate the titles, headings, tabs, buttons and facts the Python code
  passes them: `i18n.screen_texts()` reads them from the `render_template("inv/…")` calls for the coverage test),
  settings, users, employees, doctors, Deleted Records. `tr()` without values now also uses pattern entries, so texts
  built in the code (`f"Edit {no}"`) translate. A whole-app test walks every page as an Arabic user and checks no
  dropdown submits an Arabic value.
- **Left in English on purpose:** IT pages (Backup & Recovery, Scheduled Jobs, Interfaces, Audit Trail).
- **Later:** dropdown-list values (hospital data), Hijri dates, Arabic plural forms, bilingual lab / imaging report
  prints, a review of the fragment translations on report pages. Dropdown-list values (hospital data), Arabic plural
  forms and Hijri dates (needs an Umm al-Qura table) are left for later.
- **Arabic digits (done):** Arabic-Indic (٠–٩) and Eastern Arabic-Indic (۰–۹) digits and the Arabic decimal point
  typed by users become 0-9 / "." in every form, query and JSON value (`i18n.request_class()`), so phones, ID numbers,
  MRNs, amounts and barcodes are stored and searched alike; letters are untouched, password fields left as typed.
  Values saved before this change are not rewritten.
- **The Arabic is a draft** for the hospital to review, like the phase 55 catalogue.
- **Tests:** `test_messages_and_script_texts_follow_the_users_language`,
  `test_arabic_digits_typed_by_users_are_saved_and_searched_as_western_digits`,
  `test_ward_pages_in_arabic_keep_english_values_and_slips_are_bilingual`, `test_emr_and_diagnostics_pages_in_arabic`
  (helper `arabic_pages_keep_english_values`), `test_dental_and_operation_theatre_pages_in_arabic`, `test_ivf_pages_in_arabic`,
  `test_inpatient_pages_in_arabic_and_bilingual_admission_prints`, `test_insurance_reports_quality_privacy_pages_in_arabic`,
  `test_setup_screens_in_arabic_and_no_page_submits_arabic_values`; the catalogue test covers messages and script
  texts.

## Phase 55 — Arabic / right-to-left interface — done

**Goal:** a user can work in Arabic with the layout mirrored, and the documents handed to patients print in both
languages – without a new library.

- **Translation layer** (`i18n.py`, no dependency; Flask-Babel was declined): catalogue `hms/translations/ar.json`
  keyed by the English text; Jinja `tr("…")` (user's language, `%(name)s` values), `bi("…")` (Arabic · English, for
  patient prints), `ar("…")`, `lang()`, `text_dir()`, `name_ar(mrn)`; a missing text shows in English.
  `nice_date` / `time12` give Arabic month names and ص / م (Western digits, Gregorian). `flask --app hms i18n-missing`
  lists texts without Arabic; a test requires none (template literals, menu titles / labels / descriptions,
  discharge summary sections). **The Arabic text is a draft for the hospital to review.**
- **Language per user:** `users.language` (`en` / `ar`), set on My account or from the user menu; the sign-in page
  has its own switch (`POST /language`, public, CSRF; session only) and that choice becomes the user's language at
  sign-in (audited `set_language`); signing out keeps the sign-in page in the user's language without passing it to
  the next user.
- **Right-to-left:** `<html lang dir>` on every page; `style.css` uses logical properties (inline-start / end), so
  the layout mirrors; codes (`.mono`), numbers and dates are isolated; untranslated English text keeps its own reading
  order (`unicode-bidi: plaintext`); the odontogram / perio chart, wristband and sample labels stay left-to-right.
- **Translated now:** top bar and alerts, user menu, sidebar / module tiles (all menu titles and labels), sign-in,
  two-step sign-in, My account, error page, print header.
- **Bilingual patient prints** (the same whatever the printing user's language: English layout and dates, labels in
  both languages; `patient_print` → `i18n.pin_lang`): invoice (with the existing ZATCA block),
  discharge summary, prescription, OT and IVF consents, wristband (Arabic name, allergy flag); the patient's Arabic
  name (`patients.full_name_ar`) where registered. Consent forms have an **Arabic text** (`body_ar` on
  `ot_consent_templates` / `ivf_consent_templates`, same `{placeholders}`), copied at preparation and printed under the
  English.
- **DB:** `EXTRA_COLUMNS` `users.language`, `ot_consent_templates.body_ar`, `ot_consents.body_ar`,
  `ivf_consent_templates.body_ar`, `ivf_consents.body_ar`.
- **Left for 55b and later:** the bodies of module pages, flash / `RuleError` messages, JavaScript strings, Arabic
  plural forms, Hijri dates, Arabic for other prints (lab report, admission slip, estimates).
- **Done when:** an Arabic user sees the shell and menus in Arabic, mirrored, every page still renders, and the
  patient documents carry both languages.

## AMB-1 — Ambulance & Fleet: fleet register and readiness checks (21 Dec — built, pushed as `e25143e`)

Saudi-market choice recorded for this slice: **CBAHI / MOH operational readiness** for the hospital's own ambulances
and support vehicles first – a register, a shift equipment / medication / safety / documentation checklist, a signed
check with a printed sheet, and a check history. No GPS / AVL, mobile dispatch app, SMS dispatch, external CAD
integration or crew rostering; those belong to later slices. No stock movement or encounter is created by a check.

- **Goal and tasks:** register each vehicle with status and registration / insurance expiry; maintain the shared
  checklist (22 starter lines, editable / deactivatable); record one check per shift with found quantity, result, seal
  / lot / expiry and notes; derive Pass / Fail from the lines and require an action note on Fail; keep snapshots so
  old records stay truthful; show fleet alerts (due checks, expiring documents) and print an audited check sheet.
- **Files:** `hms/ambulance.py` (blueprint `ambulance` `/ambulance`, menu `ambulance` view / create / edit / print,
  granted by hand); 8 templates in `hms/templates/ambulance/`; blueprint import / registration in `hms/__init__.py`;
  menu in `hms/modules.py`; starter seed from `hms/db.migrate()`; `i18n.MESSAGE_MODULES` and `variable_texts()`
  entries; all new UI, validation and flash texts in `hms/translations/ar.json`; 8 routes in `API.md`.
- **DB (`hms/schema.sql`, no `EXTRA_COLUMNS` / `EXTRA_INDEXES`):** `amb_vehicles` (unique code, plate, type, make /
  model / year, base, capacity, status, expiry dates, notes, active, who / when), `amb_checklist_items` (section,
  text unique per section, expected quantity, sort, active), `amb_checks` (AMBC… number, vehicle, shift, time, derived
  result, action note, checked by), `amb_check_lines` (snapshot of section / name / quantities / result / seal / lot /
  expiry / note). Indexes: vehicle status, active checklist, checks by vehicle + time and by result, lines by check.
- **Rules:** Pass only when every line is OK or Not applicable; a short quantity cannot be OK; an expired item cannot
  be OK; Missing / Damaged / Expired fails the check and needs the action note; a deactivated vehicle cannot be
  checked; Decommissioned is refused. Menu is granted by hand (no privilege inferred from another module).
- **Tests:** `test_ambulance_fleet_migration_creates_tables_and_seeds_checklist`,
  `test_ambulance_vehicle_register_checklists_check_history_and_print`,
  `test_ambulance_access_is_granted_by_hand`, `test_ambulance_pages_in_arabic`.
- **Done when:** an authorised user can register a vehicle, maintain the checklist, save and print a failed or passing
  check, and an Arabic user sees the whole flow RTL with English option values; anonymous → login and no privilege →
  403; `i18n-missing` prints nothing. **Status:** built; module, app-wide and full-suite checks passed (371 tests,
  21 Dec); committed and pushed by OpenCode as `e25143e`.
- **Later slices:** dispatch / trip log (vehicle status changes, assignment, trip numbers), en-route care and ER
  handover with transport billing, maintenance / reports.

## AMB — Full Ambulance & Fleet module: plan (22 Dec 2026, user: "Plan full ambulance and fleet module")

**Scope.** The hospital's *own* ambulances and support vehicles: inter-facility transfers (out to and in from other
hospitals), discharge-home and intra-campus transport, event standby. Pre-hospital 997 emergency response belongs to
the **Saudi Red Crescent Authority (SRCA)**: the HIS receives SRCA patients through the ER (handover recorded in
AMB-4) but does not dispatch them.

**Saudi sources checked (22 Dec 2026).**
- **MOH Inter-facility Critical Care Transportation (IFCT) policy:**
  - **Referral logging:** referrals are logged in the Medical Referral Center (**MRC / EHALA**) system and confirmed through **Life line 1937**.
  - **Before leaving:** the patient is stabilised first, or the transferring physician documents why the benefit outweighs the risk; the receiving physician approves and the patient / relatives agree.
  - **Team and records:** the medical team, ambulance and equipment match the patient's needs, and all notes / images / results go with the patient.
  - **Responsibility:** the referring physician stays responsible until handover.
  - **En route:** deterioration means calling 1937 and diverting to the nearest suitable facility.
  - **Urgency:** life-saving requests are transferred within 24 hours.
  - **Risk scoring:** the Risk Score for Transported Patients (RSTP) is recommended.
- **CBAHI national priority "Patient Transfer" (PT):**
  - **PT.1:** transfer policies for internal and external transfers, acceptance processes and structured handover (including ambulance EMS / EMT handover, PT.1.6), and transfer morbidity / mortality reviewed monthly (PT.1.7).
  - **PT.7 (newborns):** go from the ambulance straight to the NICU, in an incubator with warming and temperature checks when < 28 days or at risk of hypothermia, with vital signs on arrival.
- **Saudi EMS practice:**
  - **Service levels:** BLS and ALS ambulances; critical-care transfers add a physician / ICU nurse per IFCT.
  - **Crew:** EMTs and paramedics licensed by **SCFHS**; BLS / ACLS / PALS certification.
- **Vehicle compliance (traffic rules):** registration (*Istimara*), compulsory motor insurance, periodic technical inspection (**MVPI / Fahas**), driver licence; accidents reported through **Najm**.

**Recommended choices (no question needed).**
- **External systems:** EHALA / MRC and 1937 references are typed and stored, not integrated (no public API). The same goes for Najm report numbers. GPS / AVL, SRCA CAD and a mobile app are out of scope; the pages work on a tablet in the ambulance (responsive, existing CSS).
- **Transfer risk:** a computed checklist score (RSTP items) suggests the level (BLS / ALS / critical care) and the escort; the clinician may choose higher, never lower without a reason.
- **Charges:** go through the existing ordering engine (`orders.place_services`) on the patient's encounter, so payer contracts, prior approval and patient share apply. Transport services in the Service Master carry SBS codes; private / external trips without an encounter get a self-pay invoice.
- **Ambulance stock:** each vehicle may have its own inventory sub-store (`inv_stores.is_ambulance`); medicines given en route are issued first-expiry-first from that store; controlled drugs need a witness (as CP3).

### AMB-2 — Transport requests and dispatch board
- **Requests:** `amb_requests` (AMR… number), created from:
  - ER disposition *Transferred out* and ICU / NICU / ADT *Transferred to another hospital* (prefilled);
  - an inpatient discharge (*home transport*);
  - the request page (inbound pick-up of an accepted referral, intra-campus, event standby).
- **Request fields:**
  - **Clinical:** type, urgency (*Life-saving < 24 h* / Urgent / Routine), level needed (BLS / ALS / Critical care), from / to (hospital, unit, address), and patient (MRN or unidentified).
  - **References:** EHALA / MRC number, 1937 confirmation.
  - **Acceptance and consent:** receiving physician and time, consent by patient / relative, and reason when the patient is not stable (IFCT).
  - **Needs:** oxygen, ventilator, incubator, isolation.
- **Dispatch board:**
  - **Columns:** waiting requests by urgency and waiting time; vehicles with status and today's readiness result.
  - **Assignment rule:** a vehicle is assignable only if *Available*, its latest shift check is *Pass*, and its level covers the request.
  - **Trip:** `amb_trips` (AMT…), with time stamps Dispatched → At pick-up → Patient loaded → Arrived → Handover done → Back in service (or Cancelled with reason, Diverted with reason / 1937 reference).
  - **Vehicle status:** follows the trip (*On trip* ↔ *Available*).
- **Done when:** an ER transfer-out creates a request, it is dispatched to a passing vehicle with a crew, the times are stamped and the vehicle returns to Available; a failed-check vehicle is refused.
- **Status:** built 22 Dec 2026. `amb_requests` (AMR) / `amb_trips` (AMT) in `schema.sql`; `amb_vehicles.service_level`
  added through `EXTRA_COLUMNS` (BLS / ALS / Critical care, default BLS). Request list / new / detail, dispatch board,
  dispatch and trip transitions with server-side guards (active, Available, no active trip, latest check Pass, level
  covers), vehicle status sync, ER transfer-out and IP discharge / ICU / NICU transfer prefill, `API.md`, Arabic.
  Tests: AMB-2 dispatch-board flow and ER prefill (`2 passed`); app-wide checks `38 passed, 340 deselected`;
  `i18n-missing` 0; full suite **378 passed** (43 min 05 s, 22 Dec). Crew rostering and competence are AMB-3.

### AMB-3 — Crew, shifts and competence
- **Roster:** `amb_crew_shifts` assigns a crew per vehicle and shift (driver, EMT, paramedic, nurse, physician), picked from Personnel.
- **Composition rules:**
  - **BLS:** driver + EMT / paramedic.
  - **ALS:** paramedic.
  - **Critical care:** physician or ICU nurse plus paramedic (IFCT).
  - **Neonatal:** NICU nurse and incubator.
- **Competence checks:** SCFHS licence via `identity.licence_problem` (extended to EMS staff), BLS / ACLS / PALS / NRP certificate validity from HR5 training records, driver licence expiry. Expired → not rosterable (override reason by the EMS supervisor, audited).
- **Dispatch link:** dispatch takes the vehicle's current crew; changes are logged.
- **Done when:** an ALS request can't be dispatched with a BLS-only crew, and an expired licence blocks rostering.
- **Status:** built 22 Dec 2026. `amb_staff`, `amb_crew_shifts`, `amb_crew_members`, `amb_trip_crew` in
  `schema.sql`; `amb_vehicles.has_incubator` through `EXTRA_COLUMNS`. EMS staff profiles (role, ICU / NICU flags,
  driver licence), daily roster per vehicle / shift with composition rules (BLS, ALS, critical care, neonatal),
  competence checks (SCFHS licence, BLS / ACLS / PALS / NRP from HR training, driver licence expiry), supervisor
  override with reason (audited; the `override` action was granted to existing ambulance editors by `migrate()`),
  dispatch takes the current shift's crew and snapshots it on `amb_trip_crew`. Tests: ambulance flow `7 passed`
  (incl. the ALS request refused with a BLS-only crew, the expired licence blocked, the audited override);
  app-wide checks `39 passed`; `i18n-missing` 0.

### AMB-4 — Transfer clinical record (ePCR) and handover
- **Before departure:** a pre-transfer checklist (IFCT: stabilised, airway secured, lines, documents / images sent, receiving acceptance, consent, equipment, oxygen sufficiency computed from flow × time + 30 % reserve), plus the RSTP risk score with the suggested level.
- **En route:**
  - **Records:** vitals (reusing the vitals model, NEWS2 alerts), interventions, medicines given from the vehicle store (witness for controlled drugs), events.
  - **Deterioration:** recorded with *Divert*, which needs a reason and the 1937 reference.
  - **Newborns:** incubator temperature checks (CBAHI PT.7).
- **Handover:** a structured ISBAR / ATMIST form with the receiver's name, role and signature time; for inbound and SRCA patients, the ER receiving nurse records the EMS handover.
- **Print:** a bilingual transfer record goes with the patient; the record is linked to the patient chart.
- **Done when:** a critical-care transfer can't depart with an incomplete checklist, and the handover closes the trip.
- **Status:** built 22 Dec 2026. `amb_transfer_records`, `amb_transfer_vitals`, `amb_transfer_medicines`,
  `amb_transfer_events` in `schema.sql`; ePCR page and print. IFCT checklist with oxygen sufficiency, RSTP score and
  suggested level, en-route NEWS2 observations (incubator temperature), medicines with a witness, events, ISBAR /
  ATMIST handover signature. Critical care can't reach *Patient loaded* with an incomplete checklist; *Handover
  done* needs the signed handover. Tests: ambulance `8 passed`; app-wide checks `55 passed`; `i18n-missing` 0.

### AMB-5 — Charges, ambulance stock and restocking
- **Charge services:** transport services by type and level, with optional distance bands and waiting time (Service Master category *Ambulance*, SBS codes).
- **Posting:** posted on the patient's encounter at trip completion via `orders.place_services` (IP → running account, OP → front office, insured → contracts / prior approval); private trips get a self-pay invoice.
- **Vehicle stock:**
  - **Sub-stores:** one per vehicle (`inv_stores.is_ambulance`, Stores & Taxes).
  - **Checklist link:** readiness-check medication / consumable lines can link to Item Master items, so a short quantity shows the stock gap.
  - **Restocking:** after a trip, restock = a store request to the main store (existing flow).
  - **Expiry:** expired stock in a vehicle is flagged on the board.
- **Done when:** a completed ALS transfer bills the right service to the patient's payer, and the medicines given leave the vehicle's stock.
- **Status:** built 22 Dec 2026. Vehicle stock sub-store per vehicle (`inv_stores.is_ambulance`, `amb_vehicles.store_id`)
  with stock levels, expiry flags, restocking transfers from the General Main Store and a restock request for short
  linked checklist items (`amb_checklist_items.item_id`). Medicines given en route are issued first-expiry-first
  from the vehicle store (`amb_transfer_medicines.item_id`). On *Back in service* the transport service (AMB01 BLS /
  AMB02 ALS / AMB03 critical care, seeded in an Ambulance category) is posted on the visit: IP account, or an
  *Ambulance* (AMB) bill for outpatients; a failed charge can be retried from the request
  (`amb_trips.charge_order_id`). Tests: ambulance `9 passed`; ambulance + dialysis + app-wide checks `59 passed`;
  `i18n-missing` 0.

### AMB-6 — Fleet maintenance, fuel and compliance
- **Odometer:** recorded per trip (start / end km), checked to only increase.
- **Maintenance:**
  - **Preventive plans:** by km and / or date; due / overdue alerts.
  - **Work orders:** vendor, cost, downtime; *Out of service* while open; the cost links to a supplier invoice in payables.
- **Fuel log:** litres, cost, card / receipt; cost per km.
- **Document expiry:** Istimara registration, insurance, MVPI (Fahas) inspection and operating permit, with alerts (extends AMB-1's expiry warnings).
- **Accidents:** Najm report number, damage, injuries; each also opens a Quality incident.
- **Infection control:**
  - **Disinfection:** after a trip with an isolation / infectious patient (from `patient_isolations`), the vehicle needs a recorded terminal disinfection before it is assignable again (as bed cleaning).
- **Done when:** an overdue service or an expired Fahas / insurance makes the vehicle unassignable, and an infectious trip forces disinfection.
- **Status:** built 22 Dec 2026. `amb_maint_plans`, `amb_work_orders`, `amb_fuel_log`, `amb_accidents`,
  `amb_disinfections` in `schema.sql`; `amb_vehicles.odometer_km` / `mvpi_expiry` / `operating_permit_expiry` /
  `needs_disinfection` and `amb_trips.start_km` / `end_km` through `EXTRA_COLUMNS`. Maintenance plans (km / days) with
  due detection and work orders that put the vehicle out of service while open (cost can link a supplier invoice);
  fuel log with the cost per km and a monotonic odometer; accidents that also open a Quality incident; terminal
  disinfection after an isolation trip. Dispatch refuses an expired document, a due plan, an open work order or an
  uncleared disinfection. Tests: ambulance `10 passed`; ambulance + dialysis + app-wide checks `60 passed`;
  `i18n-missing` 0.

### AMB-7 — Reports and KPIs
- **Times:** request → dispatch, dispatch → pick-up, total trip time; life-saving requests within 24 h (IFCT).
- **Volumes:** trips by type, level and destination; cancellations and diversions with reasons.
- **Fleet:** vehicle utilisation and downtime, readiness-check compliance %, fuel and maintenance cost per km.
- **Crew:** hours.
- **Quality:** adverse events and deterioration during transfer for the monthly morbidity / mortality review (CBAHI PT.1.7).
- **Output:** CSV and print, granted by hand.
- **Status:** built 22 Dec 2026. `/ambulance/reports` for a date range: request→dispatch, dispatch→pick-up and total trip times (average / median), life-saving requests completed within 24 h, volumes by level / source / destination, cancellations and diversions with reasons and the 1937 reference, per-vehicle utilisation, readiness %, downtime days, fuel and maintenance cost, km covered and cost per km, crew hours (8 per shift) and deterioration events for the monthly review. CSV export (`security.csv_writer`, audited) and a printable report, both under the `print` action. Tests: ambulance `11 passed`; ambulance + dialysis + app-wide checks `61 passed`; full suite **383 passed** (43 min 28 s, 22 Dec); `i18n-missing` 0. The AMB module is complete.

**Order and size.** AMB-2 → AMB-3 → AMB-4 → AMB-5 → AMB-6 → AMB-7, each about the size of AMB-1 (one part per push, with the module tests and app-wide checks; the full suite once at the end of the group). **Not in this plan:** air ambulance, GPS / AVL tracking, SRCA CAD / EHALA / Najm / Absher integrations (agreements needed), a native mobile app.

---

## HHC / TM — Home Healthcare and Telemedicine: plan (22 Dec 2026)

**Why.** MOH is expanding home care and telehealth; CBAHI audits home-care files (consent, care plan, visit notes,
medication reconciliation) and PDPL covers remote consent and video consults. They are **two separate modules**
(user, 22 Dec), each with its own menu, blueprint and privilege.

**Home Healthcare (HHC).**
- **HHC-1 Enrolment, care plan and home visits.** Menu `homecare` (*Home Healthcare*, view / create / edit / print,
  granted by hand). Enrolment from a patient (episode number, referral source, care level, diagnosis, address /
  phone, signed consent, coordinator and doctor, Active / On hold / Discharged). One active care plan per enrolment
  with goal, frequency and an optional Service Master service. Scheduled visits (nurse / doctor / physiotherapist /
  laboratory / other) with an assigned user, status (Scheduled / In progress / Completed / Missed / Cancelled),
  check-in, a visit note with vitals scored by NEWS2, and the next visit. Printable care plan.
- **HHC-2 Home services from the EMR (22 Dec, user).** A doctor's lab or radiology order for a home-care patient
  becomes a home service request: the lab sample (not yet collected) or the portable screening order appears in a
  Home Healthcare queue, and a visit (kind Laboratory / Other) is scheduled and linked to it. Collecting at home
  marks the sample collected by that clinician; the lab then processes it as usual. Portable screening keeps the
  service order reference on the visit.
- **HHC-3 Pharmacy delivery with invoice and cash collection (22 Dec, user).** Pharmacy dispenses as today (one OP
  pharmacy invoice, insurance share applied). A *Deliver to home care* action hands the medicines to the HHC team or
  a delivery person:
  - **Record:** a delivery number, the pharmacy bill, the enrolment, the courier user or team, status *Prepared →
    Out for delivery → Delivered*, delivered time and who received it.
  - **Insurance:** the invoice already carries the insurer and patient share; the courier sees what to collect.
  - **Cash:** the courier (or team) records the collection against the invoice (Cash / Card / Transfer) with the
    normal cashier-shift rule, and the patient gets the receipt. The insurer part follows the existing claim flow.
- **HHC-4 Routing and e-Prescription.** A day route list per clinician, GPS typed at check-in (no device
  dependency), and the prescription from the visit reusing the EMR prescription engine. **Phase plan (23 Dec):
  HHC-4a / 4b / 4c below.**

**Telemedicine (TM).**
- **TM-1 Sessions.** Menu `telemedicine` (*Telemedicine*, view / create / edit / print). Booked session for a patient
  (session number, Video / Phone, time, doctor, reason, meeting link, consent recorded with who gave it), started
  only with the consent, ended with a note / recommendation / follow-up, or cancelled / no show. Printable summary.
- **TM-2 Appointment, payment and the meeting link (22 Dec, user).** How it fits what exists: appointments are
  booked by the front office (`appointments`), check-in creates the encounter and the consultation bill, and
  payments are rows on that bill (cashier shift rule). Plan:
  - **Booking:** a *Telemedicine* checkbox on the appointment (and a booking button in the Telemedicine module that
    creates the appointment + session). The doctor's existing day list shows a *Telemedicine* badge and the session.
  - **Payment gates the link:** the meeting link is released only when the consultation bill is fully paid (or the
    patient share is zero under the insurance rules); until then it is hidden and marked *awaiting payment*. The
    doctor sees the link in-app; the patient gets it on the printed appointment slip and through the notification
    outbox (there is no SMS / WhatsApp gateway – the message waits for an integration, the print always works).
  - **EMR entry:** the session is the normal EMR visit (the same encounter). The doctor documents, orders and
    prescribes in the EMR; the telemedicine page keeps the logistics, the consent and a summary print.
- **TM-3 Remote monitoring and follow-up.** Readings from home devices with alert thresholds and a follow-up
  queue, linked to the patient chart. **Phase plan (23 Dec): TM-3a / 3b / 3c below.**

**Rules.** Consent is required before care or a consultation starts; a discharged enrolment stops further visits
and closes the plan; vital signs are scored with the existing NEWS2 engine and a raised risk is shown as an alert
(never hidden); every visit / session keeps who / when.

**End-to-end flows.**
1. **Telemedicine consultation.** Front office books a telemedicine appointment (doctor, date, slot) → the doctor's
   list shows it → the patient checks in (encounter + consultation bill) → the patient pays (or the insurer covers
   and only the share is due) → the meeting link is released to the doctor in-app and queued for the patient
   (SMS / WhatsApp, also printed on the slip) → the doctor consults in the EMR (notes, orders, prescriptions) →
   the session ends and the summary prints.
2. **Home care.** Referral → enrolment with consent → care plan → scheduled visits → visit note with NEWS2 →
   discharge (or hold).
3. **Home diagnostic service.** The doctor orders a lab test or portable screening in the EMR for a home-care
   patient → the order queues in Home Healthcare → a visit is scheduled and linked → the clinician collects at home
   (the sample is marked collected) → the laboratory processes it as usual and the result reaches the EMR.
4. **Home pharmacy delivery.** The doctor prescribes in the EMR → Pharmacy dispenses (one OP pharmacy invoice, the
   insurance share applied) → *Deliver to home care* assigns the HHC team or a delivery person → the courier
   delivers and collects the patient share (cash / card) when due → the receipt prints; the insurer part follows the
   claim flow.

**Data model.**
- Built: `hc_enrolments`, `hc_care_plans`, `hc_visits`, `tm_sessions`, `tm_link_messages`; columns
  `appointments.telemedicine`, `tm_sessions.appointment_id` / `link_released_at` / `link_printed_at`.
- Planned: `hc_visits.sample_id` / `order_id` (home services), `hc_deliveries` (delivery_no, enrolment, pharmacy
  bill, courier user, status, delivered_at, received_by, note), and `tm_monitor_readings` (patient, parameter,
  value, read at, alert) for remote monitoring.

**Integration points (existing engines).**
- Appointments and front office: booking, check-in, encounter, consultation bill.
- Contracts / patient share: `contracts.share_figures` decides what the patient owes; the meeting link and the
  courier collection both use it.
- Billing / cashier: `billing.pay_bill`, the cashier-shift rule; the receipt is the existing payment print.
- EMR: `emr.chart`, the orders engine and prescriptions.
- Laboratory: `lab_samples` (Collected → Dispatched → Accepted); a home collection is a collection done by the
  HHC clinician.
- Pharmacy: `pharmacy.dispense_page` and `issue_line`.
- Notifications: there is no SMS / WhatsApp gateway – `tm_link_messages` waits as Queued for a future integration
  (or the patient portal); the printed slip always works.

**Rules and safety.**
- Consent before care or a consultation, with who / when stored.
- The meeting link is never shown to the patient before the patient share is settled; the doctor can still document the visit.
- The queued message carries only time, doctor and link (PDPL minimisation) – no diagnosis.
- A discharged enrolment can't schedule visits; open visits are cancelled on discharge.
- NEWS2 Medium / High is always visible; a closed session can't be changed; a controlled drug still needs a witness.
- Cash collection follows the cashier shift rule, the courier is recorded as the receiver, and the insurer part is
  never collected from the patient.
- One active plan per enrolment; one session per appointment (reopening finds the existing one).

**Tests.** HHC-1 workflow (consent required, plan, visit with NEWS2, discharge stops scheduling), TM-1 workflow
(consent to start, note to end, print), TM-2 (payment gates the link, the released message is queued, the slip
prints it), access (anonymous → login, no privilege → 403) and Arabic pages for both modules.

---

## TM-3 / HHC-4 – Remote monitoring follow-up and home-care routing (plan 23 Dec, Claude Code; for OpenCode to build)

**Built 23 Dec by Claude Code** (user: "Develop TM-3", then HHC-4): every numbered rule below has a test. Changes
from the text: the alert queue lives at `/telemedicine/monitoring/alerts` (the module's pages are under
`/telemedicine/monitoring`, file `hms/rpm.py`); *Complete* records the check-out when none was recorded before
(the separate *Leaving the patient* step keeps its own time and pin); the home medicines show on the visit page and
the care-plan print (there is no separate visit print). Not built: device integration (readings are typed).

**Why.** The Saudi *Governing Rules of Telehealth* (NHIC / Saudi Health Council) class remote patient monitoring (RPM)
as a telehealth activity: informed consent recorded before it (3.1.17), the patient may stop at any time without a
reason (3.1.18), every activity goes in the medical record with the clinician, date / time and what was decided
(3.3.1), and devices follow SFDA rules (3.1.5). MOH home healthcare: hospital referral naming the service, first
visit within a week, patients within about 50 km / 30 minutes of the hospital, a caregiver at home. The CBAHI
home-care standards audit the visit record, the visit bag and home medication management.

**Built already (extend, don't rebuild):** `tm_monitor_readings` + `telemedicine.add_reading` with fixed thresholds
(`MONITOR_PARAMETERS`), listed on the session; `homecare.route` (day list per clinician with address and check-in
GPS – `hc_visits.checkin_lat / lng`, `checkout_lat / lng` columns exist); `homecare.visit_prescribe` (EMR engine,
doctor-only and override reasons kept since the 22 Dec review).

**Way of working (user, 22 Dec):** OpenCode builds **one part at a time** in this order – TM-3a → TM-3b → TM-3c →
HHC-4a → HHC-4b → HHC-4c – writes one test per numbered rule, runs the module tests + the app-wide checks, writes
its `handoff.md` section and stops without committing. Claude Code reviews against this plan, fixes, runs the full
suite, commits and pushes; then the next part starts.

### TM-3a Remote-monitoring enrolment (consent, programme, thresholds)
- **What:** `tm_rpm_enrolments` (patient, ordering doctor, condition, start / end date, status Active / Paused /
  Ended, end reason, consent_by, consent_method, consent_at, `expected_every_hours` default 24, device note,
  created / updated who / when) and `tm_rpm_thresholds` (enrolment, parameter from `MONITOR_PARAMETERS`, low, high,
  critical_low, critical_high). Started from the telemedicine session or the EMR chart; thresholds default from
  `MONITOR_PARAMETERS`. Pages inside the `telemedicine` menu (no new menu).
- **Rules:**
  1. Enrolment needs the RPM consent (who gave it, method) – refused without it.
  2. One Active enrolment per patient and condition.
  3. Only a doctor (`emr_patients:consult`) enrols or changes thresholds; each change audited old → new.
  4. low < high, and critical_low ≤ low, high ≤ critical_high when given – refused otherwise.
  5. *Ended* needs a reason; *Patient withdrew* is allowed at any time; Ended / Paused accept no readings.

### TM-3b Readings against the patient's thresholds and the alert queue
- **What:** readings (existing `add_reading` and a form on the enrolment page) are judged against the enrolment's
  thresholds; `tm_rpm_alerts` (reading, enrolment, level Warning / Critical, latest value, count, status Open →
  Acknowledged → Closed, action, note, acknowledged / closed who / when, outcome). Page *Monitoring alerts*
  (`/telemedicine/alerts`): Open first, Critical first, oldest first, minutes waiting, filter by doctor.
- **Rules:**
  1. Outside low / high → Warning; outside critical → Critical; inside → no alert.
  2. A reading for an Ended or Paused enrolment is refused.
  3. Another out-of-range reading of the same parameter while its alert is Open updates that alert (latest value,
     count, level raised to Critical if needed) – no second alert.
  4. Acknowledge needs the action (Called patient / Advised / Medication changed / Booked visit / Sent to ER / Other
     with a note); Close needs the outcome.
  5. Overdue: Critical not acknowledged within 60 minutes, Warning within 24 hours (constants, shown red); a header
     badge for the doctor's own overdue alerts (like `critical_alerts`).
  6. Every alert action calls `audit()`.

### TM-3c Follow-up and the chart link
- **What:** acknowledging with *Booked visit* books a telemedicine appointment through the existing booking path
  (no payment at booking; payment still gates the meeting link) and links it on the alert; *Sent to ER* records the
  advice only. EMR chart panel *Remote monitoring* (Jinja helper, one query per request): active enrolment, last
  reading per parameter, open alerts. Trend print per enrolment (readings + alerts, bilingual header, audited).
- **Rules:**
  1. The follow-up appointment is with the enrolment's doctor unless another is chosen.
  2. The chart panel shows only for patients with an enrolment, and an open Critical alert is always visible on it.
  3. An Active enrolment with no reading for `expected_every_hours` is listed under *No readings* on the alerts page.
- **Out of scope:** device integration (Bluetooth / vendor APIs) – readings are typed in.

### HHC-4a Route planning
- **What:** `homecare.route` becomes a planner: per clinician and day, visits in `hc_visits.route_order` with *Move
  up / Move down*, and a printable route sheet (patient, National Address, phone, kind, planned time, notes;
  bilingual header, audited). `hc_enrolments.zone` (dropdown list `hc_zone`) and `distance_km` (typed).
- **Rules:**
  1. Only Scheduled / In progress visits are on the route; Missed / Cancelled are listed under it.
  2. Reordering needs `homecare:edit` and moves only within that clinician's day.
  3. A clinician can't have two visits at the same planned time – refused at scheduling.
  4. `distance_km` > 50 (MOH coverage radius) needs a reason on the enrolment.

### HHC-4b Check-out, duration and the visit bag
- **What:** check-out time + typed GPS with the visit duration shown; visit-bag checklist per visit kind (master
  `hc_bag_items`: item, kind, active, seeded; ticks in `hc_visit_bag`: visit, item, OK / Missing, note) at check-in;
  *Missed* needs a reason (Patient not home / Refused / Hospitalised / Staff unavailable / Other).
- **Rules:**
  1. Check-out only after check-in; *Completed* needs a check-out.
  2. GPS validated (lat −90…90, lng −180…180), never required.
  3. A *Missing* bag item needs a note; the visit still goes ahead (warning shown on the visit).
  4. *Missed* without a reason is refused.

### HHC-4c Home medication reconciliation
- **What:** `hc_med_reconciliation` (visit, medicine text / generic, dose, frequency, source, action Continue / Stop
  / Change / New, `medication_id`, by / at; `hc_visits.no_home_meds`, `meds_reviewed_by / at`). The nurse lists the
  home medicines; the doctor decides each line and prescribes from the visit (existing `visit_prescribe`); the visit
  print shows the reconciled list and new prescriptions.
- **Rules:**
  1. Nurses (`homecare:edit`) record lines; only a doctor (`emr_patients:consult`) sets Stop / Change / New and marks
     the reconciliation reviewed.
  2. A *New* or *Change* line needs its prescription from the visit (`medication_id`) before *Reviewed*.
  3. Allergy / interaction override reasons from `visit_prescribe` are stored (a test proves it).
  4. The first visit of an enrolment can't be *Completed* without a reconciliation or *No home medicines* ticked.

**Every part also needs:** Arabic for each new text (`flask --app hms i18n-missing` prints 0), routes in `API.md`,
tables in `schema.sql` + `DATABASE.md` (new columns via `EXTRA_COLUMNS`), `merge.MOVE` for every `patient_id`
column, `audit()` on writes, CSRF on forms, no inline JS, local times, tests that compute their own dates, and a
dated `handoff.md` section listing files changed, tests run and anything left open.

## BIT – Biomedical, IT & Asset Management: plan (23 Dec 2026, Claude Code; for OpenCode to build)

**Built 23 Dec** – OpenCode drafted all seven parts at once without tests; Claude Code reviewed and rebuilt BIT-2 … BIT-7
(user: "Fix BIT-1 to BIT-7, then run the full suite, commit & push"). Every numbered rule has a test. Changes from the
text: menus `helpdesk_biomed` / `helpdesk_it` (one per team) in a *Service Desk* module and `asset_recalls` (recalls,
condemnation, disposal, depreciation); the incident category is the existing *Equipment / device*; a corrective work
order linked to a patient-safety ticket can't pass until the Quality incident is closed (quarantine); the gain / loss on
disposal posts to a new account 5700; PM compliance counts planned work orders due in the period that passed on time.
Not built: SLA editing page (seeded `helpdesk_sla` rows), scanning a tag with a camera (the asset is picked from a list).

User (23 Dec): "Biomedical, IT & Asset Management – for IT also equipment details, AMC details, asset management,
software licence register, and other users can create tickets to Biomedical and IT for issues. Check how other
systems are handling it based on the Saudi market and plan them for OpenCode."

**Why / Saudi requirements (checked online 23 Dec):**
- **CBAHI FMS.25 / FMS.26** (hospital standards): qualified biomedical staff; a written medical-equipment plan with a
  *comprehensive inventory with locations* (25.2.1), *preventive maintenance per the manufacturer* (25.2.2) stating
  for each device the frequency, method, acceptance criteria and action on failure (25.2.3), failure investigation and
  follow-up (25.2.4), electrical safety testing, maintenance / repair history used for replacement decisions (25.6,
  25.10), an implemented *recall system* (25.8), a back-up for each critical device (25.9), *inspection of every new
  device before commissioning, demo units included* (26.1) and *tags* showing PM test / due date, inventory number,
  removal from service and electrical safety check (26.2); user training on new equipment.
- **SFDA MDS-REQ 11** (post-market surveillance): the facility reports device incidents / complaints to the National
  Center for Medical Devices Reporting (NCMDR / Saudi Vigilance), replies to the weekly safety-alert report whether
  or not it holds affected devices, and acts on field safety corrective actions (FSCA / FSN). Devices carry an SFDA
  marketing authorisation (MDMA) and UDI.
- **NCA ECC-2:2024 control 2-1 (Asset management):** an accurate, current inventory of information and technology
  assets with owner, location and classification; assets classified, labelled and handled per regulation (2-1-5);
  acceptable-use policy. Storage media wiped before disposal. Software must be licensed.
- **Market practice** (Saudi MOH cluster CMMS such as iAssets, Oracle / SAP EAM, ServiceNow ITSM): one asset register
  for medical, IT and facility assets; contracts (warranty / AMC / CMC) linked to assets; PM work orders generated from
  plans; a service desk where any staff member raises a ticket against an asset; SLA timers; KPIs PM compliance %,
  downtime / uptime %, MTTR / MTBF, cost of ownership.

**Built already – reuse, don't rebuild:** `vendors` (Purchase), `supplier_invoices` (Payables), `departments`,
stores and `inventory.issue_fefo` (spare parts), `incidents` (Quality – patient-safety events), `gl_post` sweep with
accounts 1500 / 1590 / 5400 (depreciation), `barcode.code128_svg` (tags), `uploads.check` / `uploads.send`
(certificates), `drugs.parse_barcode` (UDI), the ambulance maintenance pattern (`amb_maint_plans` /
`amb_work_orders`: plans by interval → due → work order that takes the asset out of service). Ambulance vehicles stay
in the ambulance module (not duplicated).

**Module:** *Biomedical, IT & Assets* (new `MODULES` entry), files `hms/assets.py` (register, contracts, PM, recalls,
disposal – split into `assets_pm.py` if it grows past ~1,500 lines), `hms/helpdesk.py` (tickets), `hms/sw_licences.py`
(software licences); templates `templates/assets/`, `templates/helpdesk/`. Menus (granted by hand): `assets` view /
create / edit / approve / print, `asset_contracts` view / create / edit / approve, `asset_pm` view / create / edit
(biomedical and IT engineers), `helpdesk_biomed` view / edit, `helpdesk_it` view / edit, `sw_licences` view / create /
edit / approve, `asset_reports` view / print. `helpdesk.new` / `helpdesk.mine` are **SIGNED_IN_ENDPOINTS** and
`helpdesk.ticket` is **SELF_CHECKED** (own ticket, or the team's view privilege) so every staff member can raise and
follow a ticket.

**Way of working (same as TM-3):** OpenCode builds **one part at a time** in the order BIT-1 → BIT-7, one test per
numbered rule (not only the happy path), runs the module tests + the app-wide checks with temp files on D:, updates
`API.md` / `DATABASE.md` / Arabic, writes its `handoff.md` section and stops without committing. Claude Code reviews,
fixes, runs the full suite, commits and pushes; then the next part starts.

### BIT-1 Asset register, acceptance and tags
1. `assets` (AST…): `asset_class` Medical equipment / IT hardware / Facility / Furniture & fittings; asset tag
   unique; name; manufacturer, model, serial (unique per manufacturer + model when given), department, location
   text, custodian user; purchase date, cost, supplier (`vendors`), optional PO / GRN / supplier-invoice link;
   warranty end; `status` In store / Awaiting acceptance / In service / Out of service / Under repair / Condemned /
   Disposed (CHECK list); `capitalised` flag + useful-life years (depreciation in BIT-6).
2. Medical equipment extra fields: SFDA MDMA number, UDI / GTIN (parsed with `drugs.parse_barcode`), device type,
   `risk_level` High / Medium / Low – **computed** from three scores (function: therapeutic / life support 1–5,
   physical risk 1–5, maintenance needs 1–3; ≥ 9 High, 6–8 Medium, else Low – shown with the arithmetic),
   `life_support` flag, `backup_asset_id` (FMS.25.9: a life-support device without a back-up shows on a warning list).
3. IT hardware extra fields: kind (Desktop / Laptop / Server / Network / Printer / Mobile / Medical-IT interface /
   Other), hostname (unique when given), IP, MAC (format checked), OS + version, assigned user, `data_class`
   (Public / Restricted / Secret / Top Secret – NCA / NDMO) and `holds_patient_data` flag; a Restricted+ or
   patient-data asset needs an assigned custodian (ECC 2-1-5).
4. **Acceptance before service (FMS.26.1):** a new asset starts *Awaiting acceptance*; `assets.accept` records the
   inspection (checklist ticks, electrical safety Pass / Fail / N/A – required Pass for Medical equipment, user
   training done, by, date); only a passed acceptance moves it to *In service*; a failed one keeps it out with a note.
   Demo / loan units use the same flow with `ownership` Owned / Demo / Loan / Leased and a return date.
5. Moves between departments (`asset_moves`: from, to, by, at, reason) – the register keeps the current department.
6. Tag print (Code 128 tag, inventory number, PM due date, electrical-safety date; *OUT OF SERVICE* when not in
   service) – `print` action, audited.
7. Lists: by class / department / status, warranty expiring in 60 days, life-support devices without back-up; CSV via
   `security.csv_writer`.

### BIT-2 Warranty, AMC and service contracts
1. `asset_contracts` (CTR…): vendor, `kind` Warranty / AMC / CMC (comprehensive – parts included) / Lease /
   Software support; start / end (end > start), annual cost, payment terms, coverage text, PM visits per year,
   response time hours, resolution time hours, uptime % committed; status Draft → Active (approved by a user other
   than the creator) → Expired (computed from the end date, not stored) / Terminated (reason).
2. `asset_contract_items`: which assets are covered (an asset can have one active contract of each kind; overlapping
   periods of the same kind refused).
3. The asset page shows its cover today (warranty / AMC / CMC / none). A ticket or PM on a covered asset defaults the
   vendor and shows the SLA hours.
4. Renewal alerts: contracts ending within 90 / 60 / 30 days on the contracts list and dashboard; an expired contract
   on a life-support device is flagged red.
5. Vendor service visits (`asset_vendor_visits`: date, engineer, report upload via `uploads.check`, linked work
   order) count against PM visits per year (shown as done / committed).

### BIT-3 Preventive maintenance, calibration and electrical safety
1. `asset_pm_plans`: per asset (with *copy to all assets of this model*), `kind` Preventive maintenance /
   Calibration / Electrical safety / IT patching / IT backup check; interval days; checklist lines with **acceptance
   criteria** (FMS.25.2.3); method text; last done.
2. Due detection (computed, never stored): due date = last done + interval; *Due* within 14 days, *Overdue* after.
   High-risk overdue first on the dashboard.
3. Work order `asset_work_orders` (WO…, kind Preventive / Calibration / Safety / Corrective / Recall): generated from a
   due plan (one open per plan), assigned engineer, each checklist line Pass / Fail / N/A with the reading; **any Fail
   → result Fail, the asset becomes Out of service and a Corrective work order opens** (action on failure,
   FMS.25.2.3); Pass updates the plan's last done and the tag dates.
4. Calibration needs the test equipment used: another asset flagged `test_equipment` with its own calibration not
   overdue – refused otherwise; certificate upload.
5. Spare parts issued from the Biomedical / IT sub-store (`inv_stores.is_biomed`, `is_it` – EXTRA_COLUMNS) through
   `inventory.issue_fefo` (kind `Asset repair`, ref = WO number); part cost + labour hours × rate + vendor cost =
   work-order cost.
6. PM compliance % (done on time ÷ due in the period) per class / department, High risk separately.

### BIT-4 Service desk: tickets to Biomedical and IT
1. Any signed-in user: `helpdesk.new` – team Biomedical / IT, asset (scan tag or pick from their department) or *no
   asset* (IT: software, account, network, access), category list per team (`helpdesk_category_biomed`,
   `helpdesk_category_it` dropdown lists), description, location, contact phone (digits check), optional attachment
   (`uploads.check`).
2. `priority` Critical / High / Medium / Low with SLA response / resolution hours (setup table, starter 0.5 h / 4 h,
   2 h / 8 h, 8 h / 24 h, 24 h / 72 h); Critical is forced for a life-support device reported *not working*.
3. **Patient-safety flag:** "a patient was harmed or could have been" → opens a Quality incident (category
   *Medical equipment*, added to `incident_category`) linked to the ticket, puts the asset Out of service (quarantine –
   not repaired before the investigation releases it) and asks for the SFDA NCMDR report reference before closure.
4. Flow New → Assigned (engineer) → In progress → On hold (Vendor / Parts / User – reason) → Resolved (resolution,
   root-cause list) → Closed (requester confirms, or automatically 3 days after Resolved, computed on page load like
   the CSSD stale reservations) / Cancelled (requester, before In progress). Reopen within 7 days of Resolved.
5. Ticket ↔ work order: a Biomedical ticket on an asset opens a Corrective work order (BIT-3); downtime = asset
   Out of service → back In service.
6. SLA computed (response = first Assigned; resolution = Resolved; *On hold – Vendor / Parts* pauses the clock);
   breached tickets highlighted; covered assets show the contract's SLA too.
7. "My tickets" in the user menu; a header badge for each team's unassigned Critical / High tickets (one query per
   request, like `rpm_header`). The requester sees updates and comments (`helpdesk_comments`, internal notes hidden).
8. `helpdesk_tickets.patient_id` optional (device in use on a patient) → `merge.MOVE`.

### BIT-5 Software licence register (IT)
1. `sw_licences` (LIC…): product, publisher, version, `licence_type` Per user / Per device / Concurrent / Site /
   Subscription / Open source; seats (not for Site / Open source); start / expiry; cost; linked contract (BIT-2
   *Software support*); owner; approved-software flag (NCA acceptable use).
2. **Never store licence keys or passwords in clear:** only a reference (where the key is kept) and the last 4
   characters; a value that looks like a full key (≥ 16 characters of letters / digits / dashes) is refused with a
   message (test).
3. `sw_licence_assignments`: to a user (Per user) or an IT asset (Per device); **assignments ≤ seats**, above it
   refused unless an `approve` holder records a true-up reason; ending an assignment frees the seat; a disposed asset
   or a deactivated user is listed as *seat to release* for IT to confirm.
4. Expiry alerts 90 / 60 / 30 days; usage % per licence; unassigned seats list.

### BIT-6 Recalls, condemnation, disposal and depreciation
1. `asset_recalls` (RCL…): SFDA safety alert / FSCA reference, date, manufacturer, model(s), serial range or list,
   hazard, action required; **matching assets found automatically** (manufacturer + model, serial in range) with an
   action per asset (Inspected / Updated / Removed / Not affected – note); the weekly NCMDR reply is recorded as
   *Reviewed – affected / not affected* with the date; closed only when every matched asset has an action.
2. Condemnation request (reason list: beyond economic repair – repair cost > 50 % of replacement –, obsolete, unsafe,
   lost / stolen) → committee approval by an `approve` holder who is not the requester → *Condemned*; repair history
   and age shown to support the decision (FMS.25.10).
3. Disposal (method Sold / Scrapped / Returned to vendor / Donated / Recycled, value, date); **IT assets – and medical
   devices – flagged `holds_patient_data` need a data-wipe record (method, by, date, certificate upload) before
   Disposed** (NCA).
4. Depreciation: straight line monthly for `capitalised` assets ((cost − residual) ÷ months of useful life); posted by
   the existing `gl_post` sweep as a new source `asset_depreciation` (5400 Dr / 1590 Cr, cost centre from the
   department); disposal posts the removal of cost and accumulated depreciation with gain / loss (new rule rows in
   `gl_posting_rules`). No direct journal writes.

### BIT-7 Dashboard and reports
1. Dashboard: assets by status / class, PM due / overdue (High risk first), open tickets by team / priority / SLA
   breach, contracts and licences expiring, recalls open, life-support devices without back-up.
2. Reports for a date range: PM compliance %, uptime % per asset / department (time in service ÷ period), MTTR, MTBF
   (time between corrective work orders), ticket volume and SLA %, cost of ownership per asset (purchase + contract +
   parts + labour + vendor), replacement candidates (age ≥ useful life, repairs > 50 % of cost, ≥ 3 failures in 12
   months).
3. CSV (formula-safe, audited) and print under `asset_reports:print`.

**Not in scope** (outside agreements / hardware): automatic network discovery of IT assets, RFID / RTLS tracking,
live SFDA NCMDR / Saudi Vigilance submission (references recorded only), dedicated label printers (browser print).

## FO – Front office gaps: plan (23 Dec 2026, Claude Code; for OpenCode to build)

User (23 Dec): "Front office: doctor schedules by weekday, with leave blocking bookings; waitlist; family linking; VIP
access control; referral appointments; no-show rules."

**Why / Saudi practice (checked online 23 Dec):**
- **MOH Mawid** (central appointment system, now inside Sehhaty): bookings in slots released in a rolling window; a
  confirmed appointment not cancelled at least **4 hours** before is a **no-show**; **2 no-shows within 60 days → a 30-day
  booking block** (emergency care unaffected); a centre supervisor can lift the block with a reason; a cancellation by
  the centre (doctor on leave) never counts as a no-show and is re-booked. Referral appointments are booked against the
  referral.
- **CBAHI patient rights / information management and PDPL:** care by medical need (VIP status never changes clinical
  priority), confidentiality of the record, access only for those caring for the patient, access logged.
- **Market practice** (Cerner / Epic / local HIS): session templates per weekday and clinic, exceptions (leave, holidays)
  that block slots and list affected bookings, a waitlist offered when a slot frees, family / guarantor links,
  restricted (VIP / confidential) records with "break-the-glass" and an access report.

**Built already – extend, don't rebuild:** `appointments.py` (`free_slots(doctor_id, day, ignore_appt_id)` from
`doctors.work_start` / `work_end` / `slot_minutes`, unique slot index `uq_appt_slot`, statuses Scheduled / Checked-in /
Completed / Cancelled / No-show, unregistered bookings, telemedicine flag), HR leave (`hr_leaves` Pending / Approved,
`users.doctor_id` links a login to a doctor), `patients.vip` checkbox (`fields.py`), next-of-kin / insurance-holder
fields with the `relation` list, `security.VIEW_LOG` (view audit), `audit()`, Arabic rules, `merge.MOVE`.

**Way of working (same as TM-3 / BIT):** OpenCode builds **one part at a time** in the order FO-1 → FO-6, writes **one
test per numbered rule** (refusals too, not only the happy path), **runs the module tests + the app-wide checks before
handing over**, updates `API.md` / `DATABASE.md` / Arabic, writes its `handoff.md` section and stops without
committing. Claude Code reviews, fixes, runs the full suite, commits and pushes; then the next part starts.

### FO-1 Doctor schedules by weekday and clinic sessions
1. `doctor_sessions`: doctor, weekday (Sun … Sat), start, end, slot minutes, clinic (optional), session kind
   (Clinic / Telemedicine / Procedure), valid from / to, active; several sessions a day allowed but **no overlap for the
   same doctor and weekday** (refused); start < end; slot minutes from `doctors.SLOT_CHOICES`.
2. `free_slots` uses the sessions of that weekday when the doctor has any (valid on the day); otherwise the old
   `work_start` / `work_end` window (no change for doctors without sessions). Each slot knows its session (kind / clinic).
3. A booking must fall on a free slot of a session (server check in `_save` / reschedule – today only the picker shows
   free slots); a telemedicine booking only in a Telemedicine session when the doctor has sessions.
4. Doctor form: a weekly grid of sessions (add / end-date / stop); the schedule page prints the doctor's week.

### FO-2 Leave and closures block bookings
1. `schedule_blocks`: doctor (or all doctors = hospital closure / public holiday), from date-time, to date-time, reason
   list (Leave / Conference / Emergency / Public holiday / Other), source (Manual / HR leave), created by.
2. An **approved HR leave** of the doctor's login (`users.doctor_id`) blocks those days automatically – computed from
   `hr_leaves` (status Approved), not copied, so a cancelled leave frees the days again; Pending leave only warns.
3. `free_slots` drops blocked slots; booking or rescheduling into a block is refused (server side).
4. Adding a block (or approving a leave) over existing Scheduled bookings lists them on an **affected bookings** page:
   each is rescheduled or cancelled with reason *Doctor unavailable*; such cancellations are `cancel_source = 'Hospital'`
   and never count as a no-show (FO-6). Affected waitlist entries (FO-3) are offered first.
5. Audit every block; the doctor's week print shows blocks.

### FO-3 Waitlist
1. `appointment_waitlist`: patient (or guest name / phone like unregistered bookings), doctor or specialty / clinic,
   earliest / latest date, preferred time of day (Any / Morning / Afternoon / Evening), priority (Routine / Urgent with
   a reason), reason for visit, status Waiting / Offered / Booked / Expired / Removed, created by / at.
2. One Waiting entry per patient and doctor (or clinic); a latest date in the past is refused; entries past their
   latest date become *Expired* (computed when the list loads).
3. When a booking is cancelled, rescheduled away or a no-show is recorded **before the slot time**, the matching
   waitlist entries (doctor or clinic, date within range, time preference) are listed on the freed-slot notice – Urgent
   first, then oldest; the clerk offers the slot (status Offered, offered slot + time stamped).
4. *Book from waitlist* uses the normal booking engine (slot still free, FO-1 / FO-2 checks) and sets Booked with the
   appointment id; an Offered entry not booked within `waitlist_hold_minutes` (setting, default 30) returns to Waiting.
5. Waitlist page per doctor / clinic with counts on the appointments list.

### FO-4 Family linking
1. `patient_family_links`: patient, related patient, relation (from the `relation` list), guarantor flag, created by /
   at; a link is stored once per pair and shown from both sides with the reverse relation (`RELATION_REVERSE`: Father ↔
   Son / Daughter by the other patient's gender, Spouse ↔ Spouse …); no self-link, no duplicate pair.
2. The patient page shows the family with MRN, age and an *Open* link (only what the viewer may see – FO-5 applies to
   restricted relatives: name and MRN only).
3. *Register a family member* pre-fills address, phone, nationality and insurance holder from the linked patient
   (fields stay editable) and creates the link.
4. Insurance dependants: when the relation is a dependant and the insurance holder is the linked patient, the holder's
   policy can be copied (same rule as the newborn dependant policy).
5. Links move with `merge.MOVE` (both columns); a merge never leaves a self-link.

### FO-5 VIP / restricted records and access control
1. `patients.restricted` levels: None / VIP / Confidential (e.g. staff member, public figure, sensitive case) – set by
   the new action `patients:restrict` with a reason (audited old → new). The old `vip` checkbox maps to VIP at upgrade.
2. A restricted record shows its name and MRN in lists and searches but **opening the chart / registration / EMR needs
   a relationship**: the user is the patient's treating doctor or nurse (open visit / admission, assigned nurse) or holds
   `patients:restrict`; anyone else must **break the glass** – a reason from a list + free text – which is logged
   (`patient_access_breaks`: user, patient, reason, at) and alerts the privacy officer list.
3. Every view of a restricted record is in the view audit (`security.VIEW_LOG`); a *Restricted access report*
   (`privacy` menu) lists views and break-the-glass events by patient / user / date.
4. VIP never changes clinical order (triage, queue, lab priority) – test that the ER board / token order are unchanged;
   the VIP flag only shows a discreet badge to front office (service-recovery hint).
5. Restricted patients' names are masked on public screens (token display) and on printed lists leaving the department.

### FO-6 Referral appointments and no-show rules
1. Referral booking: `appointments.referral_id` → `appointment_referrals` (internal from a doctor's EMR referral /
   consultation request, or external with referring facility, doctor, letter upload via `uploads.check`, referral
   number, valid until); booking against a referral requires it valid and unused (one booking per referral, unless it
   allows a series); the letter shows to the doctor on the chart for that visit.
2. No-show is recorded only **after** the slot time (refused before); cancelling within `cancel_cutoff_hours` (setting,
   default 4 – Mawid) is marked *Late cancellation*; hospital-side cancellations never count.
3. **Rule:** `no_show_limit` (default 2) no-shows or late cancellations in `no_show_window_days` (default 60) → the
   patient is **blocked from booking** for `no_show_block_days` (default 30) from the last one – computed, not stored;
   booking is refused with the date the block ends; walk-in / ER visits are never blocked.
4. A supervisor (new action `appointments:override`) lifts the block with a reason (`no_show_overrides`, audited); the
   lift covers the current block only.
5. No-show report: by doctor / clinic / period, rate = no-shows ÷ booked, blocked patients list, CSV (formula-safe,
   audited); the patient page shows the count in the window and the block end date.

**Not in scope** (outside agreements): SMS / WhatsApp reminders and confirmations (need a gateway; the reminder list is
ready for it), Mawid / Sehhaty integration, online self-booking (patient portal).

**Built 23 Dec (Claude Code, at the user's request instead of OpenCode):** `hms/frontdesk.py`, all six parts, one test
per part covering its numbered rules (`test_fo1_*` … `test_fo6_*`) plus Arabic. Deviations: FO-4 rule 2 masks a
restricted relative as initials (not name) on the family list; FO-5 rule 5 – the token screen already shows no patient
names, so nothing to mask there; printed lists leaving a department are not masked yet (open item). FO-3 "offered when a
slot frees" is a notice to the clerk (who offers the slot), not an automatic SMS (no gateway).

## I3 / RAD / ONC2 / PB / HH / AC / P-7…P-9 – clinical and governance gaps (23 Dec 2026, user; built by Claude Code)

**I3 ICU** (`icu_bundles.py`, blueprint `icub` on menu `icu`): 1 a bundle is due per day only with its device (VAP – ETT /
tracheostomy, CLABSI – central line, CAUTI – urinary catheter); 2 every element answered Yes / No / N/A, a No needs the
corrective action; 3 compliance is all-or-none; 4 "device still needed" answered No flashes "remove it"; 5 sedation hold
only on ventilator days – not eligible needs the exclusion, eligible needs RASS before / after and the outcome, Failed
needs the failure signs (restart at half dose), Passed needs the SBT; 6 monitor feed `POST /icu/bundles/feed` with an
`X-Device-Key` from `ICU_DEVICE_KEYS` / `HMS_ICU_DEVICE_KEYS` (≥ 24 characters), MRN of an active episode, reading within
24 h, values in range – stored Pending, a nurse accepts it into the flowsheet (not if a later entry exists) or rejects
it with a reason; 7 compliance page: %, device-days, confirmed HAI per 1000 device-days.
**RAD-1 … RAD-4** (`rad_safety.py`, blueprint `radx` on `rad_worklist` / `rad_authorise`): bookings per machine – no
overlap, not in downtime, not in the past; screening before `start` (ACR / SFDA radiation protection): pregnancy for
women 12–50 on ionising modalities, contrast needs eGFR, pregnancy possible / previous contrast reaction / eGFR < 30 need
a radiologist's approval by someone other than the screener, an implant not confirmed MR conditional blocks MRI;
CT / fluoroscopy / nuclear medicine need the dose before `complete`, above the service's DRL needs a justification;
Critical / Urgent finding (ACR actionable levels) can't be authorised before the call (who, how, read-back), then a
Notified `critical_alerts` row for the doctor to acknowledge.
**ONC2** (`onc_ext.py`, blueprint `oncx` on `oncology`): RT course Referred → consent → simulation → plan → approval
(`oncology:verify`, not the planner) → physics check (a third person) → fractions (`administer`; second therapist,
imaging on the first, one a day unless twice-daily, never above the prescribed total) → Completed / Stopped (reason);
gaps > 2 working days (Fri / Sat weekend) flagged. Tumour board: case recommendations only at a held meeting with ≥ 3
disciplines and a chair; copied to `onc_episodes.mdt_decision`. Follow-up every 3 months to 2 years, 6 months to 5,
then yearly; death closes the episode; Kaplan–Meier OS at 1 / 3 / 5 years.
**PB** (`governance.py`, menu `privacy_breaches`, report link for every user): PDPL Implementing Regulations art. 24 –
risk = likelihood × severity (health data never Low severity); Medium / High are notifiable to SDAIA within 72 h of
discovery with all required contents and the reference (late needs the reason) and to the people affected (same harm
test, Law art. 20(2));
close needs containment, root cause, actions and the notifications due.
**HH / AC** (menus `hh_audits`, `accreditation`): WHO 5 Moments sessions (5–60 min), compliance by area / profession /
moment against `gov_settings.hh_target_pct`; accreditation standards imported from the hospital's own CBAHI list (CSV –
the standards text is licensed, not shipped), Met needs evidence, gaps need owner + due date, ESR not met flagged,
score = (met + ½ partial) ÷ applicable.
**Report builder** dataset *claims* (NPHIES denial analytics: denial rate, disallowed %). **FO-5 rule 5**: Jinja
`list_name(name, mrn, encounter_no)` masks restricted patients on the kitchen sheet, tray cards, home-care route sheet
and daily census print.
**P-7 … P-9** (`portal_extras.py`, blueprints `portalx` /portal/more – public, `portal_required` – and `prodoc`
/emr/pro): verified discharge summaries; one satisfaction survey per closed visit within 30 days (NPS, low scores to
`patient_experience`); PROs PHQ-9 / GAD-7 / pain sent by the doctor (consult), PHQ-9 item 9 > 0 → alert the doctor
acknowledges with the action, the patient sees the 937 / emergency message.

## HK – Housekeeping, laundry & facilities (23 Dec 2026, user; built by Claude Code)

Saudi basis: GCC Unified Law of Healthcare Waste Management (Royal Decree M/53) and its regulation – segregation at
source (yellow infectious, red human tissue …), sealed and labelled in the producing area, temporary storage ≤ 24 h,
transport by a carrier licensed by MWAN with a transport document signed by producer and transporter; CBAHI FMS / IPC
(environmental cleaning by risk, utility management, emergency power); NFPA 110 (monthly generator test ≥ 30 min,
≥ 30 % load, transfer ≤ 10 s); thermal linen disinfection 65 °C ≥ 10 min or 71 °C ≥ 3 min (HTM 01-04).

- **HK-1 cleaning schedules:** (1) areas with risk High / Moderate / Low and cleans a day (seeded from stations,
  theatres, clinics, ER, lobby); (2) the day's rounds are made when the board loads; (3) a High-risk round needs every
  checklist item; (4) inspection by someone other than the cleaner, score below `fac_settings.inspection_pass_pct`
  (85) = Fail → a re-clean round; (5) a missed round needs the reason; past pending rounds show Missed.
- **HK-2 linen:** (1) items and par levels per area; (2) purchases into the laundry, issues / condemnations limited to the
  clean stock (condemn needs the reason); (3) soiled linen received per area (infectious batch flagged; more than the area
  holds needs "count checked"); (4) processing needs thermal disinfection and clean + rejected = received (rejections
  explained); (5) areas below par listed.
- **HK-3 waste:** (1) bags by category / colour with kg; hazardous sealed and labelled; (2) hazardous bags on site past
  `waste_storage_hours` (24) flagged; (3) manifest only to a transporter with a valid MWAN licence, hazardous bags only,
  vehicle + driver, transporter signed; (4) closed with the treatment certificate (upload) and treated kg – a gap above
  `weight_tolerance_pct` (5) needs a note; printable transport document.
- **HK-4 facilities:** (1) monitoring points on Facility-class assets (system, parameter, limits, frequency), due by
  frequency; (2) an out-of-range reading opens a corrective work order through `assets_pm.create_wo` (one open at a
  time); (3) generator load tests Pass only within the NFPA 110 limits, a failure opens a work order, due monthly;
  (4) Facilities team on the service desk (`helpdesk_facilities`, ticket on an asset → work order); facility PM uses
  the BIT-3 PM plans; (5) dashboard.
- **Built 23 Dec:** `hms/facilities.py` (blueprint `fac` /facilities), tests `test_hk1_*` … `test_hk4_*`, Arabic. Not
  built: pest control, laundry costing, building-management-system feeds.

## R – Report builder and MOH statistical return (23 Dec 2026, user; built by Claude Code)

- **R-1 report builder:** (1) fixed catalogue of datasets (visits, admissions, bills, ordered services, appointments,
  prescriptions) – SQL only from catalogue expressions, every value a parameter; (2) group-by (≤ 3) + measures, or listed
  columns; filters; period ≤ 10 years; sort; ≤ 5000 rows; (3) each dataset needs its source menu's view; MRN / name /
  phone need `bi_builder:confidential`; (4) saved reports private or shared, only the owner changes them; (5) CSV
  (`bi_builder:export`, formula-safe, audited) and print (audited).
- **R-2 MOH monthly statistical return:** (1) figures per the MOH Statistical Yearbook definitions – beds, bed-days
  available, inpatient days, admissions, discharges incl. deaths, deaths < / ≥ 48 h, ALOS, occupancy, turnover, gross
  death rate (deaths ÷ discharges), net death rate (deaths ≥ 48 h ÷ (discharges − deaths < 48 h)), readmissions,
  OP new / follow-up, ER and ER admitted, operations, deliveries, caesarean rate, live births, stillbirths, LBW,
  laboratory / radiology tests – each with how it is counted; (2) Draft recomputed on demand, only for a started month;
  (3) approved after the month ends by someone other than the preparer – figures frozen; (4) submission reference
  recorded; CSV / print audited.
- **Built 23 Dec:** `hms/bi_builder.py` (blueprint `bi` /reports/bi), tests `test_r1_*`, `test_r2_*`. Not built: NPHIES
  denial analytics, direct upload to an MOH system (none published).

## P – Patient portal & mobile (23 Dec 2026, user; built by Claude Code)

Market practice (hospital portals beside Sehhaty): own-patient portal, national sign-in by Nafath, mada / Apple Pay /
STC Pay; results released with a delay and sensitive results after the doctor; PDPL consent and audit; parents manage
children's records. Nafath and the payment gateway need agreements – built so they can be switched on later.
- **P-1 accounts:** (1) the front desk issues a one-time code (8 characters, hashed, 72 h) only after checking the ID in
  person, shown once on the page; (2) activation = MRN + date of birth + code + password rules + privacy notice;
  (3) 5 failed sign-ins lock 15 minutes; idle 15 minutes signs out; (4) its own session – never a staff sign-in;
  (5) staff lock / close accounts with a reason. `portal_settings.identity_mode` reserved for Nafath.
- **P-2 appointments:** booking through `frontdesk.booking_problems` (sessions, blocks, no-show block, telemedicine
  sessions) and the doctor's licence; cancel own future bookings (late cancellation inside the cut-off).
- **P-3 results:** authorised results after `result_delay_hours` (24); sub-categories in `hold_subcategories`
  (Histopathology, Cytology) never shown – the doctor discusses them.
- **P-4 medicines:** current medicines. **P-5 bills:** due amounts; a self-pay balance creates a Pending payment link
  for the cashier (one per bill); insurance / company bills paid at the hospital.
- **P-6 profile / proxy / mobile:** password change, read-only demographics; act for own children under 18 linked on
  the family record (ends at 18, not for restricted records); installable web app manifest, no offline cache of health
  data; bilingual; every view audited.
- **Built 23 Dec:** `hms/portal.py` (blueprints `portal` /portal, `portaladmin` /front-office/portal), tests `test_p1_*`,
  `test_p2_*`, `test_p3_p4_p5_*`, `test_p6_*`. Not built: Nafath, gateway capture, SMS, PROs / surveys, discharge
  summaries in the portal, native apps.

## NPHIES-first and compliance upgrades for HHC / TM (22 Dec 2026, user)

**Why.** Insured revenue in KSA runs through NPHIES (directly or through an intermediary such as Waseel), invoices must
follow ZATCA Phase 2, identity and consent are legally significant (Nafath, PDPL), and patient money moves by mada /
Apple Pay / STC Pay. This block records the user's requirements against what the HIS already has, and the build order.

**Checked against the code (22 Dec 2026).**

| Requirement | Status |
|---|---|
| NPHIES eligibility engine (messages, MockTransport / HttpTransport) | **built** (phase 50–51); enforced at encounter creation (ineligible → self pay or an override reason) |
| Eligibility at booking, with policy class / deductible / co-pay from the response | **missing** |
| Prior authorization before services, `preAuthRef` carried to the claim | **partial**: order-level preauth exists (`create_order_preauth`, held service orders, NPHIES prior-auth messages); not enforced for home care, diagnostics dispatch or pharmacy |
| ZATCA Phase 2 generation: UBL XML, QR, ICV / PIH hash chain, Simplified / Standard, credit note on cancel, immutable invoices | **built** (phase 48) |
| Fatoora clearance / reporting to ZATCA | **missing** (needs ZATCA onboarding) |
| Split invoicing: patient share Simplified, insurer share Standard, reconciled with the NPHIES claim | **missing** (one live invoice per bill) |
| Citizen VAT exemption (Saudi National ID) vs Iqama / passport | **built** (`einvoice.citizen_id`: nationality Saudi + Saudi National ID on file; medicines VATEX-SA-35) |
| No edits / voids on an issued invoice; credit note instead | **built** for full cancels; **missing** partial credit / debit notes and automatic ones for failed deliveries |
| Nafath SSO / verified digital consent | **missing** (external agreement); consent is recorded today (privacy consents, home care / telemedicine) |
| PDPL: in-kingdom hosting, no raw PHI over WhatsApp | hosting is a deployment decision (documented); no WhatsApp integration exists, telemedicine messages carry only time / doctor / link |
| Payment links (mada / Apple Pay / STC Pay) | **missing** (no gateway); payment modes are manual |
| National Address + GPS pin for home visits | **missing** |
| Bilingual patient communications | **built**: bilingual prints (`bi()`), complete Arabic; SMS / WhatsApp only as a Queued outbox |
| Telemedicine: no printing, payment link before check-in, summary / e-Rx / sick leave digitally | **missing** (no patient app / gateway); the session summary and appointment slip print today |
| Telemedicine: Nafath + telehealth consent gate before the link | **partial**: a consent flag gates the link (TM-2); Nafath is missing |
| Telemedicine: MOH audit trail (credentials, location, date / time, activities, prescriptions in the EMR) | **partial**: EMR audit + session times + doctor; no credentials / location snapshot |
| Telemedicine: no-show, doctor cancel, dropped call grace → reschedule / credit note | **partial**: statuses exist; no grace / reschedule / credit automation |
| Home care: guardian / family verified consent | **partial**: consent signer is free text |
| Home care: clinician gender preference | **missing** |
| Home care: care-plan preauth with renewal alerts | **missing** |
| Home care: GPS check-in / check-out, offline | **missing** (no mobile app; typed coordinates are possible) |
| Home care: NEWS2 escalation (on-call → ER / Red Crescent, Hold – Hospitalized) | **partial**: NEWS2 is computed and shown; no escalation |
| Home diagnostics: dispatch only after preauth / pre-pay | **missing** |
| Home diagnostics: barcode, timestamps, cold-box temperature log, lab receipt | **partial**: barcode and collection / dispatch / acceptance timestamps exist; no cold-box log |
| Home diagnostics: rejected sample → zero-charge re-collection linked to the order | **partial**: the new sample links the old one (`lab_samples.recollect_of`) and rejection statistics exist; no zero-charge rule |
| Home pharmacy: SFDA RSD (GS1 DataMatrix scan + report) | **missing** (GS1 fields on Item Master and MAR scan exist; no RSD integration) |
| Home pharmacy: controlled / cold-chain courier rules | **missing** |
| Home pharmacy: NPHIES pharmacy fields (days supply, SFDA drug code) | **partial**: `drug_items.sfda_code` exists; days supply is not sent |
| Home pharmacy: pre-payment, failed-delivery reversal (restock + credit note + claim reversal + RSD) | **missing** |
| Wasfaty | **missing** (future, external) |

**Build order (in-house first, external agreements later).**
- **P1 (can build now):** split invoicing from the patient share (`share_figures`): the patient share as a Simplified
  invoice and the insurer share as a Standard invoice, both reconciled to the bill; partial credit notes; the
  eligibility check offered at appointment booking; preauth enforcement for home care visits, diagnostic dispatch and
  pharmacy delivery; `preAuthRef` on the claim; home-care clinician gender preference, guardian / family consent
  fields, typed GPS at check-in / check-out, NEWS2 escalation to *On hold – Hospitalized* with an on-call alert;
  cold-box temperature log; zero-charge re-collection link; pharmacy delivery pre-payment gate, controlled / cold
  chain delivery flags, failed-delivery reversal (restock + credit note).
- **P2 (needs an outside agreement or gateway):** Nafath SSO, mada / Apple Pay / STC Pay payment links, ZATCA
  Fatoora clearance / reporting, live NPHIES, SFDA RSD, Wasfaty, WhatsApp / patient portal secure links.

**Built so far (22 Dec 2026).**
- **P1:** split invoicing from the patient share (Simplified + Standard, reconciling to the bill), partial credit
  notes, eligibility shown at booking with an on-demand check, home-care preauth guard, home sample collection /
  dispatch with cold-box temperatures, pharmacy home delivery (pre-payment, cash collection, controlled-medicine ID
  check, cold-chain bag, failed-delivery reversal), mandatory clinician gender preference, guardian consent fields,
  GPS check-in / check-out, NEWS2 escalation to *On hold*, and *Home care* markers in the lab and pharmacy windows.
- **P2 (buildable now):** mada / Apple Pay / STC Pay payment modes and payment links (a recorded payment closes
  them), the Fatoora submission payload with a per-invoice attempt log, the Nafath request / outcome seam, the SFDA
  RSD dispense-event queue, and the National Address on home-care enrolment.
- **Waiting on outside parties:** live Nafath SSO, a payment gateway, ZATCA CSID clearance, CHI sandbox NPHIES,
  SFDA RSD reporting, Wasfaty, and SMS / WhatsApp or the patient portal.

---

## Future development plan (from 14 Dec 2026)

Phases 0–58c, 59a–59d, M1 (ANC OPD) and M2 (antenatal risk, investigations, overdue visits) are built (CSSD complete; phases 12–13 wait for a confirmed LIS / PACS vendor; phase 49 awaits ZATCA onboarding; phase 51 runs on `MockTransport` and awaits CHI sandbox credentials for live endpoint verification; phase 57d PostgreSQL is decided, not started). The plan below continues from the Saudi
requirements gap analysis of 14 Dec 2026 (NPHIES / CHI, HIMSS EMRAM, national platforms, CBAHI / MOH, PDPL / NCA ECC /
ZATCA, Arabic and technical requirements), whose agreed steps 1–4 are phases 45–48 (with phase 50 NPHIES foundation now built). Numbers are planned, not promised:
renumber freely, and write each phase up in full (goal, tasks, files, DB, tests, done when) when it starts.

### Decisions and outside work the hospital owns (they block go-live, not development)

| Item | Why it matters | Needed for |
|---|---|---|
| Prices VAT-inclusive or VAT-exclusive | Phase 48 assumes inclusive (VAT split out of the net, no total changes). Exclusive means VAT added on top for non-citizens: `billing.recalc`, every total, claims and reports change | ZATCA go-live |
| Tax adviser confirms the zero-rating rules | `einvoice.line_category`: medicines `VATEX-SA-35`, citizens with a Saudi National ID `VATEX-SA-HEA`, else 15 % | ZATCA go-live |
| New libraries: `segno` (QR image), `cryptography` (ECDSA signing) | The project has added no dependency so far (`requirements.txt`: Flask, pytest) | Phase 49 |
| ZATCA onboarding (CSID certificate, compliance checks) | Stamp, clearance (standard) and reporting (simplified) | Phase 49 |
| CHI / NPHIES onboarding (certified system, PKI certificates, sandbox) | Only certified systems may connect | Phase 51 |
| Licensed code lists: SBS, SFDA, LOINC, ICD-10-AM (+ SNOMED CT if used) | Imported in Master → Code Sets / ICD-10 Codes (phase 47) | Phases 50–51 |
| Agreements / credentials for Yaqeen, SCFHS, Wasfaty, SeHE, Sehhaty / SEHA, MOH reporting | Each is an external service | National platforms below |
| Hosting in the Kingdom (on-premise or in-country cloud), disk encryption, DR site | PDPL data residency, NCA ECC | Go-live |
| Choice of LIS / PACS vendors and an integration engine | HL7 v2 / DICOM interfaces | Phases 12–13, 57 |

### Track A — Saudi readiness (continues phases 45–48)

| Phase | Theme | Depends on | Outside prerequisite |
|---|---|---|---|
| 49 | ZATCA completion: QR image, ECDSA stamp (XAdES) with the CSID, QR tags 7–9, Fatoora clearance / reporting API with retries and a status per invoice, compliance-check run, partial credit / debit notes, deposit invoices; VAT-exclusive option if chosen | 48 | ZATCA onboarding, libraries |
| 50 | NPHIES foundation *(built — see Phase 50 above)*: bill-line code snapshots, SBS on encounter types & bed categories, FHIR R4 builders & validator, message log, `MockTransport` + `HttpTransport` | 42, 45, 47 | — (built) |
| 51 | NPHIES transactions *(built against `MockTransport` — see Phase 51 above; live CHI sandbox testing awaits onboarding)*: eligibility, prior auth, claims, `Communication`, `PaymentReconciliation`, denial resubmit | 50 | CHI onboarding & sandbox credentials for live run |
| 52 | Closed-loop medication administration *(built — see Phase 52 above)*: scan the wristband (MRN barcode, phase 7 / ADT band) and the medicine (item barcode / GS1 GTIN on Item Master) in the MAR; five-rights check; warnings and overrides logged | 5, 47 | Barcode scanners |
| 53 | Clinical decision support (EMRAM 5–6): *53a built* – NEWS2 computed from vitals with escalation alerts and a ward / ER board, sepsis screen (paediatric score left for later); *53b built* – order sets for CPOE (named bundles of services + medicines per diagnosis / specialty) | 5, 15 | — |
| 54 | Quality and safety (CBAHI): incident reporting (anonymous option, severity, investigation, actions, closure), infection-control basics (isolation flag on the patient / bed, HAI log), KPI list for accreditation evidence | — | — |
| 55 | Arabic / RTL *(built — see Phase 55 and 55b above: every module's pages, messages and scripts; IT pages stay English)*: own translation layer, `dir="rtl"` layouts, bilingual patient-facing prints (invoice, discharge summary, prescription, consents, wristband), per-user language | 11 | Arabic translations reviewed by the hospital |
| 56 | PDPL and continuity *(built – 56a privacy notice, consents, data export; 56b retention, downtime view; see above)*: patient privacy notice / consent record, purpose and retention schedule with a purge / anonymise job, data-subject access export, a read-only downtime view (allergies, active medicines, problems, recent results) and a downtime export | 46 | Retention periods from the hospital |
| 57 | Platform *(57a–57c built – disaster recovery, job worker with off-site backups, HL7 v2 hand-off; 57d PostgreSQL decided 23 Dec 2026, not started, see above)*: PostgreSQL option with a migration path, replication / DR runbook, background job worker (outgoing messages, Fatoora / NPHIES retries, reminders), integration engine hand-off (e.g. Mirth Connect) for HL7 v2 (ADT, ORM / OML, ORU, SIU, MDM, DFT) and DICOM / IHE | — | Hosting decision |

**National platforms** (one phase each, once the agreement and credentials exist): Yaqeen / Absher identity check from
registration (phase 45 numbers), SCFHS licence verification and renewal sync (phase 45 licences), Wasfaty
e-prescriptions from the EMR medications, SeHE record exchange with consent, Sehhaty / SEHA (appointments, sick-leave
reports, vaccinations, summaries), MOH notifiable-disease reporting from diagnoses.

### Track B — follow-ups of built modules

- **OT:** operation-note print; specimens sent to histopathology as lab orders; CSSD instrument trays (with Track C);
  surgery packages including stay days, for several / bilateral procedures, or per room category.
- **Billing / insurance:** price lists for consultation fees and bed charges; insurer master with VAT numbers and
  addresses (standard tax invoices, NPHIES payer ids).
- **Security:** QR enrolment and recovery codes for two-step sign-in; sending the audit chain's last hash off-site
  automatically; LDAP / SSO if the hospital uses a directory.
- **Code sets:** LOINC on whole lab tests / panels; SNOMED CT for findings and problems; AR-DRG grouping variables for
  inpatient claims.
- **Identity / staff:** list of possible duplicate patients already on file (same ID number or name + birth date +
  phone) feeding Merge Records; undo a merge on screen; medical director / technical supervisor roles and secondment
  limits (MOH law).
- **Dental:** external dental-lab charges to Payables; X-ray viewer / PACS link for dental images.

**Status (22 Dec 2026): built.** Duplicate-patient candidates on the Merge page and undo a merge on screen; authority role and secondment limit date on the employee record; LOINC on services (also in the NPHIES claim item), SNOMED CT on diagnoses with the encounter snapshot and AR-DRG / MDC / weight on inpatient claims; consultation and bed price lists; the insurer master address (Standard-invoice buyer prefill); recovery codes for two-step sign-in; external dental-lab invoices in Payables and PACS viewer links on dental images. Still outside-dependent: QR enrolment (a QR image library), LDAP / SSO (the hospital directory).

### Track C — roadmap modules (`CLAUDE.md` target roadmap)

Blood bank (58a–58c built: screening, collection, processing, stock, requests, cross-match, issue, transfusion) · CSSD (59a–59d built: trays, versions, inspection / packing checklists, Bowie-Dick & QC, sterilization cycles, bins, reservations, requests, loaners, implant UDI, non-conformances, recall, dashboard & par levels) · Maternity and NICU (M1 ANC OPD and M2 risk assessment / antenatal test schedule / overdue visits built; partograph, delivery, birth registration, APGAR, growth charts remain) · ICU (scores, ventilator charting, device data) ·
Mortuary · Oncology (regimens, cycles, toxicity, tumour board) · Rehabilitation · Dietary · Home care · Patient portal
and SMS / WhatsApp reminders · Telemedicine · HR / payroll · Finance (general ledger, AR / AP, cost centres, budgets). See [`vision.md`](vision.md) for the complete Saudi-aligned enterprise module catalogue.

### Recommended order

1. **Now, by the hospital:** settle the decisions above (VAT pricing, libraries) and start ZATCA and CHI onboarding;
   obtain the licensed code lists.
2. **Next development:** paused by the user on 21 Dec evening; resumed only on explicit requests. The front-office flow part (nurse token call, nurse allergy / social-history intake, structured follow-up, doctor-completed queue, pharmacy prescription print, mobile input check) was built (16 Dec); M1 ANC OPD (17 Dec), M2–M4 maternity and N1–N2 NICU (20 Dec), dietary, dialysis and D1–D3 (21 Dec), then AMB-1 fleet register / readiness checks (21 Dec) were built. Next on the user's list: the five reported defects (HR Exit settlement loans, Corporate Billing cancelled bills, Revenue Reports advance cash flow, Card Reconciliation terminal totals, Payroll joining-date proration), then the remaining Ambulance slices or another Track C module. 55b is built (16 Dec: form validation messages, problem-check helpers and warning lists added to the coverage check and translated – 412 texts –, and a whole-app Arabic sweep fixed the interface text still in English; what stays English is data – master records, dropdown values, seeded texts – for the 55b follow-up, and the IT pages); 57d PostgreSQL is decided (23 Dec 2026) as the first build step of the multi-facility target, not started.
3. **When onboarding completes:** phase 49 (ZATCA stamp & Fatoora) and live CHI sandbox verification for 51.
4. **Alongside, as the hospital prioritises:** Track B items and Track C modules (blood bank and CSSD pair naturally
   with OT).
