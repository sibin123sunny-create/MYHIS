# Ḥayāh – project guide

> **Agent handover:** Read [`handoff.md`](handoff.md) at the start of every new session (current state, recent session log, errors fixed, decisions, and next steps) before modifying code. Dated sections are appended; the newest (currently **116**) is the last one, and sections 02 / 06 hold the current state and next step.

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

## Current state (updated 21 Dec 2026)

Flask + SQLite hospital management system in `hms/`, private GitHub repo, branch `main` (with the target enterprise module catalogue in `vision.md`).
The module list further down is the full target roadmap; this section records what exists.

### Run and test
- Dev server: `.venv/Scripts/python -m flask --app hms run --port 5001 --debug` (database `instance/hms.sqlite`); the
  browser pane's `.claude/launch.json` entry "hms" runs the same app on port 5000 without debug.
- Backup: `flask --app hms backup-db [--to <folder>] [--keep 14]` (`db.backup`: online copy + integrity check +
  uploads; restore steps in `README.md`).
- Tests: `.venv/Scripts/python -m pytest -q` (all in `tests/test_app.py`; keep them passing).
- Try UI changes on a throwaway instance (temporary database, `init_db` + `seed_demo`), not the dev database.

### Conventions
- One blueprint per area; menus and privileges live in `hms/modules.py` (`MODULES`: menu key, actions,
  blueprints/endpoints). Check actions with `@requires(menu, action)`, `require()` or `can()` in templates.
  Fail closed (`enforce_menu_access`): every endpoint needs a signed-in user except `modules.PUBLIC_ENDPOINTS` (login,
  static, pending MFA step, language switch, and token-gated public donor e-questionnaire); then it must be in `SHARED_ENDPOINTS` (lookups of several menus), `SIGNED_IN_ENDPOINTS` (account, logout,
  dashboard), `SELF_CHECKED_ENDPOINTS` (no menu, checks the record itself – the dict value says how) or belong to a
  menu whose view privilege the user has; anything else is 403. A new endpoint goes in a menu's blueprints /
  endpoints or is classified (test `test_every_route_is_classified_for_access`). API reference: `API.md`.
- Database access (57d-1a): only `hms/dbapi.py` imports `sqlite3` or uses `BEGIN IMMEDIATE`; `PRAGMA` / `sqlite_master` also in `db.py`
  (test `test_dbapi_only_door_to_sqlite`). Use `dbapi.IntegrityError`, `dbapi.columns(db, table)`, `dbapi.table_exists`,
  `db.begin_write()` and `with db.savepoint():` (inside the `try`; the block must not commit; never around `chain_insert`).
  NULL-safe compare: `IS [NOT] DISTINCT FROM ?`. `.lastrowid` never after `INSERT OR IGNORE` / `ON CONFLICT`. `HMS_DATABASE_URL` is a
  secret and must stay empty for the real HIS until the hospital moves (`README.md`, *Moving to PostgreSQL*; without `HMS_POSTGRES_LIVE=yes` only a name ending in `_test` is accepted). Backups from PostgreSQL are SQLite files (`hms/pg/data.py` `export`). `pytest --sql-report` writes the PostgreSQL work list to `.pytest_cache/sql_report.txt`;
  with `HMS_TEST_DATABASE_URL` (test server, `postgresql-test/README.md`) it also lists what PostgreSQL refuses – keep that at 0.
  Lists (57d-3e, rules 22–25): `GROUP BY` names the `id` of every joined table shown; never write `NULLS FIRST` / `NULLS LAST` (the adapter adds
  it); `SELECT DISTINCT` sorts only by selected columns; compare whole numbers in conditions (`= 1`).
  Dates in SQL (57d-3a): only `date` / `datetime` / `julianday` with `'now', 'localtime'` or a column, shifted by a number of seconds …
  years; no `strftime`, no `'start of month'`. `CAST(… AS INTEGER)` only around a calculation. `pytest --sql-translated` runs the
  application on its PostgreSQL translation (still inside SQLite). `pytest --postgres` (57d-1b, `tests/pg_suite.py`; needs
  `HMS_TEST_DATABASE_URL` and `postgresql-test/scripts/local_server.py start`, about 18 minutes) runs the application on PostgreSQL itself;
  add `--unsorted-reversed` to find code that relies on the order of an unsorted answer. In `migrate()` new SQLite-only steps go under
  `if not pg:`; starter data and grants run on both engines (`dbapi.table_names`, never `sqlite_master`). A test that expects a database
  error and goes on in the same transaction puts the statement in `with db.savepoint():`.
  Matching without regard to capitals (57d-3c): only `column = ? COLLATE NOCASE` (or `!=`), on text columns; nowhere else `COLLATE`.
  Totals and lists (57d-3d, rules 16–20): `GROUP_CONCAT` only on text; no NULL in two-value `MAX` / `MIN` (use `COALESCE`); `HAVING` never uses
  an `AS` name; a subquery in `FROM` / `JOIN` always has a name; `IS NOT DISTINCT FROM` between columns; no `printf`, no `?1`.
  Text searches (57d-3b): only `x LIKE ?` or `x LIKE 'fixed text'`, on text columns; build the pattern in Python (no `||`, `ESCAPE`,
  `COLLATE`).
- Many users at once (57d-4a): never call another system (NPHIES, ZATCA, a network address) while a save is open: commit, `dbapi.outside_call(db)`, call, store the
  answer, read the record again before changing it (`nphies.send_message` commits). A payer's record changes only when the answer holds the decision (`nphies.fate_of`); a failed, empty or unreadable answer never approves, rejects, denies or pays. `db.lock(kind, key)` / `db.lock_row(table, id)` before reading what you
  change, in `dbapi.LOCK_ORDER`. A screen that may save beside others gets `@saves_for("visit")` (`hms/holds.py`: holds the patient, and `stock=`), an entry in `PARALLEL` and a `race` test (57d-4b); one commit per save. New columns: `schema.sql` **and** `EXTRA_COLUMNS`. Lists of one day in a growing table: `DAYS` in `scripts/make_pg_schema.py` (57d-4c). `flask pg-copy [--check]` copies to PostgreSQL (57d-5). On PostgreSQL audit
  rows are written by `commit()`: don't look for them before it. A busy database answers 503 (`errors.py`).
- **Masters per location (stage SM, 26 Dec; SM-1 and SM-2 built):** `hms/site_masters.py`. Services, price lists and payer contracts are common or made for chosen locations (`master_sites`; no row =
  all); a service's price and a doctor's fee can differ per location (`master_values`). A location's own version wins over the common one. **Reading a service's price: `price_lists.service_price` /
  `master_price`, a fee: `encounter_types.fee_of` / `offered`, never `services.price` / `doctor_fees.fee` directly.** A picker of services adds `site_masters.applies("services", "v", place(db))` (test
  `test_service_pickers_ask_for_the_location`). Rights: `may_add` / `require_change` on every form of the record instead of `@requires(menu, "edit")`; forms use `read_sites` / `save_sites` and the
  macro `sites_field` (`master/_sites.html`). A new master table goes into `site_masters.KINDS`. SM-3, SM-4: plan → *Stage SM*.
  SM-2: note templates, scored assessments and order sets have versions that **replace** the common record: a picker uses `site_masters.current(table, alias, place(db, e))`, saving calls `clashes`,
  *Version for other locations* is `version_page`. Complaints, visit types, departments, dropdown values: `applies` (`complaint_options`, `offered`, `master.departments_here`, `fields.lookups()`; never read
  `lookups` with SQL). `fields.COMMON_LISTS` are the same everywhere; a shared record's default uses `common_lookups()`. Dose times / usual dose: `site_masters.texts`; consent texts:
  `consent_versions.local_text`. A form that replaces all its rows (doctor's fees) is never filtered.
- **Data types / new client (26 Dec):** `hms/data_types.py` puts every table into master, setup, staff, business, system or patient; **a new table must be entered there** (else it counts as patient
  data; test `test_every_table_has_a_data_type`). `flask --app hms clear-client-data [--dry-run] [--keep-staff | --keep-admin] [--to-file F]` keeps master + setup and clears the rest: backup → clear a copy → check →
  put in place (`dbapi.empty_tables`, `put_in_place`). Never run it on the user's HIS unless asked for exactly that. README → *New client*.
- **Several facilities (E2, 25 Dec):** never write a facility filter in SQL: the database does it (row-level security, PostgreSQL only; SQLite holds one facility). **A new table** goes into
  `hms/facility_map.py` (shared, with the reason) **or** gets `facility_id INTEGER NOT NULL DEFAULT 1` in `schema.sql`, plus `PER_FACILITY` when a name or code is unique per facility. One patient's
  record or a safety check reads the group with `with sites.everywhere(db):` (reading only, never for a list). A page that changes rows of the whole group goes into `sites.WHOLE_GROUP`; a job that writes
  owned rows works inside `sites.one_facility(db, f)`; a public page gets its facility in `sites._public`. New shared master menu: `modules.GROUP_MENUS`. Own `fetch` calls send `hmsHeaders()` (it carries the
  facility). Tests: fixture `two_sites`, `work_at`, `fill_facility`; the acceptance test `test_facilities_nothing_leaks` must stay green. Off unless `HMS_MULTI_FACILITY=yes`.
- PostgreSQL schema (57d-2): `hms/pg/` (`schema.json` is generated, never edit it). **After any schema change run
  `.venv/Scripts/python scripts/make_pg_schema.py`** (test `test_pg_schema_file_is_up_to_date`); a changed type, NOT NULL, default or data also needs a step
  in `hms/pg` `STEPS`. Not used by the application until 57d-1b.
- Schema: `hms/schema.sql` (`CREATE TABLE IF NOT EXISTS`); new columns go in `EXTRA_COLUMNS` in `hms/db.py`,
  indexes on child rows (`<child>(<parent>_id)`) or on added columns in `EXTRA_INDEXES`.
  `db.migrate()` runs on every start: seed functions only fill empty tables, and new menus are granted
  to existing users with a `had_<table>` check (usually copied from the `form_templates` privileges).
- Records entered in error are soft-deleted (`hms/recycle.py`); masters use an Active flag instead of delete.
  Clinical records copy names/codes/prices at the time they are saved. Times are stored in local time:
  `datetime('now', 'localtime')`, never plain `datetime('now')`.
- Every POST form carries the CSRF token (`_csrf`); write actions call `audit()`.
- No inline JavaScript (CSP `script-src 'self'`, test `test_templates_and_scripts_have_no_inline_code`): code lives in
  `static/*.js`. Shared behaviours by `data-` attribute in `static/common.js` (`data-autosubmit`, `data-confirm`,
  `data-print` / `data-close`, `data-check-all`, `data-show-for`, dialogs, `data-autoprint` on print pages); small page
  scripts in `static/pages.js` (each part starts when its page's element exists); server values via `data-` attributes
  or `<script type="application/json" id=…>{{ x|tojson }}</script>`.
- Errors (`hms/errors.py`): engines refuse with `raise RuleError("why, and what to do", back=url)` (rolled back +
  flashed); views answering scripts are `@json_endpoint` (errors as `{"ok": false, "error"}`), called from JS via
  `hmsJSON()` / `hmsShowError()` in `static/api.js`.
- Don't commit `instance/`. Commit and push only when asked; commit messages end with the
  Co-Authored-By line. Never put the admin password in chat or files.
- Daily log: `Daily Development/Daily Update.md` (one heading per day). Keep it: update it together with the other
  documents at each phase / push (user, 15 Dec), with a short summary of the day's work and decisions.
- `handoff.md` is the session handoff (goal, current state, files, rules, what failed and why, next step): refresh
  its sections 02 and 06 at the end of a working day. `GEMINI.md` points other agents (Google Antigravity) to
  `handoff.md`, `AGENTS.md`, this file and `IMPLEMENTATION_PLAN.md`; don't use two agents on this folder at once.
- Test helpers live at the end of `tests/test_app.py`; grep before naming a new one (a duplicate name silently
  replaces the earlier helper).
- Adding a `@json_endpoint` route requires updating `test_json_helpers_answer_errors_with_json` in `tests/test_app.py`
  (`JSON_HELPERS` for GET endpoints, or explicit POST 401/403/404 JSON checks like `mar.scan_check`).
- Indexes on columns added through `EXTRA_COLUMNS` in `hms/db.py` (e.g. `uq_drug_items_barcode`) must be created inside
  `db.migrate()` *after* the `EXTRA_COLUMNS` loop, never in `schema.sql` (which executes before `EXTRA_COLUMNS` on
  existing databases).
- In tests, `/logout` is POST-only (`_csrf` required), `relogin()` rotates the CSRF token (fetch a new token from a
  form page like `/patients/new`), and `admit_for_test` admission rows don't join `patients.mrn`.
- Arabic (55b) rules for any new page / message: wrap UI text in `tr()` (JS: `hmsT('…')`), keep the English output
  byte-identical (tests compare English; singular / plural as two keys, never "patient(s)"), give every translated
  `<option>` a `value="English"` (never compare against or post a `tr()` value), add a new module to
  `i18n.MESSAGE_MODULES` and its status / type lists to a `*_texts()` set, then add Arabic until
  `flask --app hms i18n-missing` prints nothing. Messages stay English in code (translated when shown);
  form validation lists `errors.append("…")` / `problems.append("…")` are messages too (checked by the coverage test,
  `i18n.MESSAGE_LISTS`, also `warnings` / `issues` / `out`, and the return values of `*_problem(s)` / `*_error` /
  `check_value` functions, `MESSAGE_RETURNS`) – don't glue English plural endings into them. Screen texts held in
  constants or passed to macros (KPI names / formulas, list titles, stage names, Deleted Records kinds) must be shown
  with `tr()` / `msg()` and listed in `i18n.screen_value_texts()` (`dict_texts(module, keys)` reads dict literals);
  a message inside a message is translated too (`message` recurses one level; lower-cased labels use their
  capitalised entry; patterns are tried most fixed text first). Patient
  handouts: `{% set patient_print = true %}` + `bi()`. IT pages stay English.
- **Development paused after 59b-2 (user, 16 Dec); since then each part was built only on request: CSSD 59c / 59d
  (CSSD complete), the front-office flow, M1 Antenatal Care, the Front Office menu / unregistered bookings (18 Dec)
  and M2 Maternity (20 Dec) – paused again after each.
  The user then approved the front-office flow part (16 Dec, all six items) – built the same day: nurse token call,
  nurse allergy / personal-history intake, the doctor's structured follow-up, a front-office "doctor completed"
  queue (bill services or print order details, book the follow-up, print the prescription, admission link),
  prescription print in the pharmacy, mobile-number input check.**
  (Until 21 Dec the standing instruction to keep building automatically was suspended.)
  **Automatic building resumed (user, 21 Dec 00:40): "Continue building (don't stop) automatically plan next phases, check
  how existing systems are working based on Saudi Market and standards (get help online if needed)"** – keep building the
  next parts without waiting (order in `IMPLEMENTATION_PLAN.md`: BC / CS → finance front-end (receipts, discount
  authority, advances, corporate credit, mada / bank deposit, petty cash) → Finance & GL). A one-time scheduled task
  `his-resume-development` restarts the work at 04:01 on 21 Dec if a session stopped.
- **Paused (user, 21 Dec evening: "we can stop for today"; session closed 21 Dec night):** after dietary, dialysis fixes, D1–D3, AMB-1 and the five defect fixes, wait for the
  user's next instruction before building again. Resumed only on the explicit AMB-1 request; do not continue past it
  automatically.
- Standing user instructions (15 Dec): (1) keep building the next phases automatically, also after a context reset,
  choosing the recommended option for the Saudi market (MOH, CBAHI, NHIC, CHI, ZATCA, SFDA, SDAIA / PDPL, NCA, HIMSS
  EMRAM) instead of asking, and record each choice in `IMPLEMENTATION_PLAN.md`; (2) after every phase / part, write a
  dated handover section in `handoff.md` (metadata, history, exact changes, errors with cause and fix, state,
  decisions, next steps) and sync `CLAUDE.md` / `GEMINI.md` / `AGENTS.md` / other docs.
- Security rule (22 Dec review): never put a secret (recovery codes, keys) in `flash()` – flashed messages live in the
  signed but readable session cookie; render them on the response page instead (`mfa_codes.html`).
- Gotcha (21 Dec): drive C: filled up during a full test run (every later test errored). Run the full suite with its
  temporary files on D:: `TMP="D:/My HIS/.pytest_cache/tmp" TEMP="D:/My HIS/.pytest_cache/tmp" .venv/Scripts/python -m
  pytest -q -p no:cacheprovider --basetemp="D:/My HIS/.pytest_cache/fullrun"` (`.pytest_cache/` is git-ignored).
- Gotcha (24 Dec): in tests, "N minutes ago" / "in N hours" can fall on another day when the suite runs around midnight; use `now` or
  set the day explicitly.
- Gotcha (20 Dec): never name a list that holds non-message text `errors` / `problems` / `warnings` / `issues` / `out` –
  the Arabic check reads those as message lists (an SVG builder's `out` list was flagged).
- Gotchas (15 Dec): during a full test run never add templates with new `tr()` texts or edit existing files (the
  coverage test reads the disk; create only not-yet-imported Python files); Jinja `x.items` on a dict is the method –
  use `x['items']` or another key; flashed text is HTML-escaped (`'` → `&#39;`) in test assertions; the throwaway demo
  server runs without debug and caches templates (restart it); every new route goes in `API.md` and every menu action
  in `modules.ACTIONS` (tests check both).
- Testing rule (user, changed 20 Dec – "Use the faster option from next part"): for each part, run the changed module's
  tests **plus the app-wide checks** before its push – `-k "<module words> or i18n or arabic or every_route or route_catalogue or menu_action or inline_code or json_helpers or merge or privilege"`
  (about 3–4 minutes); the **full** suite (~60–90 min, 594 tests) runs once before a group of parts is pushed or once a
  day, and whenever shared code changes widely. (Until 20 Dec the rule was the full suite before every push.)

### Built so far
- **Front Office** (menu order: Dashboard, Appointment, Patient Registration, …): dashboard, patient registration (configurable fields, MRN, duplicate check,
  insurance, documents; *Merge Records*, see Emergency), appointments, encounters (check-in, tokens), billing (bill per
  encounter; New invoice for ordered services; payments, discounts, cancel/refund, print), Lab Reports print.
  Encounter types (`encounter_types.py`, Master → Encounter Types, menu `encounter_types`): Normal, Emergency,
  Follow Up, Dental, … each runs as OP or ER (`base_type`: number prefix and emergency behaviour; `follow_up` sets
  `visit_type` Follow-up; `couple_visit` = IVF, see below). Each doctor ticks the types they see with a fee (`doctor_fees`, doctor form; replaces the
  single fee, `doctors.consultation_fee` = first type's fee); the encounter form offers only the doctor's types
  (`encounter_types.offered` / `pick`), `encounters.encounter_type_id` / `encounter_type_name`, and
  `billing.consultation_line` bills that fee. Editing a visit keeps OP / ER. `encounters.chief_complaint` is the
  **Reason for visit** (user, 16 Dec): filled from the appointment's reason, else typed at the desk; shown only to the
  doctor (EMR worklist / chart "Reason for visit:"), never on the visit slip or prescription and never used as the chief
  complaints – the doctor picks those (`encounter_complaints`).
  The front-office outpatient flow (16 Dec): the encounters list has a **Doctor completed** stage filter and column;
  once the doctor finishes the EMR note, the visit shows *After the doctor* actions (bill services, print order details
  `/encounters/<eid>/orders-print`, print prescription, book the follow-up pre-filled with the doctor's advice, admit) and
  the doctor's structured follow-up recommendation (`encounters.follow_up*`, saved on the consultation, shown here).
  Nurses call the token from the vitals page and record allergies / NKA and the structured personal & social history
  (`nursing_intake`, one row per visit; shown to the doctor on the EMR chart and here) with `nursing_triage:create`.
  Unregistered bookings (`patients.unregistered_bookings`: Scheduled, `patient_id` NULL, today onwards) are listed as
  *Booked without registration?* (`patients/_bookings.html`) on the Patient Registration list (not while searching) and
  the new-patient form; *Register* opens `patients.create?appt_id=` pre-filled and links the booking to the MRN.
  Pharmacists print the prescription from both panels. Mobile numbers are digits-only (`pattern` + server check,
  "Enter the mobile number in digits, e.g. 05XXXXXXXX").
  IVF couples (`ivf.py`, blueprint `ivf` /ivf, menu `ivf_couples` view / create / edit): each partner registered
  separately (menu now in the IVF Management module); `ivf_couples` links a Female and a Male patient (CPL number, one active couple per patient, unlink with
  reason keeps history). A couple-visit encounter type (starter "IVF") opened for either partner creates one
  encounter per partner (`ivf.open_couple_visit`: same doctor / type / token, `couple_id`, `partner_encounter_id`);
  only the female partner's gets the consultation bill (`create_encounter(bill=False)` for the male); edit of doctor /
  type and cancel apply to both. Jinja globals `couple_for_patient`, `couple_partner`, `couple_cycles`.
- **Obstetrics / Antenatal Care (M1, 17 Dec)** (`obstetrics.py`, blueprint `obstetrics` /obstetrics, menu `anc`
  view / create / edit / print, granted on upgrade to existing EMR patient consult holders): patient finder →
  pregnancy episodes (`ob_pregnancies`; one active per patient, LMP, EDD computed as LMP + 280 days when blank,
  gravida / para / abortus / living, notes) → ANC visits (`ob_anc_visits`; visit date, gestational weeks / days
  derived from LMP when blank, weight, BP, fundal height, fetal heart, complaints, plan, next visit). Episodes can
  be edited, closed with a reason (no reopen in M1) and printed as an audited antenatal record; visits can be edited
  only while the episode is active. **M2 (20 Dec):** risk assessment (`ob_risk_assessments`, ticked
  `obstetrics.RISK_FACTORS` High / Moderate, latest counts; derived flags computed – maternal age < 18 / ≥ 35 / ≥ 40,
  para ≥ 5, BP ≥ 140/90 at the last visit, ≥ 41 weeks; level badge `obstetrics/_risk.html`); antenatal test schedule
  (`ob_anc_tests`, `/obstetrics/test-schedule`, anc:edit to change; seeded 15 tests, services mapped by the hospital);
  the pregnancy page shows each test Not due yet / Due now / Window passed / Ordered / Result ready, and *Order ticked
  tests* places them on the patient's open, editable visit with `orders.place_services` (guards as `orders.place`,
  needs anc:create **and** emr_patients:consult) linked in `ob_investigations`; overdue visits (latest next-visit date
  before today, computed) and High risk as list tabs. **M3-1 (20 Dec):** *Labour & Delivery* (`labour.py`, blueprint
  `labour` /obstetrics/labour, menu `labour` view / create / edit / print in the Obstetrics module, granted on upgrade to
  `anc` holders): `ob_labours` (one In labour per pregnancy; start from the mother's active pregnancy – links her current
  admission or open ER visit –; end as Transferred / Cancelled with a reason; Delivered comes with M3-2) and
  `ob_partograph_entries` (time in order, ranges checked). WHO Labour Care Guide (2020): active first stage from 5 cm,
  `labour.PROGRESS_LIMIT_H` (5 cm 6 h … 9 cm 2 h), second stage 3 h nulliparous / 2 h parous, `entry_alerts` (FHR,
  contractions, pulse, BP, temperature, liquor, moulding) – computed, never stored; server-side SVG cervicograph
  (`cervicograph_svg`). Progress alerts are formatted English shown with `msg()` (pattern keys in `ar.json`). **M3-2:**
  `labour.delivery` (`?babies=2` twins) writes `ob_deliveries` + `ob_babies` (APGAR from the five signs per minute,
  5-min required for a live birth; outcome Live birth / Stillbirth with Fresh / Macerated), sets the labour Delivered and
  closes the pregnancy (`closed_reason = 'Delivered'`); each live birth gets a patient record via `register_baby`
  (`next_mrn`, audit, HL7 A28, "Baby of <mother>", `ob_babies.baby_patient_id` in `merge.MOVE`), a stillbirth none;
  `baby_death` records a later neonatal death (≤ 28 days; `death_kind` early < 7 days / late); flags computed
  (`delivery_flags` PPH ≥ 500 / ≥ 1000 mL caesarean, `baby_flags` APGAR5 < 7, < 2500 g, ≥ 4000 g); prints
  `print_record` and the bilingual `birth_notification` (the hospital's, not the national form). **M3-3:** closing an
  episode needs a structured `outcome` (`obstetrics.CLOSE_OUTCOMES`: miscarriage complete / incomplete / missed, ectopic,
  molar – hCG reminder –, transferred care, other) with date, `end_gest_weeks`, `management`; *Delivered* only from a
  delivery, *Termination (MTP)* only from `mtp_perform`. MTP (`ob_mtp_requests`, Saudi Art. 22 –
  `obstetrics.MTP_INDICATIONS` / `mtp_problem`: ≤ 40 days legitimate reason, ≤ 120 days serious threat to the mother's
  health, later only to save her life): request (anc:edit) → committee decision (new action **`anc:approve`**, granted by
  hand; ≥ 3 members with specialty, decision date, director / designee; not the requester) → both consents (woman +
  husband / guardian) → perform (gestation re-checked) closes the pregnancy; committee report print `mtp_print`.
  **M4 (20 Dec):** *Postnatal Care* (`postnatal.py`, blueprint `postnatal` /obstetrics/postnatal, menu `postnatal`
  view / create / edit / print, granted on upgrade to `labour` holders): per delivery, the WHO 2022 contacts
  (`postnatal.CONTACTS`: 24 h, day 3, days 7–14, 6 weeks; Done / Due now / Missed / Upcoming computed by `contacts`),
  the mother's visits (`ob_postnatal_visits`; `mother_flags`: BP ≥ 140/90, T ≥ 38, pulse ≥ 120, heavy / offensive lochia,
  uterus, wound, EPDS ≥ 13 / 10–12) and each live-born baby's checks (`ob_newborn_checks`; `baby_flags`: weight loss
  > 10 %, temperature, poor feeding, significant jaundice, cord, abnormal metabolic / hearing refer / CCHD fail;
  BCG / hepatitis B ticks); list of mothers delivered in the last 49 days; print `print_record`. The baby's wristband
  / admission (NICU) – see Neonatal ICU.
- **Dialysis & Nephrology (HD, 21 Dec):** `dialysis.py` (blueprint `dialysis` /dialysis, module *Dialysis & Nephrology*, menu `dialysis` view / create / edit / print, granted by hand): seeded 6 haemodialysis chairs (`dialysis_chairs`: 4 General, Hep B & Hep C isolation), dialysis enrolment (`dialysis_patients`), vascular access history (`dialysis_access`), chair scheduling (`dialysis_sessions`) enforcing **CBAHI serology isolation** (hard block) and no double-booking, pre-dialysis (auto target UF from dry weight), hourly intra-dialysis flowsheet (`dialysis_obs`) with computed BP/HR/VP/TMP alerts, post-dialysis Kt/V (flags < 1.2) / URR % & printable run sheet, RO water-quality QC log (`dialysis_water_qc`, auto Pass/Fail vs AAMI/CBAHI limits); `dialysis_patients`, `dialysis_access`, `dialysis_sessions` in `merge.MOVE`.
  **HD fixes (21 Dec):** serology per the MOH / GDIPC dialysis IPC guideline – Unknown status only on the
  unknown-viral-status chair (`dialysis_chairs.unknown_status`, seeded UNK-01), `serology_due` (HBsAg monthly when
  susceptible, anti-HBs yearly when vaccine immune, ALT monthly / anti-HCV 6-monthly when HCV negative), `dialysis.serology`;
  the nephrologist signs the prescription (`dialysis.prescribe`, emr_patients:consult; required before `save_pre`); one
  session per patient per shift; `spktv` Daugirdas II Kt/V + URR from pre / post urea; completed session → `post_charge`
  (service HD01 via `orders.place_services` on today's open OP / ER visit – payer contracts apply; else *Post charge*
  later); medicines prescribed on the visit given in the session (`dialysis_session_meds`); water action levels
  (`water_warnings`) and tests due (`water_due`: chlorine daily, culture / endotoxin monthly).
  **HD D1–D3 (21 Dec):** `dialysis_orders.py` – blueprint `dialysisdoc` /emr/dialysis (on `emr_patients`, chart bar
  *Dialysis order*): `dialysis_orders` (signed with consult; a new order supersedes – `create_order` / `apply_order` copy it
  onto the enrolment; unenrolled → `dialysis.orders` queue → `accept`), standing `dialysis_order_meds` copied onto the
  session visit when due (`supply = 'Dialysis unit'`, not sent to the pharmacy); `book_series` from the order's weekdays
  (`slot_problems`, clashes skipped), `reschedule`, Missed / Cancelled need a reason, `missed` report, `cancel_future`
  (order stop, patient leaving). `dialysis_billing.py`: `session_visit` (admission → IP account; today's FO visit; else a
  new visit on encounter type *Dialysis* with `create_encounter(bill=False)`, ordering doctor, order visit's payer);
  insured + contract *Approval required* → `dialysis_approvals` block approval or self pay; `charge_session` (HD01–HD04 by
  modality, approved amount) on a per-session bill type **Dialysis** (DLB, `dialysis_sessions.bill_id`) with
  `bill_sections` (session / consumables / medicines / laboratory); kits (`dialysis_kit_items`) and items from the
  *Dialysis Sub-Store* (`inv_stores.is_dialysis`) via `pharmacy.issue_line`; `dialysis.today` / `arrive` / `approvals`
  are SHARED_ENDPOINTS (front office / billing).
- **Ambulance & Fleet (AMB-1, 21 Dec):** `ambulance.py` (blueprint `ambulance` /ambulance, module *Ambulance & Fleet*,
  menu `ambulance` view / create / edit / print, granted by hand): vehicle register (`amb_vehicles`) for ambulances
  and support vehicles (code, plate, base, capacity, status, registration / insurance expiry), shared shift checklist
  (`amb_checklist_items`: 22 seeded Equipment / Medication / Safety / Documentation lines), signed readiness checks
  (`amb_checks`, `amb_check_lines`) deriving **Pass** only when every line is OK / Not applicable; Missing / Damaged /
  Expired fails the check and requires an action note. Line snapshots keep old checks truthful after master edits;
  printable check sheet, expiry and checks-due warnings. This slice does not move stock, dispatch or create a visit.
  **Plan for the rest (22 Dec; AMB-2 built 22 Dec):** AMB-2 requests & dispatch board · AMB-3 crew, shifts & competence
  (SCFHS, BLS / ACLS) · AMB-4 transfer record & handover (MOH IFCT, RSTP, CBAHI PT) · AMB-5 charges & vehicle stock ·
  AMB-6 maintenance, fuel, Istimara / insurance / Fahas, Najm accidents, disinfection · AMB-7 KPIs – `IMPLEMENTATION_PLAN.md`
  → *AMB – Full Ambulance & Fleet module*.
- **Number series (25 Dec, built by Claude Code; user: "every number should be configurable"):** `numbering.py` (blueprint `numbering`
  /master/number-series, menu `number_series` view / edit in Master, granted by hand): every document number comes from `numbering.take(db, key)`
  (or `diagnostics.next_no` / `inventory.doc_no`, which find the series by table, column and original prefix); one row per series in `number_series`.
  **A new number = a line in `numbering.AREAS` + Arabic name; never count "highest + 1" by hand** (test `test_no_number_is_made_outside_the_series`).
  Never rely on a number's look (prefix, year, length). New databases: MRN 8 digits from 10000001, never restarted; hospitals with patients keep their format.
  `number_series.overflow` (26 Dec): after the last number Longer (100000) or Letter (A00001); the user's MRN is 00000001 … 99999999, A00000001 …
  Not configurable: blood DIN, ZATCA ICV. Rules: `IMPLEMENTATION_PLAN.md` → *Number series*.
- **Remote monitoring (TM-3) and home-care routing (HHC-4), 23 Dec – built by Claude Code** (user: "Develop TM-3",
  then "Develop Home-care routing (HHC-4) after TM-3"), rules in `IMPLEMENTATION_PLAN.md` → *TM-3 / HHC-4*:
  - **TM-3** `rpm.py` (blueprint `rpm` /telemedicine/monitoring on menu `telemedicine`): `tm_rpm_enrolments` (consent
    by / method required, one Active / Paused per patient and condition, `expected_every_hours`), `tm_rpm_thresholds`
    (per-patient low / high / critical, defaults `rpm.DEFAULT_THRESHOLDS`, doctor-only – `emr_patients:consult` –,
    `threshold_problem`, audited old → new), Pause / Resume / End (reason; *Patient withdrew*), `record_reading` (Active
    only) → `tm_rpm_alerts` Warning / Critical (a repeat reading while Open updates the alert, level only raised);
    `/telemedicine/monitoring/alerts` (Critical first, minutes waiting, overdue Critical 60 min / Warning 24 h,
    *No readings* list); acknowledge needs the action (*Booked visit* books a telemedicine appointment through
    `appointments.free_slots` + `licence_problem`; payment still gates the link), close needs the outcome; header badge
    `rpm_header()` (the signed-in doctor's overdue alerts); EMR panel `rpm/_chart_panel.html` (`rpm_panel(pid)`;
    an alert not closed always shows); trend print (audited). A session reading (`telemedicine.add_reading`) goes
    to the patient's Active enrolment when there is one. Tests: `test_rpm_enrolment_consent_limits_and_end`,
    `test_rpm_alert_queue_follow_up_chart_and_badge`.
  - **HHC-4** in `homecare.py`: route planner (`hc_visits.route_order`, `homecare.route_move`, `route_print` audited;
    missed / cancelled under the route), no two open visits of one clinician at the same time (`_clash`),
    `hc_enrolments.zone` (list `hc_zone`) / `distance_km` (> 50 km needs `distance_reason`); check-in ticks the visit
    bag (`hc_bag_items` seeded by `seed_bag`, `hc_visit_bag`; Missing needs a note, warning only), `checkout`
    (`checked_out_at` + GPS, duration shown; *Complete* needs the check-in and keeps the check-out), *Missed* needs
    `missed_reason`; home medication reconciliation `hc_med_reconciliation` (nurse lists, doctor decides
    Continue / Stop / Change / New, New / Change need the prescription from the visit – `rec_line_id` –
    before *Mark reviewed*; the first visit can't be completed without the list or *No home medicines*; shown on the
    care-plan print). Tests: `test_homecare_route_planner_distance_and_clashes`,
    `test_homecare_checkout_bag_missed_and_home_medication`; test helper `hc_bag_ok(app, kind)` for check-ins.
- **Rules for OpenCode (from the 22 Dec review, standing):** one test per numbered rule in the plan, not only the
  happy path; reuse the existing engines (appointments, billing, EMR prescribing, `audit`, NEWS2) – never write
  bills or prescriptions directly; doctor acts need `emr_patients:consult`; never put secrets in `flash()`; outside
  URLs through `nphies.endpoint_problem`; Arabic, `API.md`, `DATABASE.md`, `merge.MOVE`; tests compute their own
  dates; temp files on D:; Jinja: an inner `{% for %}` hides the outer `loop` (copy `loop.first` first); don't commit
  – write the handover section and stop for Claude Code's review.
- **Biomedical, IT & Assets (BIT-1 … BIT-7, 23 Dec – OpenCode draft, reviewed and largely rebuilt by Claude Code):**
  module *Biomedical, IT & Assets* (`assets.py` register / acceptance / tags / contracts, `assets_pm.py` PM / work orders /
  recalls / disposal / depreciation / reports on the same `assets` blueprint – menus by `endpoints` lists –,
  `sw_licences.py`) and *Service Desk* (`helpdesk.py`). Menus granted by hand: `assets`, `asset_contracts`, `asset_pm`,
  `asset_recalls`, `sw_licences`, `asset_reports`, `helpdesk_biomed`, `helpdesk_it`. Rules (plan → *BIT*): acceptance gate
  (`assets.acceptable` / `acceptance_result`: every check, medical = electrical safety Pass + training); contracts approved
  by another user, one per kind per asset; PM due computed (`assets_pm.plan_due`), any failed check → asset Out of service +
  corrective work order, calibration needs calibrated test equipment (`calibration_valid`) + certificate, parts via
  `inventory.issue_fefo` from an `is_biomed` / `is_it` store; **any signed-in user** raises tickets (`helpdesk.new` /
  `mine` SIGNED_IN, ticket pages SELF_CHECKED by `may_see` / `may_work`), life-support *not working* = Critical, SLA
  computed (`sla_state`, Vendor / Parts hold pauses), Biomedical asset ticket → corrective work order, patient-safety flag →
  Quality incident (*Equipment / device*) + quarantine (repair can't pass until the incident closes) + NCMDR reference
  before closing, auto-close 3 days after resolution, header badge `helpdesk_header()`; licences never store full keys,
  seats ≤ licences unless `sw_licences:approve` + true-up; recalls match by manufacturer / model / serials and close only
  with every action; condemnation by a committee member other than the requester, disposal of a data-holding asset needs
  the wipe certificate; depreciation runs (ended months, once) reach the ledger only through `gl_post`. Uploads through
  `assets._save_upload` / `uploads.check` and `uploads.send`. Tests `test_bit1_*`, `test_bit2_*` … `test_bit7_*`,
  `test_bit_pages_in_arabic`. **OpenCode lesson (23 Dec):** it built BIT-2 … BIT-7 in one go without tests; pages called
  missing tables / functions (`inv_items`, `post_movement`, `uploads.save`) – always run the module's tests before the
  handover.
- **Housekeeping & facilities, report builder / MOH return, patient portal (23 Dec, built by Claude Code; user):**
  `facilities.py` (blueprint `fac` /facilities; module *Housekeeping & Facilities*, menus `fac_dashboard`, `hk_cleaning`
  view / create / edit / approve, `hk_linen`, `hk_waste`, `fac_rounds`; Service Desk menu `helpdesk_facilities` – team
  Facilities, a ticket on an asset opens a work order): HK-1 risk-based cleaning rounds (made on load, High-risk needs
  the whole checklist, inspection by another person → re-clean), HK-2 linen par / stock / soiled batches with thermal
  disinfection, HK-3 GCC waste (colour categories, 24 h storage flag, MWAN-licensed transporter manifest closed with the
  treatment certificate), HK-4 facility readings → corrective work order via `assets_pm.create_wo`, NFPA 110 generator
  tests. `bi_builder.py` (blueprint `bi` /reports/bi; BI menus `bi_builder` view / create / edit / confidential /
  export, `bi_moh` view / create / approve / print): catalogue-only report builder (`DATASETS`, `build_query` – never
  user SQL) and the monthly MOH statistical return (`moh_figures`, frozen at approval by a second person). `portal.py`
  (blueprints `portal` /portal – in `modules.PUBLIC_ENDPOINTS`, every page checks `session["portal"]` via
  `portal_required` – and `portaladmin` /front-office/portal, menu `portal_admin`): activation code from the front desk,
  lockout / idle, booking through `frontdesk.booking_problems`, results after the delay with held sub-categories, payment
  requests as `payment_links`, proxy for own children < 18 (`proxies` via `frontdesk.family`); its own `portal/base.html`
  (no staff shell), `static/portal.webmanifest`. All menus granted by hand.
- **Clinical and governance gaps (23 Dec, built by Claude Code; user):** I3 ICU bundles / sedation holds / monitor feed
  (`icu_bundles.py`, `icub`; feed key `ICU_DEVICE_KEYS`), RAD-1 … RAD-4 machine schedule / safety screening / dose /
  actionable-finding calls (`rad_safety.py`, `radx`; hooks in `imaging.step` start / complete and in Radiology
  authorisation), ONC2 radiotherapy / tumour boards / survival (`onc_ext.py`, `oncx`), PDPL breach register, hand-hygiene
  audits and accreditation self-assessment (`governance.py`, `gov`; menus `privacy_breaches`, `hh_audits`,
  `accreditation`; *Report a data breach* for every user), report-builder dataset *claims*, masked names on printed lists
  (Jinja `list_name`), portal discharge summaries / surveys / PROs (`portal_extras.py`, `portalx` public + `prodoc`; menu
  `patient_experience`). Rules in `IMPLEMENTATION_PLAN.md` → *I3 / RAD / ONC2 / PB / HH / AC / P-7…P-9*. New menus are
  granted by hand.
- **Front office gaps FO-1 … FO-6 (23 Dec, built by Claude Code; user: "develop FO-1 to FO-6"):** `frontdesk.py`
  (blueprint `fo` /front-office; Front Office menus `doctor_schedule` view / edit / print, `appointment_waitlist` view /
  create / edit, `appointment_referrals` view / create / edit, `noshow_report` view / edit / override; family / restrict
  endpoints on `patients` with the new action **`restrict`**; Privacy menu `restricted_access`; all granted by hand).
  `appointments.free_slots` = `frontdesk.slot_table` (weekday `doctor_sessions` else daily hours, minus booked,
  `schedule_blocks` / approved HR leave of the doctor's login, past); `appointments._save` runs
  `frontdesk.booking_problems` (server slot check, telemedicine only in Telemedicine sessions when the doctor has
  sessions, no-show block, referral valid / unused) and warns on Pending leave. Affected bookings page cancels as
  `cancel_source = 'Hospital'` (never a no-show). Waitlist: a cancellation / no-show / move of a future Scheduled slot
  flashes the matching entries (`freed_slot`, Urgent first) → offer (held `waitlist_hold_minutes`) → book through the
  normal rules. Family: `patient_family_links` both directions (`REVERSE`), *Register a family member*
  (`patients.create?family_of=&relation=` pre-fills, `link_after_register`), dependant policy copy. Restricted records:
  `patients.restricted` VIP / Confidential; `frontdesk.restricted_gate` (before_request after the menu check, `GATED`
  endpoints) lets in the care team (`in_care_team`: today's / open visit or booking of the user's doctor, assigned
  nurse), `patients:restrict` holders or an 8-hour break-the-glass (`fo.break_glass`, SIGNED_IN; `patient_access_breaks`,
  audited), report `fo.access_report`. No-shows (MOH Mawid): No-show only after the slot time; cancelling within
  `cancel_cutoff_hours` = late cancellation; `no_show_block` computed (limit in window → block days from the last;
  `no_show_overrides` lifts it); walk-in / ER never blocked. Tests `test_fo1_*` … `test_fo6_*`, `test_fo_pages_in_arabic`.
- **Ambulance review fixes (22 Dec, Claude Code, after OpenCode's AMB-2 to AMB-7):** an outbound transfer (ER / ICU /
  NICU / IP) is dispatched only with the receiving physician, acceptance time and consent (`request_problems`,
  `ambulance.request_update`); a level below the RSTP suggestion needs `level_reason`; isolation comes from
  `patient_isolations`; a diversion needs the reason, the 1937 reference and `divert_to`, and the trip carries on;
  a controlled medicine needs a witness; `charge_trip` leaves a contract-held order unbilled and bills a trip
  without a visit as a self-pay invoice (`charge_bill_id`); the ER records outside-ambulance handovers
  (`er.ems_handover`, `er_ems_handovers`, SRCA 997 / other hospital / private EMS, ATMIST).
- **Ambulance & Fleet (AMB-2, 22 Dec):** transport requests (`amb_requests`, AMR…; source ER / ICU / NICU / IP
  transfer out, inpatient discharge, inbound referral, intra-campus, event standby; urgency Life-saving < 24 h /
  Urgent / Routine; level BLS / ALS / Critical care; MRC / EHALA and 1937 references; receiving physician and
  acceptance, consent, unstable reason, oxygen / ventilator / incubator / isolation needs) and the dispatch board
  (`amb_trips`, AMT…; Dispatched → At pick-up → Patient loaded → Arrived → Handover done → Back in service, or
  Cancelled / Diverted with reason and 1937 reference). `amb_vehicles.service_level` (BLS / ALS / Critical care,
  default BLS, `EXTRA_COLUMNS`). A vehicle is assignable only when active, *Available*, no active trip, its latest
  shift check is *Pass* and its level covers the request; the vehicle follows the trip (*On trip* ↔ *Available*).
  Requests are prefilled from ER *Transferred out*, IP discharge *Referred to another hospital* / home transport, and
  ICU / NICU *Transferred to another hospital*. Crew is a free-text note until AMB-3 links the roster. Tests:
  `test_ambulance_request_dispatch_board_flow`, `test_ambulance_request_prefill_from_er_transfer`; app-wide checks
  passed; full suite 378 passed (22 Dec). Arabic complete.
- **Ambulance & Fleet (AMB-3, 22 Dec):** EMS staff profiles (`amb_staff`: role Driver / EMT / Paramedic / Nurse /
  Physician, ICU / NICU flags, driver licence and expiry), shift rosters (`amb_crew_shifts`, AMCR…, one Active per
  vehicle / date / shift; `amb_crew_members` with the override reason / by / at) and the crew snapshot at dispatch
  (`amb_trip_crew`). Competence on the roster: SCFHS licence (identity), BLS / ACLS / PALS / NRP from HR training,
  driver licence expiry; an expired item blocks unless a holder of the new `override` action gives a reason
  (audited). Composition: BLS driver + EMT / paramedic, ALS paramedic, critical care paramedic + physician or ICU
  nurse, neonatal NICU nurse + incubator vehicle (`amb_vehicles.has_incubator`, `EXTRA_COLUMNS`). Test:
  `test_ambulance_crew_roster_competence_and_dispatch`; app-wide batch 39 passed. Arabic complete.
- **Ambulance & Fleet (AMB-4, 22 Dec):** patient care record (ePCR) per trip - `amb_transfer_records`,
  `amb_transfer_vitals`, `amb_transfer_medicines`, `amb_transfer_events`. IFCT pre-transfer checklist with oxygen
  sufficiency (flow × time + 30 % reserve), RSTP score and suggested level, en-route NEWS2 observations (reusing
  `ews.news2`) with incubator temperature, medicines with a controlled-drug witness, events and the ISBAR / ATMIST
  handover signature. Critical care can't reach *Patient loaded* on an incomplete checklist; *Handover done* needs
  the signed handover; printable bilingual record. Test: `test_ambulance_epcr_transfer_record_flow`; app-wide batch
  55 passed. Arabic complete.
- **Ambulance & Fleet (AMB-5, 22 Dec):** vehicle stock and transport charges - a stock sub-store per vehicle
  (`inv_stores.is_ambulance`, `amb_vehicles.store_id`) with levels, expiry flags, restock transfers from the General
  Main Store and a restock request for short linked checklist items (`amb_checklist_items.item_id`); medicines
  given en route are issued first-expiry-first from the vehicle store (`amb_transfer_medicines.item_id`). On *Back
  in service* the transport service (AMB01 / AMB02 / AMB03, seeded under an Ambulance category) is posted on the
  visit (IP account or an *Ambulance* bill, AMB numbers; retry from the request, `amb_trips.charge_order_id`).
  Reuse: `open_visit` moved to `encounters.py`, `bill_order` to `billing.py`. Test:
  `test_ambulance_vehicle_stock_and_transport_charge`; ambulance + dialysis + app-wide batch 59 passed. Arabic complete.
- **Ambulance & Fleet (AMB-6, 22 Dec):** fleet maintenance, fuel and compliance - maintenance plans by km / days
  with due detection, work orders (`amb_work_orders`) that take the vehicle out of service while open (optional
  supplier-invoice link), fuel log with cost per km and a monotonic odometer, accidents (`amb_accidents`) that also
  open a Quality incident, and terminal disinfection after an isolation trip (`amb_disinfections`,
  `amb_vehicles.needs_disinfection`). Trip start / end km, MVPI and operating-permit expiry. Dispatch refuses an
  expired document, a due plan, an open work order or an uncleared disinfection. Test:
  `test_ambulance_fleet_maintenance_fuel_accidents_and_disinfection`; ambulance + dialysis + app-wide batch 60 passed.
  Arabic complete.
- **Ambulance & Fleet (AMB-7, 22 Dec):** reports and KPIs - `/ambulance/reports` for a date range: response / trip times (average / median), life-saving within 24 h, volumes by level / source / destination, cancellations and diversions, per-vehicle utilisation / readiness / downtime / fuel + maintenance cost per km, crew hours and deterioration events. CSV export (formula-safe, audited) and a printable report under the `print` action. Test: `test_ambulance_reports_and_kpis`; ambulance + dialysis + app-wide batch 61 passed. Arabic complete. **The AMB module is complete (AMB-1 to AMB-7); full suite 383 passed (43 min 28 s, 22 Dec).**
- **Home Healthcare (HHC-1, 22 Dec):** `homecare.py` (blueprint `homecare` /homecare, menu *Home Healthcare*, view /
  create / edit / print, granted by hand) – two separate modules with Telemedicine (user, 22 Dec). Enrolment with a
  signed consent (required), care level, doctor / coordinator and Active / On hold / Discharged state; one active
  care plan (goal, visits per week, optional Service Master service); scheduled visits per clinician, check-in,
  completion with a note and vital signs scored by NEWS2 (raised risk shown as an alert), missed / cancelled;
  printable care plan. Discharge closes the plan and cancels open visits. Tests:
  `test_homecare_enrolment_plan_visits_and_discharge`, `test_homecare_and_telemedicine_pages_in_arabic`; Arabic complete.
- **Telemedicine (TM-1, 22 Dec):** `telemedicine.py` (blueprint `telemedicine` /telemedicine, menu *Telemedicine*) –
  sessions booked by patient MRN (Video / Phone, time, doctor, reason, meeting link), consent recorded before
  starting, consultation note / recommendation / follow-up to end, cancel / no show, printable summary. Test:
  `test_telemedicine_session_consent_and_notes`.
- **Dietary & Nutrition (DIET, 21 Dec; fixes the same day):** `dietary.py` (blueprints `dietary` /dietary menu `dietary` view /
  create / edit / print, granted by hand; `dietdoc` /emr/diet on `emr_patients`; `dietmeal` /nursing/meals SELF_CHECKED):
  14 seeded `diet_types`; diet orders by the **doctor** from the EMR (start at once), by a **nurse** for a named doctor
  (`diet_order_requests` → the dietitian accepts / rejects), by the **dietitian** under protocol (a change of an existing
  diet waits for the doctor's confirmation on the EMR, or applies at once with phone confirmation + read-back); the
  admission-orders diet (`admission_requests.diet_*`) starts at ADT admission (`apply_request_diet`); food allergies are
  matched to `ALLERGEN_GROUPS` (`allergen_groups`) and every matched group must be in the order's `exclusions` (others
  need the allergy note); NRS-2002 screening as published (`nrs2002`, ≥ 3 at risk stored as High, not at risk →
  `next_due` + 7 days, board state *Re-screen due*); kitchen trays with allergens / exclusions, tray card, production
  sheet, intake %; extra food (follows the diet, not while NPO) and companion meals (`meal_requests`, doctor or nurse);
  outpatient nutrition counselling (`nutrition_consults`: EMR referral → dietitian → printed advice); nurses see the diet
  on the ward list (`diet_of`). Errors: `_refuse(errors, back)` flashes all, refuses with the first.
- **Laboratory quality control (LQC, 21 Dec):** `lab_qc.py` (blueprint `labqc` /service/lab/qc, menu `lab_qc` view /
  create / approve in Service Management → Laboratory, granted by hand; templates in `templates/lab/`): control lots
  (approve), QC runs (create) → `westgard(current, history)` / `run_status`, corrective action required before the next
  run, `lj_svg` chart; `qc_problem(db, parameter_ids)` gate called by `diagnostics._qc_blocked` in `authorise_result` for
  Laboratory (no run within `validity_hours` or latest Rejected → refused; `qc_override` reason by `lab_qc:approve`,
  audited `qc_override`; no lots = not checked); EQA (`lab_eqa`, |SDI| ≤ 2 or within range = Acceptable); turnaround report.
- **HR6 separation (21 Dec):** `hr_exit.py` (blueprint `hrexit` /hr/separation, menu `hr_exit` view / create, granted by
  hand; `hrexit.resign` SIGNED_IN from My HR): notice check (indefinite contracts: 30 days employee / 60 employer, else a
  note), end of probation only within probation; flow `separation` = HR (not the leaver; line managers see leavers on My
  team); clearance `CLEARANCE` all required before settlement; exit interview; `eos_award` (Art. 84 half month × first 5
  years + a month after; Art. 85 resignation 0 / ⅓ / ⅔ / full; none in probation; full with an Art. 87 reason) and
  `settlement_figures` (salary days, annual balance encashed at monthly ÷ 30, loans, other deductions); settlement approved
  by another `hr_payroll:approve` user, paid → HR file Terminated, `users.active` / `can_login` 0, loans Settled; ledger
  source `settlement`. **HR & payroll (HR1–HR6) complete.**
- **HR5 performance / development (21 Dec):** `hr_perf.py` (blueprint `hrperf` /hr/performance, menu `hr_perf` view /
  create / approve, granted by hand; `hrperf.my_hr` SIGNED_IN; `hrperf.letter` SELF_CHECKED – own issued letter or
  hr_perf view): appraisal cycles (one appraisal per active employee with a manager), the manager rates `COMPETENCIES`
  1–5 (`overall_label`), employee acknowledges, HR closes; probation review (manager recommends, HR decides; an extension
  ≤ join + 180 days; Confirm sets `probation_confirmed`); training / CME with expiring certificates; disciplinary actions
  (approve, not yourself) acknowledged on My HR; letters requested on My HR, issued by HR, bilingual print (salary
  certificate shows the salary in force).
- **HR4 payroll (21 Dec):** `hr_payroll.py` (blueprint `hrpay` /hr/payroll, menu `hr_payroll` view / create / approve
  by endpoints, granted by hand; `hrpay.my_payslips` SIGNED_IN): run per month → `build_run` / `compute_slip` (days
  worked ÷ days in the month for a joiner (calendar days, 21 Dec fix), `leave_deductions`: paid % of each type, sick `sick_share` 30 full / 60 at 75 % / then unpaid per calendar
  year; overtime hours × (monthly ÷ 240 + 0.5 × basic ÷ 240); loan instalments; `gosi()` floors 1,500 / 400, ceiling 45,000,
  9.75 % / 10.75 % and 11.75 % / 12.75 %, non-Saudi 2 % employer); payslips are rebuilt while Draft (ids change); flow
  `payroll` HR → Finance; paid reduces loan balances; WPS CSV; payslip print; loans flow `loan`. Ledger (`gl_post`):
  `payroll` (salaries = gross − leave / other deductions, + employer GOSI; accrued = net + both GOSI; loans back to
  1250), `payroll_paid` (accrued → bank), `hr_loan` (1250 ← bank). HR2 shows payroll actuals per department.
- **HR3 recruitment (21 Dec):** `hr_recruit.py` (blueprint `hrrec` /hr/recruitment, menu `hr_recruit` view / create /
  approve by endpoints, granted by hand; `hrrec.my_interviews` SIGNED_IN for panel members): requisition (`vacancy` =
  posts − holders − other open requisitions; above it only as *New post*; flow `requisition` line manager → HR →
  Finance), candidates, interviews (panel ids, `my_interviews` scorecard per `CRITERIA`), offer (range check unless
  justified, probation ≤ 180; flow `offer` HR → Finance; accepted / declined), onboarding `needed_items` (SCFHS licence for
  clinicians / nurses, Iqama for non-Saudis), *Create the employee* = `users` row without login (role receptionist,
  `can_login` 0) + HR file (position, probation end) + salary from the offer; requisition Filled at its headcount.
- **HR2 workforce plan / budget (21 Dec):** `hr_plan.py` (blueprint `hrplan` /hr/workforce, menu `hr_budget` view /
  create / approve, granted by hand; Finance role of the approvals engine = `hr_budget:approve`): positions per
  department, `hr_profiles.position_id` (department taken from the position, must match), department budgets (kind
  `budget`: HR → Finance), `department_figures` (posts, filled, vacant, committed cost = salary × 12 + employer GOSI –
  `employer_gosi_rate` 2 % / 11.75 % / 12.75 % on basic + housing capped 45,000 –, Saudization with the half count
  below SAR 4,000, over-budget flag).
- **HR1 staff file / approvals / leave (21 Dec):** `hr.py` (blueprint `hr` /hr, module *Human Resources*, menus
  `hr_staff` view / edit and `hr_leave` view / create / approve by endpoints, granted by hand; `hr.my_leave` and
  `hr.my_team` are SIGNED_IN_ENDPOINTS, links in the user menu). Employees stay Personnel → Employees (`users`); HR adds
  `hr_profiles` + `hr_salaries` (`salary_on`). Approvals engine for every HR request: `APPROVAL_FLOWS[kind]` (levels;
  Line manager skipped without a manager), `start_approvals`, `current_step`, `may_decide` (line manager = the HR file's
  manager; other roles by `ROLE_PRIVILEGE`; never your own), `decide_step`, `approvals_trail`. Leave: `leave_problem`
  (type, dates, overlap, annual balance 21 / 30 after 5 years pro rata in the joining year + adjustments, yearly caps,
  maternity not for men), line manager on *My team* then HR on `hr.leave`; `expiring` (ID / Iqama, passport, contract,
  probation within 60 days). Plan HR2–HR6 in `IMPLEMENTATION_PLAN.md` (budget, recruitment, payroll, performance,
  separation).
- **Financial statements / VAT return (GL4, 21 Dec):** `gl_reports.py` (blueprint `glreports` /finance/statements on menu
  `gl_reports` by endpoints): `income_statement(db, from, to, cc)`, `balance_sheet(db, at)` (profit not yet closed added to
  equity, `balanced` flag), `vat_return(db, from, to)` – ZATCA boxes (`VAT_BOXES` 1–13) from bills by
  `einvoice.line_category` (S → box 1, citizen healthcare VATEX-SA-HEA → box 2 with VAT the state bears, medicines → box
  3), approved supplier invoices and paid petty vouchers (box 7 / 10), ledger 2200 / 1400 movement shown as a check.
  **Finance & GL (GL1–GL4) complete.**
- **Stock cost / bank reconciliation / close checklist (GL3, 21 Dec):** `gl_post` source `stock_day` (one journal per
  day: owned batches' consumption at cost excl. purchase VAT → `cogs`, adjustments → `stock_adjust` 5110, stock entries →
  `stock_opening`; GRN / returns / transfers left out; consignment invoices → `cogs`; petty top-ups → `petty_replenish`
  bank); `gl.bank_rec` (gl_journals; approve to save: tick lines → `gl_lines.reconciled_on`, difference needs a note,
  `gl_bank_recs`); `gl.close_checklist` on the periods page (`CLOSE_CHECKS`, only drafts block the close). `seed_gl`
  adds starter-chart accounts added later when their code is free.
- **Automatic ledger postings (GL2, 21 Dec):** `gl_post.py`: `sweep(db, user_id)` (route `gl.postings` *Post pending
  documents*, gl_journals:approve; worker job `gl_post`, hourly) – per source document a *target* (account → net debit)
  from its current state, minus what is already posted for `source` / `source_id` → a delta journal posted at once
  (re-run posts nothing, a change posts the difference, a cancelled bill its reversal); only documents whose fingerprint
  changed (`gl_doc_state`); closed period → first open period after it (narration names the date); unmapped rule →
  `gl_exceptions` (state forgotten so it is looked at again), never an error – each document in `SAVEPOINT gl_doc`, any exception caught; automatic journals can't be reversed by hand (correct the document); a rule's account can't be deactivated; next year's periods always exist. Bill target: receivable by payer
  (patient share / insurer / company) = net, revenue by line kind excl. VAT (`einvoice.line_category` when e-invoicing is
  on), discount contra revenue, VAT output. Rules editable on the page (`gl_posting_rules`, seeded by `seed_gl`).
- **General ledger core (GL1, 21 Dec):** `gl.py` (blueprint `gl` /finance/ledger; Finance menus `gl_journals` view /
  create / approve, `gl_reports` view, `gl_accounts` view / edit – by endpoints, group *General Ledger*, granted by
  hand): `seed_gl` (at migrate: starter chart with Arabic names when empty, cost centres from departments, this year's
  periods – `gl_periods.period` PK so re-seeding adds nothing); `create_journal(db, day, narration, lines, source,
  source_id, post, user_id)` (balanced, postable active accounts, open period via `period_problem`); Draft → Posted by
  another user (approve), Draft → Cancelled (no hard delete), Posted → reversed by a new posted journal; ledger,
  trial balance (`balances`), periods close / reopen (no drafts left). GL2 postings must be a sweep, not hooks in
  recalc (see the plan). `receipts.number_payments` skips mode `Advance` rows (internal transfers).
- **Petty cash (FA5, 21 Dec):** `pettycash.py` (blueprint `pettycash` /finance/petty-cash, menu `petty_cash` view /
  create / approve in Finance, granted by hand): funds (approve) per custodian with imprest and single-voucher limit;
  custodian's vouchers (PCV…, receipt number, not above cash in hand; above the limit Pending until another person
  approves); replenishment claim (PCR…) paid / returned by finance (not the custodian) → vouchers Replenished; cash
  counts with a difference note.
- **Finance module / card & bank reconciliation (FA4, 21 Dec):** `reconcile.py` (blueprint `recon`
  /finance/reconciliation, module *Finance*, menu `finance_recon` view / create / approve, granted by hand): card
  settlement per day / terminal vs `card_total` (Card payments of patients + Card advances; variance needs a note);
  bank deposits (DEP…) of Received cashier shifts (cash counted − float; `cashier_shifts.deposit_id`, once each),
  confirmed Credited with the bank reference (approve); bank accounts with a Saudi IBAN check (approve).
- **Corporate credit (FA3, 21 Dec):** `corporate.py` (blueprint `corporate` /billing/corporate, menu
  `corporate_accounts` view / create / edit in Front Office, granted on upgrade to `ins_claims` view holders): payer
  Corporate on the visit form needs a company (`encounters.corporate_id`, `read_form(..., keep_corporate=)` skips the
  credit check when an edit keeps the company) and `credit_problem` (inactive, on hold, open balance ≥ credit limit);
  `billing.recalc` copies it to `bills.corporate_id`; statements (CST…, due after credit days) of unpaid bills not on
  another statement; company payment allocated oldest first as `payer = 'Company'` payments (no receipt number, not on
  shifts); ageing by due date; statement print.
- **Patient advances (FA2, 21 Dec):** `advances.py` (blueprint `advances` /billing/advances on menu `billing`):
  deposits on account (ADV…, on the cashier's shift; billing:create), applied to unpaid non-IP bills as payments of mode
  `Advance` + `advance_allocations` (billing:edit), `billing.cancel` returns the Advance part to the balance (negative
  allocation + payment) and refunds only the rest; refund of the unused balance (billing:cancel; reason; cash refund
  limit; above `refund_approval_limit` Pending for a supervisor ≠ requester, `advances.decide`); `cashier.totals` counts
  advances and leaves `Advance`-mode payments out; `cashier.change_mode` refuses Advance payments; both tables in `merge.MOVE`. Forms read amounts
  with `request.form.get(k, type=finite_float)` (`finite_float('')` raises).
- **Receipts / discount authority (FA1, 21 Dec):** `receipts.py` (blueprint `receipts` /billing/receipts on menu
  `billing`): `number_payments` (called by `billing.recalc`) gives patient payments RCT… and refunds RFV… numbers;
  `receipts.receipt` bilingual print (COPY on reprint, audited); `discount_problem` (per-user `discount_authority`,
  `billing:approve` unlimited, fail open unless `discount_authority_required`), discount reason required
  (`bills.discount_reason`; tests send `discount_reason`); `refund_mode_problem`: refunds above `cash_refund_limit`
  (default 5000) not in cash (bill cancel and line cancel); setup on `receipts.authority`.
- **Line cancellation / cashier shifts (BC / CS, 21 Dec):** `bill_cancel.py` (blueprint `billcancel`
  /billing/cancellations on menu `billing`, new action `approve`): one line of a Services / Consultation / Pharmacy bill
  (`line_problem`: not started work, no active claim, not the only line, not the consultation fee) → reason list
  `bill_cancel_reason`; within `refund_approval_limit` (default 500) and same-day bill, or by a `billing:approve` user, it
  runs at once, else Pending for another supervisor; `execute` removes the line (kept in `bill_line_cancellations`),
  returns dispensed stock, cancels the order / medicine back to Pending, recalc, refunds the excess, ZATCA credit (381) +
  reissue (388). Report + CSV on `billcancel.index`. `cashier.py` (blueprint `cashier` /billing/cashier, menu
  `cashier_shifts` view / create / edit / approve; view + create granted on upgrade to `billing:create` holders):
  shift open (float) → `billing.recalc` stamps the user's new Patient payments with `payments.shift_id` → close with
  cash counted (variance note) → Submitted → finance (not the cashier) Received / Returned; Z-report `cashier.view`;
  `require_cashier_shift` gate in `pay_bill`; `change_mode` (edit) with a reason in `payment_mode_changes`, refused once
  Received or for insurer payments.
- **Oncology (ONC, 21 Dec)** (`oncology.py`, blueprint `onc` /oncology, module *Oncology*, menu `oncology` view /
  create / edit / verify / administer / print, granted by hand; new action `administer`): `onc_episodes` (from an HP2
  cancer case or typed; TNM AJCC 8th, stage group, ECOG, intent, MDT decision) → `onc_plans` (one active regimen) →
  `onc_cycles` ordered on an open visit / admission: BSA Mosteller, CrCl Cockcroft–Gault (creatinine µmol/L), carboplatin
  Calvert (GFR ≤ 125), rounding (oral to 50 mg), dose % with reason, `max_dose` cap, lifetime `cumulative_limit`
  (per m² / total; override with reason), labs within 72 h meeting the regimen's ANC / platelets / CrCl / bilirubin (else
  delay or override), consent, oral lines need `onc_education`; allergy / interaction checks with override reasons; each
  drug → `emr.insert_medication` (pharmacy dispenses / bills). `onc.verify`: another user re-enters BSA and chemotherapy
  doses (±5 %, doses hidden on the page) → cycle + medications Verified; `clinpharm.dispense_problem` blocks oncology lines
  until then, the CP1 queue leaves them out and redirects; the MAR leaves them out and refuses them. `onc.give`: per line
  and day, second licensed user + six checks, vesicant patency, IT confirmation (vinca never IT); a fully given line stops
  its medication, an all-oral cycle is Given at verification, ordering the next cycle stops the earlier ones'. Toxicity
  (CTCAE v5, grade ≥ 3 prompt), RECIST response, adherence, treatment summary print; regimen library (8 seeded) on
  `onc.regimens`; `drug_generics.hazardous` seeded (NIOSH names).
- **Histopathology HP2 (20 Dec):** organ synoptic templates (`path_templates` / `path_template_fields`, seeded GEN,
  breast with ER / PR / HER2 / Ki-67, colorectal, prostate, lung, thyroid, endometrium; `synoptic_problems` blocks
  sign-out on an empty Required element); malignant cases need ICD-O-3 topography / morphology (/2 or /3) and a
  different pathologist's *Agree* (`path_reviews`); an *unexpected* finding needs a read-back call (`path_calls`); a frozen
  section needs `frozen_concordance`; sign-out of a malignant case writes `path_cancer_cases` (Saudi Cancer Registry
  notification, tumour board decision, CSV `pathology.cancer`); working-day turnaround against `path_tat_targets`
  (`tat_of`, `pathology.turnaround`); `path_images` on the case and print.
- **Microbiology MB2 (20 Dec):** `micro.report(kind)` interim (no growth so far, refused once there is an isolate) /
  preliminary (a positive blood / CSF needs a read-back call in `micro_calls` first) / final (no-growth final only after
  `micro_incubation` hours or the entered no-growth hours; after `micro.amend` the final is *Amended*); each is a
  `micro_reports` version and the EMR result lists the earlier ones. `micro.reading`, `micro.bottle` (time to positivity),
  `micro.call`; *Incubation due* tab. Susceptibility form = the organism group's panel (`panel_for`), intrinsic R
  pre-filled, cascade (`apply_cascade`: reported only if the trigger is R unless `forced`); `bug_drug_mismatches` on the
  case and the stewardship queue (`micro_antibiotics.generic_id`, matched by name at seed). Rules editable on `micro.setup`.
- **Payer contracts, eligibility, prior approval (PC, 20 Dec)** (`contracts.py`, blueprint `contracts`
  /master/payer-contracts, menu `payer_contracts` view / create / edit in Master, granted on upgrade to `price_lists`
  holders; `contracts.desk` SHARED for `billing` / `ins_preauth`, link on Billing). **Fail open:** no contract / no rule =
  old behaviour. `contract_for` (plan, then company) + `rule_for` / `approval_needed(db, e, service, medicine, amount)`;
  ER never held (`Notify`). Hooks: `orders.place_services` → `flag_orders` (every service path); `emr.insert_medication`
  → `flag_medication` (OP only; `clinpharm.dispense_problem` blocks Required); `billing.new` refuses held orders and offers
  *Request approval* (`create_order_preauth`: pre-auth + `insurance_preauth_items`) / *Bill as cash* (`bill_as_cash`, Self
  pay bill); `preauth.decide` per-item for Partly approved + `apply_item_decisions` (split on partial qty; also from NPHIES
  full approve / reject); desk: deemed approval after 60 minutes (CHI), IP Required / ER Notify → pre-auth, emergency
  admission notifications, OP medicine approval numbers. Eligibility: `patients` create / edit → `check_patient` after the
  commit (NPHIES `check_eligibility` wrapped, else `local_eligibility`); visit form shows it, Ineligible → Self pay default,
  Insurance needs `eligibility_override`. ADT admit: `admission_problem` (planned + *Inpatient admission* rule needs an
  approved pre-auth without items), `after_admission` links it or drafts the emergency notification (`admissions.preauth_id`).
  Rehab holds insured OP lines only when `approval_needed`. **Patient share (PS, 21 Dec):** `payer_contract_shares`
  per care type (`contracts.SHARE_TYPES`; CHI ceilings in `CHI_SHARE` checked by `share_problem`, *Fill CHI maximums*);
  `billing.recalc` → `apply_share` sets `bills.patient_share` (% of net, capped per visit across bills of the same
  `share_care`; ER exempt; IP = Inpatient rule; Pharmacy bill = Outpatient medicines; OP = `encounters.share_category`
  from the visit form, default Specialist (referred)); fail open. `payments.payer` (remittances post Insurer);
  `share_figures` / Jinja `bill_share(b)` (bill lines, cashier default = patient due); claims claim the insurer share only
  (`ins_due` in `insurance.claimable_bills`); NPHIES claim items carry `extension-patientShare`.
- **Rehabilitation (RH, 20 Dec)** (`rehab.py`, blueprint `rehab` /rehab, module *Rehabilitation*, menu `rehab` view /
  create / edit / print, granted by hand; doctor `rehabdoc` /emr/rehab on `emr_patients`, chart bar *Refer to
  rehabilitation*): referral lines = service × units per session × sessions, ordered as qty = units × sessions
  (`place_services(repeat=True)`, IP posted); billed / done / pending per line (`lines_of`); a session needs a billed
  session left. Insured OP visits: lines wait (`approval_status = 'Awaiting'`); `rehab.approvals` (SHARED: `billing` or
  `ins_preauth` create; link on Billing) records approved sessions, the payer's amount and approval number → insurance
  Services bill at that amount (`_post_order`), the rest on a self-pay bill or dropped. Assessments (pain, Barthel
  all-or-none, FOIS), goals, sessions, appointments against a line and / or a room (capacity, therapist clash, sessions
  left to book; series), day board, rooms, discharge (needs the discharge assessment), summary print.
- **Medical records (MR, 20 Dec)** (`medrecords.py`, blueprint `mr` /records, module *Medical Records*, menu
  `medical_records` view / create / edit / approve / release, granted by hand; doctor side `mrdoc` /emr/my-records on
  `emr_patients`, link *My incomplete records* on the EMR patient list for logins with a doctor): chart deficiencies
  computed (`DEFICIENCY_SQL`: closed OP / ER visit without diagnosis, note pending verification, discharge advised
  without verified summary, discharged admission without diagnosis, verbal order pending, death not certified), per
  doctor, delinquent after 30 days; coding queue (closed / discharged, last 90 days) with the coder's abstract
  (`mr_coding`, ICD-10 checked, clinician's diagnoses untouched) and queries (`mr_queries` Open → Answered by the doctor
  → Closed; coding refused while one is open); release of information (`mr_roi_requests`, due 30 days – PDPL; a third
  party needs the authorisation reference, court / police the order reference, a deceased patient's records go to the
  next of kin; approve → release with delivery and pages).
- **Mortuary (MO, 20 Dec)** (`mortuary.py`, blueprint `mortuary` /mortuary, module *Mortuary*, menu `mortuary`
  view / create / edit / verify / release / print, granted by hand): one `mort_deaths` per patient; *Deaths to register*
  is computed (`PENDING_SQL`: ER disposition Deceased, IP `discharge_type = 'Death'`, neonatal death, ICU / NICU Died,
  `patient_status = 'Deceased'` – those flows are unchanged); registering sets the patient Deceased; brought in dead by
  MRN (medico-legal). WHO medical certificate of cause of death (Part I a–d + ICD-10 checked against `icd10_codes`,
  Part II, manner, pregnancy for women 10–54) by `verify`; corrections need a reason (`mort_corrections`). Non-natural /
  undetermined manner = medico-legal → police report + hold; autopsy. Body: `mort_slots` (one body per slot, partial
  unique index), tag (Code 128), move, release (`release_problems`: hold, requested autopsy, uncertified natural death).
  Bilingual certificate print, deaths report + CSV.
- **Microbiology & antibiogram (MB, 20 Dec)** (`microbiology.py`, blueprint `micro` /service/microbiology, menu
  `microbiology` view / create / authorise / print in Service Management → Laboratory; view + create granted on upgrade to
  Result Entry holders, authorise by hand): cases from billed lab orders of sub-category Microbiology (starter MB01–MB03;
  `micro_organisms` / `micro_antibiotics` seeded, editable on `micro.setup`); Gram stain, isolates (significance, alert
  markers MRSA / VRE / ESBL / carbapenemase …), susceptibility S / I / R entered (breakpoints licensed – not computed)
  with a *report to clinician* tick; preliminary (positive blood / CSF needs `called_to`) and final reports write the
  order's `diag_results` (only reported antibiotics). `micro.alerts` and `micro.antibiogram` (CLSI M39 first isolate,
  < 30 flagged, CSV) are SHARED_ENDPOINTS for `microbiology` or `infection_control`. `lab.entry` refuses an order with a case.
- **Histopathology & cytology (HP, 20 Dec)** (`pathology.py`, blueprint `pathology` /service/pathology, menu
  `histopathology` view / create / authorise / print in Service Management → Laboratory; view + create granted on upgrade
  to Result Entry holders, authorise (sign-out) by hand): cases from billed lab orders whose service sub-category is
  Histopathology / Cytology (`seed_pathology` adds the Cytology sub-category and HP02 / CY01–CY03 when the codes are free);
  `path_cases` S… / C… → parts, gross + blocks (routine H&E per block), slides (special / IHC / recut / cytology),
  frozen sections, bench steps, report (synoptic key: value lines; Bethesda categories), sign-out writes the order's
  `diag_results` (Authorised, one level → EMR unchanged), addenda / amended reports update it; archive locations and
  loans. `lab.entry` refuses an order that has a case.
- **Clinical pharmacy CP1 (20 Dec)** (`clinpharm.py`, blueprint `clinpharm` /pharmacy/verification, menu
  `pharmacy_verify` view / verify / edit in Pharmacy – view + verify granted on upgrade to Inpatient Panel holders):
  `medications.verify_status` (NULL waiting → Verified / Clarification needed / Rejected; pre-CP1 orders marked Verified
  at upgrade) – no change to the five order-creating paths (they set `dispense_status`, the queue reads NULL
  `verify_status`). Queue (IP first, minutes waiting, STAT / high-alert / LASA), review page (allergies, overrides on
  record, other active medicines, weight, latest creatinine – information only), interventions (`pharm_interventions`,
  prescriber response, acceptance rate). Gate `compliance_settings.require_rx_verification` (off by default, switched on
  the queue page): `clinpharm.dispense_problem` blocks unverified lines in both panels; a Rejected line is never dispensed
  or given; MAR *Given* for an unverified order needs `unverified_reason` (logged `mar_unverified`). Badges via Jinja
  `VERIFY_BADGE` / `rx_verification_required()`. `drug_generics.high_alert` / `lasa` on the Generic Master.
  **CP2** patient's own medicines (`pom.py`, blueprint `pom` /emr/own-medicines on `emr_patients`; pharmacist side
  `clinpharm.pom` / `pom_verify` / `pom_dispose`): `pom_items` – the doctor records each medicine with Continue / Hold /
  Stop (admission reconciliation; decision changeable until checked); the pharmacist verifies (checks ticked, storage,
  not expired) or rejects; a continued verified one becomes an IP medication with `supply = "Patient's own"`
  (`dispense_status` NULL → not in the IP panel; MAR badge, no "not issued" warning); disposal Returned to patient
  (receiver) / Destroyed (witness = another user) stops that order. Link *Patient's own medicines* on the IP chart bar.
  **CP3** controlled drugs (`controlled.py`, blueprint `controlled` /pharmacy/controlled, menu `controlled_drugs` view /
  create, granted on upgrade to Inpatient Panel holders): `drug_generics.controlled` (Narcotic / Psychotropic /
  Controlled, Generic Master); register = `stock_moves` of a store + item with running balance vs batches on hand;
  `cd_wastage` and `cd_counts` (witness = another user, `controlled.witness_problem`; a count that differs needs a note).
  Dispensing a controlled item needs `cd_witness_<mid>` (stored `bill_items.cd_witness_id`, audit `cd_issue`); MAR
  *Given* of a high-alert or controlled medicine needs `double_check_by` (`mar.needs_double_check`, Jinja
  `double_check_needed` / `double_check_users`).
  **CP4** compounding (`compounding.py`, blueprint `compound` /pharmacy/compounding, menu `pharmacy_compounding` view /
  create / verify / release – granted on upgrade to Inpatient Panel holders; doctor side `tpndoc` /emr/tpn on
  `emr_patients`, link *TPN* on the IP chart bar): `cmp_orders` IV admixture (for an IP IV medication) / TPN (per kg)
  Requested → Verified (note required with TPN warnings) → Prepared (ingredients + lots) → Released (checked by another
  person, `expires_at` from `bud_hours`) / Cancelled; label print. `tpn_figures` computes volume, rate, kcal (4 / 3.4 /
  10 per g), GIR, osmolarity (dextrose g × 5 + AA g × 10 + cation mEq × 2 per L; peripheral > 900 flagged) and the
  Ca (mEq/L) × PO4 (mmol/L) > 200 screen.
  **CP5** (`protocols.py`): PCA – doctor `pcadoc` /emr/pca on `emr_patients` (limit checked against bolus × 60 /
  lockout + basal per window; one active), nursing `pcanurse` /nursing/pca on `nursing_mar` (POSS sedation, RR, SpO2,
  attempts / delivered, amount used; `pca_alerts` computed, link on the MAR station); stewardship `amr` /pharmacy/stewardship
  and ADR `adr` /pharmacy/adr on menu `pharmacy_verify` (new action `approve` there, granted by hand):
  `drug_generics.restricted_amr` → dispensing blocked until `medications.amr_status = 'Approved'` (`amr_problem`, called
  by `clinpharm.dispense_problem`); antimicrobial orders (restricted or drug class antibiotic / antimicrobial /
  antifungal / antiviral) due for the 72-hour review; `adr_reports` with the SFDA reference. **Clinical pharmacy
  (CP1–CP5) complete.**
- **Adult ICU (I1, 20 Dec)** (`icu.py`, blueprint `icu` /icu, module *Critical Care*, menu `icu` view / create / edit /
  print, granted by hand): `icu_episodes` on the patient's current ADT admission (one Active; source, reason, weight;
  ended Transferred to ward / Discharged / Transferred to another hospital / Died – devices still in are removed);
  flowsheet `icu_obs` (vitals, MAP from BP, GCS E/V/M, RASS, CPOT, support + ventilator settings, ABG, vasopressor dose,
  glucose, in / out) with `icu.obs_alerts(o, prev, weight)` – MAP < 65, HR < 40 / > 130, RR > 30, SpO2 < 90, T < 36 /
  > 38.3, GCS fall ≥ 2, RASS ≥ +2 / ≤ −4, lactate > 2, P/F < 300 / < 100, plateau > 30, glucose < 4 / > 10, urine
  < 0.5 mL/kg/h – computed; `icu_devices` with `device_days` (CLABSI / VAP / CAUTI denominators). **I2:** `icu_apache`
  (worst first-24-h values prefilled by `apache_prefill`, labs / chronic health by hand; `apache_score` – A–a gradient
  when FiO2 ≥ 50 %, creatinine µmol/L doubled with acute renal failure) and `icu_sofa` per day (`sofa_prefill` from the
  day's flowsheet; `sofa_score`, change from the previous day), `ventilator_days`; discharge summary print `icu.summary`.
  Don't pass a template variable named `today` (it hides the `today()` helper used by `print_base.html`).
- **Neonatal ICU (N1, 20 Dec)** (`nicu.py`, blueprint `nicu` /nicu, module *Neonatal ICU*, menu `nicu` view / create /
  edit / print, granted by hand): `nicu_episodes` is the clinical layer on the baby's **ADT admission** (bed, IP account
  and the infant wristband `adt.patient_band?size=infant` stay in ADT; no admission → link to `adt.admit?pid=`); one
  Active per baby; birth gestation / weight from the delivery (`nicu.birth_details` via `ob_babies.baby_patient_id`) or
  entered; ended Discharged / Transferred / Died with a note; `merge.MOVE` has `nicu_episodes.patient_id`. Flowsheet
  `nicu_obs` (vitals, glucose, respiratory support with FiO2 / PEEP / PIP / rate, feeds, IV, urine, stool, bilirubin,
  phototherapy) with `nicu.obs_alerts` (temperature, HR, RR, SpO2 < 90, SpO2 > 95 on oxygen when born < 32 weeks,
  FiO2 > 40, glucose < 2.6, mean BP < gestational weeks) – computed. **N2:** `nicu_growth` (weight / length / head;
  `corrected_age`, `weight_svg`, `regained_day`), `nicu_screens` with `screening_due` (ROP: born < 32 weeks or < 1500 g,
  later of 4 weeks of age and 31 weeks corrected; cranial ultrasound: born < 32 weeks, days 3–7 and 36 weeks
  corrected; hearing before discharge; finding required unless Normal); discharge summary print `nicu.summary`.
- **Rooming-in cradle and newborn band (20 Dec):** registering a live birth of an admitted mother writes `ob_rooming_in`
  (no ADT admission – see the plan entry for why). `labour.CRADLE_SQL` / `active_cradles` / Jinja `cradles_of(admission
  id)` (one query per request): active while her admission is current, the baby alive and not admitted itself; 👶 line
  under the mother on `ip/beds.html` and `ip/nursing_list.html`; `cradle_of_baby` gives the location on the labour /
  postnatal pages. A normal ADT admission of the baby ends it automatically. `labour.baby_band` prints the newborn band
  (labour:print, `print_band` audited) without an admission. **Newborn referral** (`labour.baby_refer`, labour:create,
  `newborn_billing.py`): a visit with a Neonatal / Pediatrics doctor via `create_encounter(bill=False)` (no admission, no
  consultation charge, payer Self pay) + `nb_referrals`; mother's valid policy and baby ≤ 30 days (Insurance Authority
  rule) → dependent policy copied onto the baby. `route_orders` (after `place_services` in `orders.place` / order-set
  apply only): covered service (in cover + on the insurer's price list in force, if any) → baby's insurance account
  (Services bill, insurer's price); otherwise unbilled → front office like OPD; `orders.cancel` unposts from that
  account. Coverage notice for doctors / nurses: `labour/_newborn_cover.html` (Jinja `newborn_cover(eid)`) on the EMR
  chart and nursing vitals page; ordering flashes what is covered / must be paid first.
- **IVF Management** (module `ivf`: Couples above, menus `ivf_couples`, `ivf_cycles`, `ivf_embryology`; cycles and
  embryology granted by hand): treatment cycles (`ivf_cycles.py`, blueprint `ivfcycle` /ivf/cycles): IVF / ICSI /
  IVF + ICSI / FET / IUI, one open per couple, Planned → Stimulation (monitoring `ivf_scans`, trigger) → Culture (egg
  retrieval; FET thaw) → Transferred (1–3 culture embryos; IUI insemination) → Completed (beta hCG, clinical
  pregnancy) / Cancelled / closed without transfer; can't finish with embryos in culture. Embryology (blueprint
  `embryology` /ivf/embryology): `ivf_embryos` per cycle (≤ eggs, ICSI ≤ MII), Day 1 / 3 / 5 grades, Frozen with device
  / tank / canister / position (Cryo Storage list), Discarded / Arrested; FET moves a frozen embryo's
  `current_cycle_id` to the FET cycle. IVF Lab (`ivf_lab.py`, Service Management, blueprint `ivflab` /service/ivf-lab,
  menu `ivflab`): board + lab sheet; sperm samples (`ivf_sperm_samples`), egg collection (`record_retrieval` with
  procedure room / embryologist / witness), insemination (`ivf_inseminations`, `make_embryos` per IVF / ICSI),
  transfer (`record_transfer` with room / witness); every step needs a witness who is not the user (also freezing and
  thawing on the cycle's embryology). Procedure-room bookings (`ivf_room_bookings`, `/service/ivf-lab/rooms`): no
  overlap per room, not a gate – recording the step prefills the room and marks the booking Done. Tests: `cyc_post`
  sends the `ivf_witness` login as witness by default. Packages (`ivf_billing.py`, blueprint `ivfpkg` /ivf/packages, menu
  `ivf_packages`): stage prices per cycle type; `post_due()` after each cycle step posts due charges once
  (`ivf_charges`) on the cycle's IVF bill (bill_type 'IVF', IVB…); cancelling that bill releases them (`release`).
  The cycle's payer (`ivf_cycles.payer_type` / `insurance_id`, locked once charged) picks the price list; package
  stage prices per list in `price_lists.price_list_packages` (price list tab *IVF packages*), else the package amount.
  Donors (`ivf_donors.py`, blueprint `ivfdonor` /ivf/donors, menu `ivf_donors`): egg / sperm donors, DNR code only on
  recipient records (identity only on the Donors menu); Eligible = every `ivf_donor_test` normal within 180 days
  (`screening_valid_until`), use_limit; sperm vials `ivf_donor_samples`; `ivf_cycles.egg_donor_id` / `sperm_donor_id`
  checked by `usable_problem`, the vial is used at retrieval / IUI (`sperm_sample_id`). Vials are quarantined
  (`quarantine_until` = collected + 180 days) and only released vials (`released_at`, *Release vials after retest*:
  every test repeated, normal, after the quarantine) can be offered or thawed.
  Consents (`ivf_consents.py`; blueprint `ivfconsent` /ivf/consents, privileges of ivf_cycles / ivf_donors;
  `ivfconsentforms` /ivf/consent-forms, menu `ivf_consent_forms`): template per kind (`ivf_consent_templates`, seeded,
  versioned, required flag); `ivf_consents` prepared (text copied) → Signed (signers, witness, doctor, scan) / Withdrawn;
  `require_signed()` gates retrieval, IUI, thaw, transfer (≤ `embryos_max`), freezing and donor eligibility.
  Consent validity: form `valid_days` / cryo storage years → `ivf_consents.valid_until`; an expired consent counts as
  unsigned. Expiry reminders `ivfcycle.expiring_view` (Jinja `ivf_expiring_count()`, `soon_date()`).
  Tests use `sign_consents()`.
- **Emergency** (`er.py`, blueprint `er` /er, menu `er_board` view / register / edit; granted on upgrade from
  encounters and Vitals): *Quick registration* (`er.quick`) creates the patient (names optional → unknown,
  `patients.unidentified`, placeholder "Unknown Male ~30"; age → estimated date of birth, `estimated_age`) and the ER
  visit via `create_encounter` (doctor's ER type, self pay); *ER board* (`er.board`): open ER visits ordered not
  triaged → triage level (latest `vitals.triage_level`) → arrival, waiting / late (`WAIT_WARN_MIN`), bay
  (`encounters.er_bay`, list `er_bay`, one open visit per bay), reload every minute (`#erBoard`); *Identify*
  (`er.identify`) fills in an unknown patient's details (a duplicate is joined with *Merge Records*). *Disposition* (`er.disposition`):
  Discharged / Transferred out / LAMA / Absconded / Deceased (note required) closes the visit (`encounters.close`);
  Admitted is set by ADT admitting the visit's request (`er.admitted_from_request`). ER → IP (phase 33): header badge
  for unacknowledged ER admission requests (`er_unacknowledged()`, action `adt_requests:acknowledge`, information
  only); the bay stays held until the ward nurse marks arrival (`er.waiting_to_move`); `er.transfer_charges` posts
  unbilled ER orders and moves untouched ER bills onto the IP account (`bill_items.from_bill_id` / `er_encounter_id`,
  `bills.transferred_to_bill_id`), paid / discounted ER bills stay (`open_account` `er_bills`, counted in clearance);
  cancelling the admission reverses it (`er.admission_cancelled`, reopens the ER visit before arrival). An Admitted ER
  visit isn't `editable()` and the OP pharmacy won't dispense on it (or list it). ER verbal orders
  (`verbal.er_patient` / `er_services` / `er_medicine`, `verbal_orders.admission_id` NULL) go on the open ER visit.
  Flags `encounters.er_trauma` / `er_mlc` (+ `er_mlc_no`, `er_mlc_note`) and the Code Blue log (`er_code_blue`) on
  `er.details`. Merging records (`merge.py`, blueprint `merge` /patients/merge, menu `patient_merge` view / merge,
  granted by hand): every patient column is in `merge.MOVE` (a test scans the live database; bookkeeping columns in
  `NOT_MOVED`), the duplicate is soft-deleted with `patients.merged_into_id` (page redirects, MRN search finds the
  kept record, no restore), `patient_merges` logs the moved row ids.
- **Operation Theatre** (phases 37–41; `ot.py`, `ot_tariff.py`, `ot_pac.py`, `ot_schedule.py`, `ot_case.py`, `ot_billing.py`): Master → *OT Tariff* (`ottariff`,
  menu `ot_tariff`): rules row `ot_tariff`, `ot_theatres`, `ot_anaesthesia_types`, `ip_bed_categories.surgery_pct`,
  procedure grade / minutes on `services`; the surgeon fee = Surgery service price (payer list overrides).
  `ot_tariff.compute(db, [(service, side)], anaesthesia, theatre, minutes, assistant, recovery, emergency, asa,
  room_category, price_list)` → lines (each with its arithmetic) + total + snapshot – used for estimates and (phase 41)
  the final charge. Surgery request from the EMR chart (`otdoc` /emr/ot, `emr_patients:consult`; `otdoc.view` /
  `print_estimate` shared with `ot_requests`): `ot_requests` + `ot_request_procedures`, estimate kept in
  `estimate_json`. OT module *Surgery Requests* (`ot` /ot, menu `ot_requests`, granted by hand). Pre-anaesthesia
  check-up (`ot_pac.py`, blueprint `otpac` /ot/pac, menu `ot_pac`, granted by hand): `ot_pac` (latest counts; Fit →
  request *PAC done* + `asa`, re-estimated; Deferred / Unfit → Requested / Postponed); consents `ot_consents` from
  `ot_consent_templates` (surgery / blood by the surgeon on `otdoc`, anaesthesia by the anaesthetist on `otpac`;
  print `otdoc.print_consent` shared); `ot_pac.readiness(db, r)` = what is missing before scheduling. Scheduling
  (`ot_schedule.py`, `otsched` /ot/schedule, menu `ot_schedule`): booking columns on `ot_requests`, clash checks
  (`clashes`: theatre, surgeon, `ivf_room_bookings` of the same room name), Emergency override reason; ward checklist
  `ot_preop` (`otpreop` /nursing/preop, menu `ot_preop` in Nursing) sends the patient to OT. Theatre case
  (`ot_case.py`, `otcase` /ot/case, menu `ot_case`): `ot_cases` (WHO sign in / time out / sign out as JSON, times,
  anaesthesia record, operation note, recovery), `ot_case_procedures` (done – for the charge), `ot_case_vitals`;
  steps in order via `otcase.save(step)`; `ot_case.actual_minutes(c)` = out − in. Charge (`ot_billing.py`, `otbill`
  /ot/billing, menu `ot_billing`): `final_charge` = `compute` with actual values; posted once to `ot_charges` on the IP
  account (current admission) or a day-case Services bill, lines `service = 'surgery'`; implants / consumables via
  `pharmacy.issue_line` (`ot_charge_items`); `billing.cancel` releases them (to charge again). *OT Reports* (`otreport`,
  menu `ot_reports`). Surgery services can't be
  ordered as plain services (`orders.service_lines`; pickers hide the category).
- **Nursing**: Vitals (by category, triage), Vital Templates (scored assessments, e.g. Morse Fall Scale),
  Nurses Notes from templates. Early warning (phase 53a, `ews.py`, blueprint `ews`): `nursing.record` calls
  `ews.score_set` → NEWS2 Scale 1 stored on the set (`vitals.ews_score` / `ews_risk` / `ews_sepsis` / `ews_detail`;
  Incomplete without all seven inputs, Not scored under 16; built-in vitals `consciousness`, `oxygen`); Low-medium /
  Medium / High or sepsis screen (NEWS2 ≥ 5 + abnormal temperature or infection ICD) → `ews_alerts` Open →
  Acknowledged (menu `emr_ews` view / acknowledge, `/emr/ews-alerts`) or Superseded by a newer alerting set of the
  visit; deleting a set (`ews.set_deleted`) re-opens what it superseded. *Early Warning* board (menu `nursing_ews`,
  `/nursing/ews/`, ward station or `area=er`); header badge `ews_header()`, chart banner `ews/_banner.html`, badge
  macro `ews/_badge.html` in `nursing/_vitals.html` and the ER board. IP ward nursing (`nursing_shift.py`, blueprint `wardnursing` /nursing):
  *Patient Assignment* (menu `nursing_assign` view / edit, granted by hand) assigns a station's admitted patients to
  staff nurses (users of type Nurse; `nurse_assignments`, one current per admission, ended by ADT discharge / cancel);
  *My Patients* (menu `nursing_my`) is a nurse's landing page at sign-in when she has patients (`auth.landing_page`):
  a shift note per patient (`nursing_shift_notes`, one per nurse / patient / shift) and *Hand over* to another nurse
  (`nursing_handovers`; each patient needs this shift's note; the incoming nurse acknowledges); *Shift Handover*
  (menu `nursing_handover` view / print) per station. Shifts: dropdown list `nursing_shift` "Morning (07:00-14:00)"
  (`current_shift`: a night after midnight belongs to the day it began). The Nursing IP list shows each nurse.
  *Medication Chart (MAR)* (`mar.py`, blueprint `mar` /nursing/mar, menu `nursing_mar` view / create / delete / print):
  doses are computed, not stored – each IP medication (on the admission's encounter) gives times from its frequency
  (Master → *Dose Times*, `med_frequency_times`, menu `mar_times`: Scheduled times / PRN / STAT, every N days) from
  prescribing (30 min grace) until duration / stop / discharge; `med_administrations` (one per medication and time,
  soft-deleted via `recycle`) records Given / Held / Refused (reason) / Missed; PRN recorded when given; due from 2 h
  before, overdue 1 h after. *Given* re-checks `allergies.matches` (reason kept in `allergy_note`); not issued by the
  IP pharmacy = warning only. **Closed-loop barcode MAR** (phase 52; `mar.scan_check`, `static/mar_scan.js`,
  `drug_items.barcode` on Item Master, `mar_scan_logs`): scan wristband MRN and medicine barcode / GTIN (including
  GS1 DataMatrix `(01)` GTIN / `(17)` expiry extraction via `drugs.parse_barcode`) for Five-Rights verification
  (Right Patient, Drug, Dose, Route, Time); wrong patient wristbands are blocked and logged, while medicine/dose/route/time
  warnings require an override reason and log both `mar_scan_logs` and audit events (`mar_scan_block`, `mar_scan_warn`,
  `mar_override`). Station view (doses due / overdue), patient day chart, print (audited).
  *Intake / Output* (`intake_output.py`, blueprint `io` /nursing/io, menu `nursing_io` view / create / delete / print):
  `io_entries` (Intake / Output, kind from the `io_intake` / `io_output` lists, mL, time measured; after arrival,
  soft-deleted via `recycle`); totals computed per shift and fluid day (starts at the first timed nursing shift,
  07:00) plus the balance since admission; station list, patient day chart, print (audited).
  *Verbal Orders* (`verbal_orders.py`): the nurse (menu `nursing_verbal`, /nursing/verbal) orders services / medicines
  for an arrived inpatient naming the doctor and ticking read-back; they take effect at once (`orders.place_services`
  + `ipd.post_orders`, medicines Pending for the Inpatient Panel, `emr.check_prescription`) and a `verbal_orders` row
  waits for that doctor (login `doctor_id`) to verify it (menu `emr_verbal`, /emr/verbal-orders; overdue after 24 h;
  IP chart badge). The EMR lookups the form uses are `modules.SHARED_ENDPOINTS` (`@requires(ORDER_LOOKUP_MENUS, …)`).
  *Patient Indent* (`indents.py`, blueprint `indent` /nursing/indent, menu `nursing_indent` view / create / print): the
  station's sub-store (`ip_stations.store_id`, Bed Master) issues consumables (not medicines) first expiry first onto
  the IP account (`pharmacy.issue_line`, which returns the bill line id) and a Pending `store_requests` row to its main
  store asks for the same items back (`patient_indents.request_id`).
  *Discharge summary* (`ipd/summary.py`, on `ipemr`: `ipemr.summary` / `summary_save` / `summary_print`, privileges
  `emr_patients` view / consult / verify / print): advising discharge opens a draft (`ensure_draft`) in
  `discharge_summaries` (one per admission) with sections copied as text from the chart (`from_chart`: diagnoses,
  reason / complaints, procedures, flagged authorised results, last vitals, active medicines; *Refresh from chart*
  while a draft); the doctor completes and verifies it (required: diagnoses, reason, course, condition, follow-up);
  ADT *Discharge* needs it Verified; reopen with a reason until discharge; read-only afterwards; A4 print (audited).
  Sidebar groups: a menu item's `group` puts it under a heading (Master: *Pharmacy* = Generic Master, Recommended
  Dose, Item Master); the first item without a group closes it with a divider.
- **EMR**: doctor's patient list; chart sections reached from the right-hand icon rail with counts
  (`emr/_chart_rail.html`, no tab row) and
  - *Patient view* (`emr/_patient_view.html`, `emr.patient_view`; default tab when no open visit) – height /
    weight / BMI in the banner, report / vital / medication count cards, quick links, previous visits
    filtered by date range, type (OP/IP/ER) and search;
  - *Consultation* – EMR entry: chief complaints from the master (searchable checkbox dropdown, with duration),
    notes as free text or a note template filled in inline (`emr.note_form`, saved with the entry as a
    `clinical_notes` row; an incomplete required field saves nothing), ICD-10
    diagnoses (primary/secondary, provisional/final), save & close visit; a closed visit can be
    reopened with *Edit visit* until 23:59 on its closing day (`encounters.editable()`,
    `session["editing_visits"]`);
  - EMR entry steps (`emr/_flow.html`, `static/emr_flow.js`): Consultation offers Save & next (default) or Save &
    complete EMR (skips orders and medicines); Save & next → *Orders* (optional; Save & next
    places the basket) → *Medications* (optional) → Save & complete EMR sets `encounters.emr_completed_at/by`
    (`emr.complete`; also on Save & close); the visit stays open, the worklist shows "EMR completed".
  - *Orders* – services from the Service Master (Lab, Radiology, Cardiology, OP Procedures, Surgery),
    priority, requisition print; billed by the front office (Billing → New invoice), progress and
    authorised result shown per order;
  - *Order sets* (phase 53b, `order_sets.py`): Master → Order Sets (`ordersets` /master/order-sets, menu `order_sets`
    view / create / edit, granted on upgrade from `form_templates`; `modules.PICKER_MENUS` (service / drug pickers only, never the allergy check) includes it;
    `_rx_form.html` without `rx_pid` has no patient check). *Use an order set* on Orders / Medications
    (`ordersetuse.pick` / `apply`, emr_patients consult): sets matching the visit's ICD codes, then department, first;
    services via `orders.service_lines` + `place_services` (one requisition, bad lines skipped and named, IP →
    `ipd.post_orders`), medicines via `emr.check_prescription` + `emr.insert_medication` (alerting ones left out);
    `service_orders.order_set_id`, `medications.order_set_id`, audit `apply_order_set`;
  - *Notes* – template notes with verification and confidential headings;
  - *Medications* – prescribe by generic → recommended dose → optional brand (or free text), stop,
    prescription print;
  - *Clinical reports* (authorised lab / imaging results plus uploaded reports), *Vitals*, *Visits*.
  - *Allergies* (`allergies.py`, `patient_allergies` + `allergy_reactions`: several reactions, each with
    its severity; the allergy's severity = worst active reaction): generic, drug class (substring of the
    generic's class), food, other; pharmacy badge + read-only `pharmacy/ippharmacy.allergies`; red banner (`allergies/_banner.html`) on chart and pharmacy screens;
    `matches()` checks prescribing (JS check before save + server) and OP/IP dispensing; going ahead
    needs a reason, stored in `allergy_overrides`. "No known allergies": `patients.allergy_status = 'NKA'`
    (`allergies.set_nka`, cleared when an allergy is recorded).
  - *Drug interactions / duplicate therapy* (`interactions.py`, menu `drug_interactions`, starter list `SEED`):
    `drug_interactions` pairs (side = generic name incl. combination components, or drug-class substring),
    `interactions.check()` against active medications (free text resolved to generics) runs inside
    `allergies.check` (JSON `alerts`) and `emr.add_medication`; Moderate+ and duplicates need
    `interaction_reason`, kept in `prescribing_overrides` (chart Medications tab, pharmacy dispense).
- **Pharmacy**: Outpatient Panel – dispense prescribed medicines (brand, quantity) on a PHM invoice;
  Inpatient Panel (`ippharmacy` blueprint, menu `pharmacy_ip`) – issue items to a patient on a PHM invoice
  without an encounter. Each panel uses the stores with `inv_stores.pharmacy_panel` OP / IP (chosen per
  session, `session["pharmacy_store_OP|IP"]`); issued first expiry first at the batch selling price
  (`sale_rate`), `bills.store_id` set, `dispense_batches` (cancelling the invoice returns the stock).
- **Purchase & Inventory** (`inventory.py` engine; `purchase.py` PR/RFQ/PO + item API, `receiving.py`
  GRN/returns, `payables.py` supplier invoices/payments, `stock.py`, `vendors.py`, `inv_master.py`):
  PR → approval → RFQ (quotes, comparison, vendor selection) → PO → approval → GRN (batch, expiry,
  free/rejected) → approval posts stock (`stock_batches` + `stock_moves` ledger) → supplier invoice
  (GRN match, returns as debit notes) → approval → payments. Stores are Main or Sub (`main_store_id`);
  manual Stock Entry (`stockentry`, all fields required, batch keeps `sale_price` + `tax_group_id`);
  Store Requests sub → main (`storereq`, issue = transfer with `request_id`); transfers only Main → Sub.
  Adjustments, expiry, vendor
  contracts / price agreements / evaluation. Consignment (`consignment.py`, blueprint `consign` /payables/consignment,
  menu `inv_consignment` view / create): a GRN with Ownership = Consignment gives vendor-owned batches
  (`stock_batches.consignment`, never merged with owned stock, kept by transfers, left out of the stock value);
  use = Dispense / Dispense return / Adjustment moves of those batches, per vendor and period; booking the supplier
  invoice (`supplier_invoices.consignment`) stamps `stock_moves.invoice_id` so each use is invoiced once (reject /
  cancel clears it via `payables.release`); unused stock goes back on a consignment purchase return (no set-off). Item Master covers all item types (`drug_items.item_type`,
  dose only for medicines). Taxes: `tax_groups` + `tax_components`; lines snapshot `tax_detail` JSON.
  Generic list/form/view templates in `templates/inv/` (`doc_form.html` + `static/inv_lines.js`).
- **Service Management** (`diagnostics.py` engine, `lab.py`, `imaging.py`): billed services only.
  Lab: collection (samples per type) → dispatch → acceptance/rejection → result entry (parameters,
  flags) → authorisation; rejected tests are recollected (highlighted in Sample Collection) and the
  Sample Log (`lab.sample_log`, menu `lab_samplelog`) shows each sample's history and recollection chain
  (`lab_sample_tests`, `lab_samples.recollect_of`). Radiology/Cardiology: acknowledge (accession) → arrived → start (room) →
  completed → report (manual or PACS link + files) → authorisation → print. 1–3 authorisation levels
  per section (`diag_settings`, privileges `level1..3`); results are `diag_results` (+ values, auth trail,
  files); `service_orders.work_status` tracks progress and blocks bill/encounter cancellation.
  Critical values (`critical.py`): lab parameters have `crit_low` / `crit_high` / `crit_options`; values are
  flagged HH / LL / C; authorising such a result raises a `critical_alerts` row (Open → Notified by the lab,
  menu `lab_critical` → Acknowledged by the visit's doctor with the action taken, menu `emr_critical`);
  header badge, chart banner. Overdue after `diag_settings.crit_escalate_min` (Laboratory): the `supervise`
  action sees every doctor's overdue alerts and records the escalation (`escalated_to`).
  Sample labels (`lab.print_labels`: `lab.labels` after collection with copies 1–4, `lab.sample_label` reprint from the
  Sample Log; privilege `lab_collection:print`, audited `print_label` per sample): sample number as a Code 128 barcode
  (`barcode.code128_svg`), one label per page at `diag_settings.label_size` (Laboratory, `lab.LABEL_SIZES`); Dispatch /
  Acceptance have a scan box (`static/lab_scan.js`) that ticks the scanned sample; a sample number searched in the
  Sample Log opens the sample. *Rejection Statistics* (`lab_rejections.py`, routes on `lab`, menu `lab_rejections`
  view / print): samples collected in the period (as the Sample Log) with rate = rejected / collected, by reason, sample
  type, collector, visit (OP / IP / ER), stage and day (month when > 62 days); filters, rejected list, CSV, print (audited).
  Sample rejection reasons are the `sample_reject_reason` dropdown list; `lab.reject_accepted` rejects an
  accepted sample from result entry (drafts cleared); `service_orders.work_note` shows on the EMR Orders tab.
- **Master**: Settings (registration fields, dropdown lists), Department, Clinics, Vitals, Vital Category,
  Vital Templates, Templates (form builder), Chief Complaints, ICD-10 Codes (with CSV import; `code_system` ICD-10 /
  ICD-10-AM, unique per system – `_rebuild_for` needle `UNIQUE (code_system, code)`; the EMR picker offers
  `codesets.diagnosis_system`), Code Sets (phase 47, `codesets.py`: `code_catalogue` SBS / SFDA / LOINC; `services.sbs_code`,
  `drug_items.sfda_code`, `lab_parameters.loinc_code` checked by `codesets.check`),
  Generic Master, Recommended Dose, Item Master, Dose Times, Drug Interactions, Stores & Taxes, Bed Master, Service Master
  (categories, sub-categories, department mapping, worklist section), Price Lists, Encounter Types, Dental Setup,
  Diagnostics Setup (lab parameters, rooms, workflow & PACS), Deleted Records.
- **Dental** (`dental.py`): dental chart from the EMR rail 🦷 (blueprint `dental` /dental, menu `emr_patients`):
  FDI odontogram, select one / several teeth or full mouth / arch / quadrant (`QUICK`), surfaces, diagnosis and / or
  treatment (Master → Dental Setup, `dental_master`; seeded with Service Master category Dental) → `dental_entries`
  (teeth ascending, scope). Treatments Planned (estimate via price list, printable plan) → Done on an editable visit
  (`orders.place_services(repeat=True)`, qty = teeth when per tooth) / Cancelled; diagnoses Active / Resolved.
  Periodontal chart (`dental.perio`, /dental/patient/<pid>/perio): `perio_exams` + `perio_teeth` (pd1–6, gm1–6, bop /
  plaque strings, mobility, furcation), summary and comparison with the previous exam; missing teeth excluded.
  Dental Lab (`dental_lab.py`): the dentist's lab prescription (`dlabdoc` /dental/lab, on `emr_patients`) →
  Service Management → Dental Lab (`dlab` /service/dental-lab, menus `dlab_orders`, `dlab_work`): Ordered → Received
  → Acknowledged (promised date) → In progress (tasks per technician, `dental_lab_assignments`) ⇄ Try-in (doctor:
  Approved / Adjust / Remake) → Dispatched (all tasks done, last try-in approved) → Fitted; Returned / Cancelled;
  timeline `dental_lab_events`; `dlab.print_order` is a shared endpoint (doctor print or lab view).
  External labs: acknowledging picks in-house or a vendor (`lab_type`, `vendor_id`); expected cost from the rate card
  (`dental_lab_rates`, `dlab.rates`); external cases: send out → try-ins → received back (actual cost) → dispatch, no
  technicians; *Lab costs* report (`dlab.costs`). Dental images (`dental_images`, list `dental_image_type`, recycle
  kind `dental_image`) on the dental chart.
- **Inpatients (IPD, phase 1)** (package `hms/ipd/`: shared helpers in `__init__.py`, pages in `setup.py`, `emr.py`,
  `adt_views.py`, `billing.py`; blueprints `ipsetup` /master/ip, `ipemr` /emr/ip, `adt` /adt, `ipbilling`
  /ip-billing; menus `ip_setup`, `adt_requests`, `adt_inpatients` (actions incl. `discharge`), `adt_beds`, `ip_billing`
  (`approve` = clearance)): `ip_bed_categories` (charge_basis Per day / Per hour, min_hours, deposit).
  Bed Master (menu `ip_setup`, /master/ip, tree view `ipsetup.hierarchy`): `ip_buildings` → `ip_floors` → `ip_stations`
  (`floor_id`) → `ip_wards` (unit / ward, beds directly, e.g. ICU) or `ip_rooms` (station's rooms, occupancy Single / Dual /
  Triple / Multi = capacity; beds created with the room) → `ip_beds` (`ward_id` or `room_id`, blocked_reason; bed_no unique
  per station). Units and rooms have `gender` Any / Male / Female: `ipd.gender_problem` (hard rule: unit / room set
  to the other gender) at admission and transfer; in an Any shared room the other gender is only a preference
  (`ipd.gender_note`: listed last, note flashed, still allowed); `ipd.beds_for` orders and marks the pickers.
  SQL goes through `ipd.loc_join()` / `LOC_COLS` (`ward` = unit name or "Room 201", `unit_gender`); `upgrade_bed_hierarchy`
  moved old room-numbered beds into rooms. ADT Bed Board groups beds by station → unit / room;
  ADT admission view prints the admission slip (`adt.admission_slip`, A4 with consent / signature lines) and the patient
  wristband (`adt.patient_band`, adult 254×25 mm or infant 152×19 mm, 1–4 copies, allergy flag, MRN as a Code 128 barcode
  from `hms/barcode.py`, no library); privilege `adt_inpatients:print`, each print audited;
  Housekeeping is its own module (`ipd/housekeeping.py`, blueprint `housekeeping` /housekeeping, menu `housekeeping`
  "Bed Cleaning", view / edit): discharge, transfer and a cancelled
  admission after arrival call `ipd.open_cleaning` → `bed_cleaning` job (Pending → In progress → Done, one open per
  bed); `bed_state` is *Cleaning* until Done, so the bed isn't offered for admission / transfer; bed board tile,
  census and dashboard count it.
  Transfers (`adt.transfer`, `transfer_type` on `bed_stays`): Permanent (old bed → housekeeping), Hold (old bed kept
  as a *Held* stay, charged beside the new one; `adt.return_bed` back to it / `adt.release_hold`), Temporary (OT /
  procedure bed as an uncharged *Temporary* stay, the patient keeps their bed; `adt.return_bed`). The current bed is
  the latest stay that isn't Held / Temporary (`ipd.MAIN_STAY`, `extra_stays`); census counts only those.
  Transfer requests (`ipd/transfers.py`, `transfer_requests`, menu `adt_transfers` view / edit = reject): asked from
  the IP chart (`ipemr.transfer_request_emr`, consult) or Nursing IP list (`nursing.transfer_request`, Vitals create)
  with type, category / station, priority; one open per admission; ADT *Transfer* opens the admission's form
  pre-filled (matching beds first), doing it closes the request (`bed_stay_id`); dashboard card.
  ADT opens on its Dashboard (`adt.dashboard`, menu `adt_dashboard`: beds / occupancy, waiting requests, discharges in
  progress, admitted-not-arrived, today's movement); Daily Census (`adt.census_view`, menu `adt_census` view / print):
  `ipd.census(db, day)` per nursing station from `bed_stays` – opening (00:00), admitted, transfers in / out (between
  stations; moves inside a station listed only), discharged, closing (24:00 / now), occupancy; cancelled admissions excluded; `admission_requests` from the EMR chart (`ip/_chart_panel.html`), with optional admission orders
  (`admission_request_orders`, page `ipemr.request_orders`: services + medicines, prescribing form shared as
  `emr/_rx_form.html`, checks via `orders.place_services` / `emr.check_prescription`; shown on the ADT list and admit
  form; ADT admitting directly takes up the waiting request). Nursing IP list: *Mark arrived in bed*
  (`admissions.arrived_at`, `nursing.arrived`; vitals only after arrival) pops up the admission orders; the nurse ticks
  them *executed* (`nursing.execute_orders` → `ipd.apply_request_orders`: services placed on the IP account so lab
  collection / imaging "To acknowledge" get them, medicines to the Inpatient Panel; `executed_at/by`);
  an admission = encounter_type 'IP' + `admissions` (status Admitted → Discharge advised → Discharged; final_at,
  cleared_at) + `bed_stays` (rates copied). Running IP account = bill_type 'IP' (`admissions.bill_id`, prefix IPB):
  `orders.place` posts IP orders to it (`ipd.post_orders`, blocked after the final bill), deposits are payments.
  `ipd.bed_charges()` holds the charging rule. OP lists (EMR worklist, nursing, notes, FO encounters) exclude IP
  encounters; `?view=ip` shows the IP lists (nursing station in `session["nursing_station"]`).
  IPD phase 2 (doctor side): on the IP chart the Consultation step is the *daily round* – a template note only
  (`Daily Round Note`, `form_templates.seed_round_note`, visit type IP, preselected), no free text; completing marks
  today's round (`emr_completed_at` date = today; EMR IP list "Today's round"). IP medicine orders go to the Inpatient
  Panel (`ippharmacy.dispense`, same screen as OP via `pharmacy.dispense_page`) and are issued onto the running IP
  account (bill lines with `medication_id`, no PHM invoice); `ippharmacy.return_line` returns a line before the final
  bill; items issued by hand to an admitted patient also go onto the IP account. The OP panel skips IP visits.
- **ZATCA e-invoices** (phase 48, `einvoice.py`, menu `einvoicing` Master → E-invoicing, off by default): VAT-inclusive
  bills; `einvoice.issue(db, bid, kind, buyer)` (billing route `einvoice_issue`; automatic at IP `clear` for self-pay)
  writes `einvoices` (388 / 381, ICV, PIH, hash, XML, QR TLV; triggers forbid changes); `billing.recalc` →
  `einvoice.check_locked` refuses amount changes of an invoiced bill; `billing.cancel` / IP `reopen` →
  `credit_on_cancel`. VAT rules in `line_category`. No signing / Fatoora calls yet.
- **Price lists per payer** (`price_lists.py`, blueprint `pricelists` /master/price-lists, menu `price_lists` view /
  create / edit, granted on upgrade to Service Master users): `price_lists` (payer type from the `payer_type` list, optional
  insurance company, validity, active; one active list in force per payer type / company) + `price_list_items` (a service
  or an item price). `price_lists.resolve(db, payer_type, insurance_id, day)` (company's list first, else the payer
  type's general list, else none = master prices; `for_encounter` / `for_bill`) is the single price rule:
  `orders.place_services` prices orders (rate + `service_orders.price_list_id`; billing, IP posting and admission orders
  copy the order's rate), the order picker shows the visit's price (`?eid=`), `pharmacy.issue_line` / `price_now` use
  the list's item price, else the batch selling price; `bills.price_list_id` = list in force when the bill was made,
  shown on bill view / print and the IP account. Consultation fees (`price_list_consultations`, per encounter type) and daily bed charges (`price_list_beds`, per bed category) can be set per list (22 Dec, OpenCode); without a row the doctor's fee / bed category rate applies. Copy a list
  with ± % adjustment; prices on existing orders and bills never change. Surgery packages (phase 44, tab *Surgery
  packages*, `price_list_surgery_packages`): `ot_tariff.compute` → `package_for` gives one flat *package* line for a
  single, not bilateral procedure of the payer's list (covers surgeon … recovery and surcharges); otherwise the
  itemised tariff with `snapshot.package_note`.
- **Personnel**: doctors, employees. **User Management**: logins with per-menu privileges.
  Practitioner licences (phase 45, `identity.py`, blueprint `licences` /employees/licences on menu `employees`):
  `practitioner_licences` per employee; `identity.licence_problem(db, doctor_id, day)` (expired / not yet valid, or
  missing when `compliance_settings.require_doctor_licence`) is checked in `create_encounter`, appointment booking and
  ADT admit. Patient identifiers: Saudi document types (`identity.RULES`: Saudi National ID, Iqama – Luhn check –,
  Border Number, GCC ID) are normalised and unique across patients (`check_documents` in registration create / edit
  via `patients.id_checks`, and ER Identify); other types ask for 'Register anyway'.
- **Quality & Safety** (phase 54a, `incidents.py`, blueprint `incidents` /quality/incidents): `incidents.report` /
  `incidents.mine` are `SIGNED_IN_ENDPOINTS` (user menu); anonymous reports keep `reported_by` NULL and audit with
  `audit(..., anonymous=True)` (no user / address in the chain row). Menu `incidents` view / investigate / close / print
  (granted by hand). Anonymity keeps no reporter, user or address with the report and its audit row, but times are
  exact and web-server / proxy logs still see the request: the message promises only what is true. Reported → Under investigation → Closed (summary + lessons; no open `incident_actions`; sentinel
  or Moderate+ needs factors + root cause) / Rejected; Severe / Death → `sentinel`, `rca_due` = report + 45 days.
  Lookup `incident_category`; `incidents.view` in `security.VIEW_LOG`; `merge.MOVE` covers `incidents`.
  Infection control (phase 54b, `infection.py`, blueprint `infection` /quality/infection, menu `infection_control`
  view / isolate / hai, granted by hand): `patient_isolations` (one active per patient and kind); `infection.isolate` /
  `end_isolation` are `SELF_CHECKED_ENDPOINTS` (`may_isolate()`: isolate, EMR consult or Vitals create; banner
  `infection/_banner.html` on the EMR chart and on `nursing/record.html` – set `iso_pid`; the team's list also starts by
  MRN, `infection.isolate_mrn`); a merge ends the duplicate's isolation of a kind the kept record already has; Jinja `isolations_of(pid)` (one query per request) badges the Nursing IP
  list, bed board (`BED_SQL.occ_patient_id`), ER board and Early Warning board; `ipd.open_cleaning` →
  `infection.terminal_note` sets `bed_cleaning.terminal` + note. `hai_cases` (admission covering the onset or 30 days
  after; hospital day ≤ 2 flagged POA; Suspected → Confirmed / Ruled out). Quality KPIs (`kpis.py`, `kpis` /quality/kpis,
  menu `quality_kpis` view / print, granted by hand): `kpis.compute(db, from, to)` with patient-days from
  `reports.occupancy_metrics`; per-patient-day rates count only incidents that happened during an admission.
- **Privacy (PDPL)** (phase 56a, `privacy.py`, blueprint `privacy` /privacy, module `privacy`): menu `privacy_notice`
  view / edit (versioned `privacy_notices` English / Arabic, `privacy_purposes` with legal basis; basis Consent =
  optional; seeded draft); menu `privacy_consents` view / record / print / export (view / record / print granted on
  upgrade to `patients:create` holders, export by hand): `patient_privacy_consents` one row per purpose (Informed /
  Given / Declined), re-recording supersedes, Given optional consents withdrawn with a reason; banner
  `privacy/_banner.html` on the patient record (Jinja `privacy_status(pid)`); never blocks registration.
  `privacy.consented(db, pid, code)` for features that need consent (reminders, research). Export = patient row +
  every `merge.MOVE` table except `incidents` (`EXPORT_SKIP`), JSON, audited `privacy_export`.
- **Retention / downtime** (phase 56b): `retention.py` (blueprint `retention` /privacy/retention, menu
  `privacy_retention` view / edit / run, granted by hand): `retention_rules` (patients, nphies_messages,
  login_attempts, downtime_files; seeded off, placeholder periods, basis required to switch on), dry run on the page,
  apply on the page or `flask --app hms retention-run [--apply]`, `retention_runs`; `anonymise()` clears every
  `patients` TEXT column not in `KEEP`, documents / photos, insurance ids (policies, eligibility, pre-auth, claims),
  NPHIES bodies, booking guest name / phone, linked `bb_donors` identity fields (untouched: audit chain, e-invoices,
  signed consent records, staff free text); `LAST_ACTIVITY` includes `bb_donors` / `bb_donations`, merge refuses
  anonymised records (`NOT_COPIED` has the stamp); blocked by `BLOCKS` (hold `patients.retention_hold`, open visit /
  admission, unpaid bill, open claim, IVF, isolation, open blood donation). `downtime.py` (blueprint `downtime` /downtime, menu `downtime` view / print in Nursing, granted on
  upgrade to `nursing_triage` / `emr_patients` view holders): `snapshot()` per inpatient / open ER visit; self-contained
  `downtime/sheet.html`; `flask --app hms downtime-export [--to]` (config `DOWNTIME_DIR`, tests set it to tmp).
- **Disaster recovery** (phase 57a, `dr.py`, blueprint `dr` /admin/recovery, menu `dr_backup` view / run / edit in
  User Management, granted by hand): `make_bundle` / `flask --app hms dr-bundle` writes `hms-dr-<stamp>/` (`app/` =
  `hms` package + requirements, `data/` = `db.copy_database` copy, uploads, secret key unless `HMS_SECRET_KEY`,
  `manifest.json` with SHA-256 per file, rows, key fingerprint, audit last hash; `dr_bundles` row). The standby
  **pulls** (`dr-pull --from <share>`, never deletes the source): `verify_bundle` (hashes, no extra files, integrity,
  rows, `security.verify(db, key)`, pinned key, audit chain continues the previous bundle; suspect on a > 20 % fall
  or code changed without a new commit; STALE exit 1 past `--max-age`)
  → `bundles/` or `rejected/`, `index.json`, generations (`prune`: keep + one per day); `dr-status`; `dr-restore
  --into` lays out `hms/` + `instance/` and `dr_restored.json` → `dr_restore` audit row at first start
  (`log_restore` in `migrate`) and the page banner `dr_banner()` until dismissed. Config `DR_DIR`, `DR_STORE`,
  `DR_MARKER` (tests: tmp), `HMS_DR_INTERVAL_HOURS`. Runbook in README.
- **Job worker / off-site backups** (phase 57b): `jobs.py` (`flask --app hms worker [--once]`; menu `jobs` view /
  run / edit in User Management, granted by hand): `scheduled_jobs` + lease (`claim`), `run_due(db, worker, now)`,
  `job_runs`, heartbeat `job_worker`; jobs `dr_bundle` (bundle + `offsite.copy_pending`) and `downtime_export`. New
  job = an entry in `jobs.JOBS` (seeded at migrate). `offsite.py`: targets from env / config only
  (`HMS_BACKUP_FOLDERS`, `HMS_BACKUP_S3_*`; tests `BACKUP_FOLDERS` / `BACKUP_S3`, fixture sets `BACKUP_FOLDERS: []`),
  folder copy verified, S3 PUT with stdlib SigV4 (`sigv4_headers`), `dr_copies`, uncopied bundles never pruned;
  test helper `S3Stub`. Bundle folder `HMS_DR_DIR`.
- **HL7 v2 hand-off** (phase 57c, `hl7.py`; menu `hl7` view / resend in User Management, granted by hand):
  `emit(db, event, patient_id, encounter_id, admission_id, order_ids)` queues `hl7_messages` (built at the event,
  per channel from `HMS_HL7_CHANNELS` / config `HL7_CHANNELS`, fixture `[]`), called in patients create / update
  (A28 / A31), ER quick (A28), `create_encounter` non-IP (A04), ADT admit / transfer / discharge / cancel (A01 / A02 /
  A03 / A11), `orders.place_services` (ORM^O01); never raises. Worker job `hl7_send` → `send_pending` (MLLP, ACK,
  ordered per channel, backoff, Failed on AR). Test helper `MLLPStub`. 57d PostgreSQL: decided 23 Dec, only the adapter (57d-1a), the date translation (57d-3a), the text searches (57d-3b), `COLLATE` (57d-3c), the last 49 statements (57d-3d) and the statements a real server refused (57d-3e) and the schema (57d-2) and the connection (57d-1b) built
  (`IMPLEMENTATION_PLAN.md`; taken up when scale, automatic switch-over or hosting policy needs it).
- **Arabic / RTL** (phase 55, `i18n.py`, no library): catalogue `hms/translations/ar.json` keyed by the English text
  (a draft for the hospital to review); Jinja `tr("…", name=…)` (user's language, `%(name)s`), `bi("…")` (Arabic ·
  English, patient prints), `ar()`, `lang()`, `text_dir()`, `name_ar(mrn)`; `nice_date` / `time12` localised. Wrap new
  UI text in `tr()` – test `test_i18n_catalogue_covers_templates_menus_and_helpers` requires an Arabic entry for every
  `tr` / `bi` / `L` literal, MODULES title / desc / label / group and `ipd.summary.SECTIONS` (`flask --app hms
  i18n-missing`); text passed through a variable needs `i18n.variable_texts()`. `users.language`; `POST /language`
  (`i18n.set_language`, public; before sign-in it sets the session and `lang_chosen`, adopted at sign-in). Every
  `<html>` carries `lang` / `dir` (`test_every_page_renders_in_arabic`); messages (55b) stay English in the code and
  are translated when shown (`i18n.message`, Jinja `msg()`: base.html flashes, error page, `errors.json_error`), exact
  or by a pattern key with `{0}`, `{1}` … for f-string values (`i18n.python_messages()` reads flash / RuleError / abort
  / json_error calls of `MESSAGE_MODULES` with ast; the coverage test needs them); script texts `hmsT('…')`
  (common.js, dictionary `#hmsI18n` from `js_catalogue()`); `lang()` is English outside a request; statuses / types
  shown as `tr(x.status)` with their values in `variable_texts()`; Arabic-Indic digits in every form / query / JSON
  value become 0-9 (`i18n.request_class()`, `western_digits`; password fields left as typed); `style.css` uses logical properties only
  (no `margin-left`, `left:`, `text-align: left` …); band / sample labels / dental charts stay LTR. Patient prints
  (invoice, discharge summary, prescription, OT / IVF consents with `body_ar`, band) are bilingual and fixed: they set
  `{% set patient_print = true %}` (print_base calls `pin_lang("en")`: LTR, English dates, whoever prints). Translated so far:
  shell, menus, sign-in, account, error, print header, messages and scripts, the front office (patients,
  appointments, encounters, billing, dashboard; 55b-2), ward and front line (nursing, MAR, I/O, ER, EWS, pharmacy,
  indents, verbal orders, downtime; 55b-3), EMR and diagnostics (EMR, notes, order sets, critical, lab, imaging;
  55b-4a), dental and OT (55b-4b), IVF (55b-4c), inpatients (55b-5a), insurance / reports / quality / privacy (55b-5b), setup screens and inventory (55b-5c; `screen_texts()` reads the
  texts the code passes to `inv/` templates; `tr()` without values also matches pattern entries); IT pages stay
  English. Appointment / visit slips, the admission slip and the IP bill and the token screen are patient prints. Test helper
  `arabic_pages_keep_english_values(app, client, blueprints, minimum)` for each slice. Don't name a template variable `tr`, `bi`, `ar` or `L`.
- **Blood Bank** (phase 58a; package `hms/blood_bank/`: `__init__.py`, `masters.py`, `donors.py`; blueprints
  `bbmaster` `/master/blood-bank` menu `bb_master`, granted on upgrade to `services` / `diag_setup` holders; `bbdonor`
  `/blood-bank/donors` menu `bb_donors`, granted by hand; public `bbeq` `/blood-bank/eq/<token>`): Master → *Blood Bank
  Setup* configures ISBT 128 products (`bb_isbt_products`), conditional main/sub-question donor questionnaires
  (`bb_questions`, `Yes/No`, `Text`, `Choice`, auto-deferral `None` / `Temporary` / `Permanent`), and empty blood bags
  (`bb_bag_types`, `item_type = 'Blood bag'` stocked in `inv_stores.is_blood_bank = 1` sub-stores). *Donors & Screening*
  registers donors (`bb_donors`, `BBD…`, Saudi ID/Iqama check, optional `patient_id` via `merge.MOVE`), enforces 56-day
  inter-donation interval and permanent/temporary deferrals (`bb_donor_blocks`), issues single-use 24h public
  e-Questionnaire links (`bb_questionnaire_links`, no donor PII, `static/bb_questionnaire.js`, 404 on invalid/used/expired
  tokens) plus manual entry (`_valid_answer` enforces `Yes/No` and configured `Choice` values), verifies questionnaires
  (refusing `pass` or `Temporary` downgrade on `Permanent` flags), supports cancelling open screening episodes (`cancel_donation`),
  and records MOH/CBAHI physical exams (`bb_physical_exams`, auto-deferring out-of-range weight/Hb/BP/pulse/temp/arm
  findings). Patient profiles link to `bbdonor.create` / `bbdonor.view`, and `retention` anonymises linked `bb_donors` PII
  while blocking anonymisation during open donation screening. Collection (58b-1, `collection.py`, blueprint
  `bbcollect` `/blood-bank/collection`, menu `bb_collection` view / create / print, granted by hand): `collection_problem`
  (status Exam passed, today's Fit exam, `eligibility_problems`) → `next_din` (ISBT 128 DIN = `bb_settings.facility_code`
  (placeholder `W0000`, Master → Blood Bank Setup → Settings) + yy + 6-digit sequence, allocated at collection),
  `inventory.issue_fefo` one bag (kind `Blood collection`, ref = DIN), `bb_collections` (one per donation; outcome
  Complete / Incomplete / Failed, reaction + note; grouping columns for 58b-2), donation `Collected`, donor
  `last_donation_at`, `create_unit` → `bb_units` (unit_no = DIN + product code, expiry = collection + product shelf life)
  in Quarantine (none when Failed); labels 100 × 50 mm (`=DIN00` Code 128, `iso7064_check` boxed; audited). `bb_donations`
  statuses are not extended (CHECK list): later states live in `bb_units`. Processing (58b-2, `processing.py`, blueprint
  `bbproc` `/blood-bank/processing`, menu `bb_processing` view / edit / release / override): separation (≤
  `BAG_COUNTS[bag_system]` components, Complete collections only, parent Processed), ABO / Rh on `bb_collections`
  (`grouped_by`), TTI results `bb_donation_tests` per attempt (never edited; master `bb_tti_tests`, Master → Blood Bank
  Setup → Infection Tests, seeded by `seed_tti`); `tti_state` = latest attempt per test. Reactive / Indeterminate (tick
  to confirm) holds the donation until the user's **decision** (`bbproc.decision`): *Block the donor* (`apply_block`
  Permanent / Temporary + days, source `TTI reactive`, every Quarantine / Available unit of the donation Discarded) or
  *Repeat the test* (new attempt). `release_problems`: all latest results Non-reactive, group recorded and equal to the
  donor's `blood_group` (set at release when empty), releaser entered none of the results / grouping. **Manual
  release** (user, 15 Dec): only while results are missing (never with a reactive / indeterminate latest result, a
  blocked donor or no group): one `override` holder asks with a reason, a different `override` holder verifies
  (`bb_manual_releases` Pending → Verified / Rejected / Withdrawn) → units Available with `bb_units.untested = 1`
  (`manual_release_id`); later complete results + normal release clear `untested`; a later block discards them.
  Blood Stock (`units.py`, blueprint `bbstock` `/blood-bank/stock`, menu `bb_stock` view / discard / print): product ×
  group grid, tabs Available / Expiring soon (72 h) / Quarantine / Expired (read from `expires_at`, no job) /
  Discarded, discard with `DISCARD_REASONS`, unit label (group after release, UNTESTED flag). 58b-3 (user, 15 Dec):
  `bb_settings.result_source` *Laboratory* (default) / *Blood Bank*: in Laboratory mode the tubes go to Service
  Management → Laboratory → **Donor Tests** (`lab_tests.py`, blueprint `bblab` `/service/lab/donor-tests`, menu
  `lab_donor_tests` view / edit / authorise, granted by hand; donors aren't patients, so not the patient lab engine):
  receive (tick / scan DIN, `lab_received_at`) → enter (rows `status = 'Entered'`, grouping `grouping_status =
  'Entered'`) → a different user authorises or returns (`Returned`, new attempt). `tti_state` counts only
  `Authorised` rows (`pending`, `to_enter`, `next_attempt`); `group_problem` needs `grouping_status = 'Authorised'`;
  Blood Bank direct entry saves as Authorised. Separation limit `bb_isbt_products.separation_hours` (seeded 8 h for
  E0664 FFP / E0758 platelets) via `separation_deadline`, refused when late. 58c-1 (`requests.py`, blueprints `bbreq`
  `/blood-bank/requests` menu `bb_requests` view / edit / issue / override and `bbreqdoc` `/emr/blood` on `emr_patients`
  – `bbreqdoc.view` / `label` / `cancel` are SHARED_ENDPOINTS checking both menus; `patient_lab.py` blueprint `bbxlab`
  `/service/lab/crossmatch` menu `lab_crossmatch` view / edit / authorise; all granted by hand): `bb_requests` (BRQ,
  `ot_request_id`, consent required unless Emergency) + `bb_request_items`; EMR chart panel `blood_bank/_chart_panel.html`
  (Jinja `blood_requests_for`), *Request blood* on `otdoc.view` (red cells prefilled), OT pre-op facts `blood_ready`.
  `bb_patient_samples` (BBS, taken at / by, label check; group / Rh / antibody screen; Received → Entered → Authorised /
  Returned / Rejected; `history_conflict` refuses a group differing from the patient's earlier authorised one);
  `patient_group` / `selection_group` / `unit_allowed` (two-sample rule `bb_settings.two_sample_rule`: until two
  separately taken samples agree, O red cells / AB plasma only) on top of `compatible()` (exhaustive test);
  `bb_crossmatches`: `select_units` reserves with a guarded `UPDATE … WHERE status = 'Available'`; red cells / whole
  blood Pending → result (IAT required with a positive screen; incompatible frees the unit), other components
  group-selected (Authorised at once); `release_expired_reservations` frees units when the sample is older than
  `sample_valid_hours` (72). Patient results follow `result_source` like donor tests (Laboratory → Cross-match worklist,
  second user authorises). `merge.MOVE` + `retention` (open request blocks) cover `bb_requests` / `bb_patient_samples`.
  58c-2 (`issue.py` blueprint `bbissue` `/blood-bank/issue` on menu `bb_requests`; `transfusion.py` blueprint `bbtx`
  `/nursing/transfusion` menu `nursing_transfusion` view / edit in Nursing, granted on upgrade to `nursing_mar`
  holders): `bb_issues` (BIS; issue only Reserved units with an authorised compatible cross-match on a valid sample,
  not expired / recalled, untested acknowledged; guarded Reserved → Issued; charge on issue via the product's
  `service_id` → `orders.place_services(repeat=True)` + IP `post_orders`, a refusal only notes *not charged*), emergency
  issue (`override`, Emergency requests: O red cells – RhD-negative unless known RhD-positive / male / ≥ 50 – AB
  plasma, `crossmatch_id` NULL), A5 issue slip, return (`return_minutes` + cold chain → stock, else discarded; charge
  reversed by `uncharge`: IP `unpost_order`, OP order cancelled, billed OP noted), complete request. Bedside:
  wristband MRN + `=DIN00` scan + product code + second nurse (another active user) + three confirmations; wrong
  patient / unit refused and logged (`bb_bedside_logs`, committed before the RuleError); start within
  `completion_hours` with pre vitals (`bb_transfusion_vitals` Pre / 15 min / During / Post), end → unit Transfused,
  `over_time`; reaction → `bb_reactions` (Stopped), severe / life-threatening also a sentinel incident (category
  Blood / transfusion); blood bank closes it with investigation + outcome (`bbissue.reactions`). Blocking a donor now
  discards Reserved units (cross-match cancelled) and sets `bb_units.recall_at` / `recall_reason` on Issued /
  Transfused ones (start refused while recalled). `merge.MOVE` + retention cover `bb_issues` / `bb_reactions`.
- **CSSD** (phase 59a; package `hms/cssd/`: `__init__.py` constants / seed / helpers, `masters.py` blueprint
  `cssdmaster` `/master/cssd` menu `cssd_setup` view / create / edit – granted on upgrade to `services` holders –,
  `process.py` blueprint `cssd` `/cssd` menu `cssd_process` view / edit / release / override / issue in a new *CSSD*
  module, granted by hand): sets (`cssd_sets` + `cssd_set_items` with optional Item Master link `[CODE]`, implant
  flag, packaging), physical copies `cssd_copies` (barcode `CODE-01`, status Dirty → Washed → Packed → In load →
  Quarantine / Sterile → Issued → Dirty), `cssd_washes` (Pass sets `last_wash_id`), `cssd_packs` (PK…, second-person
  count check, packaging item taken from the CSSD sub-store via `cssd.take_stock` → `inventory.issue_fefo`),
  `cssd_loads` (LD…, physical / external CI / internal CI / PCD; BI required with implants, its item taken; failure →
  reprocess; implant → Quarantine until BI Negative; release by someone other than operator / checker; early release
  `override` + reason; positive BI fails or recalls), `cssd_events` (fixed keys `cssd.EVENTS`, details in `note`),
  `cssd_locations` (seeded from theatres / clinics / stations / ER), `cssd_service_sets` (sets per Surgery / OP
  Procedures / Dental service), issue to a location or for an `ot_request_id` / `service_order_id` (pack carries the
  patient; `cssd.case_target`), OT case box *Sterile instrument packs* (`otcase.cssd_use` → Used + `ot_case_id`), ward
  pre-op fact `sets_needed` / `sets_issued`. `inv_stores.is_cssd` (Stores & Taxes; seeded *CSSD Sub-Store*), item types
  *Instrument* / *CSSD consumable*. `merge.MOVE` covers `cssd_packs.patient_id`. 59b-1: `cssd_set_versions` (`cssd.save_version` on
  every set save when the instruments differ; version 1 seeded for old sets), receipts `cssd_receipts` (CSR…) +
  `cssd_receipt_lines` on receive, `cssd.inspect` (per-instrument found / damaged against the current version +
  Inspection checklist → `cssd_inspections` Complete / Discrepancy for the copy's `last_wash_id`), packing needs that
  inspection and every Packing checklist item (`cssd_checklist_items`, Master → CSSD Setup → Checklists); the pack
  keeps `inspection_id`, `version_id`, `checklist_json`, `count_ok` / `count_note` from the inspection (label
  INCOMPLETE); issue page also lists recent OP procedure orders of mapped services. Test helpers `cssd_inspect`,
  `cssd_checks`. 59b-2 (`cssd/qc.py`, blueprint `cssdqc` `/cssd/qc` on menu `cssd_process`): `cssd_qc_tests` (`QC_TESTS`:
  Bowie-Dick daily per steam sterilizer – `qc.load_problem` refuses a steam load without today's latest test passed –,
  leak / soil / foil / seal weekly, warnings on Sterile Processing), `cssd_repairs` opened by `qc.open_repairs` from
  inspection damage / shortfall (Open → Sent for repair (vendor) → Repaired / Replaced / Condemned (note) / Found).
  Tests that start steam loads call `cssd_bowie_dick(app)` first. The user's 8-phase CSSD plan is mapped
  onto 59b–59d in `IMPLEMENTATION_PLAN.md`. 59c-1: `cssd_bins` (Master → CSSD Setup → Storage bins, seeded R1-S1-B1 …),
  `cssd_packs.bin_id` set by `cssd.put_away` (scan bin then packs; events *Put away* / *Moved*), store tab shows the bin
  and counts packs not in a bin; reservations as columns `cssd_packs.reserved_ot_request_id` / `reserved_at` /
  `reserved_by` (`cssd.reservations` page, `reserve` first expiry first valid at `scheduled_start`, `unreserve`);
  `issue` refuses a pack reserved for another case and preselects the case's; `cssd.leave_store(db, pack_id)` clears
  bin + reservation whenever a pack leaves the store (issue, receive, expiry, failed / recalled load);
  `release_stale_reservations` (surgery Cancelled / Completed / Postponed or > 24 h past) runs when the store pages
  load. Test helper `cssd_sterile_pack(app, barcode, days)`. 59c-2 (`cssd/requests.py`): blueprints `cssdreq`
  `/cssd/requests` (menu `cssd_requests` view / create / acknowledge, granted on upgrade to `nursing_indent` / `ot_preop`
  view holders) and `cssdalloc` `/cssd/allocation` (on `cssd_process`; decide / issue need `issue`): `cssd_requests`
  (CRQ…, Requested → Approved / Rejected (reason) → Partly issued / Issued → Received; Cancelled before issue) +
  `cssd_request_lines` (`issued_qty` recounted by `refresh_status`); `allocation()` = free packs first expiry first
  (reserved skipped); issue goes through `process.issue_packs(db, codes, loc, who, back, case, ot_id, order_id,
  request_row)` (also used by `cssd.issue`; sets `cssd_packs.request_id`, clears `ack_at`); destination receipt
  `cssdreq.acknowledge` (`cssd_packs.ack_at` / `ack_by`, event *Received at destination*); `cssd.return_unused`
  puts an intact unused issued pack back in the store (expiry kept, issue / patient fields cleared, event *Returned to
  store*). 59c-3 (`cssd/loaners.py`, blueprint `cssdloan` `/cssd/loaners` on `cssd_process`): `cssd_loaners` (LN…,
  vendor, surgery, second-person count `checked_by`) creates a temporary set (`cssd_sets.vendor_id`, code = LN…, version 1)
  and one copy that runs the normal cycle; `case_target` adds the surgery's loaner sets; `give_back` only when the copy
  is Washed / Packed / Sterile (shortfall needs a note) → copy Retired, set inactive (events *Loaner received* /
  *Loaner returned*). Implant register: `ot_implant_uses` recorded on the OT case (`otcase.implant` /
  `implant_remove`, `ot_case:edit`) from a GS1 / UDI scan (`drugs.parse_barcode` now also returns `serial` (21)),
  lot or serial required, expired refused, Item Master matched by GTIN (`sfda_code` copied), linked to an unlinked
  `ot_charge_items` line of the item; removal keeps the row with a reason; `merge.MOVE` has it; search
  `cssdloan.implants` (audited). Item Master: `sfda_code` is checked against the SFDA list only for medicines; devices
  keep their MDNR registration as typed. 59d-1 (`cssd/quality.py`, blueprint `cssdnc` `/cssd/quality` on
  `cssd_process`): `raise_nc()` writes `cssd_nonconformances` (NC…, `NC_KINDS`) and opens a Quality `incidents` row
  (category *Sterilization / CSSD*, added to the `incident_category` list; patient when a used pack is involved) – the
  CAPA lives in the incidents module; `recall_load()` (positive BI on a released load in `cssd.bi`, or
  `recall_by_hand` with `override`) → `_fail_packs` + `open_recall()`: `cssd_recalls` (RC…, one per load,
  `source_load_id`) + `cssd_recall_notices` (Treating doctor per used pack – surgeon / visit doctor – and Infection
  control) + a non-conformance; `suspect_loads()` = same sterilizer's released loads since its last negative BI
  (`recall_more`); `close` needs notices recorded, no recalled pack still Issued, a note and `cssd.licence_problem`
  (`compliance_settings.require_cssd_licence`, Personnel → Licences settings; also checked on load release / early
  release). `merge.MOVE` covers both patient columns. Test helper `cssd_load_row`. 59d-2 (`cssd/dashboard.py`,
  blueprint `cssddash` `/cssd/dashboard` on `cssd_process`): `figures()` (stages, loads running / quarantined, BI unread
  > 48 h, packs expiring ≤ 7 days / expired / not in a bin, open requests, recalls, non-conformances, repairs,
  loaners, QC due, locations below par), `mis(from, to)` report (+ `format=csv`, audited), `cssd_par_levels`
  (location × set × qty) with `par_rows()` held / on order / short and `request_shortfall` → a `cssd_requests` row.
  **CSSD (phase 59) complete.**
- **Reports & BI** (phase 43; `reports.py`, blueprint `reports` /reports, five menus granted by hand:
  `bi_overview` Executive Summary, `bi_occupancy` Bed Occupancy & ALOS, `bi_er` ER Waiting Times, `bi_revenue`
  Revenue & Collections, `bi_ivf` IVF Outcomes; view / print + CSV export): computes bed occupancy from `bed_stays`
  (excluding Held / Temporary stays), ALOS, 30-day readmissions and mortality on discharges; ER wait to triage /
  doctor against `er.WAIT_WARN_MIN`; billed revenue and cash / refunds from `payments`; IVF clinical pregnancy rates
  by cycle type and age band.
- **NPHIES foundation** (phase 50; `nphies.py`, `nphies_fhir.py`; blueprints `nphies` /master/nphies, menu
  `nphies_setup` granted on upgrade to `code_sets` holders; `nphies_msg` /insurance/nphies, menu `nphies_messages`
  granted on upgrade to `ins_claims` / `ins_preauth` holders): SBS codes added on `encounter_types` and
  `ip_bed_categories` (`codesets.check`); `bill_items.code_system` / `item_code` snapshot SBS (consultations, bed
  charges, services, surgery) and SFDA (medicines) at bill creation across all billing entry points.
  `nphies_settings` (facility NPHIES ID, `Mock` / `Sandbox` / `Production`, endpoint URL), `nphies_payers` (company →
  payer NPHIES ID + VAT number), pure-Python FHIR R4 Bundle builders (`build_eligibility_bundle`, `build_claim_bundle`,
  `build_communication_bundle`) + `validate_bundle` (CHI rules), `nphies_messages` log (`merge.MOVE` updated) and
  pluggable transport (`MockTransport` simulator for offline/testing + `HttpTransport` ready for CHI onboarding).
- **NPHIES transactions** (phase 51; `nphies.py`, `insurance.py`, `elig` /insurance/eligibility menu `ins_eligibility`
  view / create granted on upgrade to `ins_preauth` and `encounters` holders): *Eligibility* (`insurance_eligibilities`,
  `ELG…`, `merge.MOVE` updated) runs `CoverageEligibilityRequest` checks from Patient profile, Encounter view, or
  Insurance → Eligibility (`MockTransport` treats expired policies as `Ineligible`). *Prior authorisation* supports
  `send_preauth` (applies `ClaimResponse` approvals/queries/rejections), `poll_preauth` (`Poll` for deferred decisions),
  and `communicate_preauth` (`Communication` with attached encounter clinical notes and authorised results).
  *Claims* support `send_claim` (`Draft` → `Submitted` or synchronous `Denied`), `sync_claim_remittance` (polls
  `PaymentReconciliation` / `ClaimResponse`, posts settlements and disallowances through `insurance.apply_remittance` +
  `billing.recalc`, or marks `Denied` with `denial_code`), and *Correct & resubmit* (`claims.new?resubmit_of=<cid>`,
  linking `resubmitted_from_id`).
- **Insurance & Claims** (phase 42; `insurance.py`, blueprints `preauth` /insurance/preauth, menu `ins_preauth` view /
  create / edit / approve / cancel; `claims` /insurance/claims, menu `ins_claims` view / create / edit / approve /
  cancel / print; granted on upgrade to `billing` / `ip_billing` holders): *Pre-authorisation* (`insurance_preauths`,
  `PA…`) pulls OT estimates (`ot_requests.estimate_total` / `estimate_json`), IVF cycle package estimates
  (`ivf_billing.package_estimate` under the payer price list), IP accounts or encounter orders; Draft → Submitted →
  Approved / Partly approved (`approval_no`, `approved_amount`, validity dates) / Info requested / Rejected / Cancelled;
  linked from OT request, IVF cycle and IP account. *Claims* (`insurance_claims`, `insurance_claim_bills`, `CLM…`)
  group unpaid / partly paid Insurance bills of a patient and policy (IP bills once the final bill is prepared; no bill
  on two active claims; `billing.cancel_bill_view` blocks cancelling a claimed bill), optionally linked to an approved
  pre-auth, with ICD-10 diagnoses; Draft → Submitted → Partly settled / Settled / Denied / Cancelled; printable A4
  claim statement (`print`). *Reconciliation* (`insurance_remittances`, `insurance_remittance_lines`): records insurer
  remittances (paid + disallowed per bill), posts real `payments` rows via `billing.recalc`, allows writing off
  disallowed balances onto `bills.discount`, and provides payer reconciliation & ageing (`0–30`, `31–60`, `61–90`,
  `90+` days). Merge moves `insurance_preauths` and `insurance_claims`.
- **Hardening**: SQLite WAL + 10 s busy timeout; security headers (CSP, nosniff, frame DENY, no-store on HTML;
  HSTS and Secure cookie with env `HMS_HTTPS=1`); sign-in lockout (`login_attempts`, `auth.locked_minutes`,
  5 per username / 20 per address in 15 min, cleared by an admin password reset, failures audited
  `login_failed`); errors logged to `instance/logs/hms.log`; 413 / 500 pages. Passwords ≥ 10 characters, not
  containing the username (`auth.password_problem`); a password change ends other sessions (`session["pw"]`);
  every redirect target from a form or URL goes through `auth.safe_path` (also a Jinja global); POST requests
  open `BEGIN IMMEDIATE` in `get_db()` (read-then-write is safe); form numbers via `db.finite_float`;
  `HMS_PROXY_COUNT` behind a reverse proxy; `init-db` asks for the admin password (never written to a file).
  Test strategy: `TESTING.md`. CSP `script-src 'self'` (no inline scripts; styles still allow `'unsafe-inline'`).
  Per-tab sign-in (21 Dec, user): every tab needs its own tab key – `auth.add_tab` at sign-in (`session["tabs"]`, last 30),
  handed once to the page (`take_new_tab`, `<meta name="hms-tab">` in base / print_base), kept in that tab's
  sessionStorage by `static/tab_guard.js` (page hidden until `/tab-check` passes; BroadcastChannel finds duplicated
  tabs; tabs the HIS opens get `rel="opener"` from common.js and inherit the key); the server refuses a POST (`_tab`
  field added by common.js) or script call (`X-Tab-Token` from `hmsHeaders()`) without a valid key (`TAB_FREE`:
  sign-in, MFA, sign-out, tab check, public); `/login?tab=1` signs a tab in again (same user: adds a key, other tabs
  keep theirs; audit `tab_signin`); the sign-in page always renders signed-out (`shell` in base.html). The session
  cookie is not permanent (ends when the browser closes; the server still ends it 8 h after sign-in). Config
  `TAB_GUARD` (default on). `HisClient` sends the newest tab key (`as_script="no-tab"` to leave it out).
  Security audit (21 Dec): uploads only through `uploads.check(upload, kinds)` (extension + magic bytes) and served
  with `uploads.send(name, kinds)` (exact type, no-script CSP, 404 for other kinds); server-side session register
  `user_sessions` (`auth.session_alive` / `end_session`: sign-out, idle, 8 h after sign-in end it – a copied cookie
  dies); every CSV export via `security.csv_writer` (formula cells get a leading apostrophe); NPHIES endpoint via
  `nphies.endpoint_problem` (https, no local / private hosts – SSRF); login checks a dummy hash for unknown users
  (timing); JSON / CSV responses `no-store`, Permissions-Policy, COOP. Fuzz of 592 GET routes: no 500 / SQL error /
  reflected script.
  Request hardening (21 Dec): POSTs from another site refused (`security.cross_site_problem`, `TRUSTED_ORIGINS` /
  `HMS_TRUSTED_ORIGINS`); `@json_endpoint` calls need `X-CSRF-Token` (JS: `hmsHeaders()` / `hmsJSON()` in `static/api.js`,
  any new `fetch` must send `hmsHeaders()`), 403 otherwise; `JSON_RATE_LIMIT` (120 / min per user and endpoint, 429,
  state in `app.extensions["hms_rate"]`); `__Host-hms_session` cookie with `HMS_HTTPS=1`; item search hides purchase
  rates from non-purchasing users. Tests: the `app` fixture sets `test_client_class = HisClient` (adds the header to
  JSON calls; `as_script=False` to send a call without it).
  NCA ECC (phase 46, `security.py`): `audit(action, entity, id, detail)` appends an HMAC-chained row (ip, detail,
  prev_hash, hash; triggers refuse UPDATE / DELETE – tests that must edit audit rows call `security.drop_triggers`);
  `security.VIEW_LOG` endpoints log `view` (10 min de-dup); idle timeout `compliance_settings.idle_minutes` (session
  `last_seen`, `?auto=1` reloads aren't activity, `auth.keepalive`); TOTP two-step sign-in (`auth.mfa` public pending
  step, `mfa_policy`, `users.mfa_reset`; session stamp = `auth.user_stamp`); *Audit Trail* menu `audit_trail` +
  `flask --app hms verify-audit`. The audit chain needs a stable SECRET_KEY (`HMS_SECRET_KEY` / `instance/secret_key`).

- **Attendance, ICU 2, dialysis follow-ups, kiosk, finance follow-ups, staff mobile (23 Dec, Claude Code):**
  `hr_attendance.py` (`hratt` /hr/attendance, menu `hr_attendance` view / edit / approve; `hratt.my` / `team` / `overtime`
  SIGNED_IN): rosters (8 h / 48 h, Ramadan 6 h / 36 h for Muslim staff, break after 5 h, a seventh working day needs an
  approver's reason), holidays, clock in / out → late / overtime, overtime approved by the line manager; `month_attendance`
  feeds `hr_payroll.compute_slip` (approved overtime replaces the typed hours, absent rostered days unpaid); a nurse is
  assigned only when rostered for that shift and not on leave. `icu_infusions.py` (`icuinf`): mL/h from dose / weight /
  strength, usual maximum needs a reason, one running line per drug; episode unit ICU / CCU / PICU (PICU age bands, PALS
  hypotension; CCU rhythm, chest pain, STEMI door-to-ECG / balloon / needle). `dialysis_ext.py` (`dialx` on menu
  `dialysis`, `portalpd` public portal page): monthly KDIGO lab dashboard; PD prescription (doctor), exchange diary by the
  unit or the patient, cloudy bag / exit-site alert closed with the action. `kiosk.py` (menu `kiosk` view): kiosk mode,
  two identifiers, check-in through `create_encounter`, printed token, pay at the cashier. `gl_extras.py` (`glx`): monthly
  end-of-service provision (art. 84, second approver, sweep source `eos_provision`), budgets and budget vs actual.
  `mobile.py` (`m` /m): nurse doses due (recorded through `mar.record`, `next=/m/…`) and the doctor's list / patient view.
  Tests `test_hra_*`, `test_icu2_*`, `test_dialysis_monthly_*`, `test_dialysis_pd_*`, `test_kiosk_*`, `test_finance_eos_*`,
  `test_staff_mobile_*`. Menus granted once on upgrade (`upgrade_steps` step `grant_hr_attendance_kiosk`): `hr_attendance` to `hr_staff:edit` / `nursing_assign:edit` (view, edit) and `hr_leave:approve` (view, approve) holders, `kiosk:view` to `encounters:create` holders; a new one-time step goes in `upgrade_steps` (works on databases that already have the tables).

### Not built yet (the plan: `IMPLEMENTATION_PLAN.md` → *Future development plan*)
- **Decisions / outside work first (block go-live):** VAT-inclusive vs exclusive prices (phase 48 assumes inclusive),
  the tax adviser's OK on zero-rating, adding `segno` / `cryptography`, ZATCA and CHI (NPHIES) onboarding, licensed
  code lists, hosting in the Kingdom.
- **Planned phases:** 49 ZATCA completion (stamp, Fatoora) · 51 live CHI sandbox verification (transactions built
  against `MockTransport` in phase 51, live endpoint runs once CHI onboarding completes) · 55b follow-ups (dropdown values, Hijri dates, bilingual
  lab reports) · 57 platform (57a–57c built; 57d PostgreSQL decided 23 Dec for the multi-facility target: 57d-1a, the adapter on SQLite, 57d-3a, date calculations, 57d-3b, text searches, 57d-3c, `COLLATE`, 57d-3d, the last 49, and 57d-3e, what a real server refused, built, 57d-2 (schema, functions, upgrades) and 57d-1b (connection) built; 57d-4a (gate, late audit rows, locks, connection pool, no outside call during a save) built; 57d-4b, 57d-4c (speed) and 57d-5 (`pg-copy`) built 25 Dec; 57d-6 backup / restore / drill built; live servers need the hosting decision; next multiple facilities).
  Next roadmap modules (vision.md gaps): dietary & nutrition, home healthcare & telemedicine, patient portal, dialysis,
  biomedical assets; phase 49 once ZATCA onboarding completes; 55b follow-ups after the hospital's Arabic review.
- **National platforms** once agreements exist: Yaqeen, SCFHS, Wasfaty, SeHE, Sehhaty / SEHA, MOH reporting.
- **Phases 12–13** (LIS / PACS interfaces, HL7 / DICOM) once a vendor is confirmed.
- **Roadmap modules** below (and [`vision.md`](vision.md) for the full Saudi-aligned enterprise HIS module catalogue with a status line per module – about 86 % built on 23 Dec): still to build – home healthcare / telemedicine, biomedical & assets, patient portal. Ambulance & Fleet has AMB-1 (register and readiness checks) and AMB-2 (transport requests and dispatch board); crew / competence (AMB-3), en-route record and ER handover (AMB-4), charges and vehicle stock (AMB-5), maintenance / compliance (AMB-6) and KPIs (AMB-7) remain.
Menus granted by hand (only admin has them on upgrade): `facilities`, `number_series`, `privacy_breaches`, `hh_audits`, `accreditation`, `patient_experience`, `cssd_process`, `bb_donors`, `bb_collection`, `bb_processing`, `bb_stock`, `bb_requests`, `lab_donor_tests`, `lab_crossmatch`, `nursing_assign`, `ivf_cycles`, `ivf_embryology`,
`ivf_packages`, `ivf_donors`, `ivf_consent_forms`, `ivflab`, `dlab_orders`, `dlab_work`, `patient_merge`, `ot_requests`,
`ot_pac`, `ot_schedule`, `ot_preop`, `ot_case`, `ot_billing`, `ot_reports`, `bi_overview`, `bi_occupancy`, `bi_er`,
`bi_revenue`, `bi_ivf`, `audit_trail`, `einvoicing`, `incidents`, `infection_control`, `quality_kpis`, `privacy_notice`, `privacy_retention`, `dr_backup`, `jobs`, `hl7` `nicu`, `icu`, `mortuary`, `medical_records`, `rehab`, `oncology`, `finance_recon`, `petty_cash`, `gl_journals`, `gl_reports`, `gl_accounts`, `hr_staff`, `hr_leave`, `hr_budget`, `hr_recruit`, `hr_payroll`, `hr_perf`, `hr_exit`, `lab_qc`, `dietary`, `dialysis`, `ambulance` (and `pharmacy_verify:approve`, `histopathology:authorise`, `microbiology:authorise`, `privacy_consents:export`, `anc:approve`).

---

# Target roadmap (HMIS modules)

1. Core HMIS Architecture
Master Modules
Patient Administration System (PAS)
Patient Registration
MRN Generation
Duplicate Patient Check
National ID / Iqama / Passport Verification
Insurance Verification
Demographics
Family Linking
VIP Patient Management
Merging Patient Records
Mortality Status
Appointment Management
Provider Scheduling
Clinic Templates
Multi-Specialty Booking
Referral Appointment
Walk-in Registration
Waitlists
Queue Management
SMS/WhatsApp Reminders
Telemedicine Appointments
Electronic Medical Records (EMR)
Clinical Documentation
Progress Notes
SOAP Notes
Treatment Plans
Diagnosis Management
ICD-10 Coding
SNOMED CT Integration
Clinical Attachments
Digital Signatures
2. Clinical Modules
Outpatient Department (OPD)
Features
Triage
Consultation
Vitals
Diagnosis
Orders
Prescriptions
Follow-Up Scheduling
Clinical Notes
Inpatient Management (IPD)
Admission
Bed Allocation
Room Transfer
Ward Management
Nursing Documentation
Physician Notes
Discharge
Discharge Summary
Follow-Up Plans
Clearance Process
Billing Clearance
Emergency Department (ER)
Features
Rapid Registration
Triage Levels
Emergency Tracking
Trauma Cases
Code Blue
ER Discharge
ER Conversion to Admission
3. Nursing Module
Nursing Assessment
Initial Assessment
Fall Risk Assessment
Braden Scale
Pain Assessment
Nursing Activities
Medication Administration
Intake Output Chart
Vital Assessment
Care Plans
Handover Notes
Incident Reporting
4. Pharmacy Management
OP Pharmacy
Prescription Validation
Drug Dispensing
Inpatient Pharmacy
Unit Dose Dispensing
Medication Returns
Pharmacy Features
Drug Interaction Checks
Allergy Checks
Stock Management
Controlled Drug Register
Narcotics Control
Batch Expiry Tracking
5. Laboratory Information System (LIS)
Sample Management
Order Creation
Barcode Generation
Sample Collection
Specimen Tracking
Laboratory
Hematology
Biochemistry
Microbiology
Histopathology
Cytology
Molecular Diagnostics
Reporting
Critical Result Alerts
Result Verification
Online Reports
6. Radiology Information System (RIS)
Imaging
X-Ray
CT
MRI
Ultrasound
Mammography
Fluoroscopy
Nuclear Medicine
Features
Scheduling
Technician Workflow
Radiologist Reporting
PACS Integration
DICOM Viewer
7. Operating Theatre (OT)
Pre-Operative
Consent
Checklist
Intra-Operative
Surgical Notes
Implant Tracking
Procedure Documentation
Post Operative
Recovery Monitoring
OT Utilization Reports
8. Dental Management System
Dental Charting
Tooth Diagram
FDI Numbering
Procedures
Scaling
Root Canal
Crown
Bridge
Orthodontics
Maxillofacial Surgery
Features
Odontogram
Dental Imaging
Treatment Plans
Progress Tracking
9. IVF Management System
Registration
Couple Registration
Infertility Assessment
IVF Treatment Cycle
Ovulation Induction
Egg Retrieval
Embryology
Embryo Transfer
Features
Embryo Tracking
Cryopreservation
Donor Management
Consent Management
ART Reports
10. Oncology Information System
Cancer Registry
TNM Staging
Cancer Classification
Chemotherapy
Protocols
Regimen Builder
Toxicity Monitoring
Radiation Oncology
Simulation
Planning
Scheduling
Features
Tumor Board Records
Survival Tracking
Follow-up Monitoring
11. Maternity & Gynecology
ANC
Antenatal Visits
Obstetric Risk Assessment
Labor & Delivery
Delivery Notes
Partograph
Birth Registration
Postnatal
Mother Follow Up
Baby Follow Up
12. Neonatal ICU (NICU)
Features
Neonatal Assessment
APGAR Score
Growth Charts
Neonatal Screening
13. ICU Management
Features
Ventilator Tracking
Critical Monitoring
Device Integration
ICU Scoring Systems
14. Mortuary Management
Features
Deceased Registration
Death Certificate
Body Transfer
Release Workflow
Autopsy Tracking
Mortuary Tracking
Refrigerator Allocation
Identification Labels
Relatives Documentation
Forensic Cases
15. CSSD (Central Sterile Supply Department)
Workflow
Decontamination
Instrument Collection
Cleaning
Packing
Tray Preparation
Sterilization
Steam Sterilization
ETO Sterilization
Plasma Sterilization
Distribution
OT Distribution
Ward Distribution
Features
Instrument Tracking
Sterilization Cycles
Biological Indicators
Batch Traceability
Recall Management
16. Blood Bank
Features
Donor Registration
Blood Collection
Component Separation
Cross Matching
Blood Issue
Transfusion Monitoring
17. Rehabilitation
Physiotherapy
Occupational Therapy
Speech Therapy
18. Home Healthcare
Features
Home Visits
Nurse Scheduling
Mobile Documentation
19. Dietary & Nutrition
Features
Diet Orders
Therapeutic Diets
Meal Distribution
Nutrition Assessment
20. Infection Control
Features
HAI Monitoring
Isolation Alerts
Contact Tracing
Infection Dashboards
21. Revenue Cycle Management
Billing
Cash Billing
Insurance Billing
Corporate Billing
Features
Revenue Tracking
Package Billing
Claims Submission
Rejections Management
22. Insurance Management
Features
Eligibility Checks
Preauthorization
Claim Submission
Claim Reconciliation
Denial Management
23. Finance & Accounting
Modules
General Ledger
Accounts Payable
Accounts Receivable
Assets
Cost Centers
Budgeting
24. Supply Chain Management
Procurement
Purchase Requests
Purchase Orders
Vendor Management
Inventory
Multi Store
Reorder Levels
Stock Transfers
Batch Control
25. Human Resources
Features
Employee Records
Payroll
Leave Management
Recruitment
Performance Management
26. Quality & Accreditation
Standards
JCI
CBAHI
NABH
NABL
CAP
Features
Audits
KPI Dashboard
Incident Reporting
Risk Management
27. Medical Coding
Coding Standards
ICD-10
ICD-11
CPT
HCPCS
DRG
28. Telemedicine
Features
Video Consultation
e-Prescriptions
Remote Monitoring
29. Patient Portal
Features
Appointments
Reports
Prescriptions
Invoices
Online Payments
30. Mobile Applications
Doctor App
Patient List
Notes
Orders
Nurse App
MAR
Vitals
Patient App
Appointments
Reports
31. Clinical Decision Support
Features
Drug Interaction Alerts
Allergy Alerts
Duplicate Therapy Checks
Clinical Protocols
32. Business Intelligence & Analytics
Dashboards
Occupancy Rate
ALOS
Revenue
Claims
Mortality
Readmission
33. Integrations
Healthcare Standards
HL7 v2
HL7 FHIR
DICOM
CDA
Integrations
PACS
LIS
ERP
Payment Gateway
SMS Gateway
National Health Platforms
34. Security & Compliance
Security
Role-Based Access Control (RBAC)
Multi-Factor Authentication
Audit Trail
Encryption
Compliance
HIPAA
GDPR
Saudi PDPL
NPHIES
HL7
FHIR
Recommended Database Design

Major entities:

Patient
Encounter
Visit
Appointment
Admission
Bed
Provider
Department
Order
Result
Medication
Prescription
Inventory
Claim
Invoice
Payment
Death Record
Embryo
Chemotherapy Cycle
Dental Treatment
Sterilization Batch
Blood Product
